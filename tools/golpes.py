"""
GOLPES Y MOMENTOS FUERTES de un video, en la PC (sin IA): audio (impactos) + imagen (movimiento brusco).

    from tools import golpes
    golpes.momentos("pelea.mp4", n=10)        # [{"t": 97.4, "fuerza": 2.8, "audio": 1.9, "mov": 0.9}, ...] (segundos del video)
    golpes.impactos("pelea.mp4")              # solo audio: [{"t", "fuerza"}] (para sincronizar zoom/sacudida)

- Audio: «flujo» de energía en agudos (2-6 kHz) cada 10 ms: los golpes, choques y gritos son subidas bruscas.
- Imagen: diferencia entre cuadros a 15 fps en miniatura: la acción rápida cambia mucho la imagen.
  Las pantallas negras / casi quietas quedan fuera.
Se guarda en caché por archivo.
"""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

CACHE = Path(tempfile.gettempdir()) / "luna_golpes"
VERSION = 2
SR = 16000
FPS_MOV = 15

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"


def _clave(ruta, que):
    st = os.stat(ruta)
    return hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{que}|{VERSION}".encode()).hexdigest()[:16]


def _con_cache(ruta, que, fn):
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{que}_{_clave(ruta, que)}.json"
    if f.is_file():
        return json.loads(f.read_text(encoding="utf-8"))
    d = fn()
    f.write_text(json.dumps(d), encoding="utf-8")
    return d


def _z(x):
    x = np.asarray(x, dtype=np.float64)
    s = x.std()
    return (x - np.median(x)) / (s if s > 1e-9 else 1.0)


def _picos(curva, paso, min_sep, umbral):
    """Máximos locales por encima de umbral, separados min_sep segundos (gana el más fuerte)."""
    idx = [i for i in range(1, len(curva) - 1) if curva[i] > umbral and curva[i] >= curva[i - 1]
           and curva[i] >= curva[i + 1]]
    idx.sort(key=lambda i: -curva[i])
    elegidos = []
    sep = int(round(min_sep / paso))
    for i in idx:
        if all(abs(i - j) >= sep for j in elegidos):
            elegidos.append(i)
    return sorted(elegidos)


def _flujo_audio(ruta):
    """Curva de impactos cada 10 ms (z-score)."""
    from scipy.signal import butter, sosfilt
    r = subprocess.run([FFMPEG, "-v", "error", "-i", str(ruta), "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                       capture_output=True, timeout=900)
    a = np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0
    if len(a) < SR // 2:
        return np.zeros(0)
    agudos = sosfilt(butter(4, [2000, 6000], btype="bandpass", fs=SR, output="sos"), a)
    hop = SR // 100
    n = len(a) // hop
    e = 10 * np.log10(np.mean(agudos[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-10)
    total = 10 * np.log10(np.mean(a[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-10)
    subida = np.r_[np.zeros(3), np.maximum(0, e[3:] - e[:-3])]     # cuánto suben los agudos en 30 ms
    curva = 0.7 * subida + 0.3 * np.maximum(0, total - np.median(total)) / 3
    return _z(curva)


def _movimiento(ruta):
    """Curva de cambio de imagen a 15 fps (z-score). Cuadros casi negros cuentan como 0."""
    w, h = 64, 36
    r = subprocess.run([FFMPEG, "-v", "error", "-i", str(ruta), "-an", "-vf", f"fps={FPS_MOV},scale={w}:{h},format=gray",
                        "-f", "rawvideo", "-"], capture_output=True, timeout=900)
    fr = np.frombuffer(r.stdout, np.uint8)
    k = len(fr) // (w * h)
    if k < 3:
        return np.zeros(0), np.zeros(0)
    fr = fr[: k * w * h].reshape(k, h, w).astype(np.float32)
    dif = np.r_[0.0, np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2))]
    brillo = fr.mean(axis=(1, 2))
    dif[brillo < 18] = 0                                  # pantalla negra: no es acción
    return _z(dif), brillo


def impactos(ruta, min_sep=0.25, n=None):
    """Golpes del AUDIO: [{"t", "fuerza"}] en segundos del archivo."""
    def calc():
        c = _flujo_audio(ruta)
        if not len(c):
            return []
        ps = _picos(c, 0.01, min_sep, 1.5)
        return [{"t": round(i * 0.01, 2), "fuerza": round(float(c[i]), 2)} for i in ps]
    out = _con_cache(ruta, f"imp{min_sep}", calc)
    if n:
        out = sorted(sorted(out, key=lambda x: -x["fuerza"])[:n], key=lambda x: x["t"])
    return out


def momentos(ruta, n=12, min_sep=0.5, desde=0.0, hasta=None, evitar=(), min_mov=None):
    """Los n momentos más fuertes (audio + movimiento), separados min_sep s. evitar = [(a, b)] tramos prohibidos.
    min_mov: exige ese movimiento mínimo en la imagen (para ráfagas: que se VEA acción, no solo ruido)."""
    def calc():
        au = _flujo_audio(ruta)
        mv, brillo = _movimiento(ruta)
        if not len(au) and not len(mv):
            return []
        # todo a una rejilla de 0,1 s
        dur = max(len(au) * 0.01, len(mv) / FPS_MOV)
        k = int(dur * 10)
        def rejilla(c, paso):
            if not len(c):
                return np.zeros(k)
            t = np.arange(len(c)) * paso
            out = np.zeros(k)
            idx = np.minimum(k - 1, (t * 10).astype(int))
            np.maximum.at(out, idx, c)
            return out
        a10, m10 = rejilla(au, 0.01), rejilla(mv, 1.0 / FPS_MOV)
        oscuro = rejilla(-(brillo < 18).astype(float), 1.0 / FPS_MOV) < 0 if len(brillo) else np.zeros(k, bool)
        # el audio se topa en 6: un efecto de sonido altísimo (p. ej. «¡suscríbete!») no debe ganarle a un golpe
        score = 0.55 * np.minimum(a10, 6.0) + 0.45 * np.minimum(m10, 8.0)
        score[oscuro] = -9
        return {"score": [round(float(x), 3) for x in score], "audio": [round(float(x), 2) for x in a10],
                "mov": [round(float(x), 2) for x in m10]}
    d = _con_cache(ruta, "mom", calc)
    if not d:
        return []
    sc = np.array(d["score"])
    i0 = int(desde * 10)
    i1 = len(sc) if hasta is None else min(len(sc), int(hasta * 10))
    sc2 = np.full_like(sc, -9.0)
    sc2[i0:i1] = sc[i0:i1]
    for a, b in evitar:
        sc2[max(0, int(a * 10)): max(0, int(b * 10))] = -9
    if min_mov is not None:
        mv = np.array(d["mov"])
        sc2[mv < min_mov] = -9
    ps = _picos(sc2, 0.1, min_sep, 0.5)
    ps = sorted(ps, key=lambda i: -sc2[i])[:n]
    return [{"t": round(i / 10, 2), "fuerza": round(float(sc[i]), 2), "audio": d["audio"][i], "mov": d["mov"][i]}
            for i in sorted(ps)]
