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


def vista_previa(ruta, muestras=28):
    """Si el video es una grabación de pantalla (CapCut…) o trae franjas negras: el rectángulo donde de verdad pasa el
    video -> ((x, y, ancho, alto), es_captura). (None, False) si el video ocupa todo el cuadro."""
    import cv2
    _fps, n, W, H = _info(ruta)
    if n < muestras or not W or not H:
        return None, False
    c = cv2.VideoCapture(str(ruta))
    k = 240 / max(W, H)
    w, h = max(16, int(W * k)), max(16, int(H * k))
    fr = []
    for i in range(muestras):
        c.set(cv2.CAP_PROP_POS_FRAMES, int((i + 0.5) * n / muestras))
        ok, f = c.read()
        if ok:
            fr.append(cv2.resize(f, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32))
    c.release()
    if len(fr) < 8:
        return None, False
    a = np.stack(fr)
    cambia = a.std(0).mean(-1)                               # cuánto cambia cada punto a lo largo del video
    vivo = cambia > max(14.0, float(np.percentile(cambia, 95)) * 0.38)
    # filas y luego columnas donde casi todo cambia: la vista previa llena su franja; la línea de tiempo solo a trozos
    filas = np.convolve(vivo.mean(1) > 0.55, np.ones(3), "same") >= 2
    tramos, ini = [], None
    for y in range(h + 1):
        si = y < h and filas[y]
        if si and ini is None:
            ini = y
        if not si and ini is not None:
            tramos.append((ini, y))
            ini = None
    if not tramos:
        return None, False
    y0, y1 = max(tramos, key=lambda t: t[1] - t[0])
    cols = np.where(vivo[y0:y1].mean(0) > 0.55)[0]
    if not len(cols):
        return None, False
    x0, x1 = int(cols[0]), int(cols[-1]) + 1
    area = (x1 - x0) * (y1 - y0) / (w * h)
    if area > 0.86 or area < 0.1 or y1 - y0 < h * 0.12:
        return None, False
    fuera = np.ones((h, w), bool)
    fuera[max(0, y0 - 3):y1 + 3, max(0, x0 - 3):x1 + 3] = False
    # pegado al recuadro tiene que estar quieto (más abajo no: la línea de tiempo del editor también se mueve)
    b = max(3, int(h * 0.03))
    bandas = [z for z in (vivo[max(0, y0 - 1 - b):max(0, y0 - 1)], vivo[y1 + 1:y1 + 1 + b]) if z.size]
    if not bandas and x1 - x0 > w * 0.9 or any(z.mean() > 0.2 for z in bandas):
        return None, False
    medio = a.mean(0)
    detalle = np.abs(np.diff(medio.mean(-1), axis=1))
    captura = float((detalle[fuera[:, 1:]] > 6).mean()) > 0.02   # botones y pistas (no franjas negras lisas)
    m = 1                                                    # sin el borde
    caja = [int(round((x0 + (m if x0 else 0)) / k)), int(round((y0 + m) / k)), int(round((x1 - x0 - (m if x0 else 0)) / k)),
            int(round((y1 - y0 - 2 * m) / k))]
    caja[2], caja[3] = min(caja[2], W - caja[0]), min(caja[3], H - caja[1])
    return tuple(caja), captura


def _movimiento(prev, act):
    """Entre dos cuadros grises 160x90: (escala, dx, dy) de la imagen entera, o None si no se puede seguir."""
    import cv2
    pts = cv2.goodFeaturesToTrack(prev, 60, 0.02, 6)
    if pts is None or len(pts) < 12:
        return None
    nuevos, ok, _e = cv2.calcOpticalFlowPyrLK(prev, act, pts, None, winSize=(15, 15), maxLevel=2)
    ok = ok.ravel() == 1
    if ok.sum() < 10:
        return None
    M, dentro = cv2.estimateAffinePartial2D(pts[ok], nuevos[ok], ransacReprojThreshold=1.0)
    if M is None or dentro.mean() < 0.5:
        return None
    return float(np.hypot(M[0, 0], M[1, 0])), float(M[0, 0] * 80 + M[0, 1] * 45 + M[0, 2] - 80), \
        float(M[1, 0] * 80 + M[1, 1] * 45 + M[1, 2] - 45)


def _golpes_de_camara(movs, cortes, fps):
    """movs [(t, escala, dx, dy)] -> (zooms de golpe, sacudidas) en segundos, sin contar los cambios de plano."""
    zooms, sacs = [], []
    v = max(2, int(round(0.2 * fps)))
    for i in range(len(movs) - v):
        tr = movs[i:i + v]
        t = tr[0][0]
        if tr[-1][0] - t > 0.35 or any(t - 0.04 <= c <= tr[-1][0] + 0.02 for c in cortes):
            continue
        if abs(sum(np.log(max(0.5, m[1])) for m in tr)) > 0.05 and (not zooms or t - zooms[-1] > 0.4):
            zooms.append(round(t, 3))
        for eje in (2, 3):
            d = [m[eje] for m in tr if abs(m[eje]) > 1.2]
            if sum(a * b < 0 for a, b in zip(d, d[1:])) >= 2 and (not sacs or t - sacs[-1] > 0.4):
                sacs.append(round(t, 3))
    return zooms, sacs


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
        yield {"g8": gris.astype(np.uint8), "gris": cv2.resize(gris, (64, 36)), "hist": hist / (hist.sum() + 1e-9),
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


def medir(ruta, recorte=None, umbral_corte=0.42, max_seg=None):
    fps, _n, W, H = _info(ruta)
    serie, cortes, flashes, negros = [], [], [], []
    prev = None
    mov, movs = [], []
    for i, c in enumerate(_cuadros(ruta, recorte)):
        t = i / fps
        if max_seg and t >= max_seg:
            break
        if prev is not None:
            dif = float(np.abs(c["gris"] - prev["gris"]).mean() / 255)
            hd = 0.5 * float(np.abs(c["hist"] - prev["hist"]).sum())       # 0..1
            mov.append(dif)
            mc = _movimiento(prev["g8"], c["g8"]) if hd <= umbral_corte and dif <= 0.22 else None
            if mc:
                movs.append((t, *mc))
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
    sfx = [x for x in golpes_audio(ruta)[0] if x < dur]
    zooms, sacudidas = _golpes_de_camara(movs, cortes, fps)
    oscuro = [s["brillo"] < 12 for s in serie]
    fin_negro = next((k for k, o in enumerate(reversed(oscuro)) if not o), len(oscuro))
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
        "negro_final_seg": round(fin_negro / fps, 2), "zooms": zooms, "sacudidas": sacudidas,
        "color": {"brillo": round(float(arr["brillo"].mean()), 1), "saturacion": round(float(arr["sat"].mean()), 1),
                  "calido": round(float(arr["calido"].mean()), 1)},
        "movimiento": round(float(np.mean(mov)), 4) if mov else 0.0,
        "texto": {"fraccion_con_texto": round(con_texto, 2)},
        "sfx": {"total": len(sfx), "por_segundo": round(len(sfx) / max(dur, 1e-6), 2),
                "en_corte": en_corte, "fraccion_cortes_con_sfx": round(en_corte / max(1, len(cortes)), 2),
                "tiempos": sfx},
    }
