"""
REENCUADRE VERTICAL QUE SIGUE A LA CARA O A LA ACCIÓN (rápido: solo el tramo que usa el edit, en miniatura).

    from tools import seguimiento as SG
    r = SG.trayectoria("pelea.mp4", desde=118, hasta=126, ancho=0.316)
    # {"t": [0, 0.17, ...] (s desde «desde"), "x": [0.42, ...] (centro del recorte, 0-1), "metodo": "acción"}

- Caras (YuNet de OpenCV 5, modelo de 230 KB de opencv_zoo, licencia MIT; se descarga una vez a la caché):
  si hay una cara clara y grande, la cámara la sigue. Va muy bien con personas reales y con caras de anime
  de plano medio; en primeros planos de anime muy cerrados no siempre la ve.
- Si no hay caras (anime, juegos…): la cámara va a la ventana del ancho del recorte donde hay MÁS movimiento.
- Sin movimiento ni caras: se queda quieta donde estaba (no tiembla).
Suavizado con zona muerta: no se mueve por poquito y cuando se mueve, se mueve suave.
"""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

CACHE = Path(tempfile.gettempdir()) / "luna_seguimiento"
VERSION = 4
FPS = 6
W_AN, H_AN = 192, 108          # movimiento (gris, miniatura)
W_CARA, H_CARA = 384, 216      # caras (color)

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"


URL_YUNET = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
             "face_detection_yunet_2023mar.onnx")


def _caras():
    """Detector YuNet (o None: entonces solo se sigue el movimiento)."""
    try:
        import cv2
        modelo = CACHE / "yunet.onnx"
        if not modelo.is_file() or modelo.stat().st_size < 100_000:
            import urllib.request
            CACHE.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(URL_YUNET, str(modelo) + ".tmp")
            os.replace(str(modelo) + ".tmp", modelo)
        return cv2.FaceDetectorYN.create(str(modelo), "", (W_CARA, H_CARA), 0.75, 0.3, 20)
    except Exception:  # noqa: BLE001  (sin internet / sin OpenCV 5: solo movimiento)
        return None


def _suavizar(xs, fuerza=0.72, zona_muerta=0.03):
    out, act = [], None
    for x in xs:
        if act is None:
            act = x
        elif abs(x - act) > zona_muerta:
            act = fuerza * act + (1 - fuerza) * x
        out.append(act)
    back, act = [], None                                   # pasada al revés: que no vaya «tarde»
    for x in reversed(out):
        act = x if act is None else 0.6 * act + 0.4 * x
        back.append(act)
    return list(reversed(back))


