"""
Recorte del personaje en cada cuadro, para poner las palabras DETRÁS de él (efecto de los AMV épicos).

    from tools import recorte
    r = recorte.Recortador()              # None-safe: r.ok dice si se puede
    mascara = r.mascara(imagen_pil)       # PIL "L": 255 = personaje, 0 = fondo  (o None si no conviene)

Usa rembg con el modelo «u2net» (el que mejor recortó personajes de anime y personas en las pruebas).
La primera vez descarga el modelo (~170 MB). Instalar:   pip install "rembg[cpu]"
Si la máscara tapa casi todo el cuadro o casi nada, devuelve None: así la palabra va delante y se lee.
"""
import os

import numpy as np
from PIL import Image, ImageFilter

MODELO = os.getenv("LUNA_MODELO_RECORTE", "u2net")
ANCHO_ANALISIS = 400            # se recorta en pequeño (rápido) y la máscara se agranda


class Recortador:
    def __init__(self, modelo=MODELO):
        self.ok, self.motivo, self._ses, self.gpu = False, "", None, None
        try:
            # 2 recortes van en paralelo: cada uno con la mitad de los núcleos (si no, se estorban entre ellos)
            os.environ.setdefault("OMP_NUM_THREADS", str(max(1, (os.cpu_count() or 2) // 2)))
            from rembg import new_session
            self._ses = new_session(modelo)
            self.ok = True
            try:
                prov = self._ses.inner_session.get_providers()
                self.gpu = next((p.replace("ExecutionProvider", "") for p in prov
                                 if p.startswith(("CUDA", "Dml", "ROCM", "CoreML", "OpenVINO"))), None)
            except Exception:  # noqa: BLE001
                self.gpu = None
        except ImportError:
            self.motivo = ('Para poner las palabras detrás del personaje instala el recortador: '
                           'pip install "rembg[cpu]"')
        except Exception as e:  # noqa: BLE001
            self.motivo = f"No pude cargar el recortador ({e.__class__.__name__}: {str(e)[:100]})"

    def mascara(self, img, min_cubre=0.03, max_cubre=0.6):
        """Máscara del personaje del tamaño de `img`, o None si no hay un personaje claro."""
        if not self.ok:
            return None
        from rembg import remove
        w, h = img.size
        chico = img.convert("RGB").resize((ANCHO_ANALISIS, max(2, int(h * ANCHO_ANALISIS / w))), Image.BILINEAR)
        try:
            m = remove(chico, session=self._ses, only_mask=True)
        except Exception:  # noqa: BLE001
            return None
        a = np.asarray(m, np.float32) / 255.0
        cubre = float((a > 0.5).mean())
        if cubre < min_cubre or cubre > max_cubre:
            return None
        # bordes limpios: se endurece un poco y se suaviza el filo
        a = np.clip((a - 0.25) / 0.5, 0, 1)
        m = Image.fromarray((a * 255).astype(np.uint8)).resize((w, h), Image.BILINEAR)
        return m.filter(ImageFilter.GaussianBlur(1.2))


_UNO = {}


def recortador():
    """Un solo recortador para todo el programa (cargar el modelo tarda unos segundos)."""
    if "r" not in _UNO:
        _UNO["r"] = Recortador()
    return _UNO["r"]
