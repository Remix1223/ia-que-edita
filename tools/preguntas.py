"""
LUNA RESPONDE PREGUNTAS sobre la música, el video y la edición, sin tocar el proyecto.

    from tools import preguntas as PR
    PR.es_pregunta("¿le pusiste zoom?")          # True   («ponle zoom» -> False: es una orden)
    PR.Respondedor(agente).responder("¿qué canción le pusiste?")     # mismo formato que agente.responder()
    PR.general("¿qué estilos sabes hacer?")      # sin video ni proyecto -> {"texto", "voz"} o None

- Solo LEE: la línea de tiempo, la canción y su análisis, el análisis guardado del video, tus preferencias y el
  registro de lo que se hizo y lo que falló (proyecto["registro"]).
- 0 peticiones a la IA si la respuesta sale de esos datos. Una pregunta abierta («¿quién gana?», «¿qué pasa en el
  0:40?») gasta 1 como mucho, con un resumen corto (y los fotogramas de ese segundo si pregunta por uno).
- Si el dato no está, lo dice: nunca inventa.
"""
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

from tools import preferencias as PF
from tools.cancion import mmss as _mmss
from tools.musica_youtube import _n as _norm

EXT_VIDEO = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")


def _n(t):
    return re.sub(r"\s+", " ", _norm(t)).strip()


# ----------------------------------------------------------------------------- ¿pregunta u orden?
_SALUDO = r"(?:(?:y|pero|oye|hey|luna|porfa|por favor|mejor|ahora|entonces|ok|vale|bueno|hola|a ver|si|no)\s+)*"
_VERBOS = (r"pon|quita|cambia|haz|usa|mete|agrega|anade|sube|baja|corta|recorta|mueve|borra|elimina|saca|deja|acelera|"
           r"alarga|acorta|edita|deshaz|renderiza|exporta|rehaz|arregla|mejora|repite|guarda|prueba|busca|dale|dame|"
           r"muestra|ensena|revisa")
_ORDEN = re.compile(rf"^{_SALUDO}(?:(?:{_VERBOS})(?:me|le|les|lo|la|los|las|melo|mela|selo|sela)?|quiero|necesito|"
                    r"prefiero|ponlo|hazme|hazlo)\b")
_ORDEN_CLARA = re.compile(rf"^{_SALUDO}(?:pon|haz|(?:{_VERBOS})(?:me|le|les|lo|la|los|las|melo|mela|selo|sela))\b")
_COLETILLA = {"si", "no", "ok", "vale", "va", "puedes", "podrias", "puede ser", "porfa", "por favor", "sale", "listo",
              "de acuerdo", "te parece", "bueno", "verdad", "me ayudas", "que tal"}
_PASADO = r"(?:\w+[ai]ste)"
_SIN_SIGNO = re.compile(
    rf"^{_SALUDO}(?:"
    r"(?:de |en |a |con |desde |hasta |por )?(?:que|cual(?:es)?) (?:es |son |fue |era )?(?:el |la |los |las |lo )?(?:cancion|musica|tema|"
    r"rola|artista|efectos?|color(?:es)?|estilos?|pasa|paso|fallo|salio|formato|parte|tramo|clips?|momentos?|"
    r"textos?|fuentes?|letra|sabes|puedes|hiciste|hace|hay|dice|dicen|ritmo|bpm|genero|le|usaste|pusiste|cambiaste|"
    r"trata|segundo|minuto|velocidad|transicion(?:es)?|nota)\b"
    r"|(?:de )?cuant[oa]s?\b|(?:de |a |con )?quien(?:es)?\b|por ?que (?!sea|quede|se vea)\w+"
    r"|(?:en |a |de )?donde (?:esta|estan|cae|pusiste|va|queda|empieza|termina|sale|usaste)\b"
    r"|cuando (?:es|cae|empieza|termina|sale|entra|aparece)\b"
    r"|como (?:se|te|lo hiciste|hiciste|funciona|uso|hago|puedo|exporto|guardo)\b"
    rf"|(?:(?:me|le|les|lo|la|se) )*{_PASADO}\b(?!.*\b(?:mucho|mucha|muy|demasiad\w+|poco|poca|mal|feo)\b)"
    r"|(?:me |le |lo |se )?(?:puedes|podrias|puede|sabes)\b|(?:hay|tiene) \w+"
    r"|(?:le |crees que le )?(?:queda|quedaria|pega|combina)(?: bien)?\b.*"
    r"|(?:dime|explicame|quiero saber|cuentame) (?:que|cual|cuanto|donde|quien|por ?que|como|si|de)\b)")


def es_pregunta(texto, solo_con_signo=False):
    """¿Pregunta (se responde) u orden (se edita)? «¿puedes ponerle zoom?» es pregunta: se responde con un botón para
    hacerlo. Si el mensaje pregunta y además ordena algo («¿tiene zoom? ponle más»), manda la orden."""
    t = re.sub(r"https?://\S+", " ", str(texto or "")).strip()
    if not t:
        return False
    if "?" not in t and "¿" not in t:
        x = _n(t)
        if solo_con_signo or _ORDEN.match(x) or re.search(r"\b(ponle|hazlo|quitale|cambiale|ponlo|ponla|quitalo|quitala)\b", x):
            return False
        return bool(_SIN_SIGNO.match(x)) and not x.startswith("no ")     # «no le pusiste zoom» es una queja
    if "¿" in t:
        preguntas = re.findall(r"¿([^?¿]*)", t)
        resto = re.sub(r"¿[^?¿]*\??", ". ", t)
        ordena = False
    else:
        frases = re.split(r"(?<=[.!?\n;])\s+", t)
        preguntas = [f for f in frases if f.rstrip().endswith("?")]
        resto = ". ".join(f for f in frases if not f.rstrip().endswith("?"))
        # «ponle zoom, ok?» / «ponle zoom?»: sin el ¿ de abrir, un imperativo sigue siendo una orden
        ordena = any(_ORDEN_CLARA.match(_n(f)) for f in preguntas)
    if ordena or not [q for q in preguntas if _n(q) and _n(q) not in _COLETILLA]:
        return False
    return not any(_ORDEN.match(_n(f)) for f in re.split(r"[.,;!\n]+", resto) if _n(f))


