"""Pequeñas ayudas compartidas: ffmpeg, duración de un video, tiempos."""
import json
import subprocess


def ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def ffprobe() -> str:
    f = ffmpeg()
    return f.replace("ffmpeg", "ffprobe") if "ffmpeg" in f and f != "ffmpeg" else "ffprobe"


def duracion(ruta: str) -> float:
    """Segundos del video/audio. Usa ffprobe; si no existe, lee la salida de ffmpeg."""
    try:
        r = subprocess.run([ffprobe(), "-v", "error", "-show_entries", "format=duration",
                            "-of", "json", str(ruta)], capture_output=True, text=True, timeout=60)
        return float(json.loads(r.stdout)["format"]["duration"])
    except Exception:  # noqa: BLE001
        import re
        r = subprocess.run([ffmpeg(), "-i", str(ruta)], capture_output=True, text=True, timeout=60)
        m = re.search(r"Duration: (\d+):(\d+):(\d+\.?\d*)", r.stderr)
        if not m:
            return 0.0
        h, mi, s = m.groups()
        return int(h) * 3600 + int(mi) * 60 + float(s)


def mmss(seg: float) -> str:
    seg = int(max(0, seg))
    h, r = divmod(seg, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
