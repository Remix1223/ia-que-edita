"""
EL MEJOR TRAMO DE UNA CANCIÓN PARA UN EDIT, y su CLÍMAX (aunque no sea un drop electrónico).

    from tools import cancion as CN
    t = CN.mejor_tramo("musica/gold.mp3", dur=33.0)
    # {"desde": 30.2, "hasta": 63.2, "climax": 43.3, "etiqueta": "el estribillo", "fuerza": 4.1}

Todo es análisis del audio en tu PC (numpy), sin IA:
- Por beat (de modo_amv.analizar_ritmo): volumen y energía de la voz (300-3400 Hz) y acordes (croma).
- CLÍMAX = el beat donde la canción «entra»: sube el volumen de la sección (4 compases después vs 4 antes),
  hay un golpe de volumen y de voz en ese beat (el grito «GOLD!» del estribillo, el drop del electro…) y lo que
  sigue es fuerte. Se descartan el arranque y el final de la canción.
- ESTRIBILLO = si los acordes de lo que sigue al clímax se repiten en otra parte de la canción.
- El tramo pone el clímax a ~40 % del edit (subida antes, ráfaga/KO en el clímax, cierre después).
"""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

CACHE = Path(tempfile.gettempdir()) / "luna_cancion"
VERSION = 1
SR = 22050
N, H = 2048, 512

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"


def _ventana(v, a, c):
    """Media de v[i+a : i+c] para cada i (NaN si la ventana cae fuera)."""
    M = len(v)
    cs = np.concatenate([[0.0], np.cumsum(v)])
    i = np.arange(M)
    lo, hi = np.clip(i + a, 0, M), np.clip(i + c, 0, M)
    n = hi - lo
    out = np.full(M, np.nan)
    ok = n > 0
    out[ok] = (cs[hi[ok]] - cs[lo[ok]]) / n[ok]
    return out


def _z(v):
    v = np.asarray(v, float)
    return (v - np.nanmedian(v)) / (np.nanstd(v) + 1e-9)


