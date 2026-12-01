"""
Cerebro de Luna, la asistente del estudio de reels.

- Conversa contigo con cariño y modismos paisas y hondureños (con memoria de lo que hablan).
- Habla SOLA: da recomendaciones mientras conversan y avisa cómo va el video.
- Maneja la música (tu carpeta `musica/` o Jamendo): «ponme…», pausa, siguiente, volumen.
- Entiende lo que escribes (con Groq; si falla, con reglas locales).
- Antes de crear un video SIEMPRE te pregunta: fondo, letra, fuego, 3D, stickers y voz
  (salta lo que ya dijiste en tu mensaje).
- Si dices que no te gusta algo, EDITA ESE MISMO VIDEO (no hace otro desde cero).

enviar_mensaje() devuelve un diccionario:
    {"texto": str, "opciones": [ {"texto": str, "accion": None | "elegir_imagen" | "elegir_stickers"} ],
     "video": ruta_mp4 | None}
Las "opciones" son botones rápidos que la interfaz muestra debajo del mensaje.
"""
import json
import os
import random
import re
import unicodedata

from dotenv import load_dotenv
from groq import Groq

from tools import biblioteca as BIB
from tools import musica as MU
from tools import opciones as OP
from tools import stickers as ST
from tools import video_pipeline as VP
from tools.video_pipeline import INFO_PRODUCTOS, NOMBRES_CORTOS

load_dotenv()

MODELO = "openai/gpt-oss-120b"
EXT_IMAGEN = (".png", ".jpg", ".jpeg", ".bmp")
EXT_ANIM = (".gif", ".webp", ".apng")


def _n(x) -> str:
    """Minúsculas, sin tildes ni emojis: para comparar textos."""
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 /+]", " ", x).strip()


NOMBRE_USUARIO = os.getenv("LUNA_NOMBRE_USUARIO", "Remi")
TRATOS = [NOMBRE_USUARIO]
_SIN = "\u00a7"          # marca interna: "esta vez no lleva apodo" (se limpia en _pulir)
_ESTADO_TRATO = {"turno": 0, "decidido": -1, "valor": _SIN, "ultimo": -99}
SEPARACION_TRATO = 4     # como mínimo 4 turnos entre un apodo y el siguiente


def _nuevo_turno():
    _ESTADO_TRATO["turno"] += 1


def _t():
    """
    El apodo de esta respuesta, o una marca de 'sin apodo'. Solo se usa de vez en cuando
    (más o menos 1 de cada 4 o 5 turnos) para que no suene repetitivo.
    """
    e = _ESTADO_TRATO
    if e["decidido"] == e["turno"]:
        return e["valor"]
    e["decidido"] = e["turno"]
    if e["turno"] - e["ultimo"] >= SEPARACION_TRATO and random.random() < 0.8:
        e["valor"], e["ultimo"] = random.choice(TRATOS), e["turno"]
    else:
        e["valor"] = _SIN
    return e["valor"]


def _pulir(texto):
    """Quita la marca de 'sin apodo' y deja la frase bien escrita (comas, mayúsculas)."""
    if not texto or _SIN not in texto:
        return texto
    t = re.sub(r"(^|[.!?]\s+|\n)" + _SIN + r"\s*,\s*", r"\1", texto)        # "§, hola"     -> "hola"
    t = re.sub(r"\s*,\s*" + _SIN + r"(?=\s*[.!?¿¡]|\s*$)", "", t)           # "listo, §."   -> "listo."
    t = re.sub(r",\s*" + _SIN + r"\s*,", ",", t)                             # "Robux, §, te" -> "Robux, te"
    t = re.sub(r"\s*" + _SIN + r"\s*,", ",", t)                              # "Oye §, ¿y"  -> "Oye, ¿y"
    t = re.sub(r",\s*" + _SIN + r"\s+", ", ", t)                             # "Listo, § ya" -> "Listo, ya"
    t = re.sub(r"\s*" + _SIN, "", t)                                          # resto
    t = re.sub(r"\s+([.,;:!?])", r"\1", t)
    t = re.sub(r"(^|[.!?]\s+|\n)([¿¡]?)([a-záéíóúñ])", lambda m: m.group(1) + m.group(2) + m.group(3).upper(), t)
    return t.strip()


def _regular_apodo(texto, estado=None):
    """
    Respuestas de la IA: quita 'papacito' (y tu nombre) cuando este turno no toca, y deja como máximo
    una vez. `estado` = {"usado": bool} para controlarlo a lo largo de varias frases seguidas.
    """
    if not texto:
        return texto
    permitido = _t() != _SIN
    estado = estado if estado is not None else {"usado": False}
    patron = re.compile(r"(,\s*)?\b(papacito(?: pue)?|" + re.escape(NOMBRE_USUARIO) + r")\b(\s*,)?", re.I)

    def sub(m):
        if m.group(2).lower().startswith("papacito"):       # «papacito» nunca se deja pasar
            return "," if (m.group(1) and m.group(3)) else ""
        if permitido and not estado["usado"]:
            estado["usado"] = True
            return m.group(0)
        return "," if (m.group(1) and m.group(3)) else ""
    t = patron.sub(sub, texto)
    t = re.sub(r"\s{2,}", " ", t)
    t = re.sub(r"\s+([.,;:!?])", r"\1", t)
    t = re.sub(r"(^|[.!?]\s+)([¿¡]?)([a-záéíóúñ])", lambda m: m.group(1) + m.group(2) + m.group(3).upper(), t)
    return t.strip()


# Lo que Luna recomienda por producto: (valor, etiqueta para la frase) y el tema de fondo sugerido
ESTILO_PRODUCTO = {
    "diamantes_free_fire": dict(letra=("gamer", "gamer"), efecto=("fuego azul", "fuego azul"),
                                objeto3d=("gema", "una gema"), voz=("mujer", "voz de mujer"),
                                tema="diamantes azules brillando con fuego y chispas"),
    "robux": dict(letra=("comic", "cómic"), efecto=("fuego", "fuego"),
                  objeto3d=("moneda", "una moneda"), voz=("hombre", "voz de hombre"),
                  tema="lluvia de monedas doradas en un mundo de bloques de colores"),
    "gamepass_xbox": dict(letra=("futurista", "futurista"), efecto=("fuego verde", "fuego verde"),
                          objeto3d=("gema", "una gema"), voz=("hombre", "voz de hombre"),
                          tema="control de videojuego verde neón con rayos de energía"),
    "gamepass_ps": dict(letra=("futurista", "futurista"), efecto=("fuego azul", "fuego azul"),
                        objeto3d=("gema", "una gema"), voz=("hombre", "voz de hombre"),
                        tema="control azul neón con luces y partículas"),
    "spotify": dict(letra=("elegante", "elegante"), efecto=("fuego verde", "fuego verde"),
                    objeto3d=("moneda", "una moneda"), voz=("mujer", "voz de mujer"),
                    tema="ondas de sonido verdes neón y audífonos brillando"),
    "nitro": dict(letra=("futurista", "futurista"), efecto=("fuego morado", "fuego morado"),
                  objeto3d=("gema", "una gema"), voz=("mujer", "voz de mujer"),
                  tema="nebulosa neón morada con rayos de energía"),
    "boost_nitro": dict(letra=("gamer", "gamer"), efecto=("fuego morado", "fuego morado"),
                        objeto3d=("gema", "una gema"), voz=("hombre", "voz de hombre"),
                        tema="rayos de energía rosa y morado subiendo como cohete"),
}

CONSEJOS_GENERALES = [
    "Un tip de edición, {t}: los primeros dos segundos son clave, empieza con algo que llame la atención.",
    "En video vertical, {t}, deja los textos importantes lejos de los bordes para que no los tape la app.",
    "{t}, si cortas justo cuando termina cada frase, el video se siente más ágil y profesional.",
    "Mira {t}: cambiar de plano o de zoom cada dos o tres segundos mantiene a la gente viendo.",
    "{t}, los subtítulos grandes y con buen contraste ayudan un montón, mucha gente ve sin sonido.",
    "Oye {t}, ¿y si le ponemos stickers en tendencia? Le dan más vida al video.",
    "Mira {t}: un fondo negro con letra futurista y fuego azul se ve bien pro.",
    "Un tip, {t}: los videos de unos quince segundos se quedan mejor en TikTok y en Reels.",
    "Si algún video no te convence, {t}, dime qué le cambio y lo edito sin empezar de cero.",
    "Prueba la letra «mucha variedad», {t}: cada texto sale con su propio estilo.",
    "{t}, el fuego en una palabra clave llama la atención rapidito. ¿Lo probamos?",
    "Recuerda, {t}: puedes subir tu propia imagen de fondo si tienes una que te guste.",
]

PROGRESO = [
    (25, "Ya voy por la cuarta parte, {t}. Aguanta un ratito."),
    (55, "Vamos por la mitad, {t}. Se está viendo bien."),
    (85, "Casi listo, {t}. Ya mero."),
]


def _opc(texto, valor, accion=None):
    return {"texto": texto, "valor": valor, "accion": accion}


# ---------------------------------------------------------------------------
# Preguntas (cada una con sus botones)
# ---------------------------------------------------------------------------
PREGUNTAS = {
    "producto": dict(
        texto="¿De qué producto quieres el video?",
        opciones=[_opc(NOMBRES_CORTOS[k], k) for k in INFO_PRODUCTOS]),
    "estilo_video": dict(
        texto="¿Qué estilo de video quieres?\nMotion: titulares y tarjetas limpias sobre fondo crema, con "
              "subtítulos sincronizados (sin imágenes de IA). Clásico: fondos con IA, letras con efectos y fuego.",
        opciones=[_opc("🧩 Motion (tarjetas y titulares)", "motion"),
                  _opc("🎞️ Clásico (fondo con IA y efectos)", "clasico")]),
    "fondo": dict(
        texto="¿Cómo quieres el fondo?\n¿Tienes una imagen tuya, la genero con IA, o lo dejamos negro con solo letras?",
        opciones=[_opc("📎 Tengo mi imagen", "archivo", "elegir_imagen"),
                  _opc("✨ Que la IA lo genere", "ia"),
                  _opc("⬛ Negro, solo letras", "negro"),
                  _opc("🟩 Verde de la marca", "color")]),
    "tema": dict(
        texto="¿De qué quieres el fondo? Cuéntame la idea para que sea llamativo y tenga que ver "
              "(ej: diamantes azules con fuego, ciudad neón de noche, monedas doradas lloviendo) "
              "o dime «tú decide» y lo hago según el producto.",
        opciones=[_opc("🎲 Tú decide", "")]),
    "ruta_imagen": dict(
        texto="Perfecto. Elige tu imagen de fondo (botón de abajo o el clip 📎).",
        opciones=[_opc("📎 Elegir imagen…", "archivo", "elegir_imagen")]),
    "letra": dict(
        texto="¿Qué estilo de letra quieres?",
        opciones=[_opc("Normal", "normal"), _opc("Elegante", "elegante"),
                  _opc("Futurista / sci-fi geométrica", "futurista"), _opc("Gamer", "gamer"),
                  _opc("Cómic", "comic"), _opc("Manuscrita", "manuscrita"),
                  _opc("🎨 Mucha variedad", "variado")]),
    "efecto": dict(
        texto="¿Quieres que una palabra clave tenga fuego saliendo?",
        opciones=[_opc("🔥 Fuego", "fuego"), _opc("🔵 Fuego azul", "fuego azul"),
                  _opc("🟢 Fuego verde", "fuego verde"), _opc("🟣 Fuego morado", "fuego morado"),
                  _opc("🚫 Sin efecto", "ninguno")]),
    "objeto3d": dict(
        texto="¿Quieres un objeto 3D girando (gema o moneda)?",
        opciones=[_opc("💎 Sí, automático", "auto"), _opc("💎 Gema", "gema"),
                  _opc("🪙 Moneda", "moneda"), _opc("🚫 Sin 3D", "ninguno")]),
    "imagenes": dict(
        texto="¿Quieres poner imágenes tuyas en el video (logo, foto del producto, capturas)?\n"
              "Puedes escribir el nombre de una de tu carpeta (ej: «usa logo») o «agarra 3 de mi carpeta». "
              "Si quieres que les quite el fondo, di «sin fondo».",
        opciones=[_opc("🗂️ Algunas de mi carpeta", "carpeta"),
                  _opc("📎 Elegir mis imágenes…", "archivos", "elegir_stickers"),
                  _opc("🚫 Ninguna", "ninguno")]),
    "imagenes_archivos": dict(
        texto="Elige tus imágenes (puedes marcar varias).",
        opciones=[_opc("📎 Elegir imágenes…", "archivos", "elegir_stickers")]),
    "stickers": dict(
        texto="¿Le ponemos stickers o GIFs para que no quede seco? "
              "(puedes escribir el nombre de uno de tu carpeta de GIFs)",
        opciones=[_opc("🗂️ Los de mi carpeta", "carpeta"),
                  _opc("📎 Elegir mis GIF/stickers…", "archivos", "elegir_stickers"),
                  _opc("🔥 Buscar en tendencia", "tendencia"),
                  _opc("🚫 Sin stickers", "ninguno")]),
    "stickers_archivos": dict(
        texto="Elige tus GIFs o stickers (puedes marcar varios).",
        opciones=[_opc("📎 Elegir archivos…", "archivos", "elegir_stickers")]),
    "voz": dict(
        texto="¿Con voz? ¿Hombre o mujer?",
        opciones=[_opc("🎙️ Voz de hombre", "hombre"), _opc("🎙️ Voz de mujer", "mujer"),
                  _opc("🔇 Sin voz", "ninguna")]),
}
ORDEN_CREAR = ["producto", "estilo_video", "fondo", "letra", "efecto", "objeto3d", "imagenes", "stickers", "voz"]

