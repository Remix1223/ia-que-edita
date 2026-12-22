"""
MÚSICA DESDE UN LINK DE YOUTUBE: baja SOLO el audio de ESE video (nunca la playlist) a musica/.

    from tools import musica_youtube as MY
    url = MY.buscar_link("hazlo con esta https://www.youtube.com/watch?v=40tAl1zM5JM&list=RD…&start_radio=1")
    ruta = MY.bajar_audio(url)            # musica/<título> [40tAl1zM5JM].mp3   (si ya estaba, no se vuelve a bajar)

Usa el mismo yt-dlp que clipping/ (con sus intentos por cliente, Deno y cookies del navegador).
"""
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CARPETA = RAIZ / "musica"
ID = r"[A-Za-z0-9_-]{11}"
PATRONES = (rf"(?:youtube\.com|music\.youtube\.com)/watch\?(?:[^\s#]*&)?v=({ID})",
            rf"youtu\.be/({ID})", rf"youtube\.com/(?:shorts|embed|live)/({ID})")


def buscar_link(texto):
    """-> URL limpia de UN video (sin &list=, &start_radio=, &t=…) o None."""
    for p in PATRONES:
        m = re.search(p, texto or "")
        if m:
            return f"https://www.youtube.com/watch?v={m.group(1)}"
    return None


def _id(url):
    m = re.search(rf"v=({ID})", url)
    return m.group(1) if m else None


def ya_bajada(url):
    vid = _id(url)
    if not vid or not CARPETA.is_dir():
        return None
    return next((p for p in CARPETA.glob(f"*[[]{vid}[]].mp3")), None)


def bajar_audio(url, progreso=None, timeout=900):
    """-> Path del mp3 en musica/. Lanza RuntimeError con un mensaje claro si no se pudo."""
    url = buscar_link(url) or url
    hecho = ya_bajada(url)
    if hecho:
        return hecho
    from clipping import descargas as D
    CARPETA.mkdir(parents=True, exist_ok=True)
    if progreso:
        progreso("Bajando el audio de YouTube…")
    errores = []
    for cliente, nav in D._intentos(url):
        args = [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist", "--no-color",
                "-f", "bestaudio[ext=m4a]/bestaudio/best", "-x", "--audio-format", "mp3", "--audio-quality", "2",
                "--remote-components", "ejs:github", "--restrict-filenames", "--no-overwrites",
                "-o", str(CARPETA / "%(title).60s [%(id)s].%(ext)s")]
        if D.deno():
            args += ["--js-runtimes", f"deno:{D.deno()}"]
        if D.ffmpeg_bueno():
            args += ["--ffmpeg-location", D.ffmpeg_bueno()]
        if cliente:
            args += ["--extractor-args", "youtube:player_client=" + ",".join(cliente)]
        if nav:
            args += ["--cookies-from-browser", nav]
        try:
            r = subprocess.run(args + [url], capture_output=True, text=True, encoding="utf-8", errors="ignore",
                               timeout=timeout)
        except subprocess.TimeoutExpired:
            errores.append("la descarga tardó demasiado")
            continue
        hecho = ya_bajada(url)
        if r.returncode == 0 and hecho:
            return hecho
        errores.append(D.limpiar_error(r.stderr or "yt-dlp falló"))
        if D._sin_red(errores[-1]):
            break
    raise RuntimeError("no pude bajar el audio de YouTube: " + D.mensaje_error(D._elegir_error(errores)))


# ----------------------------------------------------------------------------- buscar por nombre (sin link)
import difflib  # noqa: E402
import unicodedata  # noqa: E402

# versiones que NO se usan salvo que el usuario las pida (se mira el título)
MALAS = ("cover", "live", "en vivo", "en directo", "concierto", "karaoke", "remix", "slowed", "sped up", "speed up",
         "nightcore", "hour", "hours", "hora", "horas", "loop", "8d", "bass boosted", "reverb", "tutorial",
         "reaction", "reaccion", "instrumental", "acapella", "a cappella", "piano version", "guitar", "mashup",
         "extended", "edit audio", "tiktok version", "letra y traduccion")
VACIAS = {"de", "la", "el", "los", "las", "y", "the", "a", "of", "by", "con", "official", "audio", "song", "cancion"}


def _n(t):
    t = "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", t)


def _tokens(t):
    return [w for w in _n(t).split() if w not in VACIAS and len(w) > 1]


