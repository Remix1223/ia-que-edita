"""
CARAS en un cuadro (anime y personas reales), en tu PC y gratis.

    from tools import caras as CA
    CA.en_video("pelea.mp4", 61.0)      # [(x0, y0, x1, y1, score), ...] normalizadas 0-1 respecto al cuadro

- Anime / dibujos: modelo YOLO «anime_face_detection» v1.4_s de deepghs (Hugging Face, licencia MIT, 44 MB).
  Se descarga UNA vez a %TEMP%/luna_caras. ~0,3 s por cuadro en CPU.
- Personas reales: YuNet de OpenCV (el mismo de tools/seguimiento.py).
Si no hay internet para la primera descarga, se usa solo YuNet (y si tampoco, no hay caras: nunca se rompe nada).
"""
import subprocess
import tempfile
from pathlib import Path

import numpy as np

CACHE = Path(tempfile.gettempdir()) / "luna_caras"
URL_ANIME = "https://huggingface.co/deepghs/anime_face_detection/resolve/main/face_detect_v1.4_s/model.onnx"
UMBRAL_ANIME = 0.307          # el del threshold.json del modelo (mejor F1)
LADO = 640

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

_sesion = None
_yunet = None


def _anime():
    global _sesion
    if _sesion is None:
        _sesion = False
        try:
            import onnxruntime as ort
            modelo = CACHE / "model.onnx"
            if not modelo.is_file() or modelo.stat().st_size < 10_000_000:
                import os
                import urllib.request
                CACHE.mkdir(parents=True, exist_ok=True)
                urllib.request.urlretrieve(URL_ANIME, str(modelo) + ".tmp")
                os.replace(str(modelo) + ".tmp", modelo)
            _sesion = ort.InferenceSession(str(modelo), providers=["CPUExecutionProvider"])
        except Exception:  # noqa: BLE001
            _sesion = False
    return _sesion or None


def _iou_grande(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy > 0.4 * min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))


def detectar(img):
    """img = RGB uint8 (alto, ancho, 3). -> lista de cajas normalizadas (x0, y0, x1, y1, score)."""
    h, w = img.shape[:2]
    cajas = []
    s = _anime()
    if s is not None:
        import cv2
        f = LADO / max(h, w)
        nw, nh = int(round(w * f / 32)) * 32, int(round(h * f / 32)) * 32
        x = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA).astype(np.float32).transpose(2, 0, 1)[None] / 255
        p = s.run(None, {s.get_inputs()[0].name: x})[0][0]
        p = p.T if p.shape[0] < p.shape[1] else p
        for cx, cy, bw, bh, sc in sorted(p[p[:, 4] > UMBRAL_ANIME][:, :5].tolist(), key=lambda r: -r[4]):
            b = ((cx - bw / 2) / nw, (cy - bh / 2) / nh, (cx + bw / 2) / nw, (cy + bh / 2) / nh, sc)
            if not any(_iou_grande(b, c) for c in cajas):
                cajas.append(b)
    global _yunet
    if _yunet is None:
        from tools import seguimiento as SG
        _yunet = SG._caras() or False
    if _yunet:
        import cv2
        from tools import seguimiento as SG
        bgr = cv2.cvtColor(cv2.resize(img, (SG.W_CARA, SG.H_CARA)), cv2.COLOR_RGB2BGR)
        _ok, cs = _yunet.detect(bgr)
        for c in (cs if cs is not None else []):
            b = (c[0] / SG.W_CARA, c[1] / SG.H_CARA, (c[0] + c[2]) / SG.W_CARA, (c[1] + c[3]) / SG.H_CARA, float(c[-1]))
            if not any(_iou_grande(b, d) for d in cajas):
                cajas.append(b)
    return [tuple(round(float(v), 4) for v in b) for b in cajas]


_tamanos = {}


def cuadro(ruta, t, ancho=640):
    """Un cuadro del video (RGB) a «ancho» píxeles, o None."""
    ruta = str(ruta)
    if ruta not in _tamanos:
        from tools.proyecto import info_medio
        inf = info_medio(ruta)
        _tamanos[ruta] = (inf["w"], inf["h"])
    sw, sh = _tamanos[ruta]
    if not sw or not sh:
        return None
    w, h = ancho, int(round(ancho * sh / sw / 2)) * 2
    r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", ruta, "-frames:v", "1",
                        "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, timeout=60)
    if len(r.stdout) < w * h * 3:
        return None
    return np.frombuffer(r.stdout[: w * h * 3], np.uint8).reshape(h, w, 3)


def en_video(ruta, t, min_alto=0.12):
    """Caras «protagonistas» (al menos 12 % del alto del cuadro) en el segundo t del video."""
    img = cuadro(ruta, t)
    if img is None:
        return []
    return [b for b in detectar(img) if b[3] - b[1] >= min_alto]


