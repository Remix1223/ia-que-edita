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

Cuando PIDES una canción por su nombre («ponle Gold de Spandau Ballet»), además de `musica/` Luna la busca en tu
carpeta de Descargas y en Música de Windows (y en las carpetas que pongas en LUNA_CARPETAS_MUSICA, separadas por ;).
Aguanta nombres raros: «spandau_ballet-gold(1).mp3», «Gold (Remastered 2003) [Official Audio].mp3».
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
# en tu PC también sirve la canción bajada como video («Spandau Ballet - Gold (Official Video).mp4»): uso su audio
EXT_VIDEO_CANCION = (".mp4", ".webm", ".mkv", ".mov")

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


# lo que suelen traer los nombres de archivo y no es parte de la canción
RUIDO = {"official", "oficial", "video", "videoclip", "audio", "lyrics", "lyric", "letra", "letras", "remaster",
         "remastered", "remasterizado", "version", "hd", "hq", "4k", "1080p", "720p", "mp3", "full", "ft", "feat",
         "featuring", "con", "music", "musica", "visualizer", "explicit", "clean", "radio", "edit", "original",
         "copia", "copy", "y2mate", "com", "www", "download", "descarga"}


def carpetas_pc():
    """Descargas y Música de tu PC (Windows en español o en inglés) + las que pongas en LUNA_CARPETAS_MUSICA."""
    casa = Path.home()
    cand = _carpetas_windows()
    for base in (casa, casa / "OneDrive"):
        for nombre in ("Downloads", "Descargas", "Music", "Música", "Musica", "Desktop", "Escritorio",
                       "Documents", "Documentos"):
            cand.append(base / nombre)
    cand.append(Path(__file__).resolve().parent.parent)        # la carpeta de Luna (donde está main.py)
    for extra in (os.getenv("LUNA_CARPETAS_MUSICA") or "").split(";"):
        if extra.strip():
            cand.append(Path(extra.strip()).expanduser())
    vistas, out = set(), []
    for c in cand:
        try:
            r = c.resolve()
            if c.is_dir() and r not in vistas:
                vistas.add(r)
                out.append(c)
        except OSError:
            pass
    return out


def _carpetas_windows():
    """Las carpetas REALES de Descargas, Música y Escritorio según Windows (aunque las hayas movido a otro disco
    o a OneDrive)."""
    out = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            for valor in ("{374DE290-123F-4565-9164-39C4925E467B}", "My Music", "Desktop", "Personal"):
                try:
                    v, _t = winreg.QueryValueEx(k, valor)
                    out.append(Path(os.path.expandvars(v)))
                except OSError:
                    pass
    except Exception:  # noqa: BLE001  (no es Windows)
        pass
    return out


def parecidos(consulta: str, n=3) -> list:
    """Los archivos de tu PC cuyo nombre se parece un poco a lo que pediste (para sugerírtelos)."""
    toks = consulta_limpia(consulta).split()
    if not toks:
        return []
    cand = [(_puntaje(toks, f.stem), f) for f in _archivos_pc()] + \
           [(_puntaje(toks, Path(p["ruta"]).stem), Path(p["ruta"])) for p in listar_local()]
    cand = sorted((c for c in cand if c[0] > 0), key=lambda c: -c[0])
    return [f.name for _s, f in cand[:n]]


def donde_busco() -> str:
    """Texto con las carpetas donde busco canciones (para decírtelo si no la encuentro)."""
    return ", ".join(str(c) for c in carpetas_pc()) or "(ninguna)"


def _archivos_pc(max_archivos=6000, profundidad=3):
    """Audios de Descargas/Música (sin entrar demasiado hondo, para que sea rápido)."""
    out = []
    for raiz in carpetas_pc():
        pila = [(raiz, 0)]
        while pila and len(out) < max_archivos:
            d, nivel = pila.pop()
            try:
                for e in os.scandir(d):
                    nombre = e.name.lower()
                    if e.is_file() and nombre.endswith(EXTENSIONES + EXT_VIDEO_CANCION):
                        try:
                            tam = e.stat().st_size
                            if tam >= 150_000 and (nombre.endswith(EXTENSIONES) or tam <= 300_000_000):
                                out.append(Path(e.path))         # sin notas de voz ni películas enteras
                        except OSError:
                            pass
                    elif e.is_dir() and nivel < profundidad and not e.name.startswith("."):
                        pila.append((e.path, nivel + 1))
            except OSError:
                pass
    return out


