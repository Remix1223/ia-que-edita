"""
RECORTAR A LA PERSONA (gratis, en tu PC): MediaPipe Selfie Segmentation en ONNX (Apache 2.0, 462 KB).
Medido en esta PC: ~13 ms por cuadro (rembg tardaba 1,85 s). Solo sirve con PERSONAS REALES; en anime falla.

Para el «texto detrás»: se calcula la silueta de la persona en cada cuadro DEL VIDEO FINAL (con el mismo
encuadre que el render) y a las letras se les quita esa silueta, así la persona queda delante del texto.

    from tools import recorte_persona as RP
    m = RP.mascara(rgb)                         # float32 HxW 0..1 (1 = persona)
    for k, m in RP.mascaras_linea(p, 3.0, 5.0, 30, 1080, 1920): ...
"""
import os
import subprocess
import tempfile
import urllib.request
from pathlib import Path

import numpy as np

URL = "https://huggingface.co/onnx-community/mediapipe_selfie_segmentation/resolve/main/onnx/model.onnx"
CARPETA = Path(tempfile.gettempdir()) / "luna_recorte"
LADO = 256
ALTO_FUENTE = 360                # se lee el video a esta altura (sobra para una máscara de 256)
_sesion = None


def _ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _modelo():
    global _sesion
    if _sesion is None:
        import onnxruntime as ort
        CARPETA.mkdir(parents=True, exist_ok=True)
        ruta = CARPETA / "selfie.onnx"
        if not ruta.is_file() or ruta.stat().st_size < 100_000:
            tmp = ruta.with_suffix(".part")
            urllib.request.urlretrieve(URL, tmp)
            os.replace(tmp, ruta)
        _sesion = ort.InferenceSession(str(ruta), providers=["CPUExecutionProvider"])
    return _sesion


def mascara(rgb):
    """rgb uint8 HxWx3 -> float32 HxW (1 = persona), suavizada en el borde."""
    import cv2
    h, w = rgb.shape[:2]
    x = cv2.resize(rgb, (LADO, LADO), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    a = _modelo().run(None, {"pixel_values": x.transpose(2, 0, 1)[None]})[0][0, 0]
    a = np.clip((a - 0.25) / 0.5, 0, 1)                  # más decidido: el modelo da bordes grises
    a = cv2.GaussianBlur(a, (5, 5), 0)
    return cv2.resize(a, (w, h), interpolation=cv2.INTER_LINEAR)


def _leer(ruta, desde, n, fps_fuente, alto):
    """n cuadros del video original desde «desde», a fps_fuente, con altura «alto»."""
    from tools.proyecto import info_medio
    inf = info_medio(ruta)
    sw, sh = inf["w"] or 16, inf["h"] or 9
    w = int(round(alto * sw / sh / 2)) * 2
    r = subprocess.run([_ffmpeg(), "-v", "error", "-ss", f"{max(0.0, desde):.3f}", "-i", str(ruta),
                        "-vf", f"fps={fps_fuente:.5f},scale={w}:{alto}", "-frames:v", str(n),
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=600)
    tam = w * alto * 3
    cuadros = [np.frombuffer(r.stdout[i * tam:(i + 1) * tam], np.uint8).reshape(alto, w, 3)
               for i in range(len(r.stdout) // tam)]
    while cuadros and len(cuadros) < n:                  # al final del video pueden faltar 1-2: se repite el último
        cuadros.append(cuadros[-1])
    return cuadros


def _encuadrar(p, clip, t_src, img, wo, ho):
    """Cuadro del video original -> como se ve en el video final (mismo encuadre que motor_render)."""
    import cv2
    m = p.d["medios"][clip["medio"]]
    h, w = img.shape[:2]
    rell = p.d.get("relleno")
    if rell in ("recorte", "seguir"):
        if w / h > wo / ho:                              # sobra ancho: se elige una franja
            ancho = h * wo / ho / w
            cx = 0.5
            if rell == "seguir":
                try:
                    from tools import seguimiento as SG
                    tr = SG.trayectoria(m["ruta"], clip["desde"], clip["hasta"], ancho)
                    cx = float(np.interp(t_src - clip["desde"], tr["t"], tr["x"]))
                except Exception:  # noqa: BLE001
                    cx = 0.5
            cx = min(1 - ancho / 2, max(ancho / 2, cx))
            x0 = int(round((cx - ancho / 2) * w))
            img = img[:, x0:x0 + max(2, int(round(ancho * w)))]
        else:                                            # sobra alto: franja del centro
            alto = w * ho / wo / h
            y0 = int(round((1 - alto) / 2 * h))
            img = img[y0:y0 + max(2, int(round(alto * h)))]
        return cv2.resize(img, (wo, ho), interpolation=cv2.INTER_AREA)
    # desenfoque / negro: el video entero centrado (el fondo no es persona)
    f = min(wo / w, ho / h)
    nw, nh = max(2, int(w * f)), max(2, int(h * f))
    out = np.zeros((ho, wo, 3), np.uint8)
    x0, y0 = (wo - nw) // 2, (ho - nh) // 2
    out[y0:y0 + nh, x0:x0 + nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    return out


def mascaras_linea(p, a, b, fps, W, H, ancho=360):
    """Una máscara (float32, tamaño ancho x alto proporcional a W x H) por cuadro de la línea de tiempo en [a, b).
    -> lista. Suavizada en el tiempo para que el borde no tiemble."""
    wo = ancho
    ho = int(round(ancho * H / W / 2)) * 2
    n = max(1, int(round((b - a) * fps)))
    tiempos = [a + k / fps for k in range(n)]
    # tramos seguidos del mismo clip: UNA lectura de ffmpeg por tramo
    tramos = []
    for k, t in enumerate(tiempos):
        clip, t_src = p.linea_a_fuente(min(t, p.duracion() - 1e-3))
        if clip is None:
            tramos.append((None, k, k, None))
            continue
        if tramos and tramos[-1][0] is not None and tramos[-1][0]["id"] == clip["id"] and tramos[-1][2] == k - 1:
            c, k0, _k1, t0 = tramos[-1]
            tramos[-1] = (c, k0, k, t0)
        else:
            tramos.append((clip, k, k, t_src))
    out = [None] * n
    for clip, k0, k1, t0 in tramos:
        if clip is None:
            out[k0] = np.zeros((ho, wo), np.float32)
            continue
        vel = clip.get("velocidad", 1.0)
        ruta = p.d["medios"][clip["medio"]]["ruta"]
        cuadros = _leer(ruta, t0, k1 - k0 + 1, fps * vel, ALTO_FUENTE)
        for i, img in enumerate(cuadros[:k1 - k0 + 1]):
            t_src = t0 + i * vel / fps
            out[k0 + i] = mascara(_encuadrar(p, clip, t_src, img, wo, ho))
    prev = None
    for k in range(n):
        if out[k] is None:
            out[k] = prev if prev is not None else np.zeros((ho, wo), np.float32)
        elif prev is not None and out[k].shape == prev.shape:
            out[k] = 0.65 * out[k] + 0.35 * prev
        prev = out[k]
    return out


def hay_persona(mascaras, minimo=0.03):
    """¿Se ve una persona en al menos la mitad de los cuadros?"""
    if not mascaras:
        return False
    vistos = sum(float((m > 0.5).mean()) >= minimo for m in mascaras)
    return vistos >= 0.5 * len(mascaras)