def analizar(ruta):
    """-> {"dur", "beats": [s], "compas0", "puntaje": [por beat], "climax": [{"t", "fuerza", "i"}], "repite": [...]}"""
    st = os.stat(ruta)
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{VERSION}".encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{clave}.json"
    if f.is_file():
        return json.loads(f.read_text(encoding="utf-8"))
    from tools import modo_amv as AMV
    x = np.frombuffer(subprocess.run([FFMPEG, "-v", "error", "-i", str(ruta), "-ac", "1", "-ar", str(SR), "-t", "900",
                                      "-f", "f32le", "-"], capture_output=True, timeout=600).stdout, np.float32)
    dur = len(x) / SR
    if dur < 8:
        raise RuntimeError("la canción es demasiado corta")
    r = AMV.analizar_ritmo(str(ruta), max_seg=900)
    beats = np.asarray(r["beats"], float)
    # espectro por bloques (para no llenar la memoria con canciones largas)
    n = 1 + (len(x) - N) // H
    fr = np.fft.rfftfreq(N, 1 / SR)
    banda_voz = (fr > 300) & (fr < 3400)
    ok = (fr > 60) & (fr < 2000)
    pc = (np.round(12 * np.log2(fr[ok] / 440.0)) % 12).astype(int)
    win = np.hanning(N).astype(np.float32)
    db, voz, C = np.empty(n, np.float32), np.empty(n, np.float32), np.empty((n, 12), np.float32)
    for a in range(0, n, 4000):
        b = min(n, a + 4000)
        idx = np.arange(N)[None, :] + H * np.arange(a, b)[:, None]
        S = np.abs(np.fft.rfft(x[idx] * win, axis=1)).astype(np.float32) ** 2
        db[a:b] = 10 * np.log10(S.mean(1) + 1e-10)
        voz[a:b] = 10 * np.log10(S[:, banda_voz].mean(1) + 1e-10)
        So = S[:, ok]
        for k in range(12):
            C[a:b, k] = So[:, pc == k].sum(1)
    tf = (np.arange(n) * H + N / 2) / SR
    seg = np.searchsorted(tf, beats)
    M = len(beats) - 1

    def por_beat(v):
        return np.array([v[seg[i]:seg[i + 1]].mean(0) if seg[i + 1] > seg[i] else v[min(seg[i], n - 1)]
                         for i in range(M)])
    L, V, Cb = por_beat(db), por_beat(voz), por_beat(C)
    Cb = Cb / (np.linalg.norm(Cb, axis=1, keepdims=True) + 1e-9)
    b = beats[:-1]
    sec_desp = _ventana(L, 0, 16)
    subida = np.nan_to_num(sec_desp - _ventana(L, -16, 0))
    golpe = np.nan_to_num(_ventana(L, 0, 2) - _ventana(L, -4, 0))
    golpe_v = np.nan_to_num(_ventana(V, 0, 2) - _ventana(V, -4, 0))
    puntaje = _z(subida) + 0.6 * _z(golpe) + 0.6 * _z(golpe_v) + 0.8 * _z(np.nan_to_num(sec_desp))
    valido = (b > max(10.0, dur * 0.06)) & (b < dur - 12.0)       # ni el arranque ni el final de la canción
    puntaje = np.where(valido, puntaje, -9.0)
    climax = []
    for i in np.argsort(-puntaje):
        if puntaje[i] < 0.8 or len(climax) >= 8:
            break
        if all(abs(b[i] - c["t"]) > 8.0 for c in climax):
            climax.append({"t": round(float(b[i]), 3), "fuerza": round(float(puntaje[i]), 2), "i": int(i)})
    # ¿lo que sigue a cada clímax se repite en la canción? (estribillo)
    K = 16
    repite = []
    for c in climax:
        i = c["i"]
        if i + K > M:
            repite.append(0.0)
            continue
        bloque = Cb[i:i + K]
        sims = [float(np.mean(np.sum(bloque * Cb[j:j + K], axis=1))) for j in range(0, M - K, 2) if abs(j - i) >= 32]
        base = [float(np.mean(np.sum(Cb[k:k + K] * Cb[j:j + K], axis=1)))
                for k in range(0, M - K, 24) for j in range(0, M - K, 24) if abs(j - k) >= 32]
        repite.append(round(float(max(sims) - np.median(base)) if sims and base else 0.0, 3))
    out = {"dur": round(dur, 2), "beats": [round(float(t), 3) for t in beats], "compas0": int(r.get("compas0", 0)),
           "bpm": round(float(r["bpm"]), 1), "climax": climax, "repite": repite,
           "volumen_seccion": [round(float(v), 2) for v in np.nan_to_num(_z(np.nan_to_num(sec_desp)))]}
    f.write_text(json.dumps(out), encoding="utf-8")
    return out


def mejor_tramo(ruta, dur, pos=0.4, evitar=()):
    """-> {"desde", "hasta", "climax" (segundo de la canción), "etiqueta", "fuerza"} o None si no hay clímax claro.
    El clímax queda a ~pos del edit; el inicio cae en un beat del mismo compás que el clímax.
    evitar = clímax (segundos de la canción) que ya se usaron: para «usa otra parte»."""
    a = analizar(ruta)
    beats = np.asarray(a["beats"])
    total = a["dur"]
    dur = float(min(dur, total))
    mejores = []
    for c, rep in zip(a["climax"], a["repite"]):
        t = c["t"]
        if any(abs(t - e) < 4.0 for e in evitar):
            continue
        ini = t - pos * dur
        # el corte de entrada en un beat que esté un número entero de compases antes del clímax
        cand = beats[(beats <= t) & (((np.searchsorted(beats, t) - np.arange(len(beats))) % 4) == 0)]
        if len(cand):
            ini = float(cand[np.argmin(abs(cand - ini))])
        ini = min(max(0.0, ini), max(0.0, total - dur))
        lugar = (t - ini) / dur
        nota = c["fuerza"] + (1.0 if rep > 0.05 else 0.0) - (2.0 if not 0.2 <= lugar <= 0.75 else 0.0)
        mejores.append((nota, ini, t, rep, c["fuerza"]))
    if not mejores:
        return None
    nota, ini, t, rep, fuerza = max(mejores)
    i = int(np.argmin(abs(beats - t)))
    fuerte = a["volumen_seccion"][min(i, len(a["volumen_seccion"]) - 1)] > 0
    return {"desde": round(ini, 3), "hasta": round(ini + dur, 3), "climax": round(t, 3), "fuerza": fuerza,
            "etiqueta": "el estribillo" if rep > 0.05 and fuerte else "la parte más fuerte"}


def mmss(s):
    s = max(0.0, float(s))
    return f"{int(s // 60)}:{int(s % 60):02d}"