def _segundo(texto):
    """«en el 0:40», «segundo 40», «minuto 1:12», «minuto 2» -> segundos, o None."""
    m = re.search(r"\b(\d{1,2}):(\d{2})(?:[.,]\d+)?\b", texto or "")
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    x = _n(texto)
    m = re.search(r"\bminuto (\d+)(?: (?:con|y) (\d+))?", x)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2) or 0)
    m = re.search(r"\b(?:segundo|seg) (\d+)|\b(?:en|a) (?:el|los) (\d+)(?: segundos)?\b|\bal (\d+)\b", x)
    return int(next(g for g in m.groups() if g)) if m else None


def mmss(s):
    return _mmss(round(float(s)))                # 52,99 es el 0:53, no el 0:52


def _para_voz(t):
    """«1:12» se lee mal en voz alta."""
    def hora(m):
        a, b = int(m.group(1)), int(m.group(2))
        if not a:
            return f"segundo {b}"
        return f"minuto {a}" + (f" con {b}" if b else "")
    t = re.sub(r"\ba los (?=\d{1,2}:\d{2})", "en el ", t)
    t = re.sub(r"\b(\d{1,2}):(\d{2})\b", hora, t)
    return re.sub(r"\b(el|al|del) segundo (\d+) al segundo", r"\1 segundo \2 al", t).split("\n")[0]


def _s(x):
    return f"{float(x):.1f}".rstrip("0").rstrip(".").replace(".", ",")


def _lista(xs):
    xs = [str(x) for x in xs]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " y " + xs[-1] if xs else ""


def _cuantos(n, uno, varios=None):
    return f"{n} {uno if n == 1 else varios or uno + 's'}"


# ----------------------------------------------------------------------------- lo que Luna sabe hacer
CAPACIDADES = [
    (r"vertical|horizontal|cuadrad|9 ?16|16 ?9|formato", "cambiarle el formato (vertical, horizontal o cuadrado)"),
    (r"zoom", "ponerle zooms en los golpes o en el segundo que digas"),
    (r"camara lenta|lento|rapido|velocidad|acelera|ralentiza", "cambiar la velocidad: cámara lenta, más rápido o más calmado"),
    (r"sacudida|shake|flash|destello|glitch|desenfoque|blur|vineta|efecto|blanco y negro", "ponerle efectos (sacudida, flash, glitch, desenfoque, blanco y negro…)"),
    (r"rafaga", "ponerle una ráfaga de cortes en el clímax"),
    (r"transicion", "ponerle transiciones"),
    (r"subtitul", "ponerle subtítulos de lo que dicen"),
    (r"letra", "ponerle la letra de la canción, palabra por palabra"),
    (r"texto|titulo|frase|palabra|fuente", "ponerle textos y cambiarles el color, el tamaño y la fuente"),
    (r"color|vivo|calido|frio|filtro", "cambiarle los colores (más vivos, apagados, cálidos o fríos)"),
    (r"musica|cancion|bachata|funk|reggaeton|dembow|phonk|cumbia|mp3|youtube.*(link|audio)|parte", "cambiarle la música o usar otra parte de la canción"),
    (r"sonido|sfx", "ponerle efectos de sonido"),
    (r"sticker|gif|emoji", "ponerle stickers"),
    (r"silencio|pausa", "quitarle los silencios"),
    (r"cortar|recortar|quitar|acortar|alargar|clip|momento", "cortar o cambiar partes del video"),
    (r"deshacer|volver", "deshacer el último cambio"),
    (r"exportar|render|calidad|guardar", "sacar el video final en calidad completa"),
    (r"editar|edit|amv|vlog|cinemat|viaje|motion", "editarte el video en cualquiera de mis estilos"),
]
NO_PUEDO = [
    (r"subir(lo|la)?|publicar|postear", "No publico videos en redes: te dejo el archivo final y lo subes tú."),
    (r"quemad|marca de agua|logo del video", "No puedo borrar textos o logos que ya vienen pegados en la imagen del video original."),
    (r"doblar|doblaje|traducir la voz|clonar", "No sé doblar ni cambiar las voces del video."),
]
_ESTILOS = "AMV, Cinemático, Mezcla de los dos, Motion YouTuber, Viaje cinematográfico y Vlog con SFX"


def _capacidad(x):
    return next((c for p, c in CAPACIDADES if re.search(p, x)), None)


_PUEDES = re.compile(r"\b(puedes|podrias|se puede|se le puede|sabes|es posible|serias capaz)\b")
_CORTES = re.compile(r"^(me|le|lo|la|se lo|te)?\s*(\w+[ae]s)\b")


def general(texto):
    """Preguntas que se responden sin video ni proyecto -> {"texto", "voz"} o None (0 peticiones)."""
    if not es_pregunta(texto):
        return None
    x = _n(texto)
    t = None
    if re.search(r"\bestilos\b|\bestilo\b.*\b(sabes|tienes|hay|puedes)\b", x) \
            and not re.search(r"\b(pusiste|usaste|tiene|es este|elegiste)\b", x):
        t = (f"Tengo 6: {_ESTILOS}.\nAMV va para peleas y acción; Cinemático, para diálogos y emoción; Motion, para "
             "alguien hablando; y Viaje y Vlog, para lo que grabas tú.")
    elif re.search(r"\b(que (mas )?(sabes|puedes) hacer|que haces|para que sirves|en que (me )?(puedes )?ayudas?r?)\b", x):
        t = ("Edito tus videos: elijo los mejores momentos, corto al ritmo de la música y pongo efectos, textos y "
             f"subtítulos.\nEstilos: {_ESTILOS}. También te recomiendo canciones y cambio lo que no te guste.\n"
             "Y con fotos hago tendencias: antes y después (glow up) o fotos al ritmo. Y con un tema o un guion, un video explicativo con gráficos.")
    elif re.search(r"\b(como (se usa|te uso|funciona(s)?|empiezo|empezamos|hago un edit|edito)|que (tengo que|debo) hacer)\b", x):
        t = ("Mándame un video con el clip 📎 y dime qué quieres.\nLo miro, te pregunto qué parte, cuánto dura, el estilo y la música, y te enseño "
             "un preview. Ahí me pides cambios, y con «Me gusta» saco el video final.")
    elif re.search(r"\bque (generos|musica|tipo de musica|canciones)\b.*\b(sabes|tienes|puedes|hay|recomiendas|conoces)\b", x):
        t = ("De todo: épica, rock, phonk, electrónica, indie, lo-fi, bachata, funk brasileño, reggaetón, dembow, "
             "cumbia, trap, y versiones remix o slowed.\nTe recomiendo según el video, o me dices una y uso esa.")
    elif re.search(r"\bque formatos\b", x):
        t = "Vertical (9:16), horizontal (16:9) y cuadrado (1:1)."
    elif re.search(r"\b(cuantas )?peticiones\b|\bcuota\b", x):
        from tools import cerebro as CB
        from tools import cuotas
        t = f"Hoy me queda gratis: {cuotas.resumen(CB.modelos())}."
    elif re.search(r"\bquien eres\b|\bcomo te llamas\b", x):
        t = "Soy Luna, tu editora de videos."
    elif _PUEDES.search(x):
        no = next((m for p, m in NO_PUEDO if re.search(p, x)), None)
        cap = _capacidad(x)
        if no or cap:
            t = no or f"Sí, puedo {cap}."
    return {"texto": t, "voz": _para_voz(t)} if t else None