def trayectoria(ruta, desde, hasta, ancho):
    """ancho = fracción del ancho del video que entra en el vertical (p. ej. 0,316 para 16:9 -> 9:16)."""
    st = os.stat(ruta)
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{desde:.2f}|{hasta:.2f}|"
                         f"{ancho:.3f}|{VERSION}".encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{clave}.json"
    if f.is_file():
        return json.loads(f.read_text(encoding="utf-8"))
    dur = max(0.2, hasta - desde)
    r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{desde:.3f}", "-t", f"{dur:.3f}", "-i", str(ruta), "-an",
                        "-vf", f"fps={FPS},scale={W_CARA}:{H_CARA}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                       capture_output=True, timeout=600)
    color = np.frombuffer(r.stdout, np.uint8)
    n = len(color) // (W_CARA * H_CARA * 3)
    color = color[: n * W_CARA * H_CARA * 3].reshape(n, H_CARA, W_CARA, 3)
    import cv2
    fr = np.stack([cv2.resize(cv2.cvtColor(c, cv2.COLOR_BGR2GRAY), (W_AN, H_AN), interpolation=cv2.INTER_AREA)
                   for c in color]) if n else np.zeros((0, H_AN, W_AN), np.uint8)
    if n < 2:
        out = {"t": [0.0], "x": [0.5], "metodo": "centro (no pude leer el tramo)"}
        f.write_text(json.dumps(out), encoding="utf-8")
        return out
    det = _caras()
    ventana = max(2, int(round(ancho * W_AN)))
    xs, usados_cara, usados_mov = [], 0, 0
    previo = 0.5
    for i in range(n):
        x = None
        if det is not None:
            _ok, caras = det.detect(color[i])
            if caras is not None and len(caras):
                c = max(caras, key=lambda c: c[2] * c[3])
                if c[2] >= W_CARA * 0.08:                   # una cara de verdad protagonista, no una del público
                    x = (c[0] + c[2] / 2) / W_CARA
                    usados_cara += 1
        if x is None and i > 0:
            mov = np.abs(fr[i].astype(np.int16) - fr[i - 1].astype(np.int16)).astype(np.float32)
            col = mov.mean(axis=0)
            col[col < np.median(col) * 1.2] = 0             # ruido fuera
            if col.sum() > W_AN * 1.5:                       # hay acción de verdad
                suma = np.convolve(col, np.ones(ventana), mode="valid")
                # preferencia por el centro (el sujeto suele estar ahí; destellos y líneas de velocidad, no)
                pos = (np.arange(len(suma)) + ventana / 2) / W_AN
                pesada = suma * np.exp(-((pos - 0.5) ** 2) / (2 * 0.26 ** 2))
                k = int(np.argmax(pesada))
                k_prev = int(round(previo * W_AN - ventana / 2))
                k_prev = max(0, min(len(suma) - 1, k_prev))
                # histéresis: solo se mueve si allí hay CLARAMENTE más acción que donde ya está
                if suma[k] > 1.3 * suma[k_prev] + 1e-6:
                    x = (k + ventana / 2) / W_AN
                    usados_mov += 1
        xs.append(previo if x is None else x)
        previo = xs[-1]
    if xs and usados_cara + usados_mov:
        primero = next((x for x in xs if x != 0.5), 0.5)     # el inicio arranca donde empieza la acción
        xs = [primero if (k < 2 and x == 0.5) else x for k, x in enumerate(xs)]
    xs = _suavizar(xs)
    lim = ancho / 2
    xs = [round(min(1 - lim, max(lim, x)), 4) for x in xs]
    metodo = ("cara" if usados_cara >= usados_mov else "acción") if usados_cara + usados_mov else "centro"
    out = {"t": [round(k / FPS, 3) for k in range(n)], "x": xs, "metodo": metodo}
    f.write_text(json.dumps(out), encoding="utf-8")
    return out


def expresion_x(tr, vel, iw="iw", ow="ow", max_puntos=48):
    """Expresión de ffmpeg para crop x (en píxeles) que sigue la trayectoria. t = segundos del clip YA acelerado
    o ralentizado (la trayectoria está en segundos del original: t_original = t * vel)."""
    ts, xs = tr["t"], tr["x"]
    if len(ts) > max_puntos:                                 # menos puntos = expresión más corta
        idx = np.linspace(0, len(ts) - 1, max_puntos).round().astype(int)
        ts, xs = [ts[i] for i in idx], [xs[i] for i in idx]
    if len(ts) == 1 or max(xs) - min(xs) < 0.005:
        return f"{xs[0]:.4f}*{iw}-{ow}/2"
    expr = f"{xs[-1]:.4f}"
    for k in range(len(ts) - 2, -1, -1):                      # se arma de atrás hacia adelante (if anidados)
        t0, t1 = ts[k] / vel, ts[k + 1] / vel
        x0, x1 = xs[k], xs[k + 1]
        tramo = f"{x0:.4f}+{(x1 - x0) / max(1e-3, t1 - t0):.5f}*(t-{t0:.3f})"
        expr = f"if(lt(t\\,{t1:.3f})\\,{tramo}\\,{expr})"
    return f"({expr})*{iw}-{ow}/2"
