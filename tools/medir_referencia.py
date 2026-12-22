"""
MEDIR UN VIDEO DE REFERENCIA CUADRO POR CUADRO (sin IA, en tu PC).

Saca números que luego van a una plantilla (plantillas/<nombre>.json): cortes y su ritmo, flashes, negros,
color (cálido/frío, saturación, brillo), movimiento, cuánto texto blanco hay en pantalla y, del audio, cuántos
golpes de sonido cortos (SFX) hay y cuántos caen justo en un corte.

Si la referencia es una GRABACIÓN DE PANTALLA de CapCut (vista previa arriba, línea de tiempo abajo) se mide solo el
rectángulo de la vista previa: recorte=(x, y, ancho, alto) en píxeles del video.

    from tools import medir_referencia as MR
    m = MR.medir("ref.mp4", recorte=(30, 250, 660, 370))
"""
import subprocess

import numpy as np


def _ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _info(ruta):
    import cv2
    c = cv2.VideoCapture(str(ruta))
    fps = c.get(cv2.CAP_PROP_FPS) or 30.0
    n = int(c.get(cv2.CAP_PROP_FRAME_COUNT))
    w, h = int(c.get(cv2.CAP_PROP_FRAME_WIDTH)), int(c.get(cv2.CAP_PROP_FRAME_HEIGHT))
    c.release()
    return fps, n, w, h


def _cuadros(ruta, recorte):
    """Recorre el video y da por cuadro: (gris 64x36, color medio, estadísticos). Poca memoria: no guarda cuadros."""
    import cv2
    c = cv2.VideoCapture(str(ruta))
    while True:
        ok, f = c.read()
        if not ok:
            break
        if recorte:
            x, y, w, h = recorte
            f = f[y:y + h, x:x + w]
        peq = cv2.resize(f, (160, 90), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(peq, cv2.COLOR_BGR2HSV).astype(np.float32)
        b, g, r = [peq[..., i].astype(np.float32) for i in range(3)]
        gris = cv2.cvtColor(peq, cv2.COLOR_BGR2GRAY).astype(np.float32)
        blanco = (b > 225) & (g > 225) & (r > 225)
        # texto blanco: píxeles blancos con borde fuerte alrededor (no un cielo quemado)
        bordes = cv2.Canny(peq, 80, 200) > 0
        texto = float((blanco & cv2.dilate(bordes.astype(np.uint8), None).astype(bool)).mean())
        hist = cv2.calcHist([hsv.astype(np.uint8)], [0, 1], None, [16, 8], [0, 180, 0, 256]).ravel()
        yield {"gris": cv2.resize(gris, (64, 36)), "hist": hist / (hist.sum() + 1e-9),
               "brillo": float(gris.mean()), "sat": float(hsv[..., 1].mean()),
               "calido": float((r - b).mean()), "blanco": float(blanco.mean()), "texto": texto}
    c.release()


def _audio(ruta, sr=16000):
    p = subprocess.run([_ffmpeg(), "-v", "error", "-i", str(ruta), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    return np.frombuffer(p.stdout, np.float32), sr


def golpes_audio(ruta, sr=16000):
    """Golpes de sonido cortos (transitorios: whoosh, pop, click, obturador…) -> lista de segundos."""
    a, sr = _audio(ruta, sr)
    if len(a) < sr:
        return [], 0.0
    hop, win = 256, 1024
    n = 1 + (len(a) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    spec = np.abs(np.fft.rfft(a[idx] * np.hanning(win), axis=1))
    spec = np.log1p(spec[:, 8:])                                   # sin graves muy bajos
    flux = np.maximum(0, np.diff(spec, axis=0)).sum(1)
    flux = (flux - np.median(flux)) / (np.percentile(flux, 90) - np.median(flux) + 1e-9)
    base = np.convolve(flux, np.ones(31) / 31, mode="same")         # media local: golpe = sobresale
    picos, ultimo = [], -1e9
    for i in range(1, len(flux) - 1):
        t = (i + 1) * hop / sr
        if flux[i] > max(1.6, base[i] + 1.2) and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1] and t - ultimo > 0.12:
            picos.append(round(t, 3))
            ultimo = t
    return picos, len(a) / sr


def medir(ruta, recorte=None, umbral_corte=0.42):
    fps, _n, W, H = _info(ruta)
    serie, cortes, flashes, negros = [], [], [], []
    prev = None
    mov = []
    for i, c in enumerate(_cuadros(ruta, recorte)):
        t = i / fps
        if prev is not None:
            dif = float(np.abs(c["gris"] - prev["gris"]).mean() / 255)
            hd = 0.5 * float(np.abs(c["hist"] - prev["hist"]).sum())       # 0..1
            mov.append(dif)
            if hd > umbral_corte or dif > 0.22:
                if not cortes or t - cortes[-1] > 0.08:
                    cortes.append(round(t, 3))
            if c["brillo"] > 215 and c["brillo"] - prev["brillo"] > 40:
                flashes.append(round(t, 3))
        if c["brillo"] < 12:
            negros.append(round(t, 3))
        serie.append({k: c[k] for k in ("brillo", "sat", "calido", "texto")})
        prev = c
    dur = len(serie) / fps
    bordes = [0.0] + cortes + [dur]
    tomas = [round(b - a, 3) for a, b in zip(bordes, bordes[1:]) if b - a > 0.02]
    sfx, _ = golpes_audio(ruta)
    en_corte = sum(any(abs(s - c) <= 0.12 for s in sfx) for c in cortes)
    arr = {k: np.array([s[k] for s in serie]) for k in ("brillo", "sat", "calido", "texto")}
    con_texto = float((arr["texto"] > 0.004).mean())
    pct = lambda v, q: round(float(np.percentile(v, q)), 3)   # noqa: E731
    return {
        "archivo": str(ruta), "duracion": round(dur, 2), "fps": round(fps, 2), "tamano": [W, H],
        "recorte": list(recorte) if recorte else None,
        "cortes": {"total": len(cortes), "por_segundo": round(len(cortes) / max(dur, 1e-6), 2),
                   "tiempos": cortes},
        "tomas": {"media": round(float(np.mean(tomas)), 3) if tomas else None,
                  "mediana": pct(tomas, 50) if tomas else None, "p10": pct(tomas, 10) if tomas else None,
                  "p90": pct(tomas, 90) if tomas else None, "max": round(max(tomas), 3) if tomas else None,
                  "lista": tomas},
        "flashes": flashes, "negros_seg": round(len(negros) / fps, 2),
        "color": {"brillo": round(float(arr["brillo"].mean()), 1), "saturacion": round(float(arr["sat"].mean()), 1),
                  "calido": round(float(arr["calido"].mean()), 1)},
        "movimiento": round(float(np.mean(mov)), 4) if mov else 0.0,
        "texto": {"fraccion_con_texto": round(con_texto, 2)},
        "sfx": {"total": len(sfx), "por_segundo": round(len(sfx) / max(dur, 1e-6), 2),
                "en_corte": en_corte, "fraccion_cortes_con_sfx": round(en_corte / max(1, len(cortes)), 2),
                "tiempos": sfx},
    }
