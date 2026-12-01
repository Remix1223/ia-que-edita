"""
Tus carpetas de recursos (junto a main.py):

    imagenes/   -> fotos, logos, capturas de pantalla (png, jpg, jpeg, webp, bmp).
                   Un archivo con «banner» en el nombre sirve de banner arriba del video.
    personajes/ -> VIDEOS de personajes (mp4, mov, webm, gif): se les quita todo el fondo
    gifs/       -> GIFs y stickers (gif, webp, apng, png)       (también lee la vieja carpeta stickers/)

Para pedirle a Luna que las use:
    «usa la imagen logo»            -> busca por el NOMBRE del archivo
    «agarra 3 imágenes de mi carpeta» -> elige al azar
    «ponle el gif de fuego»

Aquí solo se buscan y eligen archivos; quién las dibuja en el video son stickers.py y los estilos.
"""
import random
import re
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_IMAGENES = RAIZ / "imagenes"
CARPETA_GIFS = RAIZ / "gifs"
CARPETA_GIFS_VIEJA = RAIZ / "stickers"          # carpeta anterior: se sigue leyendo
CARPETA_PERSONAJES = RAIZ / "personajes"
CARPETA_VIDEOS = RAIZ / "videos"                 # tus videos para que Luna los edite
CARPETA_SONIDOS = RAIZ / "sonidos"               # tus efectos de sonido (risas, "bruh", explosiones...)
CARPETA_MINIVIDEOS = RAIZ / "minivideos"         # clips graciosos cortos (memes en video) que salen en un recuadro
EXT_VIDEO = (".mp4", ".mov", ".webm", ".mkv", ".avi", ".gif")
EXT_VIDEO_EDITAR = (".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v")
EXT_SONIDO = (".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac")

EXT_IMAGEN = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
EXT_GIF = (".gif", ".webp", ".apng", ".png")

# palabras que no sirven para buscar un archivo por su nombre
_STOP = {"usa", "usar", "usame", "use", "pon", "pone", "ponle", "ponla", "ponlo", "poner", "agarra",
         "agarrame", "toma", "coge", "mete", "metele", "con", "la", "el", "los", "las", "una", "un",
         "unos", "unas", "de", "del", "mi", "mis", "tu", "en", "al", "a", "y", "que", "por", "favor",
         "imagen", "imagenes", "foto", "fotos", "gif", "gifs", "sticker", "stickers", "carpeta",
         "archivo", "ese", "esa", "este", "esta", "quiero", "dame", "luna", "video", "fondo", "lo", "le",
         "sin", "quita", "quitale", "quitar", "recorta", "recortala", "transparente", "totalmente",
         "edita", "editame", "editar", "editalo", "mp4", "mov", "mkv", "webm", "avi", "m4v"}


def _n(x) -> str:
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", " ", x)


def asegurar_carpetas():
    for c in (CARPETA_IMAGENES, CARPETA_GIFS, CARPETA_PERSONAJES, CARPETA_VIDEOS, CARPETA_SONIDOS, CARPETA_MINIVIDEOS):
        c.mkdir(parents=True, exist_ok=True)


def carpeta(tipo: str) -> Path:
    return {"imagenes": CARPETA_IMAGENES, "personajes": CARPETA_PERSONAJES, "videos": CARPETA_VIDEOS,
            "sonidos": CARPETA_SONIDOS, "minivideos": CARPETA_MINIVIDEOS}.get(tipo, CARPETA_GIFS)


def listar(tipo: str) -> list:
    """Rutas de los archivos de la carpeta ('imagenes' o 'gifs'), ordenadas por nombre."""
    asegurar_carpetas()
    if tipo == "imagenes":
        carpetas, ext = [CARPETA_IMAGENES], EXT_IMAGEN
    elif tipo == "personajes":
        carpetas, ext = [CARPETA_PERSONAJES], EXT_VIDEO
    elif tipo == "videos":
        carpetas, ext = [CARPETA_VIDEOS], EXT_VIDEO_EDITAR
    elif tipo == "sonidos":
        carpetas, ext = [CARPETA_SONIDOS], EXT_SONIDO
    elif tipo == "minivideos":
        carpetas, ext = [CARPETA_MINIVIDEOS], EXT_VIDEO
    else:
        carpetas, ext = [CARPETA_GIFS, CARPETA_GIFS_VIEJA], EXT_GIF
    out = []
    for c in carpetas:
        if c.exists():
            out += [str(p) for p in sorted(c.rglob("*")) if p.is_file() and p.suffix.lower() in ext]
    return out


def consulta_limpia(texto: str) -> list:
    return [t for t in _n(texto).split() if t not in _STOP and not t.isdigit() and len(t) > 1]


def buscar(tipo: str, texto: str, maximo: int = 4, minimo: float = 0.99) -> list:
    """Archivos cuyo NOMBRE contiene lo que pediste. [] si no hay una coincidencia clara.
    minimo: fracción de las palabras pedidas que deben aparecer en el nombre (0.99 = todas)."""
    toks = consulta_limpia(texto)
    if not toks:
        return []
    puntuados = []
    for r in listar(tipo):
        nombre = _n(Path(r).stem)
        hits = sum(1 for t in toks if t in nombre)
        if hits:
            puntuados.append((hits / len(toks), r))
    if not puntuados:
        return []
    puntuados.sort(key=lambda sr: (-sr[0], sr[1]))
    mejor = puntuados[0][0]
    if mejor < minimo:                  # (por defecto) todas las palabras tienen que aparecer en el nombre
        return []
    return [r for s, r in puntuados if s >= mejor - 1e-9][:maximo]


def buscar_banner():
    """La primera imagen de tu carpeta imagenes/ con «banner» en el nombre (o None)."""
    for r in listar("imagenes"):
        if "banner" in _n(Path(r).stem):
            return r
    return None


def azar(tipo: str, n: int = 3, semilla=None) -> list:
    rutas = listar(tipo)
    if tipo == "imagenes":                       # el banner no cuenta como imagen para poner en las tarjetas
        rutas = [r for r in rutas if "banner" not in _n(Path(r).stem)]
    random.Random(semilla).shuffle(rutas)
    return rutas[: max(0, int(n))]


def cantidad_pedida(texto: str, defecto: int = 3) -> int:
    """'agarra 4 imágenes' -> 4; 'dos fotos' -> 2."""
    x = _n(texto)
    m = re.search(r"\b(\d{1,2})\b", x)
    if m:
        return max(1, min(8, int(m.group(1))))
    for palabra, v in (("un", 1), ("una", 1), ("dos", 2), ("tres", 3), ("cuatro", 4), ("cinco", 5)):
        if re.search(rf"\b{palabra}\b", x):
            return v
    return defecto


try:                                 # las carpetas existen desde que abres la app
    asegurar_carpetas()
except OSError:
    pass