def _tokens_nombre(nombre):
    t = re.sub(r"\(\d+\)|\[\d+\]", " ", str(nombre))               # «(1)», «[2]» de las copias
    return [w for w in _n(t).split() if w not in RUIDO and not w.isdigit()]


def _puntaje(toks, nombre):
    """0..1: qué tanto se parece el nombre del archivo a lo que pediste."""
    nt = _tokens_nombre(nombre)
    if not nt:
        return 0.0
    junto = " ".join(nt)
    hits = sum(1.0 if t in nt else 0.9 for t in toks          # palabra exacta gana a «gold» -> «golden»
               if t in nt or any(w.startswith(t) and len(t) >= 3 for w in nt) or (len(t) >= 4 and t in junto))
    s = hits / len(toks)
    # «Gold.mp3» cuando pediste «gold de spandau ballet»: todo el nombre está en lo que pediste
    if s < 0.5 and all(w in toks for w in nt) and sum(len(w) for w in nt) >= 3:
        s = 0.55
    return s


def _titulo_de(consulta: str) -> list:
    """Palabras del TÍTULO si pediste «canción de artista» o «artista - canción»; [] si no se sabe."""
    c = str(consulta or "")
    if " - " in c:
        t = c.split(" - ", 1)[1]
    else:
        m = re.split(r"\s+(?:de|by)\s+", c, maxsplit=1, flags=re.I)
        if len(m) < 2:
            return []
        t = m[0]
    return consulta_limpia(t).split()


def buscar_local(consulta: str, max_res=12, en_pc=True):
    """Pistas que coinciden con lo pedido: primero tu carpeta musica/, después Descargas y Música de tu PC.
    Sin consulta: las de tu carpeta musica/, al azar (las de Descargas nunca se eligen al azar)."""
    pistas = listar_local()
    toks = consulta_limpia(consulta).split()
    if not toks:
        random.shuffle(pistas)
        return pistas[:max_res]
    puntuadas = []
    for p in pistas:
        sc = _puntaje(toks, Path(p["ruta"]).stem)
        if sc:
            puntuadas.append((sc + 0.01, p))                # a igual parecido gana tu carpeta musica/
    if en_pc and not any(sc >= 0.99 for sc, _ in puntuadas):
        for f in _archivos_pc():
            sc = _puntaje(toks, f.stem)
            if sc:
                puntuadas.append((sc, {"titulo": f.stem, "artista": "", "fuente": "pc", "ruta": str(f),
                                       "licencia": "", "uso_comercial": None}))
    tit = _titulo_de(consulta)
    if tit:                       # «True de Spandau Ballet»: no vale otra canción del mismo artista
        puntuadas = [(sc, p) for sc, p in puntuadas if _puntaje(tit, Path(p["ruta"]).stem) > 0]
    if not puntuadas:
        return []
    puntuadas.sort(key=lambda sp: -sp[0])
    mejor = puntuadas[0][0]
    if mejor < 0.5:
        return []
    return [p for s, p in puntuadas if s >= mejor - 0.02][:max_res]


def coincide(consulta: str, titulo: str, artista: str = "") -> bool:
    """¿Ese resultado (de Jamendo, por ejemplo) ES la canción que pediste? Evita traer otra que se llama parecido."""
    toks = consulta_limpia(consulta).split()
    if not toks:
        return True
    return _puntaje(toks, f"{titulo} {artista}") >= 0.6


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


# ----------------------------------------------------------------------------
# Música PARECIDA a una canción (sin usar la canción): estilo -> música libre o generada
# ----------------------------------------------------------------------------

