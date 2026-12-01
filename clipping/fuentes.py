"""
Entrada de video: links (YouTube, Twitch, Kick, TikTok y todo lo que yt-dlp soporte) o archivos.

    pip install -U yt-dlp        (actualízalo seguido: las plataformas cambian)

- descargar(url)      -> baja el video (si es un directo en vivo avisa: usa BufferVivo)
- url_directa(url)    -> enlace de streaming del directo, para grabarlo con ffmpeg
"""
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

from . import CARPETA_TRABAJO, LOG

EXT_VIDEO = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".ts")


class EnVivo(RuntimeError):
    """El link es un directo que sigue en vivo."""


class SinYtDlp(RuntimeError):
    pass


def es_link(texto: str) -> bool:
    return bool(re.match(r"^https?://", (texto or "").strip(), re.I))


def _yt():
    try:
        import yt_dlp
        return yt_dlp
    except Exception as e:  # noqa: BLE001
        raise SinYtDlp("Falta yt-dlp. Instálalo con:  pip install -U yt-dlp") from e


def plataforma(url: str) -> str:
    u = url.lower()
    for k, n in (("youtu", "YouTube"), ("twitch", "Twitch"), ("kick.com", "Kick"),
                 ("tiktok", "TikTok"), ("instagram", "Instagram"), ("facebook", "Facebook"),
                 ("x.com", "X"), ("twitter", "X")):
        if k in u:
            return n
    return "Web"


def actualizar_ytdlp() -> bool:
    """pip install -U yt-dlp (las plataformas cambian y yt-dlp se arregla casi a diario)."""
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
                           capture_output=True, text=True, timeout=600)
        LOG.info("actualizar yt-dlp -> %s", r.returncode)
        return r.returncode == 0
    except Exception as e:  # noqa: BLE001
        LOG.error("no pude actualizar yt-dlp: %s", e)
        return False


def _descargar_cli(url, carpeta):
    """Descarga con yt-dlp en un proceso NUEVO (así usa la versión recién actualizada)."""
    r = subprocess.run([sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist",
                        "-f", "bv*[height<=1080]+ba/b[height<=1080]/b", "--merge-output-format", "mp4",
                        "--write-subs", "--sub-langs", "live_chat",
                        "-o", str(carpeta / "video.%(ext)s"), url],
                       capture_output=True, text=True, timeout=7200)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "yt-dlp falló")[-400:])


def info(url: str) -> dict:
    yt = _yt()
    with yt.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as y:
        return y.extract_info(url, download=False)


def url_directa(url: str) -> tuple[str, str]:
    """(url_de_streaming, titulo) de un directo (o de cualquier video)."""
    yt = _yt()
    with yt.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True,
                       "format": "best[height<=1080]/best"}) as y:
        d = y.extract_info(url, download=False)
    return d.get("url") or d["formats"][-1]["url"], d.get("title", "directo")


def descargar(url: str, progreso=None) -> dict:
    """
    {"ruta": mp4, "titulo": str, "chat": ruta_json_o_None, "plataforma": str, "duracion": seg}
    Lanza EnVivo si el link es un directo activo.
    """
    def avisar(m):
        if progreso:
            try:
                progreso(m)
            except Exception:  # noqa: BLE001
                pass

    yt = _yt()
    avisar("Leyendo el link…")
    d = info(url)
    if d.get("is_live"):
        raise EnVivo(d.get("title", "directo"))
    clave = hashlib.sha1(url.encode()).hexdigest()[:12]
    carpeta = CARPETA_TRABAJO / clave
    carpeta.mkdir(parents=True, exist_ok=True)
    existente = [p for p in carpeta.glob("video.*") if p.suffix.lower() in EXT_VIDEO]
    if not existente:
        def gancho(h):
            if h.get("status") == "downloading" and h.get("total_bytes"):
                avisar(f"Descargando… {int(100 * h['downloaded_bytes'] / h['total_bytes'])}%")
        opts = {"quiet": True, "no_warnings": True, "outtmpl": str(carpeta / "video.%(ext)s"),
                "format": "bv*[height<=1080]+ba/b[height<=1080]/b", "merge_output_format": "mp4",
                "progress_hooks": [gancho], "writesubtitles": True,
                "subtitleslangs": ["live_chat"], "noplaylist": True}
        try:
            with yt.YoutubeDL(opts) as y:
                y.download([url])
        except Exception as e:  # noqa: BLE001
            LOG.error("descarga falló (%s): %s", url, e)
            avisar("La descarga falló. Actualizando yt-dlp y reintentando…")
            if actualizar_ytdlp():
                _descargar_cli(url, carpeta)
            else:
                raise
        existente = [p for p in carpeta.glob("video.*") if p.suffix.lower() in EXT_VIDEO]
    if not existente:
        raise RuntimeError("No se pudo descargar ese link.")
    chat = next(iter(carpeta.glob("*.live_chat.json")), None)
    return {"ruta": str(existente[0]), "titulo": d.get("title", "video"),
            "chat": str(chat) if chat else None, "plataforma": plataforma(url),
            "duracion": float(d.get("duration") or 0)}


def desde_archivo(ruta: str) -> dict:
    ruta = str(Path(ruta))
    if not os.path.exists(ruta):
        raise FileNotFoundError(ruta)
    posible = Path(ruta).with_suffix("").with_suffix(".live_chat.json")
    return {"ruta": ruta, "titulo": Path(ruta).stem, "chat": str(posible) if posible.exists() else None,
            "plataforma": "Archivo", "duracion": 0.0}