def buscar(consulta, n=5):
    """Busca en YouTube SIN descargar. -> [{"id", "titulo", "canal", "dur", "url"}]. RuntimeError si YouTube falla."""
    from clipping import descargas as D
    yt = D._yt()
    errores = []
    for cliente, nav in D._intentos("https://www.youtube.com/"):
        try:
            o = D._base(cliente, nav)
            o.update(skip_download=True, extract_flat="in_playlist")
            with yt.YoutubeDL(o) as y:
                r = y.extract_info(f"ytsearch{n}:{consulta}", download=False)
            out = []
            for e in r.get("entries") or []:
                if e and e.get("id"):
                    out.append({"id": e["id"], "titulo": e.get("title") or "", "dur": e.get("duration"),
                                "canal": e.get("channel") or e.get("uploader") or "",
                                "url": f"https://www.youtube.com/watch?v={e['id']}"})
            return out
        except Exception as e:  # noqa: BLE001
            errores.append(e)
            if D._sin_red(e):
                break
    raise RuntimeError("YouTube no respondió a la búsqueda: " + D.mensaje_error(D._elegir_error(errores)))


def _cubre(pedido, texto):
    """Qué fracción de las palabras pedidas aparece en el texto (tolera faltas: «spandou» ~ «spandau»)."""
    ps, ws = _tokens(pedido), _n(texto).split()
    if not ps:
        return 0.0
    ok = 0
    for p in ps:
        if p in ws or any(difflib.SequenceMatcher(None, p, w).ratio() >= 0.8 for w in ws if abs(len(w) - len(p)) <= 2):
            ok += 1
    return ok / len(ps)


def puntuar(r, pedido):
    """-> (puntaje, motivo_descarte o None, cobertura)."""
    t, c = _n(r["titulo"]), _n(r["canal"])
    pide = _n(pedido)
    for m in MALAS:
        if re.search(rf"\b{m}\b", t) and not re.search(rf"\b{m}\b", pide):
            return -99, m, 0.0
    d = r.get("dur")
    largas = re.search(r"\b(hora|hour|extended|loop)\b", pide)
    if d and (d > 600 or d < 60) and not largas:
        return -99, "dura " + (f"{d // 60} min" if d > 600 else f"{d} s"), 0.0
    cob = _cubre(pedido, r["titulo"] + " " + r["canal"])
    p = 10 * cob
    if "official audio" in t or "audio oficial" in t:
        p += 3
    elif re.search(r"official (music )?video|video oficial", t):
        p += 2
    if c.endswith(" topic") or "official" in c or "vevo" in c:
        p += 3
    if _cubre(pedido, r["canal"]) > 0:                  # canal del artista
        p += 2
    if "lyrics" in t or "letra" in t:
        p -= 1
    return p, None, cob


def elegir(resultados, pedido):
    """-> {"elegida": r o None, "segura": bool, "opciones": [r...] (2-3 para preguntar), "descartadas": [...]}"""
    puntos = []
    descartadas = []
    for i, r in enumerate(resultados):
        p, malo, cob = puntuar(r, pedido)
        if malo:
            descartadas.append((r["titulo"], malo))
        else:
            puntos.append((p - 0.3 * i, cob, r))          # a igualdad, el que YouTube puso primero
    puntos.sort(key=lambda x: -x[0])
    if not puntos:
        return {"elegida": None, "segura": False, "opciones": [], "descartadas": descartadas}
    mejor_p, cob, mejor = puntos[0]
    segura = cob >= 0.999
    return {"elegida": mejor, "segura": segura, "opciones": [r for _p, _c, r in puntos[:3]],
            "descartadas": descartadas}


def mmss(s):
    s = int(s or 0)
    return f"{s // 60}:{s % 60:02d}"


# ----------------------------------------------------------------------------- recomendar una canción para el video
# (sin IA: según lo que el análisis ya dijo del video)
RECOMENDADAS = [
    # (claves del video, consulta, razón) — en orden: lo más específico primero; la acción es lo general
    (("victoria", "gana", "gano", "campeon", "champion", "winner", "triunfo", "derrota", "knockout", "nocaut"),
     "Spandau Ballet Gold", "es una pelea de victoria"),
    (("triste", "llora", "despedida", "muerte", "muere"), "Hans Zimmer Time Inception", "es emotivo y triste"),
    (("terror", "miedo", "susto", "misterio", "jumpscare"), "Kordhell Murder In My Mind", "tiene tensión y miedo"),
    (("gracioso", "meme", "humor", "chiste"), "Kevin MacLeod Sneaky Snitch", "es de humor"),
    (("calmado", "relax", "paisaje", "viaje"), "Oneheart Snowfall", "es tranquilo"),
]
ACCION = ("Interworld Metamorphosis", "es acción pura")


def recomendar(mapa):
    """-> (consulta, razón) de una canción que encaje con el video (sin IA: con lo que dijo el análisis)."""
    partes = [mapa.get("resumen"), mapa.get("ambiente"), mapa.get("tipo"), mapa.get("titulo")]
    partes += [f"{m.get('tipo')} {m.get('que_pasa')}" for m in mapa.get("momentos") or []]
    x = " " + _n(" ".join(str(p or "") for p in partes)) + " "
    for claves, consulta, razon in RECOMENDADAS:
        if sum(x.count(f" {k}") for k in claves) >= 2:
            return consulta, razon
    return ACCION