# ----------------------------------------------------------------------------- con el proyecto a la vista
EFECTOS = {"zoom_golpe": ("zoom de golpe", "zooms de golpe"), "zoom": ("zoom lento", "zooms lentos"),
           "sacudida": ("sacudida", "sacudidas"), "destello": ("flash blanco", "flashes blancos"),
           "glitch": ("glitch", "glitches"), "motion_blur": ("desenfoque de movimiento",) * 2,
           "desenfoque": ("desenfoque", "desenfoques"), "vineta": ("viñeta", "viñetas"), "negro": ("golpe a negro", "golpes a negro"),
           "fundido_negro": ("fundido a negro", "fundidos a negro")}
COLOR = {"vivo": "colores vivos", "calido": "tono cálido", "frio": "tono frío", "cine": "color de cine", "bn": "blanco y negro",
         "sepia": "sepia", "oscuro": "oscuro", "vintage": "vintage", "anime": "color anime", "nitido": "más nitidez"}
PALABRA_EFECTO = [(r"\bzooms?\b", ("zoom_golpe", "zoom")), (r"\b(sacudidas?|shakes?|temblor)\b", ("sacudida",)),
                  (r"\b(flash(es)?|destellos?)\b", ("destello",)), (r"\bglitch(es)?\b", ("glitch",)),
                  (r"\b(motion blur|desenfoques?|blur)\b", ("motion_blur", "desenfoque")), (r"\bvineta\b", ("vineta",)),
                  (r"\b(fundidos?|a negro|negro)\b", ("fundido_negro", "negro")), (r"\bblanco y negro\b", ("bn",))]
_ALUCINA = re.compile(r"suscri|gracias por ver|subtitulos (por|realizados)|amara org|subscribe|thanks for watching")

SISTEMA = """Eres Luna, editora de video. El usuario te hace una PREGUNTA (no pide cambios). Responde en español, corto y directo:
primero sí/no o el dato, y luego UNA frase de detalle si hace falta. Máximo 40 palabras.
- Preguntas de HECHOS: usa SOLO los DATOS que te paso. Si la respuesta no está ahí, di que no lo sabes: nunca inventes
  nombres, canciones, momentos ni cosas que hiciste.
- Si hay IMAGEN, es lo que se ve en ese segundo del video: describe lo que pasa AHÍ (quién aparece, qué hace, el plano),
  no el resumen general. Sin nombres propios, salvo que «momentos_cerca» diga quién es.
- Preguntas de OPINIÓN («¿le queda bien X?», «¿qué le pondrías?»): da siempre tu opinión de editora (sí, no o depende)
  con un motivo sacado del ánimo, el ritmo o lo que pasa en el video.
No digas que cambiaste o vas a cambiar algo. Los tiempos escríbelos como 1:12.
Responde SOLO JSON: {"respuesta": "..."}"""


