"""
Las VOCES del video (gritos, frases: «¡IPPO!») separadas de su música, para dejarlas encima del beat del AMV.

Con Demucs (IA de Meta) se separa la voz limpia:   pip install demucs     (opcional, ~1 GB, va lento sin tarjeta)
Sin Demucs se usa el audio original del video en esos momentos (también se oyen los golpes y el público).
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CACHE = Path(tempfile.gettempdir()) / "luna_voces"

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"


def hay_demucs():
    try:
        import demucs  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def voces(ruta, progreso=None):
    """-> (ruta_wav, motivo). Voces separadas con Demucs, o el audio original si no está instalado."""
    st = os.stat(ruta)
    h = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:14]
    CACHE.mkdir(parents=True, exist_ok=True)
    wav = CACHE / f"audio_{h}.wav"
    if not wav.exists():
        r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(ruta), "-vn", "-ac", "2", "-ar", "44100", str(wav)],
                           capture_output=True, timeout=600)
        if r.returncode != 0 or not wav.exists():
            return None, "el video no tiene audio"
    if not hay_demucs():
        return str(wav), "original"
    limpio = CACHE / f"voz_{h}.wav"
    if limpio.exists():
        return str(limpio), "demucs"
    if progreso:
        progreso("Separando las voces del video de su música (Demucs)…")
    salida = CACHE / f"demucs_{h}"
    r = subprocess.run([sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", "htdemucs", "-o", str(salida),
                        str(wav)], capture_output=True, timeout=1800)
    hallado = next(salida.glob("**/vocals.wav"), None) if salida.exists() else None
    if r.returncode != 0 or hallado is None:
        return str(wav), "original"
    shutil.move(str(hallado), limpio)
    shutil.rmtree(salida, ignore_errors=True)
    return str(limpio), "demucs"