DEFECTOS = dict(imagenes="ninguno", estilo_video="motion", fondo="ia", tema="", letra="variado", efecto="fuego",
                objeto3d="auto", stickers="ninguno", voz="ninguna")

MENU_EDITAR = [
    _opc("🖼️ Fondo", "fondo"), _opc("🔤 Letra", "letra"), _opc("🔥 Fuego en una palabra", "efecto"),
    _opc("💎 Objeto 3D", "objeto3d"), _opc("🖼️ Mis imágenes", "imagenes"),
    _opc("🎭 Stickers y GIFs", "stickers"), _opc("🗣️ Voz", "voz"),
    _opc("📝 Cambiar un texto", "textos"), _opc("🎞️ Otras animaciones", "animaciones"),
    _opc("🔁 Guion nuevo", "guion"),
]

FRASES_NO_ME_GUSTA = ("no me gusta", "no me convence", "mejoralo", "mejorarlo", "esta feo", "queda feo",
                      "cambialo", "editalo", "editar este", "editar el video", "arreglalo", "no quedo")


def self_n(n):
    return f"{n} archivo tuyo" if n == 1 else f"{n} archivos tuyos"


class LLMHandler:
    def __init__(self):
        try:
            self.client = Groq(api_key=os.getenv("GROQ_API_KEY")) if os.getenv("GROQ_API_KEY") else None
        except Exception:  # noqa: BLE001
            self.client = None
        self.on_estado = None          # la interfaz lo conecta para mostrar el progreso
        self.on_habla = None           # la interfaz lo conecta para que Luna hable sola
        self.on_habla_frase = None     # ... y para hablar por frases mientras la IA escribe
        self._llm_respondio = False
        self._prog = set()
        self._consejos_dichos = set()
        self.hist = []                 # últimas frases de la charla con Luna
        self.est = None                # estado de la conversación guiada
        self.ultimo = VP.ultimo_proyecto()   # último video hecho (para poder editarlo)
        self.ultimo_archivo_subido = None    # último archivo de video subido por el usuario

    # ------------------------------------------------------------------ utilidades
    def _estado(self, msg):
        if self.on_estado:
            try:
                self.on_estado(msg)
            except Exception:  # noqa: BLE001
                pass
        m = re.search(r"(\d+)%", msg or "")
        if m:
            pct = int(m.group(1))
            for umbral, frase in PROGRESO:
                if pct >= umbral and umbral not in self._prog:
                    self._prog.add(umbral)
                    self._hablar(frase.format(t=_t()))

    def _hablar(self, texto):
        """Luna dice algo por su cuenta (la interfaz decide si puede en ese momento)."""
        _nuevo_turno()
        texto = _pulir(texto)
        if self.on_habla:
            try:
                self.on_habla(texto)
            except Exception:  # noqa: BLE001
                pass

    # ---- cosas que Luna dice sola
    def saludo(self):
        _nuevo_turno()
        t = _t()
        return (_pulir(f"Hola {t}, soy Luna 🌙 Puedo charlar contigo, darte consejos, ponerte música mientras "
                       f"trabajamos (dime «ponme música») y ayudarte con tus videos: armo y edito reels contigo. "
                       f"Si algo no te gusta, edito ESE MISMO video sin empezar de cero."),
                _pulir(f"Hola {t}, soy Luna. ¿Qué hacemos hoy?"))

    def consejo(self):
        """Una recomendación (texto) que sirve ahora mismo. Local y rápida, sin internet."""
        _nuevo_turno()
        t = _t()
        ideas = list(CONSEJOS_GENERALES)
        pr = self.ultimo
        if pr and pr.get("producto") in ESTILO_PRODUCTO:
            e = ESTILO_PRODUCTO[pr["producto"]]
            nom = NOMBRES_CORTOS[pr["producto"]]
            ideas += [
                f"Para {nom}, {t}, te recomiendo la letra {e['letra'][1]} con {e['efecto'][1]}. Pega duro.",
                f"{t}, ¿y si en tu video de {nom} le ponemos {e['objeto3d'][1]} en 3D girando?",
            ]
        libres = [i for i in ideas if i not in self._consejos_dichos] or ideas
        elegido = random.choice(libres)
        self._consejos_dichos.add(elegido)
        return _pulir(elegido.format(t=t))

    def _reco(self, key):
        """(frase, valor_recomendado) para la pregunta actual, según el producto elegido."""
        d = self.est["datos"] if self.est else {}
        prod = d.get("producto") or (self.ultimo or {}).get("producto")
        e = ESTILO_PRODUCTO.get(prod)
        if not e:
            return None
        nom = NOMBRES_CORTOS[prod]
        t = _t()
        if key == "fondo":
            return (f"{t}, te recomiendo que la IA lo genere, así queda llamativo y con tema de {nom}.", "ia")
        if key == "letra":
            return (f"Para {nom}, {t}, te recomiendo la letra {e['letra'][1]}.", e["letra"][0])
        if key == "efecto":
            return (f"Con {nom} se ve brutal el {e['efecto'][1]}, {t}.", e["efecto"][0])
        if key == "objeto3d":
            return (f"Yo le pondría {e['objeto3d'][1]} girando en 3D, {t}.", e["objeto3d"][0])
        if key == "stickers":
            return (f"Ponle stickers en tendencia, {t}, para que no quede seco.", "tendencia")
        if key == "voz":
            return (f"Con {nom} le queda bien la {e['voz'][1]}, {t}.", e["voz"][0])
        return None

    def reiniciar(self):
        self.est = None
        self.hist = []

    @staticmethod
    def _r(texto, opciones=None, video=None, voz=None, musica=None):
        """voz = lo que Luna dice en voz alta (si es None, se lee el texto resumido)."""
        return {"texto": _pulir(texto), "opciones": opciones or [], "video": video, "voz": _pulir(voz),
                "musica": musica}

    def _llm_json(self, sistema, usuario, max_tokens=900):
        if not self.client:
            return None
        try:
            r = self.client.chat.completions.create(
                model=MODELO,
                messages=[{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
                max_tokens=max_tokens, temperature=0.2, reasoning_effort="low",
                response_format={"type": "json_object"})
            txt = r.choices[0].message.content or ""
            try:
                return json.loads(txt)
            except Exception:  # noqa: BLE001
                m = re.search(r"\{.*\}", txt, re.DOTALL)
                return json.loads(m.group(0)) if m else None
        except Exception:  # noqa: BLE001
            return None

    PERSONA = (f"Eres Luna, una asistente cariñosa, tranquila y cercana, con mucha experiencia editando video "
               f"(cortes, ritmo, ganchos, subtítulos, música, formato vertical, reels y TikToks). El usuario se "
               f"llama {NOMBRE_USUARIO}. Hablas como una mujer paisa de Medellín, Colombia, simpática "
               f"y natural, como una amiga: respondes directo a lo que te dicen, sin rodeos y sin repetir lo que "
               f"ya dijiste. NUNCA le dices «papacito» ni apodos cariñosos; la mayoría de tus respuestas NO llevan "
               f"apodo ni su nombre. Sueltas a veces "
               f"un «pues», un «hágale» o un «pue», sin exagerar. No eres solo de reels ni de ningún negocio: "
               f"puedes charlar de lo que él quiera, escucharlo, darle ánimo y darle consejos cuando te los pida "
               f"(de edición de video, de contenido, de la vida diaria). Si es algo serio como salud, dinero o "
               f"temas legales, ayúdalo con cariño pero recuérdale que consulte con un profesional. Esto sí lo "
               f"haces en esta app: crear y editar videos (reels) con él, ponerle música de su carpeta «musica» "
               f"(o abrirle una canción en YouTube), darle recomendaciones y charlar. NUNCA digas que no puedes "
               f"hacer algo de esa lista; si te piden algo fuera de ella, dilo con naturalidad y ofrece lo más "
               f"cercano que sí haces. Tus respuestas se LEEN EN VOZ ALTA: normalmente 2 o 3 frases cortas; si te "
               f"piden un consejo o que cuentes algo puedes extenderte hasta 5 o 6 frases, hablando como en una "
               f"conversación, sin listas, sin emojis y sin markdown. Cuando venga al caso, ofrécele crear o "
               f"editar un video contigo, pero sin insistir. No inventes que ya hiciste cosas que no hiciste.")

    def _recordar(self, rol, texto):
        self.hist.append({"role": rol, "content": texto})
        self.hist = self.hist[-16:]

    def _mensajes(self, mensaje, extra=""):
        sistema = self.PERSONA + (" " + extra if extra else "")
        return [{"role": "system", "content": sistema}] + self.hist + [{"role": "user", "content": mensaje}]

    def _llm_texto(self, mensaje, extra=""):
        if not self.client:
            return ""
        try:
            r = self.client.chat.completions.create(
                model=MODELO, max_tokens=450, temperature=0.8, reasoning_effort="low",
                messages=self._mensajes(mensaje, extra))
            resp = _regular_apodo((r.choices[0].message.content or "").strip())
            self._llm_respondio = bool(resp)
            return resp
        except Exception:  # noqa: BLE001
            return ""

    def _llm_stream(self, mensaje, extra="", on_frase=None):
        """
        Respuesta por frases: cada frase se entrega apenas está completa (para que Luna empiece a hablar
        mientras la IA sigue escribiendo). Devuelve el texto completo.
        """
        if not self.client:
            return ""
        try:
            flujo = self.client.chat.completions.create(
                model=MODELO, max_tokens=450, temperature=0.8, reasoning_effort="low",
                messages=self._mensajes(mensaje, extra), stream=True)
        except Exception:  # noqa: BLE001
            return ""
        estado, buf, partes = {"usado": False}, "", []

        def entregar(frase):
            frase = _regular_apodo(frase.strip(), estado)
            if frase:
                partes.append(frase)
                if on_frase:
                    on_frase(frase)
        try:
            for trozo in flujo:
                d = trozo.choices[0].delta.content if trozo.choices else None
                if not d:
                    continue
                buf += d
                while True:
                    m = re.search(r"(?<=[.!?…])\s+", buf)
                    if not m or m.start() < 10:
                        break
                    entregar(buf[:m.start()])
                    buf = buf[m.end():]
            if buf.strip():
                entregar(buf)
        except Exception:  # noqa: BLE001
            pass
        resp = " ".join(partes).strip()
        self._llm_respondio = bool(resp)
        return resp

    # ------------------------------------------------------------------ interpretación
    def _interpretar(self, texto):
        """Devuelve dict con: accion (crear|editar|charla), producto, opciones, textos, flags, respuesta."""
        ult = self.ultimo
        contexto = "No hay ningún video hecho todavía."
        if ult:
            contexto = (f"Último video: {ult['producto']} (versión {ult.get('version', 1)}), fondo={ult['fondo_modo']}, "
                        f"letra={ult['estilo_letra']}, efecto={ult.get('efecto')}, 3D={ult['objeto3d']}, "
                        f"stickers={len(ult.get('stickers_rutas') or [])}, voz={ult['voz']}. "
                        f"Textos actuales: gancho.texto='{ult['sb']['gancho']['texto']}', "
                        f"solucion.letrero='{ult['sb']['solucion']['letrero']}', "
                        f"cierre.texto='{ult['sb']['cierre']['texto']}'.")
        sistema = f"""Eres el intérprete de una app que crea y edita reels. Responde SOLO un JSON válido.
Productos válidos (clave): {', '.join(INFO_PRODUCTOS)}.
{contexto}

JSON exacto:
{{"accion": "crear" | "editar" | "charla",
 "producto": clave o null,
 "opciones": {{ solo las que el usuario pidió EXPLÍCITAMENTE:
   "fondo_modo": "ia"|"negro"|"color"|"archivo", "tema_fondo": texto,
   "estilo_letra": "normal"|"elegante"|"futurista"|"gamer"|"comic"|"manuscrita"|"variado",
   "efecto_palabra": "ninguno"|"fuego"|"fuego azul"|"fuego verde"|"fuego morado",
   "palabra_efecto": palabra, "objeto3d": "auto"|"gema"|"moneda"|"ninguno",
   "stickers": "carpeta"|"tendencia"|"ninguno", "cantidad_stickers": numero,
   "voz": "hombre"|"mujer"|"ninguna", "sonidos": true|false }},
 "textos": {{ campos a reescribir si los pidió: "gancho.texto","solucion.letrero","solucion.subletrero",
   "beneficios.encabezado","beneficios.puntos"(lista de 3),"cierre.texto","gancho.narracion","solucion.narracion",
   "beneficios.narracion","cierre.narracion" }},
 "regenerar_guion": bool, "regenerar_imagenes": bool, "variar_animaciones": bool,
 "respuesta": texto corto (solo si accion=charla)}}

Reglas:
- "charla": conversación normal, pregunta, consejo (de lo que sea), saludo o desahogo. Ante la duda entre "charla" y otra acción, elige "charla".
- "crear": quiere un video NUEVO (ej: "hazme un video de robux").
- "editar": hay video hecho y pide cambios o dice que no le gusta algo ("quítale el fuego", "ponle fondo negro", "no me gusta", "mejóralo"). Si solo dice que no le gusta sin decir qué, deja "opciones" vacío.
- "fondo negro" / "solo letras" = fondo_modo "negro". "sin fuego" = efecto_palabra "ninguno". "sin 3D" = objeto3d "ninguno". "stickers en tendencia / de moda" = stickers "tendencia".
- NUNCA inventes opciones que no dijo. Si no aplica, usa {{}} / false / null."""
        d = self._llm_json(sistema, texto)
        if not isinstance(d, dict) or d.get("accion") not in ("crear", "editar", "charla"):
            d = self._heuristica(texto)
        d.setdefault("opciones", {})
        d.setdefault("textos", {})
        if d.get("producto") not in INFO_PRODUCTOS:
            d["producto"] = None
        if not isinstance(d["opciones"], dict):
            d["opciones"] = {}
        return d

    def _heuristica(self, texto):
        """Reglas simples por si la IA no responde."""
        x = _n(texto)
        prod = None
        mapa = [("boost", "boost_nitro"), ("nitro", "nitro"), ("diamante", "diamantes_free_fire"),
                ("free fire", "diamantes_free_fire"), ("robux", "robux"), ("roblox", "robux"),
                ("xbox", "gamepass_xbox"), ("playstation", "gamepass_ps"), ("ps plus", "gamepass_ps"),
                ("gamepass ps", "gamepass_ps"), ("spotify", "spotify")]
        for k, v in mapa:
            if k in x:
                prod = v
                break
        o = {}
        if any(k in x for k in ("estilo motion", "motion graphics", "en motion", "con tarjetas")):
            o["estilo_video"] = "motion"
        elif any(k in x for k in ("estilo clasico", "video clasico")):
            o["estilo_video"] = "clasico"
        if any(k in x for k in ("fondo negro", "solo letra", "negro")):
            o["fondo_modo"] = "negro"
        if "letra" in x or any(k in x for k in ("futurista", "elegante", "gamer", "comic", "manuscrit", "sci fi")):
            o["estilo_letra"] = OP.normalizar_estilo_letra(x)
        if any(k in x for k in ("sin fuego", "quita el fuego", "quitale el fuego")):
            o["efecto_palabra"] = "ninguno"
        elif "fuego" in x:
            o["efecto_palabra"] = OP.normalizar_efecto(x)
        if any(k in x for k in ("sin 3d", "quita el 3d", "quitale el 3d")):
            o["objeto3d"] = "ninguno"
        if any(k in x for k in ("sin sticker", "quita los sticker", "sin gif")):
            o["stickers"] = "ninguno"
        elif "tendencia" in x or "de moda" in x:
            o["stickers"] = "tendencia"
        # imágenes y GIFs de tus carpetas, por nombre («usa la imagen logo», «ponle el gif fuego»)
        m_im = re.search(r"\b(?:imagen|foto)\s+(?:de\s+)?([a-z0-9_\-\.]+)", x)
        m_gif = re.search(r"\b(?:gif|sticker)\s+(?:de\s+)?([a-z0-9_\-\.]+)", x)
        if any(k in x for k in ("sin imagenes", "quita las imagenes", "sin mis imagenes")):
            o["imagenes"] = "ninguno"
        elif any(k in x for k in ("mis imagenes", "imagenes de mi carpeta", "fotos de mi carpeta")):
            o["imagenes"] = "carpeta"
            o["cantidad_imagenes"] = BIB.cantidad_pedida(x, 3)
        elif m_im and BIB.buscar("imagenes", m_im.group(1), 4):
            o["imagenes"] = BIB.buscar("imagenes", m_im.group(1), 4)
        if any(k in x for k in ("mis gifs", "gifs de mi carpeta", "mis stickers")):
            o["stickers"] = "carpeta"
        elif m_gif and BIB.buscar("gifs", m_gif.group(1), 4):
            o["stickers"] = BIB.buscar("gifs", m_gif.group(1), 4)
        # quitar el fondo a tus imágenes, banner arriba y personaje en video (carpeta personajes/)
        if re.search(r"\b(sin fondo|quit\w*\s+(?:el\s+|todo\s+el\s+)?fondo|recort\w+|transparente)\b", x) and \
                any(k in x for k in ("imagen", "foto", "logo", "personaje", "robux", "gif", "sticker")):
            o["imagenes_sin_fondo"] = True
        if "banner" in x:
            if re.search(r"(sin banner|quit\w*\s+(?:el\s+)?banner)", x):
                o["banner"] = "ninguno"
            else:
                mb = re.search(r"banner\s+(?:de\s+|llamado\s+)?([a-z0-9_\-\.]+)", x)
                hb = BIB.buscar("imagenes", mb.group(1), 1) if mb else []
                o["banner"] = hb[0] if hb else "auto"
        if "personaje" in x:
            if re.search(r"(sin personaje|quit\w*\s+(?:el\s+)?personaje)", x):
                o["personaje"] = "ninguno"
            else:
                mp = re.search(r"personaje\s+(?:de\s+|llamado\s+)?([a-z0-9_\-\.]+)", x)
                hp = BIB.buscar("personajes", mp.group(1), 1) if mp else []
                o["personaje"] = hp if hp else "auto"
        if "voz de hombre" in x or "voz hombre" in x:
            o["voz"] = "hombre"
        elif "voz de mujer" in x or "voz mujer" in x:
            o["voz"] = "mujer"
        elif "sin voz" in x:
            o["voz"] = "ninguna"
        crear = bool(prod) and any(k in x for k in ("video", "reel", "hazme", "crea", "genera", "haz "))
        editar = bool(self.ultimo) and (bool(o) or any(k in x for k in FRASES_NO_ME_GUSTA)
                                        or any(k in x for k in ("cambia", "ponle", "quita", "edita", "mejora")))
        accion = "crear" if crear else "editar" if editar else "charla"
        return {"accion": accion, "producto": prod, "opciones": o, "textos": {}, "respuesta": ""}

    # ------------------------------------------------------------------ música
    PALABRAS_MUSICA = ("musica", "cancion", "canciones", "tema", "temas", "playlist", "rola", "musiquita",
                       "lofi", "lo fi", "reggaeton", "salsa", "bachata", "merengue", "trap", "rock", "pop",
                       "jazz", "clasica", "electronica", "hip hop", "rap", "cumbia", "vallenato", "urbano",
                       "dembow", "instrumental", "beat", "beats", "relajante", "algo de")
    VERBOS_PLAY = ("ponme", "pon ", "poner", "reproduce", "reproducir", "toca ", "tocame", "quiero escuchar",
                   "quiero oir", "escuchar", "dame", "suena", "sonar")
    VERBOS_FUERTES = ("ponme", "reproduce", "reproducir", "quiero escuchar", "quiero oir", "tocame")

    def intencion_musica(self, texto, en_flujo=False):
        """Detecta comandos de música (rápido, sin internet). None si no es de música."""
        x = " " + _n(texto) + " "
        if x.strip() == "":
            return None
        def hay(*pals):
            return any(p in x for p in pals)
        tiene_musica = hay(" musica ", " cancion ", " canciones ", " tema ", " temas ", " rola ", " playlist ",
                           " musiquita ")
        # mezclar música DENTRO del video (todavía no)
        if tiene_musica and hay(" al video ", " en el video ", " del video ", " a mi video ", " al reel "):
            return {"accion": "mezclar"}
        # controles
        if hay(" volumen ", " mas alto ", " mas bajito ", " mas fuerte ", " mas bajo ") and \
                (hay(" sube", " baja", " mas ", " al ", " volumen ")):
            m = re.search(r"\b(\d{1,3})\b", x)
            if m and hay(" volumen ", " al "):
                return {"accion": "volumen", "abs": max(0, min(100, int(m.group(1))))}
            if hay(" maximo ", " al maximo "):
                return {"accion": "volumen", "abs": 100}
            if hay(" sube", " subele", " mas alto ", " mas fuerte ", " aumenta"):
                return {"accion": "volumen", "delta": 15}
            if hay(" baja", " bajale", " mas bajito ", " mas bajo ", " disminuye"):
                return {"accion": "volumen", "delta": -15}
        if hay(" para ", " apaga", " quita", " deten", " corta", " cierra") and tiene_musica:
            return {"accion": "parar"}
        if hay(" pausa ", " pausala ", " pon pausa "):
            return {"accion": "pausa"}
        if (hay(" sigue ", " continua ", " reanuda", " reanudar ") and tiene_musica) or \
                hay(" dale play ", " reanuda la musica "):
            return {"accion": "seguir"}
        if hay(" siguiente ", " otra cancion ", " otra musica ", " cambia la cancion ", " cambia la musica ",
               " pasa la cancion ", " next "):
            return {"accion": "siguiente"}
        if hay(" anterior ", " la de antes ", " regresa la cancion ") and (tiene_musica or hay(" la anterior ")):
            return {"accion": "anterior"}
        # reproducir
        if hay(" video ", " reel ", " fondo ", " letra ", " fuego ", " sticker", " efecto ", " voz de "):
            return None
        verbo = any(v in x for v in self.VERBOS_PLAY)
        fuerte = any(v in x for v in self.VERBOS_FUERTES) or hay(" ponme a ", " pon a ", " ponme algo de ")
        musical = any((" " + p.strip() + " ") in x or p in x for p in self.PALABRAS_MUSICA)
        if verbo and (musical or fuerte):
            if en_flujo and not fuerte:           # a mitad de las preguntas del video, solo si lo pide claro
                return None
            return {"accion": "reproducir", "consulta": texto}
        return None

    def ejecutar_musica(self, it):
        """Resuelve el comando y devuelve la respuesta (con la orden para el reproductor)."""
        a = it["accion"]
        t = _t()
        if a == "mezclar":
            return self._r("Todavía no sé meter música DENTRO del video, pero la puedo poner a sonar aquí "
                           "mientras trabajamos. Dime «ponme música» y listo.",
                           voz=f"Por ahora la música suena aquí mientras trabajamos, {t}. Meterla dentro del "
                               f"video lo dejamos para después.")
        if a == "reproducir":
            consulta = it.get("consulta", "")
            pistas, aviso = MU.resolver(consulta)
            if pistas:
                p = pistas[0]
                nom = p["titulo"] + (f" — {p['artista']}" if p["artista"] else "")
                texto = f"🎵 Va pues, {t}: pongo «{nom}»."
                if len(pistas) > 1:
                    texto += f" Tengo {len(pistas) - 1} más en la lista."
                if p["fuente"] == "jamendo":
                    texto += (f"\n\nEs música libre de Jamendo ({p['licencia']}). Para escucharla no hay problema; "
                              + ("si la quieres usar en videos de venta, la licencia sí lo permite."
                                 if p.get("uso_comercial") else
                                 "si la quieres usar en videos de venta, revisa que la licencia permita uso comercial."))
                return self._r(texto, voz=f"Hágale pues, {t}. Ahí te pongo música.",
                               musica={"accion": "reproducir", "pistas": pistas})
            q = MU.consulta_limpia(consulta)
            carpeta = _opc("📂 Abrir mi carpeta de música", "", "abrir_carpeta_musica")
            if q:   # una canción o artista concreto que no está en tu carpeta: se abre en YouTube al instante
                url, titulo, canal = MU.buscar_youtube(q)
                nombre = titulo or q
                texto = (f"🎵 Esa no la tengo en tu carpeta, así que te la abrí en YouTube: «{nombre}»"
                         + (f" ({canal})" if canal else "") + ".")
                if "results?search_query" in url:
                    texto += " (Te abrí la búsqueda: toca el primer resultado. Con una clave de YouTube en el .env la abro directa.)"
                texto += "\n\nSi quieres que suene aquí dentro de la app, con la música que baja cuando hablo, pon el archivo en tu carpeta de música."
                return self._r(texto, [carpeta], voz=f"Esa no la tengo en tu carpeta, {t}, pero ya te la abrí en YouTube.",
                               musica={"accion": "abrir_url", "url": url})
            base = aviso or "Todavía no tienes música en tu carpeta."
            return self._r(base + "\n\n¿Qué quieres escuchar? Dime un artista o una canción y te la abro en YouTube.",
                           [carpeta, _opc("▶️ Música para trabajar (YouTube)", MU.url_busqueda_youtube("música para trabajar lofi"),
                                          "abrir_url")],
                           voz=f"Todavía no tienes música en tu carpeta, {t}. Dime qué quieres escuchar y te la abro en YouTube.")
        frases = {"pausa": ("Pausada.", "Listo, en pausa."), "seguir": ("Sigue sonando.", "Dale, sigo."),
                  "parar": ("Música apagada.", "Listo, la apago."),
                  "siguiente": ("Siguiente canción.", "Va, la siguiente."),
                  "anterior": ("Canción anterior.", "Va, la anterior."),
                  "volumen": ("Volumen ajustado.", "Listo, ajustado.")}
        txt, voz = frases.get(a, ("Listo.", "Listo."))
        return self._r(txt, voz=voz, musica=dict(it))

    def charla_mientras_trabaja(self, texto):
        """Conversa con Luna mientras ella arma o edita un video (sin tocar el trabajo en curso)."""
        extra = ("En este momento estás armando un video para el usuario y puede tardar un par de minutos. "
                 "Si te pide otro video o cambios, dile que apenas termines lo hacen. Puedes seguir "
                 "conversando con total normalidad.")
        _nuevo_turno()
        resp = self._llm_texto(texto, extra) or \
            f"Aquí estoy, {_t()}. Dame un momentito que estoy terminando tu video."
        r = self._r(resp)
        self._anotar(texto, r)
        return r

    # ------------------------------------------------------------------ entrada principal
    def enviar_mensaje(self, mensaje, archivo_adjunto=None):
        _nuevo_turno()
        texto = (mensaje or "").strip()
        archivos = self._lista_archivos(archivo_adjunto)
        vids_subidos = [a for a in archivos if a.lower().endswith(BIB.EXT_VIDEO_EDITAR)]
        if vids_subidos:
            self.ultimo_archivo_subido = vids_subidos[0]
        self._llm_respondio = False
        try:
            it = self.intencion_musica(texto, en_flujo=bool(self.est))
            if it and not archivos:
                r = self.ejecutar_musica(it)
            elif self.est:
                r = self._continuar(texto, archivos)
            else:
                r = self._nuevo(texto, archivos)
        except Exception as e:  # noqa: BLE001
            self.est = None
            r = self._r(f"Uy, algo falló: {e}\n\nSi quieres, intenta de nuevo.",
                        [_opc("🎬 Crear un video", "crear")])
        self._anotar(texto, r)
        return r

    def _anotar(self, usuario, r):
        """Todo lo que se dijo (también lo que no vino de la IA) queda en la memoria de la charla."""
        if usuario:
            self._recordar("user", usuario)
        if r and r.get("texto"):
            self._recordar("assistant", r["texto"].split("\n\n")[0][:400])

    @staticmethod
    def _lista_archivos(a):
        if not a:
            return []
        lista = [a] if isinstance(a, str) else list(a)
        return [str(x) for x in lista if x and os.path.exists(str(x))]

    # ------------------------------------------------------------------ editar MIS videos (no de promoción)
    @staticmethod
    def _pide_comparar(x, archivos):
        vids = [a for a in archivos if a.lower().endswith(BIB.EXT_VIDEO_EDITAR)]
        claves = ("compara", "comparacion", "pantalla dividida", "lado a lado", "arriba y abajo", "split screen",
                  "versus", " vs ")
        if len(vids) >= 2:
            return any(k in x for k in claves) or not x.strip()
        return any(k in x for k in ("pantalla dividida", "split screen", "compara dos videos", "comparacion de videos"))

    def _comparar_videos(self, texto, archivos):
        from tools import editor_video as ED
        x = _n(texto)
        vids = [a for a in archivos if a.lower().endswith(BIB.EXT_VIDEO_EDITAR)]
        flags = re.I | re.S
        fin = r"(?=\s+(?:texto|con el texto|caption|marca|audio|fondo|con musica)\b|$)"
        m = re.search(r"arriba\s*[:=]?\s*(.+?)\s*[,;]?\s*(?:\by\b\s*)?abajo\s*[:=]?\s*(.+?)" + fin, texto, flags) or \
            re.search(r"(?:compara|comparar|comparacion de)\s+(.+?)\s+(?:vs|versus|contra|con)\s+(.+?)" + fin, texto, flags)
        etiquetas = (m.group(1).strip(" .,:;«»\"'"), m.group(2).strip(" .,:;«»\"'")) if m else ("", "")
        if len(vids) < 2 and m:                                  # sin adjuntos: busca los videos por nombre en tu carpeta
            hallados = [BIB.buscar("videos", e, 1, 0.5) for e in etiquetas]
            if all(hallados):
                vids = [h[0] for h in hallados]
        if len(vids) < 2:
            return self._r("Para la pantalla dividida mándame DOS videos con el botón 📎 (el primero va arriba y el "
                           "segundo abajo), o ponlos en tu carpeta de videos y dime, por ejemplo: «compara arriba "
                           "video1 y abajo video2».", [_opc("🎬 Crear un video", "crear")])
        mt = re.search(r"(?:texto|caption|con el texto)\s*[:=]?\s*[«\"“']?(.+?)[»\"”']?\s*$", texto, flags)
        mm = re.search(r"marca(?: de agua)?\s+(@[\w\.\-]+)", texto, re.I)
        audio = "ambos" if any(k in x for k in ("audio de los dos", "audio de ambos")) else \
            "abajo" if "audio de abajo" in x else "ninguno" if "sin audio" in x else "arriba"
        self._estado("Armando la pantalla dividida…")
        try:
            r = ED.comparar(vids[0], vids[1], etiquetas, mt.group(1).strip() if mt else "", mm.group(1) if mm else "",
                            audio=audio, musica="auto" if "con musica" in x else None,
                            tema="oscuro" if any(k in x for k in ("fondo oscuro", "fondo negro", "tema oscuro")) else "claro",
                            progreso=self._estado, duracion="largo" if "el mas largo" in x else "corto")
        except Exception as e:  # noqa: BLE001
            return self._r(f"No pude armar la pantalla dividida: {e}", [_opc("🎬 Crear un video", "crear")])
        lineas = [f"Listo ✨ Pantalla dividida de {r['duracion']:.0f} s: «{os.path.basename(vids[0])}» arriba y "
                  f"«{os.path.basename(vids[1])}» abajo.", f"Vertical 9:16: {r['archivos']['vertical']}"]
        lineas += [f"Aviso: {a}" for a in r["avisos"]]
        return self._r("\n".join(lineas), [_opc("✂️ Editar otro video", "editar_video"),
                                           _opc("🎬 Crear un video", "crear")], video=r["archivos"]["vertical"])

    @staticmethod
    def _confirma_pendiente(x):
        """¿Es solo un «sí, hazlo» sobre el plan que le mostré? (una orden nueva y larga NO cuenta)."""
        if "editalo asi" in x or "no es promocional" in x or "solo un video" in x:
            return True
        return bool(re.fullmatch(r"\s*(si|sii+|dale|hazlo|adelante|listo|ok|okay|editalo|edita|ya|claro|porfa|"
                                 r"de una)(\s+(por favor|asi|ya|porfa|dale))?\s*", x))

    def _pide_editar_mi_video(self, x, archivos):
        if getattr(self, "_edicion_pendiente", None) and LLMHandler._confirma_pendiente(x):
            return True
        if not archivos and re.search(r"no es (un video )?promocional|solo un video para que edit|"
                                      r"video (normal|mio|personal)", x) and getattr(self, "_ultima_edicion", None):
            return True
        hay_video = any(a.lower().endswith(BIB.EXT_VIDEO_EDITAR) for a in archivos)
        if hay_video and not any(k in x for k in ("video de robux", "video de diamantes", "video promocional", "reel de ")):
            return True
        ult = getattr(self, "_ultima_edicion", None)
        if ult and not archivos and not any(k in x for k in ("crea", "hazme", "haz un", "haz otro", "publica",
                                                             "sube ", "musica")):
            if "ajustar este video" in x or "otra vez" in x or "de nuevo" in x or "vuelve a editar" in x:
                return True
            if LLMHandler._opciones_edicion(x):
                return True
        verbo = any(k in x for k in ("edita", "editame", "editalo", "edites", "editarlo", "mejora", "arregla",
                                     "ponle", "subtitul", "hazlo", "cortale", "recortale", "listo para subir",
                                     "dame ideas", "ideas para"))
        if hay_video and verbo:
            return True
        if getattr(self, "ultimo_archivo_subido", None) and os.path.exists(self.ultimo_archivo_subido) and \
                (verbo or bool(LLMHandler._opciones_edicion(x))) and \
                not any(k in x for k in ("crea", "hazme", "haz un", "haz otro", "promo")):
            return True
        if re.search(r"\b(edita|editame|editalo|editar)\b.*\b(mi video|video mio|mis videos|de la carpeta|"
                     r"que te pase|que subi|que grabe)\b", x):
            return True
        return bool(re.search(r"\b(edita|editame|editar)\b", x) and BIB.buscar("videos", x, 1, 0.5))

    @staticmethod
    def _opciones_edicion(x):
        o = {}
        if "vertical" in x and "horizontal" not in x and "los dos" not in x and "ambos" not in x:
            o["formatos"] = ("vertical",)
        elif "horizontal" in x and "vertical" not in x and "los dos" not in x and "ambos" not in x:
            o["formatos"] = ("horizontal",)
        if any(k in x for k in ("sin cortes", "no cortes", "no cortes silencios", "sin cortar")):
            o["ritmo"] = "ninguno"
        elif any(k in x for k in ("mas rapido", "rapido", "dinamico", "bien cortado")):
            o["ritmo"] = "rapido"
        elif "suave" in x or "pausado" in x:
            o["ritmo"] = "suave"
        elif any(k in x for k in ("corta los silencios", "cortale los silencios", "recorta los silencios",
                                  "sin silencios", "quita los silencios", "con cortes", "corta los tiempos")):
            o["ritmo"] = "normal"
        if any(k in x for k in ("subtitulos clasicos", "subtitulos limpios", "subtitulos blancos",
                                "subtitulos sencillos", "subtitulos normales")):
            o["estilo_subs"] = "clasico"
        elif any(k in x for k in ("de colores", "colorid", "karaoke", "subtitulos de color")):
            o["estilo_subs"] = "color"
        if any(k in x for k in ("sin mini videos", "sin minivideos", "sin mini video", "sin clips")):
            o["minivideos"] = False
        if any(k in x for k in ("solo el plan", "muestrame el plan", "dime el plan", "que vas a hacer",
                                "antes de editar", "primero el plan", "ensename el plan")):
            o["solo_plan"] = True
        if "sin zoom" in x:
            o["zoom"] = "ninguno"
        elif "zoom fuerte" in x or "mucho zoom" in x:
            o["zoom"] = "fuerte"
        if "sin stickers" in x or "sin gifs" in x or "sin memes" in x:
            o["stickers"] = False
        elif "tendencia" in x:
            o["stickers"] = "tendencia"
        if "sin subtitulos" in x or "sin subs" in x:
            o["subtitulos"] = False
        if "sin sonidos" in x or "sin efectos" in x:
            o["sonidos"] = False
        if "sin musica" in x:
            o["musica"] = None
        elif "musica" in x:
            o["musica"] = "auto"
        if "recortado" in x or "recorte" in x or "sin fondo borroso" in x:
            o["vertical_modo"] = "recorte"
        if re.search(r"(gira|girar|rota|rotar|voltea|inclina)\w*\s+.*izquierda|a la izquierda.*(gira|rota)", x):
            o["rotar"] = 270
        elif re.search(r"(gira|girar|rota|rotar|voltea|inclina)\w*\s+.*derecha|a la derecha.*(gira|rota)", x):
            o["rotar"] = 90
        elif re.search(r"boca abajo|de cabeza|\b180\b", x):
            o["rotar"] = 180
        if any(k in x for k in ("espejo", "invierte el video", "voltealo", "al reves de izquierda")):
            o["espejo"] = True
        for nombre, claves in (("tiktok", ("tiktok", "tik tok")), ("shorts", ("shorts", "narrado")),
                               ("gameplay", ("gameplay", "de juegos", "gamer")),
                               ("creador", ("creador", "youtuber", "vlog")),
                               ("explicativo", ("explicativo", "educativo", "como andres", "explicar"))):
            if any(k in x for k in claves):
                o["estilo"] = nombre
                break
        if any(k in x for k in ("sin memes", "sin reacciones")):
            o["memes"] = "ninguna"
        elif any(k in x for k in ("muchos memes", "mas memes", "cargado", "bien cargado", "lleno de memes", "nivel cok",
                                  "como cok", "tipo cok", "nivel meme")):
            o["memes"] = "alta"
        elif any(k in x for k in ("pocos memes", "algunos memes", "unos memes")):
            o["memes"] = "baja"
        elif any(k in x for k in ("memes", "reacciones", "streamer", "vtuber", "de directos", "clips de stream")) \
                and "estilo meme" not in x:
            o["memes"] = "media"
        if "estilo memes" in x or "estilo meme" in x:
            o["estilo"] = "memes"
        if any(k in x for k in ("estilo accion", "estilo sketch", "efectos de cine")):
            o["estilo"] = "accion"
        elif any(k in x for k in ("estilo pelicula", "edit de pelicula", "clip de pelicula", "escena de pelicula",
                                  "estilo cine")):
            o["estilo"] = "pelicula"
        elif any(k in x for k in ("estilo charla", "estilo entrevista", "como el entrenador", "estilo coach")):
            o["estilo"] = "charla"
        elif any(k in x for k in ("letras de cancion", "letras de la cancion", "modo letras", "lyrics", "estilo letras",
                                  "letra de cancion")):
            o["estilo"] = "letras"
        if any(k in x for k in ("subtitulos centrados", "subtitulos al centro", "subtitulos en el centro",
                                "subtitulos en medio", "texto al centro", "letras al centro")):
            o["posicion_subs"] = "centro"
        elif any(k in x for k in ("subtitulos arriba", "subtitulos en la parte de arriba")):
            o["posicion_subs"] = "arriba"
        elif "subtitulos abajo" in x:
            o["posicion_subs"] = "abajo"
        if any(k in x for k in ("letra ancha", "letras anchas", "subtitulos anchos", "letra gruesa ancha")):
            o["estilo_subs"] = "ancho"
        elif any(k in x for k in ("letras variadas", "fuentes variadas", "colores variados", "cada palabra de un color",
                                  "letras distintas", "letras diferentes")):
            o["estilo_subs"] = "variado"
        for nombre, cod in (("ingles", "en"), ("espanol", "es"), ("portugues", "pt"), ("frances", "fr"),
                            ("italiano", "it"), ("japones", "ja"), ("coreano", "ko"), ("aleman", "de")):
            if f"en {nombre}" in x or f"cancion en {nombre}" in x or f"idioma {nombre}" in x:
                o["idioma"] = cod
                break
        if any(k in x for k in ("sin vision", "no mires el video")):
            o["vision"] = False
        elif any(k in x for k in ("con vision", "mira el video", "que mires", "que veas", "ve el video",
                                  "analiza el video", "entiende el video")):
            o["vision"] = True
        if re.search(r"\b(sin|ni|no)\s+(la\s+)?camara lenta", x):
            o["slowmo"] = False
        elif any(k in x for k in ("camara lenta", "slow motion", "slowmo")):
            o["slowmo"] = True
        if re.search(r"\b(sin|ni|no)\s+(los\s+)?(golpes|sacudidas|impactos)", x):
            o["golpes"] = False
        elif any(k in x for k in ("golpes", "sacudida", "impactos", "temblor")):
            o["golpes"] = True
        if any(k in x for k in ("efectos de luz", "rayos", "brillos", "destellos", "efectos especiales")):
            o["efectos"] = True
        colores = ("rojo", "azul", "verde", "dorado", "morado", "naranja", "cian", "amarillo", "rosa")
        for clave, defecto in (("ojos brillantes", "azul"), ("ojos de luz", "azul"), ("sable laser", "rojo"),
                               ("sable de luz", "rojo")):
            if clave in x:
                dest = "ojos" if clave.startswith("ojos") else "sable"
                resto = x.split(clave, 1)
                col = next((c for c in colores if c in resto[1][:30] or c in resto[0][-30:]), defecto)
                o[dest] = col
        if "sin mascota" in x:
            o["mascota"] = False
        elif any(k in x for k in ("mascota", "avatar", "pngtuber")):
            o["mascota"] = True
        if any(k in x for k in ("sin escenas", "sin ilustraciones", "sin broll", "sin b roll")):
            o["broll"] = False
        elif any(k in x for k in ("escenas ilustradas", "ilustraciones", "imagenes con ia", "imagenes de ia",
                                  "con broll", "con b roll", "b-roll", "escenas con ia")):
            o["broll"] = True
        if "sin emojis" in x:
            o["emojis"] = False
        elif "emoji" in x:
            o["emojis"] = True
        if any(k in x for k in ("sin transiciones", "sin efectos de transicion")):
            o["transiciones"] = "ninguna"
        elif "glitch" in x:
            o["transiciones"] = "glitch"
        elif "transicion" in x or "flash" in x:
            o["transiciones"] = "flash"
        for f, claves in (("calido", ("filtro calido", "color calido", "tonos calidos")), ("frio", ("filtro frio", "tonos frios")),
                          ("cine", ("filtro cine", "look cine", "cinematografico")), ("vivo", ("filtro vivo", "colores vivos")),
                          ("bn", ("blanco y negro", "filtro bn"))):
            if any(k in x for k in claves):
                o["filtro"] = f
                break
        if any(k in x for k in ("subtitulos neon", "subtitulos con brillo", "letras con brillo", "neon")):
            o["estilo_subs"] = "neon"
        if "mas adelante" in x or "etiqueta" in x:
            o["etiquetas"] = True
        mm = re.search(r"marca(?: de agua)?\s+(@[\w\.\-]+)", x)
        if mm:
            o["marca"] = mm.group(1)
        if any(k in x for k in ("ideas", "sugerencia", "que me recomiendas", "que opinas", "que le pondrias",
                                "que me sugieres")):
            o["ideas"] = True
            o["solo_plan"] = True
        return o

    def _editar_mi_video(self, texto, archivos):
        from tools import editor_video as ED
        x = _n(texto)
        pend = getattr(self, "_edicion_pendiente", None)
        if pend and not archivos and self._confirma_pendiente(x):
            nuevas = self._opciones_edicion(x)
            ruta, opciones, formatos = pend
            self._edicion_pendiente = None
            nuevas.pop("solo_plan", None)
            nuevas.pop("ideas", None)
            formatos = nuevas.pop("formatos", formatos)
            return self._correr_edicion(ED, ruta, formatos, {**opciones, **nuevas})
        ruta = next((a for a in archivos if a.lower().endswith(BIB.EXT_VIDEO_EDITAR)), None)
        if not ruta and getattr(self, "ultimo_archivo_subido", None) and os.path.exists(self.ultimo_archivo_subido):
            ruta = self.ultimo_archivo_subido
        ult = getattr(self, "_ultima_edicion", None)
        if not ruta and ult and "ajustar este video" in x:
            return self._r("¿Qué le cambio a ese video? Dime, por ejemplo: «sin zoom», «más rápido», «sin stickers», "
                           "«solo vertical», «subtítulos clásicos», «corta los silencios», «con música».",
                           [_opc("🎬 Crear un video", "crear")])
        if not ruta and ult and os.path.exists(ult["ruta"]) and (self._opciones_edicion(x) or
                                                                 any(k in x for k in ("otra vez", "de nuevo",
                                                                                      "vuelve a editar"))):
            nuevas = self._opciones_edicion(x)
            formatos = nuevas.pop("formatos", ult["formatos"])
            opciones = {**ult["opciones"], **nuevas}
            opciones.pop("semilla", None)                       # otra versión distinta
            if opciones.pop("solo_plan", False):
                nuevas["solo_plan"] = True
            return self._correr_edicion(ED, ult["ruta"], formatos, opciones)
        if not ruta:
            hallados = BIB.buscar("videos", x, 1, 0.5)
            todos = BIB.listar("videos")
            if hallados:
                ruta = hallados[0]
            elif len(todos) == 1:
                ruta = todos[0]
            elif todos:
                return self._r("¿Cuál de tus videos quieres que edite?",
                               [_opc(f"✂️ Editar: {os.path.basename(t)}", "editar_video") for t in todos[:6]])
            else:
                return self._r("Mándame el video con el botón 📎, o ponlo en tu carpeta de videos y dime "
                               f"«edita mi video»:\n{BIB.CARPETA_VIDEOS}", [_opc("🎬 Crear un video", "crear")])
        opciones = self._opciones_edicion(x)
        mt = re.search(r"titulo\s*[:=]?\s*[\"«“']([^\"»”']{3,70})", texto, re.I) or \
            re.search(r"titulo\s*[:=]\s*(.{3,70})$", texto, re.I)
        if mt:
            opciones["titulo"] = mt.group(1).strip()
        formatos = opciones.pop("formatos", ("horizontal", "vertical"))
        quiere_ideas = opciones.pop("ideas", False)
        if opciones.pop("solo_plan", False):
            self._estado("Armando el plan de edición…")
            try:
                r = ED.editar(ruta, formatos, progreso=self._estado, solo_plan=True,
                              llm_json=self._llm_json if self.client else None,
                              llm_vision=self._llm_vision if self.client else None, **opciones)
            except Exception as e:  # noqa: BLE001
                return self._r(f"No pude armar el plan: {e}", [_opc("🎬 Crear un video", "crear")])
            self._edicion_pendiente = (ruta, dict(opciones, semilla=r["semilla"]), formatos)   # mismo plan al confirmar
            lineas = []
            if quiere_ideas:
                self._estado("Pensando ideas para tu video…")
                lineas += [self._ideas_edicion(ED, ruta), ""]
            lineas += [f"Esto es lo que le pondría a «{os.path.basename(ruta)}»:"] + ["• " + p for p in r["plan"]]
            lineas += [f"Aviso: {a}" for a in r["avisos"]]
            return self._r("\n".join(lineas), [_opc("✅ Sí, edítalo así", "editalo_asi"),
                                               _opc("🎬 Crear un video", "crear")])
        return self._correr_edicion(ED, ruta, formatos, opciones)

    def _llm_vision(self, imagenes_b64, texto, max_tokens=1400):
        """Un modelo con visión (Groq) mira los cuadros y responde JSON. None si falla."""
        if not self.client:
            return None
        from tools.efectos_video import MODELO_VISION
        contenido = [{"type": "text", "text": texto}] + [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b}} for b in imagenes_b64]
        for formato in ({"type": "json_object"}, None):
            try:
                extra = {"response_format": formato} if formato else {}
                r = self.client.chat.completions.create(
                    model=MODELO_VISION, messages=[{"role": "user", "content": contenido}], temperature=0.2,
                    max_tokens=max_tokens, **extra)
                m = re.search(r"\{.*\}", r.choices[0].message.content or "", re.S)
                return json.loads(m.group(0)) if m else None
            except Exception:  # noqa: BLE001
                continue
        return None

    def _ideas_edicion(self, ED, ruta):
        """Ideas concretas para ese video (con la IA si hay Groq; si no, ideas fijas según lo que tiene)."""
        try:
            pal = ED.transcribir(ruta)
        except Exception:  # noqa: BLE001
            pal = []
        try:
            rs = ED.resumen_video(ruta, pal)
        except Exception:  # noqa: BLE001
            rs = {"duracion": 0, "vertical": True, "hablado": False, "audio": True}
        gifs = [os.path.basename(x) for x in BIB.listar("gifs")][:12]
        n_mini, n_son = len(BIB.listar("minivideos")), len(BIB.listar("sonidos"))
        voz = "sí hay voz" if rs.get("hablado") else "casi no hay voz (música o ruido)"
        texto = " ".join(p["w"] for p in pal)[:500]
        ctx = (f"El usuario quiere editar SU PROPIO video (no es de promoción). Datos: dura {rs.get('duracion', 0):.0f} s, "
               f"{'vertical' if rs.get('vertical') else 'horizontal'}, {voz}. "
               f"Lo que se escucha: «{texto}». Sus recursos: GIFs/stickers {gifs or 'ninguno'}, {n_mini} mini videos, "
               f"{n_son} sonidos. Lo que la app SÍ puede hacer: subtítulos de colores o clásicos, zooms de énfasis, "
               "cortar silencios, stickers y GIFs, mini videos graciosos con sonido, sonidos, música de fondo, "
               "título arriba, girar o voltear el video, emojis, transiciones (flash o glitch), filtros de color, "
               "subtítulos con brillo, marca de agua, escenas ilustradas con IA y estilos listos (tiktok, shorts, "
               "gameplay, creador, explicativo, charla (subtítulos anchos al centro), pelicula (letras variadas), letras "
               "(letras de canciones en neón), pantalla dividida con dos videos, memes: reacciones con GIFs, leyendas y mascota, accion: la IA MIRA el video y "
               "mete golpes con zoom y destello, cámara lenta, rayos y luces, ojos brillantes y sable láser). "
               "Da de 4 a 6 ideas CONCRETAS y cortas (cada una en una línea "
               "que empiece con «•»), pensadas para ESTE video; no inventes funciones que no estén en esa lista.")
        resp = self._llm_texto("Dame ideas para editar este video antes de hacerlo.", extra=ctx)
        if resp:
            return "💡 Mis ideas:\n" + resp
        ideas = []
        if rs.get("hablado"):
            ideas += ["subtítulos de colores palabra por palabra para que se entienda sin sonido",
                      "cortar los silencios para darle más ritmo", "un zoom de énfasis al empezar cada frase"]
        else:
            ideas += ["zooms en los golpes de sonido para darle energía (no hay voz que subtitular)",
                      "música de fondo para que no quede vacío", "un título corto arriba que diga de qué trata"]
        ideas += ["stickers o GIFs en los momentos más fuertes" + ("" if gifs else " (pon algunos en tu carpeta gifs)"),
                  "un mini video gracioso de reacción" + ("" if n_mini else " (pon clips en tu carpeta minivideos)")]
        return "💡 Mis ideas:\n" + "\n".join("• " + i for i in ideas)

    def _correr_edicion(self, ED, ruta, formatos, opciones):
        self._estado("Empezando a editar tu video…")
        try:
            r = ED.editar(ruta, formatos, progreso=self._estado,
                          llm_json=self._llm_json if self.client else None,
                          llm_vision=self._llm_vision if self.client else None, **opciones)
        except Exception as e:  # noqa: BLE001
            return self._r(f"No pude editar ese video: {e}", [_opc("🎬 Crear un video", "crear")])
        arch = r["archivos"]
        self._ultima_edicion = {"ruta": ruta, "opciones": {k: v for k, v in opciones.items() if k != "semilla"},
                                "formatos": formatos}
        lineas = [f"Listo ✨ Edité «{os.path.basename(ruta)}»."]
        lineas.append(f"Quedó de {r['duracion']:.0f} s" + (f" (le quité {r['recortado']:.0f} s de silencios)."
                                                        if r["recortado"] >= 1 else "."))
        lineas.append(f"Subtítulos: {r['palabras']} palabras · stickers: {r['stickers']} · "
                      f"mini videos: {r.get('minivideos', 0)} · zooms: {r['zooms']}"
                      + (f" · reacciones con IA: {r['memes']}" if r.get("memes") else "")
                      + (f" · efectos de acción: {r['acciones']}" if r.get("acciones") else "")
                      + (f" · escenas ilustradas: {r['brolls']}" if r.get("brolls") else "")
                      + (f" · transiciones: {r['transiciones']}" if r.get("transiciones") else "") + ".")
        if r.get("estilo") and r["estilo"] != "auto":
            lineas.append(f"Estilo: {r['estilo']}.")
        if "horizontal" in arch:
            lineas.append(f"Horizontal 16:9: {arch['horizontal']}")
        if "vertical" in arch:
            lineas.append(f"Vertical 9:16: {arch['vertical']}")
        lineas += [f"Aviso: {a}" for a in r["avisos"]]
        return self._r("\n".join(lineas), [_opc("✏️ Ajustar este video", "ajustar_video"),
                                           _opc("✂️ Editar otro video", "editar_video"),
                                           _opc("🎬 Crear un video", "crear")],
                       video=arch.get("horizontal") or arch.get("vertical"))

    def _nuevo(self, texto, archivos):
        x = _n(texto)
        if self._pide_comparar(x, archivos):                 # dos videos, uno arriba y otro abajo
            return self._comparar_videos(texto, archivos)
        if self._pide_editar_mi_video(x, archivos):          # editar MIS videos (antes que los botones sueltos)
            return self._editar_mi_video(texto, archivos)
        # Botones sueltos
        if x in ("crear", "crear un video", "nuevo video", "otro video"):
            return self._iniciar_crear({})
        if x == "me gusta":
            return self._r("¡Qué bueno! 🔥 Cuando quieras, hacemos otro o lo seguimos puliendo.",
                           [_opc("🎬 Crear otro video", "crear"), _opc("✏️ Seguir editando", "editar")])
        if x in ("editar", "seguir editando", "editar este video") or any(k in x for k in FRASES_NO_ME_GUSTA):
            if not self.ultimo:
                return self._r("Todavía no hay un video para editar. ¿Creamos uno?",
                               [_opc("🎬 Crear un video", "crear")])
            return self._menu_editar()

        if not archivos and not self._parece_orden_video(x):
            return self._charla(texto)               # conversación normal: va directo, sin esperar al intérprete

        d = self._interpretar(texto)
        ops = d["opciones"]
        self._clasificar_archivos(texto, archivos, ops)

        if d["accion"] == "crear":
            return self._iniciar_crear(ops, d.get("producto"))
        if d["accion"] == "editar":
            if not self.ultimo:
                return self._r("Todavía no hay un video para editar. ¿Creamos uno?",
                               [_opc("🎬 Crear un video", "crear")])
            extra = {k: d.get(k) for k in ("regenerar_guion", "regenerar_imagenes", "variar_animaciones")
                     if d.get(k)}
            if d.get("textos"):
                extra["textos"] = d["textos"]
            if not ops and not extra:
                return self._menu_editar()
            return self._aplicar_edicion(ops, extra)

        return self._charla(texto, d.get("respuesta"))

    PALABRAS_VIDEO = ("video", "reel", "fondo", "letra", "fuego", "3d", "sticker", "gif", "texto", "titulo",
                      "editar", "edita", "editalo", "cambia", "cambiale", "quita", "quitale", "ponle", "agrega",
                      "agregale", "mejora", "mejorar", "mejoralo", "no me gusta", "de nuevo", "otra vez",
                      "animacion", "efecto", "guion", "voz de", "con voz", "sin voz", "narracion", "genera",
                      "crea", "hazme", "haz un", "haz otro", "anade", "anadele", "personaje", "banner",
                      "imagen", "foto", "sin fondo", "recorta")
    PALABRAS_PRODUCTO = ("robux", "diamante", "free fire", "xbox", "playstation", "ps plus", "spotify", "nitro",
                         "boost", "game pass", "gamepass")

    def _parece_orden_video(self, x):
        """¿Parece una orden sobre videos? Si no, se conversa directo (más rápido)."""
        x = " " + x + " "
        if any(" " + p + " " in x or p in x for p in self.PALABRAS_VIDEO):
            return True
        return any(p in x for p in self.PALABRAS_PRODUCTO) and \
            any(v in x for v in ("hazme", "haz ", "crea", "genera", "quiero", "dame", "promo"))

    def _charla(self, texto, respaldo=None):
        """Conversación normal con Luna: responde por frases para empezar a hablar enseguida."""
        resp = self._llm_stream(texto, on_frase=self._frase_stream) or respaldo or \
            f"Aquí estoy, {_t()}. Cuando quieras, pídeme un video, por ejemplo: hazme un video de Robux."
        r = self._r(resp, [_opc("🎬 Crear un video", "crear")] +
                    ([_opc("✏️ Editar el último video", "editar")] if self.ultimo else []))
        r["hablado"] = self._llm_respondio and self.on_habla_frase is not None
        if r["hablado"]:
            r["voz"] = ""
        return r

    def _frase_stream(self, frase):
        if self.on_habla_frase:
            try:
                self.on_habla_frase(frase)
            except Exception:  # noqa: BLE001
                pass

    def _clasificar_archivos(self, texto, archivos, ops):
        """Si adjuntas archivos junto al mensaje, decide si son stickers o fondo."""
        if not archivos:
            return
        x = _n(texto)
        anim = [a for a in archivos if a.lower().endswith(EXT_ANIM)]
        imgs = [a for a in archivos if a.lower().endswith(EXT_IMAGEN)]
        if "sticker" in x or "gif" in x:
            anim, imgs = anim + imgs, []
        if anim:
            ops["stickers"] = anim
        if imgs:
            ops["fondo_modo"] = "archivo"
            ops["ruta_fondo"] = imgs[:3]

    # ------------------------------------------------------------------ crear (conversación guiada)
    def _iniciar_crear(self, ops, producto=None):
        datos = {}
        if producto:
            datos["producto"] = producto
        m = {"estilo_video": "estilo_video", "fondo_modo": "fondo", "tema_fondo": "tema",
             "ruta_fondo": "ruta_imagen",
             "estilo_letra": "letra", "efecto_palabra": "efecto", "objeto3d": "objeto3d",
             "stickers": "stickers", "imagenes": "imagenes", "voz": "voz",
             "imagenes_sin_fondo": "imagenes_sin_fondo", "banner": "banner", "personaje": "personaje"}
        for k, v in ops.items():
            if k in m:
                datos[k] = v
        for k in ("palabra_efecto", "sonidos", "cantidad_stickers", "cantidad_imagenes"):
            if k in ops:
                datos[k] = ops[k]
        if "fondo_modo" in datos:
            datos["fondo_modo"] = OP.normalizar_fondo(datos["fondo_modo"])
        if isinstance(datos.get("stickers"), list):
            datos["stickers_archivos"], datos["stickers"] = datos["stickers"], "archivos"
        if isinstance(datos.get("imagenes"), list):
            datos["imagenes_archivos"], datos["imagenes"] = datos["imagenes"], "archivos"
        self.est = {"modo": "crear", "datos": datos, "actual": None, "esperando": None}
        return self._siguiente()

    def _falta(self, k):
        d = self.est["datos"]
        if k == "producto":
            return "producto" not in d
        if k == "estilo_video":
            return "estilo_video" not in d
        if d.get("estilo_video") == "motion" and k in ("fondo", "letra", "efecto", "objeto3d"):
            return False        # el estilo motion no usa fondo con IA, letras con efectos ni 3D
        if k == "imagenes":
            return "imagenes" not in d
        if k == "fondo":
            return "fondo_modo" not in d
        if k == "letra":
            return "estilo_letra" not in d
        if k == "efecto":
            return "efecto_palabra" not in d
        if k == "objeto3d":
            return "objeto3d" not in d
        if k == "stickers":
            return "stickers" not in d
        if k == "voz":
            return "voz" not in d
        return False

    def _siguiente(self):
        est = self.est
        d = est["datos"]
        # seguimientos pendientes de la respuesta anterior
        if d.get("fondo_modo") == "archivo" and not d.get("ruta_fondo"):
            return self._preguntar("ruta_imagen")
        if d.get("fondo_modo") == "ia" and "tema_fondo" not in d:
            return self._preguntar("tema")
        if d.get("imagenes") == "archivos" and not d.get("imagenes_archivos"):
            return self._preguntar("imagenes_archivos")
        if d.get("stickers") == "archivos" and not d.get("stickers_archivos"):
            return self._preguntar("stickers_archivos")
        if est["modo"] == "crear":
            for k in ORDEN_CREAR:
                if self._falta(k):
                    return self._preguntar(k)
            return self._confirmar()
        return self._aplicar_edicion_desde_estado()

    def _preguntar(self, key):
        q = PREGUNTAS[key]
        self.est["actual"] = key
        opciones = [dict(o) for o in q["opciones"]]
        texto = q["texto"]
        if key == "fondo" and self.est["modo"] == "crear":
            opciones.append(_opc("🎲 Sorpréndeme (todo automático)", "sorprendeme"))
        reco = self._reco(key)
        if key == "tema":
            prod = self.est["datos"].get("producto")
            e = ESTILO_PRODUCTO.get(prod)
            if e:
                opciones.insert(0, _opc("💡 " + e["tema"], e["tema"]))
                texto += f"\n\nTe sugiero: «{e['tema']}», {_t()}."
        elif reco:
            frase, valor = reco
            texto += f"\n\n💡 {frase}"
            for o in opciones:
                if o["valor"] == valor:
                    o["texto"] = "⭐ " + o["texto"]
        return self._r(texto, opciones)

    def _por_nombre(self, key, texto):
        """Si escribiste el nombre de un archivo de tus carpetas (ej: «usa logo»), lo elige. True si lo logró."""
        d = self.est["datos"]
        if key == "fondo":
            rutas = BIB.buscar("imagenes", texto, 3)
            if rutas:
                d["fondo_modo"], d["ruta_fondo"] = "archivo", rutas
                d.pop("tema_fondo", None)
        elif key == "imagenes":
            rutas = BIB.buscar("imagenes", texto, 4)
            if rutas:
                d["imagenes"], d["imagenes_archivos"] = "archivos", rutas
        elif key == "stickers":
            rutas = BIB.buscar("gifs", texto, 4)
            if rutas:
                d["stickers"], d["stickers_archivos"] = "archivos", rutas
        else:
            return False
        self._ultimos_nombres = [os.path.basename(r) for r in rutas] if rutas else []
        return bool(rutas)

    def _continuar(self, texto, archivos):
        est = self.est
        x = _n(texto)
        key = est["actual"]
        if x in ("cancelar", "cancela", "salir", "olvidalo"):
            self.est = None
            return self._r("Listo, cancelé. ¿Qué hacemos?", [_opc("🎬 Crear un video", "crear")])

        if est["esperando"] == "confirmar":
            return self._responder_confirmacion(x)
        if est["esperando"] == "menu_editar":
            return self._responder_menu_editar(texto, x)
        if est["esperando"] == "texto_nuevo":
            return self._responder_texto_nuevo(texto)
        if est["esperando"] == "cambiar_algo":
            return self._responder_cambiar_algo(x)

        d = est["datos"]
        # --- archivos que llegan por el clip / botones
        if key == "ruta_imagen":
            imgs = [a for a in archivos if a.lower().endswith(EXT_IMAGEN)] or \
                   ([texto.strip('" ')] if texto and os.path.exists(texto.strip('" ')) else [])
            if not imgs:
                return self._r("No recibí la imagen. Usa el botón para elegirla.", PREGUNTAS["ruta_imagen"]["opciones"])
            d["ruta_fondo"] = imgs[:3]
            return self._siguiente()
        if key == "imagenes_archivos":
            fs = [a for a in archivos if a.lower().endswith(EXT_ANIM + EXT_IMAGEN)]
            if not fs:
                return self._r("No recibí imágenes. Usa el botón para elegirlas.",
                               PREGUNTAS["imagenes_archivos"]["opciones"])
            d["imagenes_archivos"] = fs
            return self._siguiente()
        if key == "imagenes" and texto and re.search(r"sin fondo|quit\w*\s+(?:el\s+)?fondo|recort|transparente", x):
            d["imagenes_sin_fondo"] = True
        if key in ("fondo", "imagenes", "stickers") and texto and not archivos and not x.isdigit() \
                and self._por_nombre(key, texto):
            r = self._siguiente()
            r["texto"] = f"Listo, uso: {', '.join(self._ultimos_nombres)}.\n\n" + r["texto"]
            return r
        if key == "stickers_archivos":
            fs = [a for a in archivos if a.lower().endswith(EXT_ANIM + EXT_IMAGEN)]
            if not fs:
                return self._r("No recibí archivos. Usa el botón para elegirlos.",
                               PREGUNTAS["stickers_archivos"]["opciones"])
            d["stickers_archivos"] = fs
            return self._siguiente()

        # --- respuestas normales
        if key == "tema":
            if x in ("tu decide", "tú decide", "tu decides", "decide", "cualquiera", "") or "tu decide" in x:
                d["tema_fondo"] = ""
            else:
                d["tema_fondo"] = texto.replace("💡", "").strip()
            return self._siguiente()

        valor = self._valor_opcion(key, texto, x)
        if valor is None:
            return self._r("No te entendí esa 😅 Elige una de las opciones:", PREGUNTAS[key]["opciones"])

        if key == "producto":
            d["producto"] = valor
        elif key == "fondo":
            if valor == "sorprendeme":
                for k, kd in (("fondo_modo", "ia"), ("tema_fondo", ""), ("estilo_letra", "variado"),
                              ("efecto_palabra", "fuego"), ("objeto3d", "auto"), ("stickers", "ninguno"),
                              ("voz", "ninguna")):
                    d.setdefault(k, kd)
                if est["modo"] == "crear" and "producto" not in d:
                    return self._preguntar("producto")
                return self._siguiente()
            d["fondo_modo"] = valor
            if valor != "ia":
                d.pop("tema_fondo", None)
            if valor != "archivo":
                d.pop("ruta_fondo", None)
            else:
                imgs = [f for f in archivos if f.lower().endswith(EXT_IMAGEN)]
                if imgs:
                    d["ruta_fondo"] = imgs[:3]
        elif key == "estilo_video":
            d["estilo_video"] = valor
        elif key == "letra":
            d["estilo_letra"] = valor
        elif key == "efecto":
            d["efecto_palabra"] = valor
        elif key == "objeto3d":
            d["objeto3d"] = valor
        elif key == "imagenes":
            if valor == "carpeta":
                if not BIB.listar("imagenes"):
                    return self._r(f"Tu carpeta de imágenes está vacía:\n{BIB.CARPETA_IMAGENES}\n"
                                   "Pon ahí tus fotos, o elige otra opción.", PREGUNTAS["imagenes"]["opciones"])
                d["cantidad_imagenes"] = BIB.cantidad_pedida(texto, 3)
            d["imagenes"] = valor
            if valor != "archivos":
                d.pop("imagenes_archivos", None)
            else:
                fs = [f for f in archivos if f.lower().endswith(EXT_ANIM + EXT_IMAGEN)]
                if fs:
                    d["imagenes_archivos"] = fs
        elif key == "stickers":
            if valor == "carpeta" and not ST.listar_carpeta():
                return self._r(f"Tu carpeta de stickers está vacía:\n{ST.CARPETA_STICKERS}\n"
                               "Pon ahí tus GIF/PNG, o elige otra opción.", PREGUNTAS["stickers"]["opciones"])
            if valor == "tendencia" and not (os.getenv("GIPHY_API_KEY") or os.getenv("TENOR_API_KEY")):
                return self._r("Para buscar stickers en tendencia necesito una clave gratis de Giphy en tu "
                               ".env (developers.giphy.com → Create an App → API):\n\nGIPHY_API_KEY=tu_clave\n\n"
                               "Mientras tanto, ¿qué prefieres?", PREGUNTAS["stickers"]["opciones"])
            d["stickers"] = valor
            if valor != "archivos":
                d.pop("stickers_archivos", None)
            else:
                fs = [f for f in archivos if f.lower().endswith(EXT_ANIM + EXT_IMAGEN)]
                if fs:
                    d["stickers_archivos"] = fs
        elif key == "voz":
            d["voz"] = valor
        return self._siguiente()

    def _valor_opcion(self, key, texto, x):
        q = PREGUNTAS[key]
        ops = list(q["opciones"])
        if key == "fondo" and self.est["modo"] == "crear":
            ops.append(_opc("🎲 Sorpréndeme (todo automático)", "sorprendeme"))
        if x in ("tu decide", "decide", "cualquiera", "lo que sea", "sorprendeme"):
            return "sorprendeme" if key == "fondo" and self.est["modo"] == "crear" else \
                DEFECTOS.get({"letra": "letra", "efecto": "efecto", "objeto3d": "objeto3d",
                              "stickers": "stickers", "voz": "voz", "fondo": "fondo",
                              "estilo_video": "estilo_video"}.get(key, key))
        for o in ops:                                   # por etiqueta del botón
            if x and x == _n(o["texto"]):
                return o["valor"]
        if x.isdigit() and 1 <= int(x) <= len(ops):     # por número
            return ops[int(x) - 1]["valor"]
        if key == "producto":
            r = self._heuristica(texto)["producto"]
            return r
        if key == "fondo":
            v = OP.normalizar_fondo(texto)
            return v if any(w in x for w in ("ia", "i a", "genera", "inteligencia", "negro", "marca",
                                             "verde", "imagen", "archivo", "mi ", "solo letra")) else None
        if key == "estilo_video":
            if any(k in x for k in ("motion", "tarjeta", "limpi", "marca")):
                return "motion"
            if any(k in x for k in ("clasic", "efecto", "fuego", "fondo")):
                return "clasico"
            return None
        if key == "letra":
            return OP.normalizar_estilo_letra(texto)
        if key == "efecto":
            return OP.normalizar_efecto(texto) or "ninguno"
        if key == "objeto3d":
            return OP.normalizar_objeto3d(texto)
        if key == "imagenes":
            if any(k in x for k in ("carpeta", "algunas", "azar", "agarra", "cualquiera")):
                return "carpeta"
            if "sin" in x or "ninguna" in x or x in ("no", "ninguno"):
                return "ninguno"
            return None
        if key == "stickers":
            if "tendencia" in x or "moda" in x or "buscar" in x:
                return "tendencia"
            if "carpeta" in x:
                return "carpeta"
            if "sin" in x or "no" == x:
                return "ninguno"
            return None
        if key == "voz":
            if "hombre" in x:
                return "hombre"
            if "mujer" in x:
                return "mujer"
            if "sin" in x or "no" in x or "ninguna" in x:
                return "ninguna"
        return None

    # ------------------------------------------------------------------ confirmar y generar
    @staticmethod
    def _txt_stickers(d):
        return {"carpeta": "los de tu carpeta", "archivos": self_n(len(d.get('stickers_archivos') or [])),
                "tendencia": "en tendencia (Giphy)", "ninguno": "sin stickers"}.get(d.get("stickers", "ninguno"), "sin stickers")

    @staticmethod
    def _txt_imagenes(d):
        base = {"carpeta": f"{d.get('cantidad_imagenes', 3)} al azar de tu carpeta",
                "archivos": self_n(len(d.get('imagenes_archivos') or [])),
                "ninguno": "ninguna"}.get(d.get("imagenes", "ninguno"), "ninguna")
        extra = []
        if d.get("imagenes_sin_fondo"):
            extra.append("sin fondo")
        if d.get("banner") not in (None, "ninguno"):
            extra.append("con banner arriba")
        if d.get("personaje") not in (None, "ninguno"):
            extra.append("con personaje sin fondo")
        return base + (" · " + ", ".join(extra) if extra else "")

    def _resumen_datos(self, d):
        if d.get("estilo_video") == "motion":
            return (f"Esto es lo que voy a hacer:\n"
                    f"• Producto: {NOMBRES_CORTOS[d['producto']]}\n"
                    f"• Estilo: motion (titulares y tarjetas, subtítulos sincronizados)\n"
                    f"• Imágenes tuyas: {self._txt_imagenes(d)}\n"
                    f"• Stickers/GIFs: {self._txt_stickers(d)}\n"
                    f"• Voz: {d.get('voz', 'ninguna')}")
        fondo = {"ia": "IA" + (f" (tema: {d['tema_fondo']})" if d.get("tema_fondo") else " (según el producto)"),
                 "archivo": "tu imagen", "negro": "negro, solo letras", "color": "verde de la marca"}[
            d.get("fondo_modo", "ia")]
        st = self._txt_stickers(d)
        efecto = d.get("efecto_palabra", "fuego")
        return (f"Esto es lo que voy a hacer:\n"
                f"• Producto: {NOMBRES_CORTOS[d['producto']]}\n"
                f"• Fondo: {fondo}\n"
                f"• Letra: {d.get('estilo_letra', 'variado')}\n"
                f"• Fuego en una palabra: {'no' if OP.normalizar_efecto(efecto) is None else efecto}\n"
                f"• Objeto 3D: {d.get('objeto3d', 'auto')}\n"
                f"• Imágenes tuyas: {self._txt_imagenes(d)}\n"
                f"• Stickers/GIFs: {st}\n"
                f"• Voz: {d.get('voz', 'ninguna')}")

    def _confirmar(self):
        self.est["esperando"] = "confirmar"
        d = self.est["datos"]
        return self._r(self._resumen_datos(d) + "\n\n¿Lo genero?",
                       [_opc("✅ Generar ahora", "ok"), _opc("✏️ Cambiar algo", "cambiar")],
                       voz=f"Ya tengo todo, {_t()}. ¿Lo genero?")

    def _responder_confirmacion(self, x):
        if any(k in x for k in ("generar", "ok", "dale", "si", "listo", "hazlo")):
            return self._generar()
        if "cambiar" in x:
            self.est["esperando"] = "cambiar_algo"
            return self._r("¿Qué quieres cambiar?",
                           [_opc("Fondo", "fondo"), _opc("Letra", "letra"), _opc("Fuego", "efecto"),
                            _opc("3D", "objeto3d"), _opc("Stickers", "stickers"), _opc("Voz", "voz"),
                            _opc("Mis imágenes", "imagenes"), _opc("Estilo de video", "estilo")])
        return self._r("¿Lo genero o cambias algo?",
                       [_opc("✅ Generar ahora", "ok"), _opc("✏️ Cambiar algo", "cambiar")])

    def _responder_cambiar_algo(self, x):
        mapa = {"fondo": ("fondo_modo", "tema_fondo", "ruta_fondo"), "letra": ("estilo_letra",),
                "fuego": ("efecto_palabra",), "efecto": ("efecto_palabra",), "3d": ("objeto3d",),
                "sticker": ("stickers", "stickers_archivos"), "voz": ("voz",),
                "imagenes": ("imagenes", "imagenes_archivos", "cantidad_imagenes"),
                "estilo": ("estilo_video",)}
        for k, claves in mapa.items():
            if k in x:
                for c in claves:
                    self.est["datos"].pop(c, None)
                self.est["esperando"] = None
                return self._siguiente()
        return self._confirmar()

    def _kwargs_desde_datos(self, d):
        kw = dict(estilo_video=d.get("estilo_video", "clasico"),
                  voz=d.get("voz", "ninguna"), fondo_modo=d.get("fondo_modo", "ia"),
                  ruta_fondo=d.get("ruta_fondo"), tema_fondo=d.get("tema_fondo", ""),
                  estilo_letra=d.get("estilo_letra", "variado"),
                  efecto_palabra=d.get("efecto_palabra", "fuego"),
                  palabra_efecto=d.get("palabra_efecto", ""), objeto3d=d.get("objeto3d", "auto"))
        st = d.get("stickers", "ninguno")
        if isinstance(st, list):
            kw["stickers"] = st
        elif st == "archivos":
            kw["stickers"] = d.get("stickers_archivos") or []
        else:
            kw["stickers"] = st
        if d.get("cantidad_stickers"):
            kw["cantidad_stickers"] = d["cantidad_stickers"]
        for k in ("imagenes_sin_fondo", "banner", "personaje"):
            if k in d:
                kw[k] = d[k]
        im = d.get("imagenes", "ninguno")
        kw["imagenes"] = (d.get("imagenes_archivos") or []) if im == "archivos" else im
        if d.get("cantidad_imagenes"):
            kw["cantidad_imagenes"] = d["cantidad_imagenes"]
        if "sonidos" in d:
            kw["sonidos"] = d["sonidos"]
        return kw

    def _generar(self):
        d = self.est["datos"]
        self._prog = set()
        self._estado("Empezando…")
        self._hablar(f"Dame un ratito, {_t()}, que ya me puse a armar tu video.")
        try:
            resumen = VP.generar_video_promocional(d["producto"], progreso=self._estado,
                                                   **self._kwargs_desde_datos(d))
        except Exception as e:  # noqa: BLE001
            self.est["esperando"] = "confirmar"
            return self._r(f"No pude generar el video: {e}\n\nTus opciones siguen guardadas.",
                           [_opc("🔁 Reintentar", "ok"), _opc("✏️ Cambiar algo", "cambiar")])
        self.est = None
        self.ultimo = VP.ultimo_proyecto()
        return self._tras_video("¡Listo! 🎬 Tu video está hecho.", resumen)

    def _tras_video(self, encabezado, resumen):
        pr = self.ultimo
        aviso = pr.get("aviso_stickers") if pr else ""
        texto = encabezado
        if aviso:
            texto += f"\n\n⚠️ {aviso}"
        texto += "\n\n¿Qué te parece? Si algo no te gusta, dime qué y edito ESE MISMO video (no hago otro desde cero)."
        voz = (f"Listo, {_t()}, ya quedó tu video. ¿Qué tal te parece? Si algo no te gusta, dime qué y lo edito."
               if "Edité" not in encabezado else
               f"Listo, {_t()}, ya lo edité. ¿Cómo quedó? Si quieres otro cambio, dime.")
        return self._r(texto, [_opc("👍 Me gusta", "ok"), _opc("✏️ Editar este video", "editar"),
                               _opc("🎬 Crear otro", "crear")],
                       video=pr["ruta_video"] if pr else None, voz=voz)

    # ------------------------------------------------------------------ editar el MISMO video
    def _menu_editar(self):
        self.est = {"modo": "editar", "datos": {}, "actual": None, "esperando": "menu_editar"}
        return self._r("¿Qué quieres cambiar? Puedes tocar un botón o escribirlo "
                       "(ej: «ponle fondo negro y solo letras», «quítale el fuego», «más stickers»).",
                       MENU_EDITAR)

    def _responder_menu_editar(self, texto, x):
        for o in MENU_EDITAR:
            if x == _n(o["texto"]) or x == o["valor"]:
                return self._elegir_menu(o["valor"])
        # texto libre: interpretarlo como cambios
        self.est = None
        d = self._interpretar(texto)
        ops = d["opciones"]
        extra = {k: d.get(k) for k in ("regenerar_guion", "regenerar_imagenes", "variar_animaciones") if d.get(k)}
        if d.get("textos"):
            extra["textos"] = d["textos"]
        if not ops and not extra:
            return self._menu_editar()
        return self._aplicar_edicion(ops, extra)

    def _elegir_menu(self, valor):
        est = self.est
        est["esperando"] = None
        if valor == "animaciones":
            self.est = None
            return self._aplicar_edicion({}, {"variar_animaciones": True})
        if valor == "guion":
            self.est = None
            return self._aplicar_edicion({}, {"regenerar_guion": True})
        if valor == "textos":
            est["esperando"] = "texto_nuevo"
            return self._r("Dime qué texto cambiar y por cuál. Ejemplos:\n"
                           "• «el título del inicio: ¡Compra diamantes ya!»\n"
                           "• «el letrero grande: Diamantes FF»\n"
                           "• «la llamada final: ¡Escríbenos!»")
        return self._preguntar({"fondo": "fondo", "letra": "letra", "efecto": "efecto",
                                "objeto3d": "objeto3d", "stickers": "stickers", "voz": "voz",
                                "imagenes": "imagenes"}[valor])

    def _responder_texto_nuevo(self, texto):
        self.est = None
        d = self._interpretar("Quiero cambiar textos del video: " + texto)
        textos = d.get("textos") or {}
        if not textos:
            self.est = {"modo": "editar", "datos": {}, "actual": None, "esperando": "texto_nuevo"}
            return self._r("No pude sacar qué texto cambiar. Dímelo así: «el título del inicio: ¡Compra ya!»")
        return self._aplicar_edicion({}, {"textos": textos})

    def _aplicar_edicion_desde_estado(self):
        d = self.est["datos"]
        self.est = None
        ops = {}
        if "fondo_modo" in d:
            ops["fondo_modo"] = d["fondo_modo"]
            if d.get("tema_fondo") is not None and "tema_fondo" in d:
                ops["tema_fondo"] = d["tema_fondo"]
            if d.get("ruta_fondo"):
                ops["ruta_fondo"] = d["ruta_fondo"]
        for k_src, k_dst in (("estilo_letra", "estilo_letra"), ("efecto_palabra", "efecto_palabra"),
                             ("objeto3d", "objeto3d"), ("voz", "voz")):
            if k_src in d:
                ops[k_dst] = d[k_src]
        if "stickers" in d:
            ops["stickers"] = d.get("stickers_archivos") if d["stickers"] == "archivos" else d["stickers"]
        if "imagenes" in d:
            ops["imagenes"] = d.get("imagenes_archivos") if d["imagenes"] == "archivos" else d["imagenes"]
            if d.get("cantidad_imagenes"):
                ops["cantidad_imagenes"] = d["cantidad_imagenes"]
        return self._aplicar_edicion(ops, {})

    def _aplicar_edicion(self, ops, extra):
        self.est = None
        kw = {}
        mapa = ("estilo_video", "fondo_modo", "tema_fondo", "ruta_fondo", "estilo_letra", "efecto_palabra",
                "palabra_efecto", "objeto3d", "voz", "stickers", "cantidad_stickers", "sonidos",
                "imagenes", "cantidad_imagenes", "imagenes_sin_fondo", "banner", "personaje")
        for k in mapa:
            if k in ops and ops[k] not in (None,):
                kw[k] = ops[k]
        if "stickers" in kw and kw["stickers"] == "tendencia" and \
                not (os.getenv("GIPHY_API_KEY") or os.getenv("TENOR_API_KEY")):
            return self._r("Para buscar stickers en tendencia necesito una clave gratis de Giphy en tu .env "
                           "(developers.giphy.com → Create an App → API):\n\nGIPHY_API_KEY=tu_clave",
                           [_opc("🗂️ Usar mi carpeta", "carpeta"), _opc("✏️ Seguir editando", "editar")])
        kw.update(extra)
        self._prog = set()
        self._estado("Editando el mismo video…")
        self._hablar(f"Hágale pues, {_t()}. Ya le estoy haciendo los cambios a ese mismo video.")
        try:
            resumen = VP.editar_video_promocional(progreso=self._estado, **kw)
        except Exception as e:  # noqa: BLE001
            return self._r(f"No pude editar el video: {e}",
                           [_opc("✏️ Seguir editando", "editar"), _opc("🎬 Crear otro", "crear")])
        self.ultimo = VP.ultimo_proyecto()
        v = self.ultimo.get("version", 2)
        return self._tras_video(f"Listo ✨ Edité el mismo video (versión {v}). "
                                f"La anterior quedó guardada en la carpeta «versiones».", resumen)