class Respondedor:
    """Lee el estado del agente (nunca lo cambia) y contesta."""

    def __init__(self, agente):
        self.ag, self.p = agente, agente.proyecto
        self.opciones, self.peticiones, self.cerebro = [], [], None

    # ---- entrada
    def responder(self, texto, archivos=()):
        """-> respuesta con el formato del agente, o None si al final no era cosa de preguntar (sigue el flujo normal)."""
        x = _n(texto)
        videos = [str(Path(a).resolve()) for a in archivos or [] if str(a).lower().endswith(EXT_VIDEO) and Path(a).is_file()]
        if archivos and not videos or videos and (_PUEDES.search(x) or re.search(r"\b(edit\w*|haces|quieres)\b", x)):
            return None                              # «¿me haces un edit de esto?» + video: eso es editarlo
        if re.search(r"^como va\b|\bme (lo )?(muestras|ensenas)\b", x):
            return None                              # ver el preview: lo hace el botón de siempre
        if videos:
            self._mirar(videos)
        try:
            r = self._local(texto, x)
        except Exception as e:  # noqa: BLE001  (un dato raro no puede tumbar la respuesta)
            self._log(f"pregunta «{texto[:80]}»: {e.__class__.__name__}: {e}")
            r = None
        t = r or self._abierta(texto, x)
        if videos:
            self.opciones.append(self._b("✂️ Editar este video", "Edita este video"))
        self._log(f"pregunta «{texto[:120]}» -> {t[:200]} ({len(self.peticiones)} petición/es)")
        ya = {o["valor"] for o in self.opciones}
        return {"texto": t, "voz": _para_voz(t), "video": None, "fallos": [], "peticiones": list(self.peticiones),
                "opciones": self.opciones + [o for o in self.ag._ultimas_opciones if o["valor"] not in ya],
                "cerebro": self.cerebro, "momentos": [], "video_b": None, "canciones": []}

    @staticmethod
    def _log(t):
        from tools.agente_editor import _log
        _log(t)

    def _mirar(self, videos):
        """Preguntó por un video que acaba de mandar: se analiza (queda guardado) y espera a que pida el edit."""
        ag = self.ag
        ag.peticiones = self.peticiones
        for v in videos:
            try:
                ag.h_analizar_video(v)
            except Exception as e:  # noqa: BLE001
                self._log(f"no pude analizar {v}: {e}")
        ag._por_editar = videos

    @staticmethod
    def _b(texto, valor):
        return {"texto": texto, "valor": valor, "accion": None}

    # ---- datos
    def _mapa(self):
        """El análisis guardado del video del proyecto (sin gastar peticiones), o {}."""
        ag = self.ag
        if ag._por_editar and ag._por_editar[-1] in ag.mapas:
            return ag.mapas[ag._por_editar[-1]]
        if self.p is not None:
            usados = Counter(c["medio"] for c in self.p.pistas["video"])
            for mid, _n_ in usados.most_common():
                ruta = self.p.d["medios"][mid]["ruta"]
                m = ag.mapas.get(ruta) or ag.mapa_guardado(ruta)
                if m:
                    return m
        return (ag._rec.mapa if ag._rec else None) or next(reversed(list(ag.mapas.values())), {}) if ag.mapas else {}

    def _musica(self):
        return self.p.pistas["musica"][0] if self.p is not None and self.p.pistas["musica"] else None

    def _ficha(self, m):
        """Título, artista y género reales de la canción del edit (lo guardado, tus preferencias o YouTube)."""
        from tools import musica_youtube as MY
        from tools.agente_editor import _nombre_cancion, letra_es_generado
        if letra_es_generado(m["ruta"]):
            return {"titulo": "un beat generado por mí", "beat": True}
        vid = re.search(rf"\[({MY.ID})\]\.\w+$", str(m["ruta"]))
        vid = vid.group(1) if vid else None
        f = {k: m.get(k) for k in ("titulo", "artista", "genero", "por_que") if m.get(k)}
        for u in PF.musica()["usadas"]:
            if vid and u.get("id") == vid:
                f = {**{k: u[k] for k in ("titulo", "artista", "genero") if u.get(k)}, **f}
        if vid and not f.get("artista"):
            f = {**MY.quien_es(f"https://www.youtube.com/watch?v={vid}"), **f}
        f.setdefault("titulo", _nombre_cancion(m["ruta"]))
        return f

    def _planos(self):
        return [(c, a, b) for c, a, b in self.p.posiciones() if c.get("grupo") not in ("rafaga", "rampa_b")]

    def _rafaga(self):
        r = [(a, b) for c, a, b in self.p.posiciones() if c.get("grupo") == "rafaga"]
        return (min(a for a, _b in r), max(b for _a, b in r), len(r)) if r else None

    def _registro(self):
        return self.p.d.get("registro") or [] if self.p is not None else []

    def _de_que_plano(self, seg):
        """Segundo del edit -> (ruta, segundo del video original)."""
        for c, a, b in self.p.posiciones():
            if a <= seg < b:
                return self.p.d["medios"][c["medio"]]["ruta"], c["desde"] + (seg - a) * c.get("velocidad", 1.0)
        return None

    # ---- respuestas con 0 peticiones
    def _local(self, texto, x):
        hay = lambda p: re.search(p, x)                                    # noqa: E731
        if hay(r"\bmis? gustos?\b|\bque (musica|generos?|canciones) me gusta") or hay(r"\b(recuerdas|sabes) (de mi|lo que me gusta)\b"):
            return self._gustos()
        if self._es_ofrecer(x):
            return self._ofrecer(texto, x)
        g = general(texto)
        if g:
            return g["texto"]
        if hay(r"\b(queda|quedaria|pega|pegaria|combina|combinaria|crees|opinas|mejor (una|un)|recomiendas|deberia)\b"):
            return None                                                     # opinión: la da la IA con los datos
        video = self._sobre_el_video(texto, x)
        if video:
            return video
        if self.p is None:
            if hay(r"\b(cancion|clips?|efectos?|edit|rafaga|zoom|letra|color|fallo|pusiste|usaste|elegiste|dura)\b") \
                    and not self._mapa():
                return "No tengo ningún edit abierto ahora. Mándame un video con el clip 📎 y te respondo sobre él."
            if hay(rf"\b{_PASADO}\b"):
                return "Todavía no lo he editado, así que no le he puesto nada."
            return None
        if hay(r"\bpor ?que no\b"):
            return self._por_que_no(x)
        if hay(r"\bfall(o|aste|os|aron)\b|\bsalio mal\b|\berror(es)?\b|\bque no salio\b"):
            return self._fallos()
        for p, f in ((r"\bque (hiciste|cambiaste|le hiciste|has hecho)\b", self._que_hizo),
                     (r"\bque nota\b|\bque tal (te )?quedo\b", self._nota),
                     (r"\bletra\b|\bsubtitul", self._letra), (r"\brafaga\b", self._que_rafaga)):
            if hay(p):
                return f(x)
        if hay(r"\b(cancion|musica|tema|rola|song|artista|cantante|canta|bpm|tempo|genero|estribillo|coro|climax|drop|beat)\b") or \
                hay(r"\b(mejor parte|que parte|que tramo|de quien es)\b"):
            return self._sobre_la_musica(x)
        if hay(r"\bpor ?que\b") and hay(r"\b(momentos?|clips?|planos?|partes|escenas?|esos|esas|tomas?)\b"):
            return self._por_que_momentos()
        if hay(r"\bcuant[oa]s? (clips?|planos?|cortes?|momentos?|tomas?|escenas?)\b"):
            return self._cuantos_clips()
        if hay(r"\b(dura|duracion|largo)\b"):
            return self._duracion(x)
        if hay(r"\bcolor(es)?\b|\blut\b|\bfiltro\b"):
            return self._color()
        if hay(r"\btransicion"):
            tr = Counter(c["transicion"]["tipo"] for c in self.p.pistas["video"] if c.get("transicion"))
            return f"Sí: {_lista(f'{k} ({v})' for k, v in tr.items())}." if tr else "No le puse transiciones: son cortes secos."
        if hay(r"\bcamara lenta\b|\bvelocidad\b|\brampas?\b"):
            return self._lentas()
        for p, tipos in PALABRA_EFECTO:
            if hay(p):
                return self._un_efecto(tipos)
        if hay(r"\befectos? de sonido\b|\bsfx\b|\bsonidos?\b"):
            n = len(self.p.pistas.get("sfx") or [])
            return f"Sí, le puse {_cuantos(n, 'efecto')} de sonido." if n else "No le puse efectos de sonido."
        if hay(r"\bsticker|\bgifs?\b"):
            n = len(self.p.pistas["stickers"])
            return f"Sí, tiene {_cuantos(n, 'sticker')}." if n else "No le puse stickers."
        if hay(r"\befectos?\b"):
            return self._efectos()
        if hay(r"\b(textos?|fuentes?|titulo|palabras?)\b"):
            return self._textos()
        if hay(r"\b(formato|resolucion|vertical|horizontal|cuadrado|fps)\b"):
            W, H = self.p.tamano()
            return f"Está en {self.p.d['formato']}, {W}x{H}, a {self.p.d.get('fps', 30)} fps."
        if hay(r"\bestilo\b"):
            return self._estilo()
        if hay(r"\bmomentos?\b") and hay(rf"\b(que|cuales|{_PASADO})\b"):
            return self._que_momentos()
        return None

    # -- pedir algo en forma de pregunta: «¿puedes hacerlo vertical?»
    def _es_ofrecer(self, x):
        if re.search(r"\bque (mas )?(estilos?|sabes|puedes|musica|generos|formatos)\b|\bsabes (que|quien|cual|por|si|como)\b", x):
            return False
        return bool(_PUEDES.search(x) or _CORTES.match(x) and re.match(
            r"^(me|le|lo|la|se lo) (pones|quitas|cambias|haces|usas|cortas|subes|bajas|metes|agregas|dejas)\b", x))

    def _ofrecer(self, texto, x):
        no = next((m for p, m in NO_PUEDO if re.search(p, x)), None)
        if no:
            return no
        cap = _capacidad(x)
        if not cap:
            return None                                      # no está en la lista: que lo diga la IA con lo que sé hacer
        if self.p is None:
            return f"Sí, puedo {cap}. Mándame el video y te lo hago." if not self._mapa() else f"Sí, puedo {cap} cuando lo editemos."
        for f in ("vertical", "horizontal", "cuadrado"):
            if f in x:
                if self.p.d["formato"] == f:
                    return f"Ya está en {f} ({'x'.join(map(str, self.p.tamano()))})."
                self.opciones.append(self._b(f"✅ Sí, en {f}", f"Ponlo en formato {f}"))
                return f"Sí. Ahora está en {self.p.d['formato']}; ¿lo paso a {f}?"
        self.opciones.append(self._b("✅ Sí, hazlo", orden_de(texto)))
        return f"Sí, puedo {cap}. ¿Lo hago?"

    # -- la música
    def _sobre_la_musica(self, x):
        m = self._musica()
        if m is None:
            self.opciones.append(self._b("🎵 Recomiéndame música", "Cambia la canción del edit"))
            return "Este edit no tiene música."
        hay = lambda p: re.search(p, x)                                    # noqa: E731
        if hay(r"\bbpm\b|\btempo\b|\britmo\b|\brapida\b"):
            bpm = m.get("bpm") or self._analisis_cancion(m).get("bpm")
            return f"Va a {bpm:.0f} BPM, medido en el audio." if bpm else "No lo sé: no pude medir el ritmo de esta canción."
        if hay(r"\b(cuanto|que) (dura|duracion)\b"):
            d = self._analisis_cancion(m).get("dur")
            return (f"La canción dura {mmss(d)}; en el edit suenan {_s(m['dur'])} s." if d else f"En el edit suenan {_s(m['dur'])} s.")
        if hay(r"\b(mejor parte|parte|tramo|estribillo|coro|climax|drop|buscaste|desde (que|donde)|empieza)\b"):
            return self._tramo(m, x)
        f = self._ficha(m)
        if hay(r"\bpor ?que\b"):
            if f.get("por_que"):
                return f"La recomendé por esto: «{f['por_que'].rstrip('.')}»."
            return "No tengo guardado el motivo de esa canción" + (": la pediste tú o es de un edit anterior a que lo anotara."
                                                                    if not f.get("beat") else ".")
        if f.get("beat"):
            return "Es un beat generado por mí, sin derechos de autor: no tiene artista."
        if hay(r"\bgenero\b"):
            return f"Es {f['genero']}." if f.get("genero") else "No lo sé: no tengo anotado el género de esta canción."
        if hay(r"\bvolumen\b|\bfuerte\b|\bbaja\b"):
            return f"La música va al {m['volumen'] * 100:.0f} %" + (" y baja cuando hablan." if m.get("bajar_con_voz") else ".")
        if hay(r"\b(artista|quien|cantante|canta|grupo)\b"):
            return f"Es de {f['artista']} («{f['titulo']}»)." if f.get("artista") else \
                f"No lo sé: el archivo se llama «{f['titulo']}» y no dice el artista."
        return f"Le puse «{f['titulo']}»" + (f", de {f['artista']}." if f.get("artista") else ". No tengo anotado el artista.")

    def _analisis_cancion(self, m):
        from tools import cancion as CN
        try:
            return CN.analizar(m["ruta"])
        except Exception as e:  # noqa: BLE001
            self._log(f"no pude analizar {m['ruta']}: {e}")
            return {}

    def _tramo(self, m, x):
        ini, fin = m["desde"], m["desde"] + m["dur"]
        base = f"usé del {mmss(ini)} al {mmss(fin)}"
        mix = re.search(r"\(desde (\d+)m(\d+)s\)", str(m["ruta"]))
        if mix:                                                             # trozo de un mix largo
            k = int(mix.group(1)) * 60 + int(mix.group(2))
            base = f"del mix usé del {mmss(k + ini)} al {mmss(k + fin)}"
            ini_mix = k
        else:
            ini_mix = 0
        cl = m.get("climax")
        self.opciones.append(self._b("🔁 Usar otra parte", "Usa otra parte de la canción"))
        if cl is None:
            return f"{base[0].upper() + base[1:]}. No tengo marcado un clímax en esta canción, así que no te puedo asegurar que sea la mejor parte."
        que = m.get("tramo_que")
        if not que:
            a = self._analisis_cancion(m)
            rep = next((r for c, r in zip(a.get("climax") or [], a.get("repite") or []) if abs(c["t"] - cl) < 0.5), None)
            que = None if rep is None else "el estribillo" if rep > 0.05 else "la parte más fuerte"
        en = cl - m["desde"] + m["en"]
        quien = f", y el clímax ({que}, " if que else ", y el clímax ("
        si = "Sí, " if re.search(r"\b(buscaste|usaste|elegiste|es la|pusiste)\b", x) and not re.match(r"que\b|cual\b|donde\b", x) else ""
        t = f"{si}{base}{quien}{mmss(ini_mix + cl)} de la canción) cae en el {mmss(en)} del edit."
        return t[0].upper() + t[1:]

    # -- la edición
    def _duracion(self, x):
        t = f"El edit dura {_s(self.p.duracion())} s."
        dur = self._mapa().get("duracion")
        return t + (f" El video original dura {mmss(dur)}." if dur and re.search(r"\bvideo\b|\boriginal\b", x) else "")

    def _cuantos_clips(self):
        n, r = len(self._planos()), self._rafaga()
        return f"Tiene {_cuantos(n + (r[2] if r else 0), 'clip')}" + (f": {n} planos normales y {r[2]} de la ráfaga." if r else ".")

    def _que_rafaga(self, _x):
        r = self._rafaga()
        if not r:
            self.opciones.append(self._b("✅ Ponle ráfaga", "Ponle una ráfaga de cortes en el clímax"))
            return "Este edit no tiene ráfaga."
        t = f"Está del {mmss(r[0])} al {mmss(r[1])}: {r[2]} cortes en {_s(r[1] - r[0])} s"
        m = self._musica()
        if m and m.get("climax") is not None and abs(m["climax"] - m["desde"] + m["en"] - r[0]) < 0.3:
            t += ", justo en el clímax de la canción"
        return t + "."

    def _efectos(self):
        cu = Counter(e["tipo"] for e in self.p.pistas["efectos"])
        ef = [f"{n} {EFECTOS[t][n > 1]}" for t, n in cu.most_common() if t in EFECTOS]
        otros = [t for t in cu if t not in EFECTOS and t not in COLOR and not t.startswith("lut_")]
        ef += [f"{cu[t]} {t.replace('_', ' ')}" for t in otros]
        if self._rafaga():
            ef.append("una ráfaga de cortes")
        t = f"Le puse {_lista(ef)}." if ef else "No le puse efectos."
        color = self._color(corto=True)
        return t + (f" En color: {color}." if color else "")

    def _un_efecto(self, tipos):
        es = sorted((e for e in self.p.pistas["efectos"] if e["tipo"] in tipos), key=lambda e: e["en"])
        nombre = EFECTOS.get(tipos[0], (COLOR.get(tipos[0], tipos[0]),) * 2)
        if not es:
            self.opciones.append(self._b(f"✅ Ponle {nombre[0]}", f"Ponle {nombre[0]}"))
            return f"No, este edit no tiene {nombre[0]}."
        donde = _lista(mmss(e["en"]) for e in es[:4])
        return f"Sí, {_cuantos(len(es), *nombre)}: " + (f"en el {donde}." if len(es) <= 4 else
                                                         f"del {mmss(es[0]['en'])} al {mmss(es[-1]['en'])}.")

    def _color(self, corto=False):
        out = []
        for e in self.p.pistas["efectos"]:
            if e["tipo"].startswith("lut_"):
                nom = f"el color del estilo {e['tipo'][4:]}"
            elif e["tipo"] in COLOR:
                nom = COLOR[e["tipo"]]
            else:
                continue
            todo = e["en"] < 0.5 and e["dur"] >= self.p.duracion() - 1.0
            out.append(nom + (" en todo el video" if todo else f" del {mmss(e['en'])} al {mmss(e['en'] + e['dur'])}"))
        out = list(dict.fromkeys(out))
        if corto:
            return _lista(out) if out else ""
        return f"Usé {_lista(out)}." if out else "No le cambié el color: es el del video original."

    def _lentas(self):
        es = [(c, a, b) for c, a, b in self.p.posiciones() if abs(c.get("velocidad", 1.0) - 1.0) > 0.01]
        if not es:
            return "No, todo va a velocidad normal."
        len_ = [a for c, a, _b in es if c["velocidad"] < 1]
        rap = [a for c, a, _b in es if c["velocidad"] > 1]
        partes = ([f"cámara lenta en el {_lista(mmss(a) for a in len_[:4])}"] if len_ else []) + \
                 ([f"más rápido en el {_lista(mmss(a) for a in rap[:4])}"] if rap else [])
        return f"Sí: {_lista(partes)}."

    def _textos(self):
        ts = self.p.pistas["texto"]
        if not ts:
            return "No le puse textos propios" + (" (solo la letra o los subtítulos)." if self.p.pistas["subtitulos"] else ".")
        return "Le puse " + _lista(f"«{t['texto']}» en el {mmss(t['en'])} ({t['color']}, {t['tamano']}, fuente {t['fuente']})"
                                   for t in ts[:5]) + (f" y {len(ts) - 5} más." if len(ts) > 5 else ".")

    def _letra(self, x):
        subs = self.p.pistas["subtitulos"]
        es_letra = (self.p.d.get("estilo_subtitulos") or {}).get("animado") == "letra"
        que = "letra" if "letra" in x else "subtítulos"
        if subs and (que == "letra") == es_letra:
            fin = max(s["en"] + s["dur"] for s in subs)
            return f"Sí tiene {que}: {_cuantos(len(subs), 'palabra' if es_letra else 'frase')}, del {mmss(subs[0]['en'])} al {mmss(fin)}."
        f = self._fallo_de("subtitulos")
        if f:
            return f"No salió: {f}."
        return f"No tiene {que}." + (f" Lo que hay son {'subtítulos de lo que dicen' if que == 'letra' else 'palabras de la letra'}." if subs else "")

    def _estilo(self):
        from tools.agente_editor import NOMBRES_ESTILO
        e = self.p.d.get("estilo_luna")
        if e == "ejemplo" and self.p.d.get("ejemplo"):
            from tools import ejemplo as EJ
            return f"Lo hice {self.p.d['ejemplo']['nombre']}. Esto copié de él:\n{EJ.resumen(self.p.d['ejemplo'])}"
        if e in NOMBRES_ESTILO:
            return f"Es estilo {NOMBRES_ESTILO[e].split(' ', 1)[1]}."
        if self._es_amv():
            return "Es estilo AMV: cortes al ritmo de la canción."
        return "No tengo anotado con qué estilo lo hice."

    def _es_amv(self):
        return self.p.d.get("estilo_luna") == "amv" or any("AMV" in c for c in self.p.cambios())

    def _tocan(self):
        """Los planos del edit que caen en momentos que el análisis marcó -> [(momento, segundo del edit)]"""
        out = []
        moms = self._mapa().get("momentos") or []
        for c, a, _b in self._planos():
            med = (c["desde"] + c["hasta"]) / 2
            m = next((m for m in moms if m["inicio"] <= med <= m["fin"]), None)
            if m:
                out.append((m, a))
        return out

    def _por_que_momentos(self):
        toc, n = self._tocan(), len(self._planos())
        if self._es_amv():
            t = "Porque son donde hay más golpes y acción: los busqué por el sonido y el movimiento, y los corté al ritmo de la canción."
        else:
            t = "Porque son los que el análisis del video marcó como más interesantes."
        if toc:
            mejores = {id(m): m for m, _a in sorted(toc, key=lambda x: -(x[0].get("intensidad") or 0))}
            ej = _lista(f"«{str(m['que_pasa']).rstrip('.')}» ({mmss(m['inicio'])})" for m in list(mejores.values())[:2])
            t += f"\n{len(toc)} de los {n} planos salen de los momentos más fuertes del video, como {ej}."
        malos = sum(1 for _r, _t, it in self.p.d.get("vistos") or [] if it.get("malo"))
        return t + (f" Descarté {malos} que se veían mal." if malos else "")

    def _que_momentos(self):
        toc = self._tocan()
        if not toc:
            return f"Usé {len(self._planos())} planos, pero no tengo anotado qué pasa en cada uno."
        vistos = {id(m): m for m, _a in toc}
        ms = sorted(vistos.values(), key=lambda m: m["inicio"])[:4]
        return "Estos son los principales: " + _lista(f"«{str(m['que_pasa']).rstrip('.')}» ({mmss(m['inicio'])})" for m in ms) + "."

    # -- lo que se hizo y lo que falló
    def _fallo_de(self, herramienta):
        for r in reversed(self._registro()):
            for nombre, e in r["fallos"]:
                if nombre == herramienta:
                    return str(e).rstrip(".")
        return None

    def _fallos(self):
        reg = self._registro()
        if not reg:
            return "No lo sé: este edit es de antes de que yo anotara lo que falla."
        con = [r for r in reg if r["fallos"]]
        if not con:
            return "Nada: todo lo que intenté en este edit salió."
        ult = con[-1]
        t = "Esto no salió: " + "; ".join(f"{n.replace('_', ' ')} ({str(e).rstrip('.')})" for n, e in ult["fallos"][:4]) + "."
        return t if ult is reg[-1] else f"En el último cambio, nada. Antes ({ult['pedido'][:50]}), " + t[0].lower() + t[1:]

    def _por_que_no(self, x):
        """«¿por qué no salió la letra?» -> el fallo real, o que sí está, o que no lo hice."""
        tabla = [(r"letra|subtitul", "subtitulos", lambda: self._letra(x)),
                 (r"rafaga", "rafaga", lambda: self._que_rafaga(x)),
                 (r"musica|cancion", "poner_musica", lambda: self._sobre_la_musica("que cancion")),
                 (r"textos?|titulo", "agregar_texto", self._textos), (r"transicion", "transicion", lambda: None)]
        tabla += [(p, "golpes_al_ritmo", lambda t=t: self._un_efecto(t)) for p, t in PALABRA_EFECTO]
        for p, h, estado in tabla:
            if not re.search(p, x):
                continue
            e = estado() or ""
            if e.startswith(("Sí", "Le puse", "Está", "Tiene")):
                return f"Sí está. {e}" if not e.startswith("Sí") else e
            f = self._fallo_de(h)
            if f:
                return e if f in e else f"No salió: {f}."
            return f"{e} No tengo anotado que lo intentara ni que fallara.".strip()
        notas = [n for r in self._registro()[-2:] for n in r.get("notas") or []]
        return f"Lo que tengo anotado: {'; '.join(notas[:2])}." if notas else None

    def _que_hizo(self, _x):
        reg = self._registro()
        if reg and reg[-1]["hecho"]:
            return "Lo último que hice:\n" + "\n".join(f"• {h}" for h in reg[-1]["hecho"][:6])
        c = self.p.cambios()
        return f"Lo último: {_lista(c[-4:])}." if c else "Todavía no hice cambios en este proyecto."

    def _nota(self, _x):
        rv = next((r["revision"] for r in reversed(self._registro()) if (r.get("revision") or {}).get("nota") is not None), None)
        return f"Me puse un {rv['nota']} de 10. {rv.get('resumen') or ''}".strip() if rv else "No tengo guardada una revisión de este edit."

    # -- tus gustos
    def _gustos(self):
        m = PF.musica()
        partes = []
        if m["generos"]:
            partes.append("lo que más eliges es " + _lista(sorted(m["generos"], key=lambda g: -m["generos"][g])[:3]))
        gustan = [u["titulo"] for u in m["usadas"] if u.get("gusto", 0) > 0]
        if gustan:
            partes.append("te gustaron " + _lista(f"«{g}»" for g in gustan[-3:]))
        if m["referencias"]:
            partes.append("me pasaste de ejemplo " + _lista(f"«{r['titulo']}»" for r in m["referencias"][-2:]))
        if not partes:
            return "Todavía no lo sé: aún no has elegido canciones conmigo."
        t = "; ".join(partes)
        return t[0].upper() + t[1:] + "."

    # -- el video original
    def _sobre_el_video(self, texto, x):
        m = self._mapa()
        if re.search(r"\b(dialogos?|hablan|voces|dicen algo)\b", x):
            return self._dialogo(m)
        if re.search(r"\b(de que (trata|va)|que tipo de video)\b", x):
            return str(m["resumen"]).rstrip(".") + "." if m.get("resumen") else "No lo sé: no tengo guardado el análisis de este video."
        if re.search(r"\bcuanto dura\b", x) and (self.p is None or "original" in x):
            return f"Dura {mmss(m['duracion'])}." if m.get("duracion") else None
        return None

    def _dialogo(self, m):
        if not m:
            return "No lo sé: no tengo guardado el análisis de este video."
        fr = m.get("frases") or []
        if not fr:
            return "No, no escuché a nadie hablar." if m.get("hay_voz") is False or not m.get("tiene_audio", True) else \
                "Hay voces, pero no pude entender lo que dicen." if m.get("hay_voz") else "No encontré diálogo."
        raras = sum(bool(_ALUCINA.search(_n(f["texto"]))) for f in fr)
        if raras / len(fr) >= 0.12:              # el transcriptor inventa «¡Suscríbete!» cuando no entiende
            return "Sí, hay voces, pero no se entienden bien: la transcripción salió con frases sin sentido, así que no me fío de ella."
        f = max(fr, key=lambda f: len(f["texto"]))
        return f"Sí, {_cuantos(len(fr), 'frase')}. Por ejemplo, en el {mmss(f['inicio'])}: «{f['texto'][:110]}»."

    # ---- pregunta abierta: 1 petición como mucho
    def _abierta(self, texto, x):
        from tools import cerebro as CB
        m, p = self._mapa(), self.p
        datos, imagen = {}, None
        seg = _segundo(texto)
        if seg is not None and (m or p is not None):
            # «segundo 40» es del video original, salvo que diga edit/preview
            del_edit = p is not None and bool(re.search(r"\b(edit|preview|resultado)\b", x))
            ruta = m.get("archivo")
            t = float(seg)
            if del_edit:
                o = self._de_que_plano(t)
                if o is None:
                    return f"El edit dura {_s(p.duracion())} s: no llega a ese segundo."
                ruta, t = o
                datos["nota"] = f"el {mmss(seg)} del edit es el {mmss(t)} del video original"
            elif m.get("duracion") and t >= m["duracion"]:
                return f"El video dura {mmss(m['duracion'])}: no llega a ese segundo."
            imagen = self._fotogramas(ruta, t)
            datos["pregunta_por"] = f"{mmss(t)} del video original" + (" (la imagen: 3 fotogramas de ese segundo, de izquierda a derecha)" if imagen else "")
            datos["momentos_cerca"] = [f"{mmss(a['inicio'])}-{mmss(a['fin'])}: {a['que_pasa']}" for a in m.get("momentos") or []
                                       if a["inicio"] - 6 <= t <= a["fin"] + 6]
        if m and seg is not None:                    # sin el resumen: si no, le pone a quien sale el nombre que lee ahí
            datos["video"] = {"tipo": m.get("tipo")}
        elif m:
            datos["video"] = {k: m[k] for k in ("titulo", "tipo", "ambiente", "resumen") if m.get(k)}
            datos["video"]["dura"] = mmss(m.get("duracion") or 0)
            datos["video"]["momentos"] = [f"{mmss(a['inicio'])}: {a['que_pasa']}" for a in
                                          sorted(m.get("momentos") or [], key=lambda a: a["inicio"])][:15]
            fr = [f for f in m.get("frases") or [] if not _ALUCINA.search(_n(f["texto"]))]
            if fr and re.search(r"\b(dice|dicen|habla|frase|quien)\b", x):
                datos["video"]["frases"] = [f"{mmss(f['inicio'])}: {f['texto'][:90]}" for f in fr[:25]]
        if p is not None and seg is None:
            datos["edit"] = {"dura": f"{_s(p.duracion())} s", "formato": p.d["formato"], "clips": len(p.pistas["video"]),
                             "efectos": self._efectos()}
            mu = self._musica()
            if mu:
                f = self._ficha(mu)
                datos["edit"]["cancion"] = " de ".join(str(f[k]) for k in ("titulo", "artista") if f.get(k)) + \
                    (f" ({f['genero']})" if f.get("genero") else "") + (f", {mu['bpm']:.0f} BPM" if mu.get("bpm") else "")
        elif p is None:
            datos["edit"] = "todavía no hay ningún edit"
        if not m and p is None or _PUEDES.search(x):
            datos["lo_que_sabes_hacer"] = [c for _p, c in CAPACIDADES]
        g = PF.familia(x)
        if g and re.search(r"\b(queda|quedaria|pega|pegaria|combina|combinaria|va bien|crees|deberia)\b", x) and (p is not None or self.ag._pendiente):
            self.opciones.append(self._b(f"🎶 Recomiéndame {g}", f"Ponle {g}"))
        self.ag._estado("Luna está pensando…")
        try:
            d, self.cerebro = CB.pedir_json(SISTEMA, f"DATOS: {json.dumps(datos, ensure_ascii=False)}\n\nPREGUNTA: {texto}", 500,
                                            None, self.ag._estado, self.peticiones, imagen=imagen, una_respuesta=True, prisa=25, ligero=True)
            t = str(d.get("respuesta") or "").strip()
            if t:
                return t
        except CB.SinCuota as e:
            self._log(f"pregunta sin IA: {e}")
            if datos.get("momentos_cerca"):
                return f"Ahora no puedo mirarlo, pero el análisis dice: {datos['momentos_cerca'][0]}"
            return "No lo sé: para eso necesito la IA y ahora no está disponible. Prueba en un rato."
        return "No lo sé."

    def _fotogramas(self, ruta, t):
        """3 fotogramas de ese segundo en un JPEG, para responder con lo que de verdad se ve. None si no se puede."""
        if not ruta or not Path(ruta).is_file():
            return None
        from tools.cancion import FFMPEG
        try:
            r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{max(0.0, t):.2f}", "-t", "1.5", "-i", str(ruta), "-vf",
                                "fps=2,scale=480:-2,tile=3x1", "-frames:v", "1", "-f", "image2", "-c:v", "mjpeg", "-"],
                               capture_output=True, timeout=40)
            return r.stdout or None
        except (OSError, subprocess.SubprocessError):
            return None


