"""
Música para el reproductor de Luna.

Dos fuentes, las dos legales:
  1) TU CARPETA `musica/` (junto a main.py): pon ahí tus mp3, wav, m4a, ogg, flac... y pídele a Luna
     "ponme <nombre de la canción o del artista>". Busca por el nombre del archivo.
  2) INTERNET con música libre de Jamendo (licencias Creative Commons), para pedirle géneros o
     estilos ("ponme lofi", "ponme salsa"). Necesita una clave gratis en tu .env:
         JAMENDO_CLIENT_ID=tu_clave      (developers.jamendo.com → crear una app)
     Ojo con las licencias: casi toda es para ESCUCHAR; para usarla en videos de venta revisa que
     la licencia permita uso comercial (Luna te avisa cuál es).

  3) YOUTUBE (cuando la canción no está en tu carpeta ni en Jamendo): Luna te la ABRE en YouTube, en su
     reproductor oficial, en tu navegador. Con una clave gratis de YouTube Data API en tu .env abre la
     canción exacta; sin clave, abre la búsqueda y tú tocas el primer resultado:
         YOUTUBE_API_KEY=tu_clave        (console.cloud.google.com → YouTube Data API v3)

No descarga música de YouTube ni de Spotify (va contra sus condiciones de uso y los derechos de autor).
Para que una canción suene DENTRO de la app (con la música que baja cuando Luna habla), ponla en `musica/`.
"""
import os
import random
import re
import unicodedata
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv()

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_MUSICA = RAIZ / "musica"
EXTENSIONES = (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".wma", ".opus")

# palabras que no sirven para buscar
STOP = {"la", "el", "los", "las", "de", "del", "una", "un", "unos", "unas", "algo", "musica", "cancion",
        "canciones", "tema", "temas", "pon", "ponme", "poner", "reproduce", "reproducir", "por", "favor",
        "que", "quiero", "escuchar", "oir", "luna", "tu", "mi", "me", "dame", "y", "en", "a", "con",
        "toca", "tocame", "suena", "para", "al", "lo", "le", "papacito", "remi", "ahora", "otra"}


class SinClaveMusica(RuntimeError):
    pass


def _n(x) -> str:
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", " ", x)


_VERBOS = re.compile(r"^(reproduc\w*|pon|pone|ponme|poner\w*|ponla|ponlo|toca\w*|escuch\w*|suen\w*|sona\w*|"
                     r"dame|damela|dime|quisiera|quiero|puedes|podrias|porfa|porfavor|favor|cualquier\w*|"
                     r"alguna|alguno|algunas|algunos|buena|buenas|bonita|bonito|cancioncita|musiquita|"
                     r"ahora|ya|mismo|ahi|aqui|esa|este|esta|ese|eso)$")


def consulta_limpia(texto: str) -> str:
    """Lo que realmente pidió el usuario, sin 'ponme', 'reproduceme', 'música de', etc."""
    return " ".join(t for t in _n(texto).split() if t not in STOP and not _VERBOS.match(t))


def listar_local():
    CARPETA_MUSICA.mkdir(parents=True, exist_ok=True)
    pistas = []
    for p in sorted(CARPETA_MUSICA.rglob("*")):
        if p.is_file() and p.suffix.lower() in EXTENSIONES:
            pistas.append({"titulo": p.stem, "artista": "", "fuente": "local", "ruta": str(p),
                           "licencia": "", "uso_comercial": None})
    return pistas


def buscar_local(consulta: str, max_res=12):
    """Pistas de tu carpeta que coinciden con lo pedido (sin consulta: todas, al azar)."""
    pistas = listar_local()
    if not pistas:
        return []
    toks = consulta_limpia(consulta).split()
    if not toks:
        random.shuffle(pistas)
        return pistas[:max_res]
    puntuadas = []
    for p in pistas:
        nombre = _n(Path(p["ruta"]).stem)
        hits = sum(1 for t in toks if t in nombre)
        if hits:
            puntuadas.append((hits / len(toks), p))
    if not puntuadas:
        return []
    puntuadas.sort(key=lambda sp: -sp[0])
    mejor = puntuadas[0][0]
    if mejor < 0.5:
        return []
    return [p for s, p in puntuadas if s >= mejor - 1e-9][:max_res]