PROMPT_ESTILO = """Te nombran una canción. NO la uses: describe su estilo para buscar MÚSICA LIBRE parecida.
Responde SOLO JSON: {"tags": ["3 a 5 etiquetas de género/estilo en inglés, en minúsculas, como las de Jamendo:
ej. 80s, synthpop, newwave, pop, rock, ballad, epic, saxophone, reggaeton, latin, hiphop, trap, lofi, electronic"],
 "generador": "ochentas|electro|phonk|trap|lofi|dembow|bachata (el ritmo generado que más se le parezca)",
 "bpm": número aproximado, "voz": true o false,
 "descripcion": "frase corta en español del estilo, ej. «pop de los 80 épico con saxo»"}"""

# sin IA: unas pistas por palabras sueltas (lo demás lo decide el DJ)
_ESTILO_SIN_IA = [
    (("80", "ochenta", "spandau", "synth", "new wave", "duran", "a-ha", "tears for fears", "toto", "europe",
      "bon jovi", "queen", "michael jackson", "madonna", "phil collins", "eurythmics", "depeche", "survivor"),
     {"tags": ["80s", "synthpop", "pop"], "generador": "ochentas", "bpm": 74, "descripcion": "pop de los 80"}),
    (("phonk", "drift", "brazilian"), {"tags": ["phonk", "electronic"], "generador": "phonk", "bpm": 140,
                                        "descripcion": "phonk"}),
    (("lofi", "lo-fi", "chill"), {"tags": ["lofi", "chillout"], "generador": "lofi", "bpm": 82,
                                  "descripcion": "lofi tranquilo"}),
    (("reggaeton", "bad bunny", "daddy yankee", "feid", "myke towers", "dembow", "karol g"),
     {"tags": ["reggaeton", "latin"], "generador": "dembow", "bpm": 95, "descripcion": "reguetón"}),
    (("bachata", "romeo santos", "aventura"), {"tags": ["bachata", "latin"], "generador": "bachata", "bpm": 128,
                                               "descripcion": "bachata"}),
    (("trap", "travis scott", "drake"), {"tags": ["trap", "hiphop"], "generador": "trap", "bpm": 140,
                                         "descripcion": "trap"}),
]


def estilo_parecido(cancion: str, llm_json=None) -> dict:
    """«Gold de Spandau Ballet» -> {"tags": [...], "generador": "ochentas", "bpm": 74, "descripcion": "..."}.
    Con IA lo deduce de la canción; sin IA, por palabras clave; si no sabe, {} (decide el DJ)."""
    if llm_json is not None:
        try:
            d = llm_json(PROMPT_ESTILO, cancion, 300) or {}
            if isinstance(d, dict) and d.get("tags"):
                d["tags"] = [_n(t).replace(" ", "") for t in d["tags"] if str(t).strip()][:5]
                return d
        except Exception:  # noqa: BLE001
            pass
    x = _n(cancion)
    for claves, estilo in _ESTILO_SIN_IA:
        if any(k in x for k in claves):
            return dict(estilo)
    return {}


def buscar_parecida_jamendo(estilo: dict, n=6) -> list:
    """Música libre de Jamendo con esas etiquetas (de la más a la menos parecida)."""
    cid = os.getenv("JAMENDO_CLIENT_ID")
    tags = [t for t in (estilo or {}).get("tags", []) if t]
    if not cid or not tags:
        return []
    base = {"client_id": cid, "format": "json", "limit": 30, "audioformat": "mp32", "order": "popularity_total"}
    if estilo.get("voz") is False:
        base["vocalinstrumental"] = "instrumental"
    res = []
    for extra in ({"tags": "+".join(tags[:2])}, {"fuzzytags": "+".join(tags)}, {"tags": tags[0]}):
        try:
            r = requests.get("https://api.jamendo.com/v3.0/tracks/", params={**base, **extra}, timeout=20)
            r.raise_for_status()
            res = r.json().get("results") or []
        except Exception:  # noqa: BLE001
            res = []
        if res:
            break
    pistas = []
    for d in res[:15]:
        if d.get("audio"):
            lic, comercial = _licencia(d.get("license_ccurl", ""))
            pistas.append({"titulo": d.get("name", "Sin título"), "artista": d.get("artist_name", ""),
                           "fuente": "jamendo", "url": d["audio"], "licencia": lic, "uso_comercial": comercial})
    random.shuffle(pistas)
    return pistas[:n]


