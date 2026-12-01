"""
motion_pro.py  ->  guárdalo en  tools/motion_pro.py

Sube el nivel del motor de animación (animaciones.py) SIN reescribirlo:

  1. MOTION BLUR real en todas las capas (ElemCapa) cuando se mueven rápido.
  2. Entradas nuevas con física de resorte (rebote suave, como After Effects):
        "resorte", "caer_rot", "latigo", "subir_blur"
  3. Títulos palabra por palabra (tipografía cinética) con entrada escalonada.
  4. Fondo con PARALLAX 2.5D usando un mapa de profundidad (Depth Anything).
     Si no está instalado transformers/torch, usa el fondo normal (no rompe nada).
  5. Bloom (resplandor en las luces) + aberración cromática leve sobre cada cuadro.

Uso: llama a  activar()  una sola vez (escenas.py ya lo hace).
"""
import math

import numpy as np
from PIL import Image, ImageChops, ImageFilter

from tools import animaciones as A
from tools.animaciones import ALTO, ANCHO, FPS, ElemCapa, Fondo, clamp, render_texto

try:
    import cv2
except ImportError:  # parallax desactivado si no hay opencv
    cv2 = None

# ---------------------------------------------------------------------------
# Ajustes (puedes tocarlos)
# ---------------------------------------------------------------------------
OBTURADOR = 1.0        # largo de la estela del motion blur, en cuadros (0 = apagado)
BLUR_MIN_PX = 6.0      # por debajo de esta velocidad (px/cuadro) no se aplica blur
BLUR_MAX_MUESTRAS = 9  # más muestras = más suave pero más lento
BLOOM_FUERZA = 0.38    # 0 = apagado
BLOOM_UMBRAL = 200
ABERRACION_PX = 2      # separación RGB en px (0 = apagado)
PARALLAX_AMP = 44      # px de desplazamiento entre lo más cercano y lo más lejano

NUEVAS_ENTRADAS = ["resorte", "caer_rot", "latigo", "subir_blur"]


# ---------------------------------------------------------------------------
# 1) Entradas con resorte
# ---------------------------------------------------------------------------
def resorte(x, ciclos=1.6, amort=5.2):
    """Resorte amortiguado: pasa de 0 a 1 con rebote (overshoot ~15 %)."""
    x = clamp(x)
    if x >= 1.0:
        return 1.0
    return 1.0 - math.exp(-amort * x) * math.cos(2 * math.pi * ciclos * x)


def _e_resorte(p, s):
    r = resorte(p)
    s["escala"] = max(0.001, r)
    s["rot"] = -10 * (1 - r)
    s["alpha"] = clamp(p * 8)


def _e_caer_rot(p, s):
    r = resorte(p, ciclos=1.2, amort=4.6)
    s["dy"] = -(1 - r) * 760
    s["rot"] = (1 - r) * 16
    s["alpha"] = clamp(p * 6)


def _e_latigo(p, s):
    r = resorte(p, ciclos=1.4, amort=4.8)
    s["dx"] = -(1 - r) * ANCHO * 0.95
    s["rot"] = -(1 - r) * 18
    s["alpha"] = clamp(p * 6)


def _e_subir_blur(p, s):
    e = 1 - (1 - p) ** 5
    s["dy"] = (1 - e) * 460
    s["alpha"] = clamp(p * 5)


_NUEVAS = {"resorte": _e_resorte, "caer_rot": _e_caer_rot,
           "latigo": _e_latigo, "subir_blur": _e_subir_blur}


# ---------------------------------------------------------------------------
# 2) Motion blur por acumulación de sub-cuadros
# ---------------------------------------------------------------------------
def _velocidad(self, s0, s1):
    """Píxeles que se mueve la capa entre dos instantes (posición + escala + giro)."""
    mayor = max(self.w, self.h)
    v = math.hypot(s1["dx"] - s0["dx"], s1["dy"] - s0["dy"])
    v += abs(s1["escala"] - s0["escala"]) * mayor * 0.5
    v += abs(math.radians(s1["rot"] - s0["rot"])) * mayor * 0.5
    v += abs(math.radians(s1["ry"] - s0["ry"])) * self.w * 0.5
    return v


