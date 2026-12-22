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
