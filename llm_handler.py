"""
Cerebro de Luna, la asistente del estudio de reels.

- Conversa contigo con cariño y modismos paisas y hondureños (con memoria de lo que hablan).
- Habla SOLA: da recomendaciones mientras conversan y avisa cómo va el video.
- Maneja la música (tu carpeta `musica/` o Jamendo): «ponme…», pausa, siguiente, volumen.
- Entiende lo que escribes (con Groq; si falla, con reglas locales).
- Edita TUS videos: los mira, te pregunta lo justo, enseña previews y renderiza
  (subtítulos, cortes, zooms, música, efectos, AMV al ritmo, frases clave...).
- Si dices que no te gusta algo, ajusta ESE MISMO video (no empieza de cero).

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
from tools import gemini as GM
from tools import musica as MU

load_dotenv()

MODELO = "openai/gpt-oss-120b"
CARPETA_PROMPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts")
ARCHIVOS_PROMPT = ("luna_editora.md", "prompt_luna_editora.md")


def cargar_prompt_luna() -> str:
    """El prompt de sistema de Luna (prompts/luna_editora.md). Se lee en cada conversación, así los cambios
    al archivo se notan sin reiniciar la app. '' si no existe."""
    for nombre in ARCHIVOS_PROMPT:
        ruta = os.path.join(CARPETA_PROMPTS, nombre)
        if os.path.isfile(ruta):
            try:
                with open(ruta, encoding="utf-8") as f:
                    return f.read().strip()
            except OSError:
                continue
    return ""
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
    t = re.sub(r",\s*" + _SIN + r"\s*,", ",", t)                             # "Hola, §, te" -> "Hola, te"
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

CONSEJOS_GENERALES = [
    "Un tip de edición, {t}: los primeros dos segundos son clave, empieza con algo que llame la atención.",
    "En video vertical, {t}, deja los textos importantes lejos de los bordes para que no los tape la app.",
    "{t}, si cortas justo cuando termina cada frase, el video se siente más ágil y profesional.",
    "Mira {t}: cambiar de plano o de zoom cada dos o tres segundos mantiene a la gente viendo.",
    "{t}, los subtítulos grandes y con buen contraste ayudan un montón, mucha gente ve sin sonido.",
    "Oye {t}, ¿y si le ponemos stickers en tendencia? Le dan más vida al video.",
    "Un tip, {t}: los videos de quince a treinta segundos se quedan mejor en TikTok y en Reels.",
    "Si algún video no te convence, {t}, dime qué le cambio y lo edito sin empezar de cero.",
    "Mándame un gameplay sin editar, {t}, y me quedo con los mejores momentos y le pongo la música que más pega.",
    "Para un AMV, {t}, el phonk queda brutal: los cortes caen justo en cada golpe.",
    "Pídeme «ver 3 previews», {t}, y eliges el estilo que más te guste antes del video final.",
    "Si el video tiene a alguien hablando, {t}, la música sin voz deja que se entienda todo.",
]

PROGRESO = [
    (25, "Ya voy por la cuarta parte, {t}. Aguanta un ratito."),
    (55, "Vamos por la mitad, {t}. Se está viendo bien."),
    (85, "Casi listo, {t}. Ya mero."),
]


def _opc(texto, valor, accion=None):
    return {"texto": texto, "valor": valor, "accion": accion}


BOTON_EDITAR = _opc("✂️ Editar un video", "editar_video")


# ---------------------------------------------------------------------------
# Preguntas (cada una con sus botones)
# ---------------------------------------------------------------------------


FRASES_NO_ME_GUSTA = ("no me gusta", "no me convence", "mejoralo", "mejorarlo", "esta feo", "queda feo",
                      "cambialo", "editalo", "editar este", "editar el video", "arreglalo", "no quedo")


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
        self.asist = None                    # asistente de edición (tools/asistente_edicion.py)
        self.agente = None                   # editora con línea de tiempo y herramientas (tools/agente_editor.py)
        self.ultimo_archivo_subido = None    # último archivo de video subido por el usuario

    # ------------------------------------------------------------------ utilidades
    def _estado(self, msg):
        self.estado_actual = msg or ""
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
        return (_pulir(f"Hola {t}, soy Luna 🌙 Mándame un video con el clip 📎 (gameplay, anime, película o tú "
                       f"hablando) y dime qué quieres: lo miro, te pregunto lo justo, elijo la música que mejor "
                       f"le pega y te lo edito. Si algo no te gusta, lo ajusto sin empezar de cero."),
                _pulir(f"Hola {t}, soy Luna. ¿Qué hacemos hoy?"))

    def consejo(self):
        """Una recomendación (texto) que sirve ahora mismo. Local y rápida, sin internet."""
        _nuevo_turno()
        t = _t()
        ideas = list(CONSEJOS_GENERALES)
        libres = [i for i in ideas if i not in self._consejos_dichos] or ideas
        elegido = random.choice(libres)
        self._consejos_dichos.add(elegido)
        return _pulir(elegido.format(t=t))


    def reiniciar(self):
        self.hist = []
        if self.asist is not None:
            self.asist.reset()

    @staticmethod
    def _r(texto, opciones=None, video=None, voz=None, musica=None):
        """voz = lo que Luna dice en voz alta (si es None, se lee el texto resumido)."""
        return {"texto": _pulir(texto), "opciones": opciones or [], "video": video, "voz": _pulir(voz),
                "musica": musica}

    @property
    def ia(self):
        """¿Hay alguna IA? (Gemini o Groq)"""
        return bool(self.client) or GM.disponible()

    def _historial_texto(self, mensaje):
        h = "\n".join(f"{'Usuario' if m['role'] == 'user' else 'Luna'}: {m['content']}" for m in self.hist[-10:])
        return (f"Conversación hasta ahora:\n{h}\n\n" if h else "") + f"Usuario: {mensaje}"

    def _llm_json(self, sistema, usuario, max_tokens=900):
        if GM.disponible():                                  # Gemini primero (mejor razonando), Groq de respaldo
            try:
                d = GM.json_(sistema, usuario, max(max_tokens, 1200))
                if isinstance(d, dict):
                    return d
            except Exception:  # noqa: BLE001
                pass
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

    def _sistema_charla(self, extra=""):
        """System de cada conversación: el prompt de Luna (prompts/) + cómo habla en esta app."""
        base = cargar_prompt_luna()
        persona = self.PERSONA + (" " + extra if extra else "")
        if not base:
            return persona
        return (base + "\n\n## CÓMO HABLAS EN ESTA CHARLA\n" + persona +
                "\nIMPORTANTE: en esta charla NO tienes herramientas de edición conectadas. Nunca escribas llamadas a "
                "funciones (como agregar_texto(...)) ni digas que editaste, cortaste o renderizaste algo. Si quiere "
                "editar, pídele que te mande el video con el clip 📎 y ahí empiezas a editar de verdad.")

    def _mensajes(self, mensaje, extra=""):
        return [{"role": "system", "content": self._sistema_charla(extra)}] + self.hist + \
            [{"role": "user", "content": mensaje}]

    def _llm_texto(self, mensaje, extra=""):
        if not self.client:
            if GM.disponible():
                try:
                    resp = _regular_apodo(GM.texto(self._sistema_charla(extra),
                                                   self._historial_texto(mensaje), 600).strip())
                    self._llm_respondio = bool(resp)
                    return resp
                except Exception:  # noqa: BLE001
                    return ""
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
            return self._llm_texto(mensaje, extra)              # sin Groq: Gemini responde de una vez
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
        from tools import ejemplo as EJ
        if EJ.pide(texto, bool(EJ.links(texto))):       # «como el ejemplo pero con otra música» es para el edit
            return None
        # un link de YouTube es música PARA EL EDIT (lo baja Luna), salvo que pida claro escucharla aquí
        if re.search(r"youtu\.?be", texto or "", re.I) and not any(v in x for v in self.VERBOS_FUERTES):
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
        estado = getattr(self, "estado_actual", "") or "trabajando en su video"
        asist = self.asist
        elegido = ""
        if asist is not None and asist.activo:
            d = asist.diseno or {}
            elegido = (f" Diseño: {d.get('nombre', 'aún sin elegir')}. Música: "
                       f"{asist.musica_desc or ('la elige el DJ al final' if not asist.musica_ruta else 'la elegida')}. "
                       f"Letra: {'sí' if asist.con_letra else 'no'}.")
        extra = ("AHORA MISMO el programa está haciendo esto con su video: «" + estado + "»." + elegido +
                 " REGLAS ESTRICTAS: no puedes cambiar ni decidir nada de ese trabajo desde esta charla. "
                 "NUNCA digas que pusiste, elegiste o sincronizaste algo, ni inventes nombres de canciones, "
                 "archivos o carpetas: si no está escrito aquí, NO lo sabes. Si pregunta por la música o el "
                 "progreso, di SOLO lo que dice el estado de arriba. Si quiere cambiar algo, dile que cuando "
                 "termine le aparecen los botones para cambiarlo. Responde corto.")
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
            if self._usar_agente(texto, vids_subidos, archivos):
                r = self._editar_con_agente(texto, archivos)
                self._anotar(texto, r)
                return r
            from tools import preguntas as PR
            g = PR.general(texto) if not archivos and not (self.asist is not None and self.asist.activo) else None
            if g:                                    # qué sabe hacer, estilos, cómo se usa… sin video abierto
                r = self._r(g["texto"], [BOTON_EDITAR], voz=g["voz"])
                self._anotar(texto, r)
                return r
            it = self.intencion_musica(texto, en_flujo=False)
            if it and not archivos:
                r = self.ejecutar_musica(it)
            elif self._pide_stickers(_n(texto)):
                r = self._extraer_stickers(texto, archivos)
            elif self._pide_clips(_n(texto)) and not (self.asist is not None and self.asist.activo
                                                      and self.asist.etapa == "video_largo"):
                r = self._sacar_clips(texto, archivos)
            elif self.asist is not None and self.asist.activo and (not archivos or self.asist.acepta(archivos)):
                r = self.asist.responder(texto, archivos)
                if r is None:
                    r = self._nuevo(texto, archivos)
            else:
                r = self._nuevo(texto, archivos)
        except Exception as e:  # noqa: BLE001
            r = self._r(f"Uy, algo falló: {e}\n\nSi quieres, intenta de nuevo.",
                        [BOTON_EDITAR])
        self._anotar(texto, r)
        return r

    # ------------------------------------------------------------------ editora con línea de tiempo
    SALIR_EDITOR = ("cerrar proyecto", "salir del editor", "salir del proyecto", "terminar proyecto")

    def _usar_agente(self, texto, vids_subidos, archivos=()):
        """La editora con herramientas se encarga si mandan un video o si ya hay un proyecto abierto.
        LUNA_EDITOR_AGENTE=0 en el .env vuelve al asistente anterior."""
        if os.getenv("LUNA_EDITOR_AGENTE", "1") == "0" or not (GM.disponible() or self.client):
            return False                     # el cerebro es Gemini; Groq es el respaldo
        x = _n(texto)
        if self.agente is not None and self.agente.activo and any(s in x for s in self.SALIR_EDITOR):
            return True
        # una vez que empezó una sesión de edición, todo sigue con la editora (aunque el primer turno fallara)
        if not vids_subidos and self.agente is None:            # «edita el mío como este <link>»: aún sin tu video
            from tools import ejemplo as EJ
            from tools import flujo_explicativo as EX
            from tools import flujo_fotos as FO
            return (any(k["rol"] == "ejemplo" for k in EJ.links(texto)) and EJ.pide(texto, True)
                    or (FO.para_mi(texto, archivos) or EX.pide(texto)) and not (self.asist is not None and self.asist.activo))
        return True

    def es_pregunta(self, texto):
        """Con la editora abierta, «¿qué canción le pusiste?» se responde: no es una orden para el reproductor."""
        from tools.preguntas import es_pregunta
        return self.agente is not None and es_pregunta(texto) and not any(v in _n(texto) for v in self.VERBOS_FUERTES)

    def espera_cancion(self):
        """La editora está preguntando la música del edit: «pon X» es para el edit, no para el reproductor."""
        a = self.agente
        return a is not None and bool(a._espera_cancion or a._pendiente or a._ej)

    def escuchar_cancion(self, id_, de_nuevo=False):
        """▶️ Escuchar: el audio de una canción recomendada para oírlo en el programa (no se baja nada)."""
        if self.agente is None:
            raise RuntimeError("esa recomendación es de una sesión que ya cerré")
        return self.agente.escuchar(id_, de_nuevo)

    def _editar_con_agente(self, texto, archivos):
        from tools.agente_editor import AgenteEditor
        if any(s in _n(texto) for s in self.SALIR_EDITOR):
            nombre = self.agente.proyecto.d["nombre"]
            self.agente = None
            return self._r(f"Listo, cerré el proyecto «{nombre}». Queda guardado en la carpeta proyectos/. "
                           f"Mándame otro video cuando quieras.", [BOTON_EDITAR])
        prompt = cargar_prompt_luna()
        if not prompt:
            return self._r("No encuentro mi prompt de editora en la carpeta prompts/ (luna_editora.md). "
                           "Sin él no edito con la línea de tiempo; revisa que el archivo esté ahí.", [BOTON_EDITAR])
        if self.agente is None:
            self.agente = AgenteEditor(on_estado=self._estado)   # cerebro con rotación de modelos gratis
        else:
            self.agente.on_estado = self._estado
        self._prog = set()
        r = self.agente.responder(texto, archivos)
        # los botones de la editora van directo a ella (si no, «otra canción» lo tomaba el reproductor de música)
        opciones = [dict(o, accion=o.get("accion") or "directo") for o in r["opciones"]]
        out = self._r(r["texto"], opciones, r["video"], voz=r.get("voz") or None)
        out["momentos"] = r.get("momentos") or []
        out["antes_de_editar"] = r.get("antes_de_editar")
        out["video_b"] = r.get("video_b")
        out["imagen"] = r.get("imagen")
        out["canciones"] = r.get("canciones") or []
        out["fallos"] = r["fallos"]
        out["peticiones"] = r.get("peticiones", [])
        return out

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
                           "video1 y abajo video2».", [BOTON_EDITAR])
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
            return self._r(f"No pude armar la pantalla dividida: {e}", [BOTON_EDITAR])
        lineas = [f"Listo ✨ Pantalla dividida de {r['duracion']:.0f} s: «{os.path.basename(vids[0])}» arriba y "
                  f"«{os.path.basename(vids[1])}» abajo.", f"Vertical 9:16: {r['archivos']['vertical']}"]
        lineas += [f"Aviso: {a}" for a in r["avisos"]]
        return self._r("\n".join(lineas), [_opc("✂️ Editar otro video", "editar_video"),
                                           BOTON_EDITAR], video=r["archivos"]["vertical"])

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
        if hay_video and not any(k in x for k in ("video promocional",)):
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
                           [BOTON_EDITAR])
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
                               f"«edita mi video»:\n{BIB.CARPETA_VIDEOS}", [BOTON_EDITAR])
        opciones = self._opciones_edicion(x)
        pide_auto = any(k in x for k in ("editalo ya", "hazlo directo", "sin preguntar", "edicion automatica"))
        if not pide_auto and (archivos or not opciones):  # video nuevo: la IA lo mira y PREGUNTA antes de editar
            asist = self._asistente()
            if asist is None:
                return self._r("⚠️ No pude abrir el asistente de edición, así que no edité nada (no quiero editar sin "
                               f"preguntarte).\n\nError: {getattr(self, 'error_asist', '')}\n\nSuele pasar cuando falta "
                               "copiar algún archivo de la carpeta «tools» (asistente_edicion.py, dj.py, gemini.py, "
                               "ritmos.py, modo_amv.py, recorte.py, utilidades_media.py) o falta instalar algo: "
                               "pip install -r requirements.txt\n\nSi quieres que lo edite igual en automático, "
                               "escríbeme «edítalo ya».", [BOTON_EDITAR])
            if archivos and texto.strip() and asist._es_orden_libre(texto, "modo", ruta):
                return asist.libre_directo(ruta, texto, archivos)      # «quítale los primeros 5 s»: sin preguntas
            return asist.iniciar(ruta, texto)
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
                              llm_json=self._llm_json if self.ia else None,
                              llm_vision=self._llm_vision if self.ia else None, **opciones)
            except Exception as e:  # noqa: BLE001
                return self._r(f"No pude armar el plan: {e}", [BOTON_EDITAR])
            self._edicion_pendiente = (ruta, dict(opciones, semilla=r["semilla"]), formatos)   # mismo plan al confirmar
            lineas = []
            if quiere_ideas:
                self._estado("Pensando ideas para tu video…")
                lineas += [self._ideas_edicion(ED, ruta), ""]
            lineas += [f"Esto es lo que le pondría a «{os.path.basename(ruta)}»:"] + ["• " + p for p in r["plan"]]
            lineas += [f"Aviso: {a}" for a in r["avisos"]]
            return self._r("\n".join(lineas), [_opc("✅ Sí, edítalo así", "editalo_asi"),
                                               BOTON_EDITAR])
        return self._correr_edicion(ED, ruta, formatos, opciones)

    def _llm_vision(self, imagenes_b64, texto, max_tokens=1400):
        """Un modelo con visión (Gemini o Groq) mira los cuadros y responde JSON. None si falla."""
        if GM.disponible():
            try:
                d = GM.vision(imagenes_b64, texto, max(max_tokens, 1400))
                if isinstance(d, dict):
                    return d
            except Exception:  # noqa: BLE001
                pass
        if not self.client:
            return None
        imagenes_b64 = imagenes_b64[:5]                          # Groq acepta máximo 5 imágenes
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

    def _asistente(self):
        """El asistente que mira el video, pregunta y enseña previews (se crea la primera vez que se usa)."""
        if self.asist is None:
            try:
                from tools.asistente_edicion import AsistenteEdicion
                self.asist = AsistenteEdicion(self)
                self.error_asist = ""
            except Exception as e:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                ultimo = traceback.extract_tb(e.__traceback__)[-1]
                self.error_asist = (f"{e.__class__.__name__}: {str(e)[:160]} "
                                    f"(en {os.path.basename(ultimo.filename)}, línea {ultimo.lineno})")
                return None
        return self.asist

    def _correr_edicion(self, ED, ruta, formatos, opciones):
        self._estado("Empezando a editar tu video…")
        try:
            r = ED.editar(ruta, formatos, progreso=self._estado,
                          llm_json=self._llm_json if self.ia else None,
                          llm_vision=self._llm_vision if self.ia else None, **opciones)
        except Exception as e:  # noqa: BLE001
            return self._r(f"No pude editar ese video: {e}", [BOTON_EDITAR])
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
                                           BOTON_EDITAR],
                       video=arch.get("horizontal") or arch.get("vertical"))

    # ------------------------------------------------------------------ sacar stickers de MIS videos
    @staticmethod
    def _pide_stickers(x):
        verbo = r"(extrae|extraer|extraeme|extraelos|saca|sacar|sacame|sacale|sacales|recorta|recortale|recortar)"
        return bool(re.search(rf"\b{verbo}\w*\b.{{0,45}}\b(stickers?|pegatinas|calcomanias|memes?)\b", x) or
                    re.search(r"\b(stickers?|pegatinas)\b.{0,30}\b(de|del) (mis |este |estos |el |los |cada )?"
                              r"(videos?|clips?)\b", x) and re.search(r"\b(extrae|saca|recorta|hacer|haz|crea)", x))

    def _extraer_stickers(self, texto, archivos):
        from tools import extraer_stickers as XS
        x = _n(texto)
        ok, motivo = XS.disponible()
        if not ok:
            return self._r("⚠️ " + motivo, [BOTON_EDITAR])
        vids = [a for a in archivos if a.lower().endswith(BIB.EXT_VIDEO_EDITAR)]
        if not vids and any(k in x for k in ("este video", "ese video", "el video")) and \
                getattr(self, "ultimo_archivo_subido", None) and os.path.exists(self.ultimo_archivo_subido):
            vids = [self.ultimo_archivo_subido]
        if not vids:
            todos = BIB.listar("videos")
            nombre = re.sub(r"\b(extrae|extraer|saca|sacar|sacale|recorta|los|las|el|la|de|del|mis|mi|videos?|stickers?|"
                            r"pegatinas|animados?|personajes?|por favor|porfa|dame|para|este|ese)\b", " ", x)
            nombre = re.sub(r"\s+", " ", nombre).strip()
            hallados = BIB.buscar("videos", nombre, 3, 0.5) if len(nombre) >= 3 else []
            vids = hallados or todos
        if not vids:
            return self._r("Mándame los videos con el botón 📎, o ponlos en tu carpeta de videos y dime «extrae los "
                           f"stickers de mis videos»:\n{BIB.CARPETA_VIDEOS}", [BOTON_EDITAR])
        if re.search(r"\b(pegad\w+|encima|overlay|montad\w+|memes?|ya (puest|salen)\w*|que (salen|le pusieron|puso))\b", x):
            self._estado(f"Buscando los stickers pegados en {len(vids)} video(s)… (~20 s por cada minuto de video)")
            rp = XS.extraer_pegados(vids, None, self._estado)
            if not rp["total"]:
                return self._r("No encontré stickers pegados encima de ese video 🤔 Si sí los tiene, dime en qué "
                               "segundo salen y los recorto a mano.\n" + "\n".join(rp["avisos"]), [BOTON_EDITAR])
            return self._r(f"Listo ✨ encontré {rp['total']} stickers pegados y los guardé en:\n{rp['carpeta']}\n\n"
                           + rp["lista"] + "\n\nLa lista también quedó en lista_stickers_pegados.txt. Renómbralos "
                           "como quieras (Luna usa el nombre del archivo para ponerlos cuando se dice esa palabra)."
                           + ("\n" + "\n".join("⚠️ " + a for a in rp["avisos"][:3]) if rp["avisos"] else ""),
                           [BOTON_EDITAR])
        m = re.search(r"(\d{1,2})\s*(?:stickers?|pegatinas|por video|de cada)", x)
        cuantos = max(1, min(40, int(m.group(1)))) if m else 10
        ma = re.search(r"(\d{1,2})\s*animad", x)
        animados = max(0, min(10, int(ma.group(1)))) if ma else (3 if "animad" in x else 0)
        estilo = "personas" if any(k in x for k in ("personas", "gente", "real", "streamer", "youtuber")) else \
            "general" if any(k in x for k in ("gameplay", "juego", "objetos", "general")) else "anime"
        self._estado(f"Sacando stickers de {len(vids)} video(s)… (tarda ~1 min por video)")
        r = XS.extraer_varios(vids, None, cuantos, animados, estilo, "sin borde" not in x, "alta", self._estado)
        lineas = [f"Listo ✨ {r['total_estaticos']} stickers y {r['total_animados']} animados guardados en:",
                  r["carpeta"] or str(BIB.CARPETA_GIFS), ""]
        for nom, rv in r["por_video"].items():
            lineas.append(f"• {nom}: {len(rv['estaticos'])} fijos + {len(rv['animados'])} animados")
        for rv in r["por_video"].values():
            if rv.get("hoja"):
                lineas.append(f"\n👀 Mira cómo quedaron: {rv['hoja']}")
                break
        lineas += [f"⚠️ {a}" for a in r["avisos"][:4]]
        lineas.append("\nLuna los usa solos en tus edits (los que no son AMV). Si alguno no te gusta, bórralo de la "
                      "carpeta gifs/.")
        return self._r("\n".join(lineas), [BOTON_EDITAR])

    # ------------------------------------------------------------------ clips cortos de un video largo
    @staticmethod
    def _pide_clips(x):
        if re.search(r"\b(stickers?|pegatinas)\b", x):
            return False
        return bool(re.search(r"\b(saca|sacar|sacale|sacame|haz|hazme|hacer|crea|creame|corta|cortame|divide|"
                              r"dividelo|parte|partelo|convierte|conviertelo)\w*\b.{0,45}\b(clips?|shorts|reels|"
                              r"tiktoks|videos? cortos|cortos)\b", x))

    def _sacar_clips(self, texto, archivos):
        """«sácale 5 clips a este video» -> clips verticales de 20–60 s con subtítulos (tools/clips.py)."""
        from tools import clips as CL
        x = _n(texto)
        vids = [a for a in archivos if a.lower().endswith(BIB.EXT_VIDEO_EDITAR)]
        if not vids and getattr(self, "ultimo_archivo_subido", None) and os.path.exists(self.ultimo_archivo_subido):
            vids = [self.ultimo_archivo_subido]
        if not vids:
            nombre = re.sub(r"\b(saca|sacar|sacale|sacame|haz|hazme|clips?|shorts|reels|cortos|de|del|el|la|mi|"
                            r"video|este|ese|por favor|porfa|\d+)\b", " ", x)
            nombre = re.sub(r"\s+", " ", nombre).strip()
            vids = BIB.buscar("videos", nombre, 1, 0.5) if len(nombre) >= 3 else []
        if not vids:
            return self._r("Mándame el video largo con el botón 📎 y dime «sácale 5 clips» 📱", [BOTON_EDITAR])
        m = re.search(r"\b([1-9]|1[0-5])\s*(?:clips?|shorts|reels|tiktoks|videos|cortos)", x)
        n = int(m.group(1)) if m else 5
        portada = bool(re.search(r"\b(portadas?|miniaturas?)\b", x)) and "sin portada" not in x
        ia = getattr(self, "ia", bool(self.client))
        self._estado(f"Buscando los {n} mejores momentos para clips…")
        res = CL.hacer_clips(vids[0], n=n, llm_json=self._llm_json if ia else None,
                             llm_vision=self._llm_vision if ia else None, progreso=self._estado, portada=portada,
                             limpiar="sin limpiar" not in x, subtitulos="sin subtitulos" not in x)
        if not res["clips"]:
            return self._r("No pude sacar clips de ese video 😕\n" + "\n".join(res["avisos"][:4]), [BOTON_EDITAR])
        lineas = [f"Listo ✨ {len(res['clips'])} clips verticales en:\n{res['carpeta']}", ""]
        for k, c in enumerate(res["clips"], 1):
            mm = lambda s_: f"{int(s_ // 60)}:{int(s_ % 60):02d}"  # noqa: E731
            lineas.append(f"{k}) {mm(c['inicio'])}–{mm(c['fin'])} · «{c.get('titulo') or 'momento'}»")
        lineas += [f"⚠️ {a}" for a in res["avisos"][:4]]
        if not portada:
            lineas.append("\n¿Les hago portada? Dime «sácale 5 clips con portada».")
        return self._r("\n".join(lineas), [BOTON_EDITAR], video=res["clips"][0]["archivo"])

    def _nuevo(self, texto, archivos):
        x = _n(texto)
        if self._pide_stickers(x):                           # sacar stickers de mis videos
            return self._extraer_stickers(texto, archivos)
        if self._pide_comparar(x, archivos):                 # dos videos, uno arriba y otro abajo
            return self._comparar_videos(texto, archivos)
        if self._pide_editar_mi_video(x, archivos):          # editar MIS videos (antes que los botones sueltos)
            return self._editar_mi_video(texto, archivos)
        # Botones sueltos
        if x in ("crear", "crear un video", "nuevo video", "otro video", "editar video", "editar_video", "editar"):
            return self._pedir_video()
        if x == "me gusta":
            return self._r("¡Qué bueno! 🔥 Cuando quieras, editamos otro o lo seguimos puliendo.",
                           [BOTON_EDITAR])
        return self._charla(texto)

    def _pedir_video(self):
        return self._r(f"Mándame el video con el clip 📎 (o dime su nombre si está en tu carpeta:\n"
                       f"{BIB.CARPETA_VIDEOS}).\nLo miro, te pregunto lo justo y lo edito.", [])

    def _charla(self, texto, respaldo=None):
        """Conversación normal con Luna: responde por frases para empezar a hablar enseguida."""
        resp = self._llm_stream(texto, on_frase=self._frase_stream) or respaldo or \
            f"Aquí estoy, {_t()}. Cuando quieras, mándame un video con el clip 📎 y lo edito."
        r = self._r(resp, [BOTON_EDITAR])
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


    # ------------------------------------------------------------------ confirmar y generar
