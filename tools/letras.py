"""
Entrada de video: links (YouTube, Twitch, Kick, TikTok y todo lo que yt-dlp soporte) o archivos.

    pip install -U "yt-dlp[default]" deno     (actualízalo seguido; YouTube exige Deno desde 2025)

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


ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\[0;3\dm|\[0m")
FORMATO = "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b"
# Si juntar video + audio falla («Conversion failed!»), se prueba así, en orden:
FORMATOS = (("bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b", "mp4"),
            ("bv*[height<=1080]+ba/b[height<=1080]/b", "mkv"),        # mkv acepta cualquier códec
            ("b[ext=mp4]/b", None))                                      # un solo archivo: no hay que juntar nada

# Formas de pedirle el video a YouTube. Si una falla («Requested format is not available», 403…), se prueba la
# siguiente. Las demás plataformas usan solo la primera.
CLIENTES_YT = (None, ["tv", "web_safari"], ["web_embedded", "mweb"], ["android_vr"], ["ios"])
NAVEGADORES = ("firefox", "edge", "chrome", "brave")


def limpiar_error(e) -> str:
    """El error de yt-dlp sin los códigos de color raros (�[0;31m) y en corto."""
    t = ANSI.sub("", str(e)).replace("ERROR:", "").strip()
    t = re.sub(r"Deprecated Feature:.*?(above|later)\.?", "", t, flags=re.S)   # aviso de Python viejo, no es la falla
    return re.sub(r"\s+", " ", t)[:300]


def deno() -> str | None:
    """Ruta del motor JavaScript Deno (YouTube lo exige desde 2025 para dar los formatos de video)."""
    import shutil
    p = shutil.which("deno")
    if not p:
        try:
            import deno as _d                     # pip install deno  (trae el programa dentro)
            p = _d.find_deno_bin()
        except Exception:  # noqa: BLE001
            p = None
    return p if p and os.path.exists(p) else None


class _Callado:
    """yt-dlp sin llenar la terminal de errores: los intentos fallidos se anotan en clipping.log."""
    def debug(self, m):
        pass

    info = warning = debug

    def error(self, m):
        LOG.info("yt-dlp: %s", limpiar_error(m))


def _sin_red(e) -> bool:
    t = str(e).lower()
    return any(k in t for k in ("unable to connect", "getaddrinfo", "timed out", "network is unreachable",
                                "no address associated", "connection refused"))


def _elegir_error(errores):
    """El error que explica el problema (no el de «no encontré las cookies de tal navegador»)."""
    utiles = [e for e in errores if "cookies database" not in str(e) and "could not find" not in str(e).lower()]
    return (utiles or errores or [None])[0]


def ffmpeg_bueno() -> str | None:
    """El ffmpeg que trae Luna (imageio-ffmpeg): yt-dlp lo necesita para juntar video y audio."""
    from .utilidades import ffmpeg
    f = ffmpeg()
    if f and os.path.isfile(f):
        return f
    import shutil
    return shutil.which(f) if f else None


def _postproceso(e) -> bool:
    t = str(e).lower()
    return "postprocessing" in t or "conversion failed" in t or "ffmpeg" in t or "merg" in t


def _base(cliente=None, navegador=None) -> dict:
    o = {"quiet": True, "no_warnings": True, "noplaylist": True, "remote_components": ["ejs:github"],
         "logger": _Callado()}
    ff = ffmpeg_bueno()
    if ff:
        o["ffmpeg_location"] = ff
    d = deno()
    if d:
        o["js_runtimes"] = {"deno": {"path": d}}
    if cliente:
        o["extractor_args"] = {"youtube": {"player_client": list(cliente)}}
    if navegador:
        o["cookiesfrombrowser"] = (navegador,)
    return o


def _intentos(url):
    """Primero sin cookies con varios clientes; al final con las cookies de tu navegador (videos con edad, etc.)."""
    yt = "youtu" in url.lower()
    for c in (CLIENTES_YT if yt else (None,)):
        yield c, None
    if yt:
        for n in NAVEGADORES:
            yield None, n


def actualizar_ytdlp() -> bool:
    """pip install -U "yt-dlp[default]" deno  (las plataformas cambian y yt-dlp se arregla casi a diario)."""
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-U", "yt-dlp[default]", "deno"],
                           capture_output=True, text=True, timeout=600)
        LOG.info("actualizar yt-dlp -> %s", r.returncode)
        return r.returncode == 0
    except Exception as e:  # noqa: BLE001
        LOG.error("no pude actualizar yt-dlp: %s", e)
        return False


def _descargar_cli(url, carpeta):
    """Descarga con yt-dlp en un proceso NUEVO (así usa la versión recién actualizada), probando cada cliente."""
    errores = []
    for cliente, nav in _intentos(url):
        args = [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist", "--no-color",
                "-f", FORMATO, "--merge-output-format", "mkv", "--write-subs", "--sub-langs", "live_chat",
                "--remote-components", "ejs:github", "-o", str(carpeta / "video.%(ext)s")]
        if deno():
            args += ["--js-runtimes", f"deno:{deno()}"]
        if ffmpeg_bueno():
            args += ["--ffmpeg-location", ffmpeg_bueno()]
        if cliente:
            args += ["--extractor-args", "youtube:player_client=" + ",".join(cliente)]
        if nav:
            args += ["--cookies-from-browser", nav]
        r = subprocess.run(args + [url], capture_output=True, text=True, timeout=7200)
        if r.returncode == 0:
            return
        errores.append(limpiar_error(r.stderr or "yt-dlp falló"))
        LOG.error("yt-dlp (cli, cliente=%s, nav=%s): %s", cliente, nav, errores[-1])
        if _sin_red(errores[-1]):
            break
    raise RuntimeError(_elegir_error(errores))


def info(url: str) -> dict:
    """Datos del link (título, duración, si está EN VIVO). No falla aunque YouTube esconda los formatos."""
    yt = _yt()
    errores = []
    for cliente, nav in _intentos(url):
        try:
            o = _base(cliente, nav)
            o.update(skip_download=True, ignore_no_formats_error=True)
            with yt.YoutubeDL(o) as y:
                return y.extract_info(url, download=False)
        except Exception as e:  # noqa: BLE001
            errores.append(e)
            LOG.error("info (cliente=%s, nav=%s): %s", cliente, nav, limpiar_error(e))
            if _sin_red(e):
                break
    raise RuntimeError(mensaje_error(_elegir_error(errores)))


def url_directa(url: str) -> tuple[str, str]:
    """(url_de_streaming, titulo) de un directo (o de cualquier video)."""
    yt = _yt()
    errores = []
    for cliente, nav in _intentos(url):
        try:
            o = _base(cliente, nav)
            o.update(skip_download=True, format="best[height<=1080]/best")
            with yt.YoutubeDL(o) as y:
                d = y.extract_info(url, download=False)
            u = d.get("url") or next((f["url"] for f in reversed(d.get("formats") or []) if f.get("url")), None)
            if u:
                return u, d.get("title", "directo")
        except Exception as e:  # noqa: BLE001
            errores.append(e)
            LOG.error("url_directa (cliente=%s, nav=%s): %s", cliente, nav, limpiar_error(e))
            if _sin_red(e):
                break
    raise RuntimeError(mensaje_error(_elegir_error(errores)))


def mensaje_error(e) -> str:
    t = limpiar_error(e) if e else "no pude leer ese link"
    consejo = ""
    if _sin_red(t):
        consejo = " → No hay conexión con la página (revisa tu internet, VPN o antivirus)."
    elif _postproceso(t):
        consejo = (" → No pude juntar el video con el audio. Instala:  pip install -U imageio-ffmpeg "
                   "\"yt-dlp[default]\" deno  y vuelve a intentar.")
    elif "format is not available" in t or "Sign in" in t or "403" in t or "n challenge" in t.lower():
        consejo = (" → YouTube no entregó el video. Arreglo: en la terminal de VS Code corre  "
                   "pip install -U \"yt-dlp[default]\" deno  y vuelve a tocar Analizar."
                   + ("" if deno() else " (Te falta Deno, el motor que YouTube pide ahora.)"))
    elif "private" in t.lower() or "members" in t.lower():
        consejo = " → El video es privado o solo para miembros: inicia sesión en YouTube en Firefox o Edge y reintenta."
    return t + consejo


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
    if d.get("is_live") or d.get("live_status") in ("is_live", "is_upcoming"):
        raise EnVivo(d.get("title", "directo"))
    clave = hashlib.sha1(url.encode()).hexdigest()[:12]
    carpeta = CARPETA_TRABAJO / clave
    carpeta.mkdir(parents=True, exist_ok=True)
    existente = [p for p in carpeta.glob("video.*") if p.suffix.lower() in EXT_VIDEO]
    if not existente:
        def gancho(h):
            tot = h.get("total_bytes") or h.get("total_bytes_estimate")
            if h.get("status") == "downloading" and tot:
                avisar(f"Descargando… {int(100 * h['downloaded_bytes'] / tot)}%")
        ultimo, errores = None, []
        for k, (cliente, nav) in enumerate(_intentos(url)):
            if k:
                avisar(f"YouTube puso trabas; pruebo otra forma ({k + 1})…")
            e = None
            for j, (fmt, contenedor) in enumerate(FORMATOS):
                if j:
                    avisar("No pude juntar video y audio; pruebo otra forma…" if contenedor == "mkv"
                           else "Pruebo bajando el video en un solo archivo…")
                o = _base(cliente, nav)
                o.update(outtmpl=str(carpeta / "video.%(ext)s"), format=fmt, progress_hooks=[gancho],
                         writesubtitles=True, subtitleslangs=["live_chat"])
                if contenedor:
                    o["merge_output_format"] = contenedor
                try:
                    with yt.YoutubeDL(o) as y:
                        y.download([url])
                    e = None
                    break
                except Exception as ex:  # noqa: BLE001
                    e = ex
                    errores.append(ex)
                    LOG.error("descarga falló (%s, cliente=%s, nav=%s, formato=%s): %s", url, cliente, nav,
                              contenedor, limpiar_error(ex))
                    for p in carpeta.glob("video.*"):          # restos del intento fallido
                        try:
                            p.unlink()
                        except OSError:
                            pass
                    if _sin_red(ex) or not (_postproceso(ex) or "format is not available" in str(ex)):
                        break                                   # otro tipo de error: cambiar de cliente
            ultimo = e
            if e is None:
                break
            if _sin_red(e):
                break
        if ultimo is not None:
            ultimo = _elegir_error(errores)
            avisar("La descarga falló. Actualizando yt-dlp y Deno y reintentando…")
            if actualizar_ytdlp():
                try:
                    _descargar_cli(url, carpeta)
                except Exception as e:  # noqa: BLE001
                    raise RuntimeError(mensaje_error(e)) from None
            else:
                raise RuntimeError(mensaje_error(ultimo)) from None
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