# ----------------------------------------------------------------------------- texto que no tapa caras
POSICIONES = ("arriba", "centro", "abajo")


def _alto_texto(t, W):
    """Alto aproximado (px) del texto dibujado."""
    from tools import texto_animado as TA
    fuente = t.get("fuente") or "anton"
    size = TA.tam_px(t["texto"], W, t.get("tamano", "grande"), fuente)
    n = len(TA._lineas(t["texto"], TA._fuente(fuente, size), W * 0.86))
    return n * size * 1.18 + size * 0.3


def banda(t, posicion, W, H):
    """(y0, y1) normalizados que ocupa el texto en esa posición (igual que motor_render._y_texto)."""
    from tools import texto_animado as TA
    h = _alto_texto(t, W)
    if TA.animado(t):                                   # se colocan por su centro
        c = {"arriba": 0.17 * H, "centro": 0.5 * H, "abajo": 0.78 * H}[posicion]
        y0 = c - h / 2
    else:
        y0 = {"arriba": 0.10 * H, "centro": (H - h) / 2, "abajo": 0.72 * H}[posicion]
    return max(0.0, y0 / H), min(1.0, (y0 + h) / H)


def _a_salida(p, clip, t_src, cajas, W, H):
    """Cajas del video original -> normalizadas en el cuadro final, según el relleno."""
    m = p.d["medios"][clip["medio"]]
    sw, sh = m.get("w") or 0, m.get("h") or 0
    if not sw or not sh:
        return []
    rell = p.d.get("relleno")
    out = []
    if rell in ("recorte", "seguir") and sw / sh > W / H:
        ancho = (sh * W / H) / sw                       # fracción del ancho original que se ve
        cx = 0.5
        if rell == "seguir":
            try:
                from tools import seguimiento as SG
                tr = SG.trayectoria(m["ruta"], clip["desde"], clip["hasta"], ancho)
                cx = float(np.interp(t_src - clip["desde"], tr["t"], tr["x"]))
            except Exception:  # noqa: BLE001
                cx = 0.5
        cx = min(1 - ancho / 2, max(ancho / 2, cx))
        x0 = cx - ancho / 2
        for b in cajas:
            nx0, nx1 = (b[0] - x0) / ancho, (b[2] - x0) / ancho
            if nx1 > 0.05 and nx0 < 0.95:               # la cara se ve en el recorte
                out.append((max(0, nx0), b[1], min(1, nx1), b[3]))
    else:                                               # video entero (fondo desenfocado o negro)
        alto = min(1.0, W * sh / sw / H)
        top = (1 - alto) / 2
        out = [(b[0], top + b[1] * alto, b[2], top + b[3] * alto) for b in cajas]
    return out


def _choque(bnd, cajas):
    """Cuánto tapa la banda del texto: los ojos pesan mucho, el resto de la cara poco."""
    y0, y1 = bnd
    tot = 0.0
    for x0, fy0, x1, fy1 in cajas:
        hf = fy1 - fy0
        ojos = (fy0 + 0.25 * hf, fy0 + 0.6 * hf)
        tot += 3.0 * max(0.0, min(y1, ojos[1]) - max(y0, ojos[0])) / max(1e-3, ojos[1] - ojos[0])
        tot += 0.6 * max(0.0, min(y1, fy1) - max(y0, fy0)) / max(1e-3, hf)
    return tot


def posicion_libre(p, t, W=None, H=None, muestras=3):
    """-> (posicion, caras_vistas). La posición del texto t (dict de la pista texto) que menos tapa caras."""
    if W is None:
        W, H = p.tamano()
    cajas = []
    a, b = float(t["en"]), float(t["en"]) + float(t["dur"])
    negro = min([e["en"] + 0.3 for e in p.pistas["efectos"] if e["tipo"] == "fundido_negro"] + [1e9])
    b = min(b, negro)                                   # lo que ya está en negro no tiene caras que tapar
    if b <= a:
        return t.get("posicion") or "centro", 0
    for k in range(muestras):
        tl = a + (b - a) * (k + 0.5) / muestras
        clip, t_src = p.linea_a_fuente(tl)
        if clip is None:
            continue
        ruta = p.d["medios"][clip["medio"]]["ruta"]
        try:
            cajas += _a_salida(p, clip, t_src, en_video(ruta, t_src), W, H)
        except Exception:  # noqa: BLE001
            continue
    actual = t.get("posicion") or "centro"
    if not cajas:
        return actual, 0
    costo = {pos: _choque(banda(t, pos, W, H), cajas) for pos in POSICIONES}
    if costo[actual] < 0.3:                              # ya está bien donde la puso: no se mueve
        return actual, len(cajas)
    orden = sorted(POSICIONES, key=lambda pos: (costo[pos], pos != actual, pos == "centro"))
    return orden[0], len(cajas)