MODOS_AUDIO = {
    # «slowed + reverb»: más lenta y más grave, con eco de sala
    "slowed": "asetrate=44100*0.82,aresample=44100,aecho=0.8:0.82:70|140|230:0.32|0.22|0.14,lowpass=f=11000",
    # «sped up» / nightcore: más rápida y aguda
    "spedup": "asetrate=44100*1.22,aresample=44100",
    # solo eco, misma velocidad
    "reverb": "aecho=0.8:0.85:60|130|210:0.35|0.24|0.15",
}


def modo_de_texto(texto: str):
    """¿Pediste la música modificada? -> "slowed" | "spedup" | "reverb" | None"""
    x = _n(texto)
    if re.search(r"\bslow(ed)?\b|\blenta\b|\bralentizad|\bmas lent|\bcamara lenta", x):
        return "slowed"
    if re.search(r"\bsped ?up\b|\bspeed ?up\b|\bnightcore\b|\bacelerad|\bmas rapid", x):
        return "spedup"
    if re.search(r"\breverb\b|\beco\b", x):
        return "reverb"
    return None


def modificar(ruta: str, modo: str) -> str:
    """La pista en versión slowed / sped up / reverb (archivo nuevo; el original no se toca)."""
    filtro = MODOS_AUDIO.get(modo)
    if not filtro or not ruta:
        return ruta
    import hashlib
    import subprocess
    import tempfile
    destino = Path(tempfile.gettempdir()) / "luna_amv" / (
        hashlib.sha1(f"{ruta}|{modo}".encode()).hexdigest()[:12] + f"_{modo}.m4a")
    destino.parent.mkdir(parents=True, exist_ok=True)
    if not destino.exists():
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ruta), "-vn", "-af",
                            "aresample=44100," + filtro, "-c:a", "aac", "-b:a", "192k", str(destino)],
                           capture_output=True)
        if r.returncode != 0 or not destino.exists():
            return ruta
    return str(destino)


def parecida(cancion: str, largo=60.0, llm_json=None, semilla=0, modo=None) -> tuple:
    """Música PARECIDA a `cancion` sin usar la canción. -> (ruta | None, descripción).
    1) música libre de Jamendo con su estilo  2) un ritmo generado del mismo estilo  3) None (decide el DJ)."""
    estilo = estilo_parecido(cancion, llm_json)
    if not estilo:
        return None, ""
    desc_estilo = estilo.get("descripcion") or ", ".join(estilo.get("tags", []))
    ruta, desc = None, ""
    for p in buscar_parecida_jamendo(estilo):
        try:
            import hashlib
            import tempfile
            from tools.modo_amv import _descargar
            ruta = _descargar(p["url"], Path(tempfile.gettempdir()) / "luna_amv" /
                              (hashlib.sha1(p["url"].encode()).hexdigest()[:12] + ".mp3"))
            desc = f"«{p['titulo']}» de {p['artista']} (música libre de Jamendo, {p['licencia']}, estilo {desc_estilo})"
            break
        except Exception:  # noqa: BLE001
            continue
    if not ruta:
        gen = estilo.get("generador")
        try:
            from tools import ritmos
            if gen in ritmos.GENERADORES:
                bpm = estilo.get("bpm")
                try:
                    lo, hi = {"ochentas": (66, 84), "lofi": (70, 92)}.get(gen, (90, 160))
                    bpm = int(float(bpm)) if bpm else None
                    while bpm and bpm > hi:               # 148 BPM de los 80 = 74 a medio tiempo
                        bpm //= 2
                    bpm = bpm if bpm and lo <= bpm <= hi else None
                except (TypeError, ValueError):
                    bpm = None
                ruta = ritmos.generar(gen, max(60.0, float(largo)) + 10, bpm=bpm, semilla=semilla)
                desc = f"un ritmo {desc_estilo} que hice yo (sin derechos de autor)"
        except Exception:  # noqa: BLE001
            ruta = None
    if ruta and modo:
        ruta2 = modificar(ruta, modo)
        if ruta2 != ruta:
            ruta, desc = ruta2, desc + {"slowed": ", en versión slowed + reverb", "spedup": ", en versión sped up",
                                        "reverb": ", con reverb"}[modo]
    return ruta, desc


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