_A_ORDEN = (("ponerle", "ponle"), ("ponerlo", "ponlo"), ("ponerla", "ponla"), ("poner", "pon"), ("hacerle", "hazle"), ("hacerlo", "hazlo"),
            ("hacer", "haz"), ("quitarle", "quítale"), ("quitarlo", "quítalo"), ("quitar", "quita"), ("cambiarle", "cámbiale"),
            ("cambiarlo", "cámbialo"), ("cambiar", "cambia"), ("usar", "usa"), ("cortar", "corta"), ("subirle", "súbele"), ("subir", "sube"),
            ("bajarle", "bájale"), ("bajar", "baja"), ("agregarle", "agrégale"), ("agregar", "agrega"), ("meterle", "métele"), ("dejarlo", "déjalo"),
            ("le pones", "ponle"), ("lo pones", "ponlo"), ("pones", "pon"), ("le quitas", "quítale"), ("quitas", "quita"), ("le cambias", "cámbiale"),
            ("cambias", "cambia"), ("lo haces", "hazlo"), ("haces", "haz"), ("usas", "usa"), ("cortas", "corta"), ("subes", "sube"), ("bajas", "baja"))


def orden_de(texto):
    """«¿Puedes ponerle zoom?» -> «ponle zoom» (lo que manda el botón «Sí, hazlo»)."""
    t = re.sub(r"[¿?¡!]", "", str(texto)).strip()
    t = re.sub(r"^(luna|oye|y|me|le|lo|se|porfa|por favor|[,\s])*\b(puedes|podr[ií]as|se puede|es posible|sabes)\s+", "", t, flags=re.I)
    t = re.sub(r"^me\s+", "", t, flags=re.I)
    for a, b in _A_ORDEN:
        if re.match(rf"{a}\b", t, re.I):
            return b[0].upper() + b[1:] + t[len(a):]
    return f"Haz este cambio: {t}"