def _hacer_pintar_con_blur(pintar_orig):
    def pintar(self, frame, t):
        if OBTURADOR <= 0:
            return pintar_orig(self, frame, t)
        s1 = self._estado(t)
        dt = OBTURADOR / FPS
        s0 = self._estado(t - dt) if s1 is not None else None
        if s1 is None or s0 is None or s1["glitch"] > 0.03:
            return pintar_orig(self, frame, t)
        v = _velocidad(self, s0, s1)
        if v < BLUR_MIN_PX:
            return pintar_orig(self, frame, t)
        n = int(min(BLUR_MAX_MUESTRAS, max(3, v / 6 + 2)))
        acc = np.zeros((frame.height, frame.width, 3), np.float32)
        for k in range(n):
            tmp = frame.copy()
            pintar_orig(self, tmp, t - dt * k / (n - 1))
            acc += np.asarray(tmp)
        frame.paste(Image.fromarray((acc / n).astype(np.uint8)))
    return pintar
# NOTA: las capas que tienen su propio pintar() (giro de moneda, fuego, 3D) no llevan blur.


# ---------------------------------------------------------------------------
# 3) Acabado de cámara: bloom + aberración cromática
# ---------------------------------------------------------------------------
def bloom(img, fuerza=None, umbral=None, aberracion=None):
    fuerza = BLOOM_FUERZA if fuerza is None else fuerza
    umbral = BLOOM_UMBRAL if umbral is None else umbral
    aberracion = ABERRACION_PX if aberracion is None else aberracion
    w, h = img.size
    if fuerza > 0:
        peq = np.asarray(img.resize((w // 4, h // 4), Image.BILINEAR)).astype(np.float32)
        m = np.clip((peq.max(axis=2, keepdims=True) - umbral) / max(1, 255 - umbral), 0, 1)
        luz = Image.fromarray((peq * m).astype(np.uint8)).filter(ImageFilter.GaussianBlur(7))
        luz = luz.resize((w, h), Image.BILINEAR).point(lambda v: int(min(255, v * fuerza * 2.2)))
        img = ImageChops.screen(img, luz)
    if aberracion > 0:
        r, g, b = img.split()
        r = ImageChops.offset(r, aberracion, 0)
        b = ImageChops.offset(b, -aberracion, 0)
        img = Image.merge("RGB", (r, g, b))
    return img


# ---------------------------------------------------------------------------
# 4) Títulos palabra por palabra
# ---------------------------------------------------------------------------
def _nucleo(capa):
    """Caja del texto sin el resplandor/sombra (para poder pegar palabras sin huecos)."""
    a = capa.split()[3].point(lambda v: 255 if v > 150 else 0)
    return a.getbbox() or (0, 0, capa.width, capa.height)


def titulo_palabras(texto, tam, ancho, estilo, cx, cy, paso=0.09, **anim):
    """
    Devuelve una lista de ElemCapa (una por palabra) que entran escalonadas.
    `estilo` son los mismos argumentos de render_texto (relleno, borde, glow...).
    `anim`: t_in, t_out, entrada, salida, dur_in, dur_out, idle_dy, brillo...
    """
    t_in = anim.pop("t_in", 0.3)
    entrada = anim.pop("entrada", "resorte")
    estilo = dict(estilo)
    estilo.pop("rol", None)
    palabras = texto.split()
    if not palabras:
        return []
    capas = []
    for p in palabras:
        c = render_texto(p, tam, ancho, max_lineas=1, **estilo)
        capas.append((c, _nucleo(c)))

    gap = tam * 0.26
    lineas, actual, w_act = [], [], 0.0
    for c, b in capas:
        wb = b[2] - b[0]
        if actual and w_act + gap + wb > ancho:
            lineas.append(actual)
            actual, w_act = [], 0.0
        w_act += (gap if actual else 0) + wb
        actual.append((c, b, wb))
    lineas.append(actual)

    paso_y = tam * 1.05
    elementos, i = [], 0
    for li, linea in enumerate(lineas):
        total = sum(wb for _, _, wb in linea) + gap * (len(linea) - 1)
        x = cx - total / 2
        yc = cy + (li - (len(lineas) - 1) / 2) * paso_y
        for c, b, wb in linea:
            core_cx = x + wb / 2
            core_cy = yc
            off_x = c.width / 2 - (b[0] + b[2]) / 2
            off_y = c.height / 2 - (b[1] + b[3]) / 2
            ent = entrada if entrada else NUEVAS_ENTRADAS[i % len(NUEVAS_ENTRADAS)]
            elementos.append(ElemCapa(c, core_cx + off_x, core_cy + off_y,
                                      t_in=t_in + i * paso, entrada=ent, **anim))
            x += wb + gap
            i += 1
    return elementos


# ---------------------------------------------------------------------------
# 5) Fondo con parallax 2.5D
# ---------------------------------------------------------------------------
_DEPTH_PIPE = None
_CACHE_PROF = {}
_GRID = {}


def estimar_profundidad(imagen):
    """Mapa de profundidad (claro = cerca) con Depth Anything V2 Small. None si no se puede."""
    global _DEPTH_PIPE
    clave = hash(imagen.convert("RGB").resize((32, 32)).tobytes())
    if clave in _CACHE_PROF:
        return _CACHE_PROF[clave]
    prof = None
    try:
        if _DEPTH_PIPE is None:
            from transformers import pipeline
            _DEPTH_PIPE = pipeline("depth-estimation",
                                   model="depth-anything/Depth-Anything-V2-Small-hf")
        d = _DEPTH_PIPE(imagen.convert("RGB"))["depth"]
        prof = d.convert("L").resize(imagen.size, Image.BILINEAR)
    except Exception:  # noqa: BLE001  (sin torch/transformers, sin internet, etc.)
        prof = None
    _CACHE_PROF[clave] = prof
    return prof


class FondoParallax(Fondo):
    """Igual que Fondo (zoom, paneo, temblor, impactos) + desplazamiento por profundidad."""

    def __init__(self, imagen, profundidad, amp=PARALLAX_AMP, sentido=1, **kw):
        super().__init__(imagen, **kw)
        self._prof = Fondo(profundidad.convert("RGB").resize(imagen.size), **kw)
        self._prof.impactos = self.impactos   # mismo temblor -> profundidad alineada
        self.amp, self.sentido = amp, sentido

    def frame(self, t, dur):
        base = super().frame(t, dur)
        if cv2 is None:
            return base
        d = np.asarray(self._prof.frame(t, dur).convert("L"), np.float32) / 255.0 - 0.5
        d = cv2.GaussianBlur(d, (0, 0), 7)
        p = clamp(t / dur)
        ox = self.amp * (p * 2 - 1) * self.sentido
        oy = self.amp * 0.35 * math.sin(p * math.pi)
        if "g" not in _GRID:
            yy, xx = np.mgrid[0:ALTO, 0:ANCHO].astype(np.float32)
            _GRID["g"] = (xx, yy)
        xx, yy = _GRID["g"]
        out = cv2.remap(np.asarray(base), xx + d * 2 * ox, yy + d * 2 * oy,
                        cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        return Image.fromarray(out)


def fondo_pro(imagen, **kw):
    """Fondo con parallax si hay mapa de profundidad; si no, el Fondo normal de siempre."""
    if cv2 is not None:
        prof = estimar_profundidad(imagen)
        if prof is not None:
            return FondoParallax(imagen, prof, sentido=1 if kw.get("semilla", 0) % 2 else -1, **kw)
    return Fondo(imagen, **kw)


# ---------------------------------------------------------------------------
# Activación (monkeypatch limpio, una sola vez)
# ---------------------------------------------------------------------------
_ACTIVO = False


def activar():
    global _ACTIVO
    if _ACTIVO:
        return
    _ACTIVO = True

    entrada_orig = A._entrada

    def entrada_ext(nombre, p, s, el):
        f = _NUEVAS.get(nombre)
        if f:
            f(p, s)
        else:
            entrada_orig(nombre, p, s, el)

    A._entrada = entrada_ext
    ElemCapa.pintar = _hacer_pintar_con_blur(ElemCapa.pintar)

    grano_orig = A.Acabado.grano
    A.Acabado.grano = lambda self, img, i: grano_orig(self, bloom(img), i)