def _licencia(url: str):
    """('CC BY-NC-SA', uso_comercial?) a partir del enlace de la licencia."""
    m = re.search(r"/licenses/([a-z\-]+)/", url or "")
    if not m:
        return "licencia no indicada", None
    codigo = m.group(1)
    return "CC " + codigo.upper(), "nc" not in codigo.split("-")


def buscar_jamendo(consulta: str, n=6):
    cid = os.getenv("JAMENDO_CLIENT_ID")
    if not cid:
        raise SinClaveMusica("Falta JAMENDO_CLIENT_ID en tu .env")
    base = {"client_id": cid, "format": "json", "limit": 25, "audioformat": "mp32"}

    def pedir(extra):
        r = requests.get("https://api.jamendo.com/v3.0/tracks/", params={**base, **extra}, timeout=20)
        r.raise_for_status()
        datos = r.json()
        if (datos.get("headers") or {}).get("status") == "failed":
            raise RuntimeError((datos.get("headers") or {}).get("error_message", "Jamendo falló"))
        return datos.get("results") or []

    q = consulta_limpia(consulta)
    if q:
        res = pedir({"search": q}) or pedir({"tags": "+".join(q.split()), "order": "popularity_total"})
    else:
        res = pedir({"order": "popularity_week"})
    random.shuffle(res)
    pistas = []
    for d in res:
        url = d.get("audio")
        if not url:
            continue
        lic, comercial = _licencia(d.get("license_ccurl", ""))
        pistas.append({"titulo": d.get("name", "Sin título"), "artista": d.get("artist_name", ""),
                       "fuente": "jamendo", "url": url, "licencia": lic, "uso_comercial": comercial})
        if len(pistas) >= n:
            break
    return pistas


def resolver(consulta: str):
    """
    Devuelve (pistas, aviso). Primero tu carpeta; si no hay coincidencia y tienes clave de Jamendo,
    busca música libre en internet.
    """
    locales = buscar_local(consulta)
    if locales:
        return locales, ""
    if os.getenv("JAMENDO_CLIENT_ID"):
        try:
            pistas = buscar_jamendo(consulta)
        except Exception as e:  # noqa: BLE001
            return [], f"No pude buscar en internet ahora ({e.__class__.__name__})."
        return (pistas, "") if pistas else ([], "No encontré nada con eso, ni en tu carpeta ni en Jamendo.")
    n = len(listar_local())
    if n == 0:
        return [], (f"Todavía no tienes música en tu carpeta: {CARPETA_MUSICA}\n"
                    "Pon ahí tus canciones (mp3, wav, m4a…) y pídeme «ponme música». "
                    "Para buscar estilos en internet agrega JAMENDO_CLIENT_ID a tu .env.")
    return [], (f"No encontré «{consulta_limpia(consulta)}» en tu carpeta de música. "
                "Dime «ponme música» y pongo algo al azar, o agrega JAMENDO_CLIENT_ID para buscar en internet.")


# ----------------------------------------------------------------------------
# YouTube (se abre en el navegador, con su reproductor oficial)
# ----------------------------------------------------------------------------

def url_busqueda_youtube(consulta: str) -> str:
    from urllib.parse import quote_plus
    return "https://www.youtube.com/results?search_query=" + quote_plus(consulta.strip() or "música")


def buscar_youtube(consulta: str):
    """
    (url, titulo, canal). Con YOUTUBE_API_KEY devuelve la canción exacta (autoplay); sin clave, o si
    falla, devuelve la página de búsqueda de YouTube (titulo y canal vacíos).
    """
    texto = (consulta or "").strip()
    clave = os.getenv("YOUTUBE_API_KEY")
    if clave and texto:
        try:
            r = requests.get("https://www.googleapis.com/youtube/v3/search", timeout=15,
                             params={"part": "snippet", "type": "video", "maxResults": 1, "q": texto,
                                     "videoCategoryId": "10", "key": clave})
            r.raise_for_status()
            items = r.json().get("items") or []
            if items:
                vid = items[0]["id"]["videoId"]
                sn = items[0].get("snippet", {})
                return (f"https://www.youtube.com/watch?v={vid}&autoplay=1",
                        sn.get("title", ""), sn.get("channelTitle", ""))
        except Exception:  # noqa: BLE001
            pass
    return url_busqueda_youtube(texto), "", ""