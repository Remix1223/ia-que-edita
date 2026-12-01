"""
Detecta la cámara del streamer (su cara) para armar los diseños solos.

    detectar(ruta, inicio, dur) -> {"cara": (cx, cy, w, h) en fracción 0-1, "cam": (x, y, w, h) recuadro sugerido,
                                    "foco": 0-1, "grande": bool, "confianza": 0-1}  o  None si no hay cara.

- "cam" sirve para el diseño Dividido (el recuadro de la cámara dentro del video original).
- "foco" sirve para el diseño Enfoque (hacia dónde mirar para dejar la cara al centro).
- "grande" = la cara ocupa buena parte del cuadro (cámara a pantalla completa, no un recuadro pequeño).
Usa los detectores que trae OpenCV (sin descargar nada).
"""
import subprocess

import numpy as np

from .utilidades import ffmpeg

W_MUESTRA = 640


def _cuadros(ruta, inicio, dur, n=8):
    """n cuadros repartidos en el clip, a 640 px de ancho."""
    out = []
    for i in range(n):
        t = inicio + dur * (i + 0.5) / n
        r = subprocess.run([ffmpeg(), "-v", "error", "-ss", f"{t:.2f}", "-i", str(ruta), "-frames:v", "1",
                            "-vf", f"scale={W_MUESTRA}:-2", "-f", "image2pipe", "-vcodec", "png", "-"],
                           capture_output=True, timeout=60)
        if r.stdout:
            out.append(r.stdout)
    return out


def _buscador():
    """Función gris -> lista de caras (x, y, w, h). Usa OpenCV si trae sus detectores; si no, scikit-image."""
    import os
    try:
        import cv2
        rutas = [os.path.join(cv2.data.haarcascades, n)
                 for n in ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt2.xml")]
        clasif = [cv2.CascadeClassifier(r) for r in rutas if os.path.exists(r)]
        if clasif:
            def con_cv2(g):
                g = cv2.equalizeHist(g)
                for c in clasif:
                    f = c.detectMultiScale(g, scaleFactor=1.1, minNeighbors=6,
                                           minSize=(max(28, g.shape[1] // 40),) * 2)
                    if len(f):
                        return [tuple(map(float, r)) for r in f]
                return []
            return con_cv2
    except Exception:  # noqa: BLE001
        pass
    try:
        from skimage import data
        from skimage.feature import Cascade
        det = Cascade(data.lbp_frontal_face_cascade_filename())

        def con_skimage(g):
            f = det.detect_multi_scale(img=g, scale_factor=1.2, step_ratio=1, min_size=(28, 28),
                                       max_size=(g.shape[1] // 2, g.shape[0]))
            return [(float(d["c"]), float(d["r"]), float(d["width"]), float(d["height"])) for d in f]
        return con_skimage
    except Exception:  # noqa: BLE001
        return None


def _gris(png):
    try:
        import cv2
        return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
    except Exception:  # noqa: BLE001
        import io
        from PIL import Image
        return np.asarray(Image.open(io.BytesIO(png)).convert("L"))


def detectar_en_imagenes(imagenes_png):
    buscar = _buscador()
    if buscar is None:
        return None
    caras, (H, W) = [], (0, 0)
    for png in imagenes_png:
        img = _gris(png)
        if img is None:
            continue
        H, W = img.shape
        f = buscar(np.ascontiguousarray(img))
        if len(f):
            x, y, w, h = max(f, key=lambda r: r[2] * r[3])
            caras.append((x + w / 2, y + h / 2, w, h))
    if len(caras) < max(2, len(imagenes_png) // 4) or not W:
        return None
    a = np.array(caras)
    mediana = np.median(a, axis=0)
    # la cara tiene que estar más o menos fija entre cuadros (una cámara de streamer no se mueve)
    estable = np.mean(np.abs(a[:, 0] - mediana[0]) < W * 0.08)
    cx, cy, w, h = mediana
    grande = (w / W) > 0.16
    # recuadro de la cámara: alrededor de la cara, con aire para hombros y fondo (proporción ~ 1080x760)
    cw = min(1.0, (w * (2.1 if not grande else 1.6)) / W)
    ch = min(1.0, cw * (W / H) * 760 / 1080)
    x0 = float(np.clip(cx / W - cw / 2, 0, 1 - cw))
    y0 = float(np.clip(cy / H - ch * 0.42, 0, 1 - ch))
    # foco para recortar a vertical 1080x1920 dejando la cara en el centro
    ancho_vert = (W / H) * 1920
    foco = float(np.clip((cx / W * ancho_vert - 540) / max(1.0, ancho_vert - 1080), 0, 1)) if ancho_vert > 1080 else 0.5
    conf = round(float(len(caras) / len(imagenes_png)) * (1.0 if estable > 0.6 else 0.6), 2)
    return {"cara": (cx / W, cy / H, w / W, h / H), "cam": (round(x0, 3), round(y0, 3), round(cw, 3), round(ch, 3)),
            "foco": round(foco, 3), "grande": bool(grande), "confianza": conf}


def detectar(ruta, inicio=0.0, dur=20.0):
    try:
        return detectar_en_imagenes(_cuadros(ruta, inicio, dur))
    except Exception:  # noqa: BLE001
        return None
