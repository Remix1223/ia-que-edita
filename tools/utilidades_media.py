"""Ayudas pequeñas de audio y animación que usa el editor (sacadas del antiguo estilo_motion.py)."""
import subprocess
import wave

import numpy as np

SR = 44100


def _c(x):
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def _out_cubic(x):
    return 1 - (1 - _c(x)) ** 3


def _out_back(x, s=1.45):
    x = _c(x)
    return 1 + (s + 1) * (x - 1) ** 3 + s * (x - 1) ** 2


def _ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def _leer_audio(ruta):
    """Audio -> array float32 estéreo a 44.1 kHz."""
    cmd = [_ffmpeg(), "-v", "error", "-i", str(ruta), "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True, timeout=120).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).copy()


def _escribir_wav(ruta, a):
    with wave.open(str(ruta), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype("<i2").tobytes())
