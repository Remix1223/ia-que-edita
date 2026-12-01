"""
Motor de animación para los reels de la tienda.
Todo se dibuja con Pillow + numpy y se entrega a moviepy como clips.

Incluye:
- Texto con relleno degradado, borde, resplandor y EXTRUSIÓN 3D.
- Giros 3D con perspectiva real (flip3d).
- Letrero colgante que cae con rebote ("pum") y se balancea.
- Entradas y salidas variadas (pop, zoom, giro 3D, elástico, caída, barrido...).
- Cámara con zoom/paneo suave + temblor de cámara en mano + golpe de impacto.
- Acabado: viñeta, scrim para legibilidad y grano de película.
- Insignia (moneda) que gira en 3D, chips con icono, pastilla y fila de confianza.
- Corte con flash + barrido dorado + golpe de cámara al inicio de cada escena.
"""
import math
import os
import random
import re

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps
from moviepy import VideoClip

from tools import fuentes as F
from tools.marca import BLANCO, NEGRO, ORO, ORO_CLARO, ORO_OSCURO, VERDE, VERDE_OSCURO

ANCHO, ALTO, FPS = 1080, 1920, 30

# ----------------------------------------------------------------------------
# Easing
# ----------------------------------------------------------------------------


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def ease_out_cubic(x):
    x = clamp(x)
    return 1 - (1 - x) ** 3


def ease_in_cubic(x):
    x = clamp(x)
    return x ** 3


def ease_in_out(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def ease_out_back(x, s=1.70158):
    x = clamp(x)
    c3 = s + 1
    return 1 + c3 * (x - 1) ** 3 + s * (x - 1) ** 2


def ease_out_elastic(x):
    x = clamp(x)
    if x in (0.0, 1.0):
        return x
    return 2 ** (-10 * x) * math.sin((x * 10 - 0.75) * (2 * math.pi / 3)) + 1


def ease_out_bounce(x):
    x = clamp(x)
    n1, d1 = 7.5625, 2.75
    if x < 1 / d1:
        return n1 * x * x
    if x < 2 / d1:
        x -= 1.5 / d1
        return n1 * x * x + 0.75
    if x < 2.5 / d1:
        x -= 2.25 / d1
        return n1 * x * x + 0.9375
    x -= 2.625 / d1
    return n1 * x * x + 0.984375


# ----------------------------------------------------------------------------
# Fuentes y texto
# ----------------------------------------------------------------------------

def cargar_fuente(size, rol="titulo", texto=""):
    """Fuente según el estilo de letra activo (ver tools/fuentes.py)."""
    return F.cargar(size, rol, texto)


def _envolver(texto, fuente, ancho_max):
    med = ImageDraw.Draw(Image.new("L", (1, 1)))
    lineas, actual = [], ""
    for palabra in texto.split():
        prueba = (actual + " " + palabra).strip()
        if not actual or med.textlength(prueba, font=fuente) <= ancho_max:
            actual = prueba
        else:
            lineas.append(actual)
            actual = palabra
    if actual:
        lineas.append(actual)
    return lineas or [""]


def _capa(size, color, mascara):
    capa = Image.new("RGBA", size, tuple(color) + (255,))
    capa.putalpha(mascara)
    return capa


def _limpia(p):
    return "".join(ch for ch in p if ch.isalnum()).upper()


def render_texto(texto, size, ancho_max, relleno=BLANCO, relleno2=None,
                 borde=NEGRO, borde_w=0, extrusion=0, color_ext=ORO_OSCURO,
                 glow=0, glow_color=ORO, sombra=True, rol="titulo", max_lineas=3,
                 solo=None, omitir=None):
    """
    Devuelve una imagen RGBA con el texto ya estilizado.
    - Se achica solo si no cabe (otras fuentes miden distinto).
    - solo="PALABRA": dibuja SOLO esa palabra (primera coincidencia), en su lugar exacto.
    - omitir="PALABRA": dibuja todo menos esa palabra. Ambas capas miden igual,
      así se pueden apilar (la palabra con fuego va encima).
    """
    med = ImageDraw.Draw(Image.new("L", (1, 1)))
    tam = size
    while True:
        fuente = cargar_fuente(tam, rol, texto)
        lineas = _envolver(texto, fuente, ancho_max)
        anchos = [int(med.textlength(l, font=fuente)) for l in lineas]
        if (len(lineas) <= max_lineas and max(anchos) <= ancho_max * 1.03) or tam <= size * 0.4:
            break
        tam = int(tam * 0.93)
    asc, desc = fuente.getmetrics()
    alto_l = int((asc + desc) * 1.04)
    ancho_txt = max(anchos)
    pad = int(glow * 2.5 + borde_w + extrusion + 26)
    w, h = ancho_txt + 2 * pad, alto_l * len(lineas) + 2 * pad

    m_borde = Image.new("L", (w, h), 0)
    m_fill = Image.new("L", (w, h), 0)
    db, df = ImageDraw.Draw(m_borde), ImageDraw.Draw(m_fill)
    objetivo = _limpia(solo or omitir or "")
    usado = False
    espacio = med.textlength(" ", font=fuente)
    for i, linea in enumerate(lineas):
        cur = pad + (ancho_txt - anchos[i]) // 2
        y = pad + i * alto_l
        for pal in linea.split(" "):
            dibujar = True
            if objetivo:
                es = (not usado) and _limpia(pal) == objetivo
                if es:
                    usado = True
                dibujar = es if solo else (not es)
            if dibujar and pal:
                db.text((cur, y), pal, font=fuente, fill=255, stroke_width=borde_w)
                df.text((cur, y), pal, font=fuente, fill=255)
            cur += med.textlength(pal, font=fuente) + espacio

    lienzo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if sombra:
        ms = ImageChops.offset(m_borde, 7, 14).filter(ImageFilter.GaussianBlur(9))
        ms = ms.point(lambda v: int(v * 0.6))
        lienzo.alpha_composite(_capa((w, h), (0, 0, 0), ms))
    if glow:
        mg = m_borde.filter(ImageFilter.GaussianBlur(glow)).point(lambda v: min(255, int(v * 1.8)))
        lienzo.alpha_composite(_capa((w, h), glow_color, mg))
    for i in range(extrusion, 0, -1):
        k = i / extrusion
        f = 0.55 + 0.45 * (1 - k)
        col = tuple(int(c * f) for c in color_ext)
        lienzo.alpha_composite(_capa((w, h), col, ImageChops.offset(m_borde, int(i * 0.55), i)))
    if borde_w:
        lienzo.alpha_composite(_capa((w, h), borde, m_borde))

    if relleno2 is None:
        lienzo.alpha_composite(_capa((w, h), relleno, m_fill))
    else:
        grad = np.zeros((h, w, 4), np.uint8)
        t = np.linspace(0, 1, h, dtype=np.float32)[:, None]
        for i in range(3):
            grad[..., i] = relleno[i] * (1 - t) + relleno2[i] * t
        grad[..., 3] = 255
        capa = Image.fromarray(grad, "RGBA")
        capa.putalpha(m_fill)
        lienzo.alpha_composite(capa)
    return lienzo


def palabra_en_texto(texto, palabra):
    objetivo = _limpia(palabra or "")
    return bool(objetivo) and any(_limpia(p) == objetivo for p in texto.split())


# ----------------------------------------------------------------------------
# Paneles: letrero, tarjeta y botón
# ----------------------------------------------------------------------------


def _rect_gradiente(size, radio, c_top, c_bot):
    w, h = size
    grad = np.zeros((h, w, 4), np.uint8)
    t = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    for i in range(3):
        grad[..., i] = c_top[i] * (1 - t) + c_bot[i] * t
    grad[..., 3] = 255
    img = Image.fromarray(grad, "RGBA")
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), radio, fill=255)
    img.putalpha(m)
    return img


def render_letrero(titulo, subtitulo=None, ancho=900):
    """Letrero de madera/verde con borde dorado y tornillos. Devuelve (imagen, ojales)."""
    t_img = render_texto(titulo.upper(), 112, ancho - 140, relleno=ORO_CLARO, relleno2=ORO,
                         borde=(45, 28, 0), borde_w=6, extrusion=9, color_ext=ORO_OSCURO)
    s_img = (render_texto(subtitulo, 50, ancho - 160, relleno=BLANCO, borde=NEGRO,
                          borde_w=3, sombra=False, rol="cuerpo", max_lineas=2) if subtitulo else None)
    alto = t_img.height + (s_img.height + 6 if s_img else 0) + 70
    M, S = 30, 2
    W2, H2 = (ancho + 2 * M) * S, (alto + 2 * M) * S
    lienzo = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))

    ms = Image.new("L", (W2, H2), 0)
    ImageDraw.Draw(ms).rounded_rectangle(
        (M * S + 8, M * S + 24, (M + ancho) * S + 8, (M + alto) * S + 24), 90, fill=190)
    ms = ms.filter(ImageFilter.GaussianBlur(20))
    lienzo.alpha_composite(_capa(lienzo.size, (0, 0, 0), ms))

    panel = _rect_gradiente((ancho * S, alto * S), 90, (30, 76, 38), VERDE_OSCURO)
    lienzo.alpha_composite(panel, dest=(M * S, M * S))
    d = ImageDraw.Draw(lienzo)
    d.rounded_rectangle((M * S, M * S, (M + ancho) * S - 1, (M + alto) * S - 1), 90,
                        outline=ORO, width=20)
    d.rounded_rectangle((M * S + 34, M * S + 34, (M + ancho) * S - 35, (M + alto) * S - 35), 62,
                        outline=ORO_OSCURO, width=6)
    for bx, by in [(M + 44, M + 44), (M + ancho - 44, M + 44),
                   (M + 44, M + alto - 44), (M + ancho - 44, M + alto - 44)]:
        d.ellipse(((bx - 10) * S, (by - 10) * S, (bx + 10) * S, (by + 10) * S),
                  fill=ORO_CLARO, outline=ORO_OSCURO, width=5)
    ojales = [(M + 78, M + 16), (M + ancho - 78, M + 16)]
    for ox, oy in ojales:
        d.ellipse(((ox - 13) * S, (oy - 13) * S, (ox + 13) * S, (oy + 13) * S),
                  fill=(40, 30, 10), outline=ORO_CLARO, width=6)
    lienzo = lienzo.resize((ancho + 2 * M, alto + 2 * M), Image.LANCZOS)

    y = M + 34
    lienzo.alpha_composite(t_img, dest=((lienzo.width - t_img.width) // 2, y))
    y += t_img.height + 4
    if s_img:
        lienzo.alpha_composite(s_img, dest=((lienzo.width - s_img.width) // 2, y))
    return lienzo, ojales


def render_tarjeta(numero, texto, ancho=900):
    txt = render_texto(texto.upper(), 56, ancho - 300, relleno=BLANCO, borde=NEGRO,
                       borde_w=3, sombra=False, rol="cuerpo")
    alto = max(txt.height + 40, 170)
    M, S = 22, 2
    W2, H2 = (ancho + 2 * M) * S, (alto + 2 * M) * S
    lienzo = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    ms = Image.new("L", (W2, H2), 0)
    ImageDraw.Draw(ms).rounded_rectangle(
        (M * S + 6, M * S + 18, (M + ancho) * S + 6, (M + alto) * S + 18), 70, fill=170)
    lienzo.alpha_composite(_capa(lienzo.size, (0, 0, 0), ms.filter(ImageFilter.GaussianBlur(16))))
    lienzo.alpha_composite(_rect_gradiente((ancho * S, alto * S), 70, (26, 66, 34), VERDE_OSCURO),
                           dest=(M * S, M * S))
    d = ImageDraw.Draw(lienzo)
    d.rounded_rectangle((M * S, M * S, (M + ancho) * S - 1, (M + alto) * S - 1), 70,
                        outline=ORO, width=10)
    cx, cy = M + 100, M + alto // 2
    d.ellipse(((cx - 62) * S, (cy - 62) * S, (cx + 62) * S, (cy + 62) * S),
              fill=ORO, outline=ORO_CLARO, width=8)
    lienzo = lienzo.resize((ancho + 2 * M, alto + 2 * M), Image.LANCZOS)
    num = render_texto(str(numero), 84, 120, relleno=VERDE_OSCURO, sombra=False, rol="cuerpo")
    lienzo.alpha_composite(num, dest=(cx - num.width // 2, cy - num.height // 2))
    lienzo.alpha_composite(txt, dest=(M + 190, cy - txt.height // 2))
    return lienzo


def render_boton(texto, ancho=760, alto=150):
    M, S = 40, 2
    W2, H2 = (ancho + 2 * M) * S, (alto + 2 * M) * S
    lienzo = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    mask = Image.new("L", (W2, H2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((M * S, M * S, (M + ancho) * S, (M + alto) * S),
                                           alto * S // 2, fill=255)
    lienzo.alpha_composite(_capa(lienzo.size, ORO, mask.filter(ImageFilter.GaussianBlur(26))))
    boton = _rect_gradiente((ancho * S, alto * S), alto * S // 2, ORO_CLARO, ORO)
    lienzo.alpha_composite(boton, dest=(M * S, M * S))
    ImageDraw.Draw(lienzo).rounded_rectangle(
        (M * S, M * S, (M + ancho) * S - 1, (M + alto) * S - 1), alto * S // 2,
        outline=ORO_OSCURO, width=8)
    lienzo = lienzo.resize((ancho + 2 * M, alto + 2 * M), Image.LANCZOS)
    t = render_texto(texto.upper(), 74, ancho - 80, relleno=VERDE_OSCURO, sombra=False,
                     max_lineas=1)
    lienzo.alpha_composite(t, dest=((lienzo.width - t.width) // 2, (lienzo.height - t.height) // 2))
    return lienzo


# ----------------------------------------------------------------------------
# 3D: giro con perspectiva
# ----------------------------------------------------------------------------


def _coef_perspectiva(dst, src):
    A, B = [], []
    for (X, Y), (x, y) in zip(dst, src):
        A.append([X, Y, 1, 0, 0, 0, -x * X, -x * Y])
        B.append(x)
        A.append([0, 0, 0, X, Y, 1, -y * X, -y * Y])
        B.append(y)
    return np.linalg.solve(np.array(A, np.float64), np.array(B, np.float64)).tolist()


def flip3d(img, grados, dist=1.5):
    """Gira la imagen sobre su eje vertical con perspectiva. None si queda de canto."""
    if abs(grados) >= 86:
        return None
    w, h = img.size
    a = math.radians(grados)
    d = dist * max(w, h)
    pts = []
    for x, y in [(0, 0), (w, 0), (w, h), (0, h)]:
        cx, cy = x - w / 2, y - h / 2
        x1, z = cx * math.cos(a), cx * math.sin(a)
        k = d / (d - z)
        pts.append((x1 * k, cy * k))
    minx, maxx = min(p[0] for p in pts), max(p[0] for p in pts)
    miny, maxy = min(p[1] for p in pts), max(p[1] for p in pts)
    cw, ch = int(maxx - minx) + 2, int(maxy - miny) + 2
    dst = [(px - minx, py - miny) for px, py in pts]
    coef = _coef_perspectiva(dst, [(0, 0), (w, 0), (w, h), (0, h)])
    return img.transform((cw, ch), Image.PERSPECTIVE, coef, Image.BILINEAR)


# ----------------------------------------------------------------------------
# Elementos animados
# ----------------------------------------------------------------------------

ENTRADAS = ["pop", "subir", "bajar", "izq", "der", "zoom", "giro3d", "elastico", "revelar"]
SALIDAS = ["fade", "bajar", "subir", "zoom_out", "izq", "der", "giro3d", "encoger"]


def _con_alpha(img, alpha):
    img = img.copy()
    a = img.getchannel("A").point(lambda v: int(v * alpha))
    img.putalpha(a)
    return img


def _entrada(nombre, p, s, el):
    e, eb = ease_out_cubic(p), ease_out_back(p)
    if nombre == "pop":
        s["escala"], s["alpha"] = max(0.001, eb), clamp(p * 4)
    elif nombre == "subir":
        s["dy"], s["alpha"] = (1 - e) * 240, e
    elif nombre == "bajar":
        s["dy"], s["alpha"] = -(1 - e) * 240, e
    elif nombre == "izq":
        s["dx"], s["alpha"] = -(1 - eb) * ANCHO * 0.95, clamp(p * 5)
    elif nombre == "der":
        s["dx"], s["alpha"] = (1 - eb) * ANCHO * 0.95, clamp(p * 5)
    elif nombre == "zoom":
        s["escala"], s["alpha"] = 1 + (1 - e) * 1.7, e
    elif nombre == "giro3d":
        s["ry"], s["alpha"] = (1 - eb) * -88, clamp(p * 6)
    elif nombre == "elastico":
        s["escala"], s["alpha"] = max(0.001, ease_out_elastic(p)), clamp(p * 6)
    elif nombre == "revelar":
        s["wipe"], s["dx"] = e, -(1 - e) * 70
    elif nombre == "caida":
        s["dy"] = -(1 - ease_out_bounce(p)) * (el.cy + el.h / 2 + 60)
    elif nombre == "glitch":
        s["alpha"], s["glitch"] = clamp(p * 7), 1 - p
        s["dx"] = math.sin(p * 70) * 38 * (1 - p)
        s["escala"] = 1 + 0.12 * (1 - p) * abs(math.sin(p * 40))
    elif nombre == "rebote":
        s["escala"], s["alpha"] = max(0.001, ease_out_bounce(p)), clamp(p * 5)


def _salida(nombre, q, s, el):
    if nombre == "fade":
        s["alpha"] *= 1 - q
    elif nombre == "bajar":
        s["dy"] += ease_in_cubic(q) * 280
        s["alpha"] *= 1 - q
    elif nombre == "subir":
        s["dy"] -= ease_in_cubic(q) * 280
        s["alpha"] *= 1 - q
    elif nombre == "zoom_out":
        s["escala"] *= 1 + q * 0.8
        s["alpha"] *= 1 - q
    elif nombre == "izq":
        s["dx"] -= ease_in_cubic(q) * ANCHO
    elif nombre == "der":
        s["dx"] += ease_in_cubic(q) * ANCHO
    elif nombre == "giro3d":
        s["ry"] += ease_in_cubic(q) * 88
        s["alpha"] *= 1 - q * q
    elif nombre == "encoger":
        s["escala"] *= max(0.001, 1 - ease_in_cubic(q))
    elif nombre == "glitch":
        s["glitch"] = q
        s["dx"] += math.sin(q * 70) * 38 * q
        s["alpha"] *= 1 - q * q


def _glitch_capa(img, fuerza, t):
    """Separa los canales de color y desplaza franjas (efecto glitch) sobre una capa RGBA."""
    arr = np.asarray(img).copy()
    rng = np.random.default_rng(int(t * 30) + 5)
    k = int(6 + 26 * fuerza)
    out = arr.copy()
    out[..., 0] = np.roll(arr[..., 0], k, axis=1)
    out[..., 2] = np.roll(arr[..., 2], -k, axis=1)
    out[..., 3] = np.maximum(np.roll(arr[..., 3], k, axis=1), np.roll(arr[..., 3], -k, axis=1))
    h = out.shape[0]
    for _ in range(3):
        y0 = int(rng.integers(0, max(1, h - 20)))
        y1 = min(h, y0 + int(rng.integers(8, max(9, h // 5))))
        out[y0:y1] = np.roll(out[y0:y1], int(rng.integers(-60, 60) * fuerza), axis=1)
    return Image.fromarray(out, "RGBA")


class ElemCapa:
    """Una capa RGBA pre-renderizada con entrada, salida y movimiento en reposo."""

    def __init__(self, capa, cx, cy, t_in, t_out=None, entrada="pop", salida="fade",
                 dur_in=0.6, dur_out=0.4, idle_dy=0.0, idle_rot=0.0, idle_ry=0.0,
                 pulso=0.0, brillo=False):
        self.capa, self.cx, self.cy = capa, cx, cy
        self.w, self.h = capa.size
        self.t_in, self.t_out = t_in, t_out
        self.entrada, self.salida = entrada, salida
        self.dur_in, self.dur_out = dur_in, dur_out
        self.idle_dy, self.idle_rot, self.idle_ry, self.pulso = idle_dy, idle_rot, idle_ry, pulso
        self.brillo = brillo
        if brillo:
            yy, xx = np.mgrid[0:self.h, 0:self.w].astype(np.float32)
            self._diag = xx + yy * 0.55
            self._rgba = np.asarray(capa).astype(np.float32)

    def _estado(self, t):
        tl = t - self.t_in
        if tl < 0:
            return None
        s = dict(alpha=1.0, escala=1.0, rot=0.0, dx=0.0, dy=0.0, ry=0.0, wipe=1.0, glitch=0.0)
        _entrada(self.entrada, clamp(tl / self.dur_in), s, self)
        if self.t_out is not None and t > self.t_out:
            q = (t - self.t_out) / self.dur_out
            if q >= 1:
                return None
            _salida(self.salida, q, s, self)
        w_idle = clamp((tl - self.dur_in) / 0.5)
        s["dy"] += w_idle * self.idle_dy * math.sin(t * 2.2)
        s["rot"] += w_idle * self.idle_rot * math.sin(t * 1.7)
        s["ry"] += w_idle * self.idle_ry * math.sin(t * 1.9)
        s["escala"] *= 1 + w_idle * self.pulso * math.sin(t * 6.0)
        return s

    def _imagen(self, t):
        return self._con_brillo(t) if self.brillo else self.capa

    def _con_brillo(self, t):
        ciclo = 2.4
        fase = ((t - self.t_in) % ciclo) / ciclo
        pos = -200 + fase * 1.6 * (self.w + 400)
        banda = np.exp(-(((self._diag - pos) / 70.0) ** 2))
        arr = self._rgba.copy()
        aporte = 255 * 0.55 * banda * (arr[..., 3] / 255.0)
        for i in range(3):
            arr[..., i] = np.minimum(255, arr[..., i] + aporte)
        return Image.fromarray(arr.astype(np.uint8), "RGBA")

    def pintar(self, frame, t):
        s = self._estado(t)
        if s is None or s["alpha"] < 0.02:
            return
        img = self._imagen(t)
        if s["glitch"] > 0.03:
            img = _glitch_capa(img, s["glitch"], t)
        if s["wipe"] < 0.999:
            ancho = max(1, int(img.width * s["wipe"]))
            img = img.crop((0, 0, ancho, img.height))
            if s["alpha"] < 0.995:
                img = _con_alpha(img, s["alpha"])
            x = int(self.cx - self.w / 2 + s["dx"])
            y = int(self.cy - self.h / 2 + s["dy"])
            frame.paste(img, (x, y), img)
            return
        if abs(s["ry"]) > 0.5:
            img = flip3d(img, s["ry"])
            if img is None:
                return
        if abs(s["escala"] - 1) > 0.002:
            img = img.resize((max(2, int(img.width * s["escala"])),
                              max(2, int(img.height * s["escala"]))), Image.BILINEAR)
        if abs(s["rot"]) > 0.05:
            img = img.rotate(s["rot"], resample=Image.BILINEAR, expand=True)
        if s["alpha"] < 0.995:
            img = _con_alpha(img, s["alpha"])
        x = int(self.cx + s["dx"] - img.width / 2)
        y = int(self.cy + s["dy"] - img.height / 2)
        frame.paste(img, (x, y), img)


class ElemLetrero:
    """Letrero colgante: cae con rebote ("pum") y se balancea con dos cuerdas."""

    DUR = 0.9

    def __init__(self, titulo, subtitulo, cx, cy, t_in, t_out=None, ancho=900):
        panel, ojales = render_letrero(titulo, subtitulo, ancho)
        self.m = 120
        pw, ph = panel.size
        self.capa = Image.new("RGBA", (pw + 2 * self.m, ph + 2 * self.m), (0, 0, 0, 0))
        self.capa.alpha_composite(panel, dest=(self.m, self.m))
        self.pivote = (self.capa.width / 2, self.m + 30)
        self.ojales = [(self.m + ox, self.m + oy) for ox, oy in ojales]
        self.cx, self.cy_final = cx, cy
        self.t_in, self.t_out = t_in, t_out
        self.alto_total = self.capa.height
        self.t_impacto = t_in + 0.3636 * self.DUR

    def pintar(self, frame, t):
        tl = t - self.t_in
        if tl < 0:
            return
        p = tl / self.DUR
        arriba = -(self.alto_total * 0.5 + 40)
        cy = arriba + (self.cy_final - arriba) * ease_out_bounce(p)
        ang = 0.0 if tl < 0.3636 * self.DUR else \
            7.0 * math.exp(-2.4 * (tl - 0.3636 * self.DUR)) * math.sin(8.0 * (tl - 0.3636 * self.DUR))
        if self.t_out is not None and t > self.t_out:
            q = (t - self.t_out) / 0.45
            if q >= 1:
                return
            cy -= ease_in_cubic(q) * (cy + self.alto_total)
        img = (self.capa.rotate(ang, center=self.pivote, resample=Image.BILINEAR)
               if abs(ang) > 0.12 else self.capa)
        x0 = int(self.cx - self.capa.width / 2)
        y0 = int(cy - self.capa.height / 2)

        th = math.radians(ang)
        px, py = self.pivote
        d = ImageDraw.Draw(frame)
        for (ox, oy), ancla_x in zip(self.ojales, (self.cx - 300, self.cx + 300)):
            rx = px + (ox - px) * math.cos(th) + (oy - py) * math.sin(th)
            ry = py - (ox - px) * math.sin(th) + (oy - py) * math.cos(th)
            ex, ey = x0 + rx, y0 + ry
            d.line([(ancla_x, -20), (ex, ey)], fill=(30, 20, 5), width=11)
            d.line([(ancla_x, -20), (ex, ey)], fill=(214, 168, 98), width=6)
        frame.paste(img, (x0, y0), img)



# ----------------------------------------------------------------------------
# Iconos, chips, pastilla, fila de confianza e insignia giratoria
# ----------------------------------------------------------------------------


def _icono(nombre, size, color):
    """Icono vectorial sencillo (sin depender de emojis ni fuentes)."""
    S = 4
    n = size * S
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    col = tuple(color) + (255,)
    c = n / 2
    if nombre == "estrella":
        pts = []
        for i in range(10):
            r = n * 0.46 if i % 2 == 0 else n * 0.19
            a = -math.pi / 2 + i * math.pi / 5
            pts.append((c + r * math.cos(a), c + r * math.sin(a)))
        d.polygon(pts, fill=col)
    elif nombre == "rayo":
        d.polygon([(n * .58, n * .04), (n * .20, n * .56), (n * .46, n * .56),
                   (n * .38, n * .96), (n * .80, n * .38), (n * .54, n * .38)], fill=col)
    elif nombre == "check":
        d.ellipse((n * .06, n * .06, n * .94, n * .94), outline=col, width=int(n * .09))
        d.line([(n * .28, n * .52), (n * .44, n * .68), (n * .74, n * .34)],
               fill=col, width=int(n * .10), joint="curve")
    elif nombre == "diamante":
        d.polygon([(c, n * .06), (n * .92, n * .38), (c, n * .94), (n * .08, n * .38)], fill=col)
        d.line([(n * .08, n * .38), (n * .92, n * .38)], fill=(0, 0, 0, 90), width=int(n * .04))
    elif nombre == "escudo":
        d.polygon([(c, n * .05), (n * .88, n * .20), (n * .82, n * .62), (c, n * .95),
                   (n * .18, n * .62), (n * .12, n * .20)], outline=col, fill=None,
                  width=int(n * .08))
        d.line([(n * .32, n * .50), (n * .45, n * .63), (n * .68, n * .36)],
               fill=col, width=int(n * .08), joint="curve")
    elif nombre == "candado":
        d.rounded_rectangle((n * .18, n * .42, n * .82, n * .92), int(n * .08), fill=col)
        d.arc((n * .28, n * .06, n * .72, n * .66), 180, 360, fill=col, width=int(n * .09))
    else:  # "pregunta"
        f = cargar_fuente(int(n * .9), "titulo")
        d.text((c, c), "?", font=f, fill=col, anchor="mm")
    return img.resize((size, size), Image.LANCZOS)


def render_chip(titulo, color, icono="estrella", sub=None, ancho=300, alto=370):
    """Ficha con borde de color, icono arriba y texto (tipo 'NITRO / CUENTAS / Y MÁS')."""
    M, S = 20, 2
    W2, H2 = (ancho + 2 * M) * S, (alto + 2 * M) * S
    lienzo = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    ms = Image.new("L", (W2, H2), 0)
    ImageDraw.Draw(ms).rounded_rectangle((M * S, M * S, (M + ancho) * S, (M + alto) * S),
                                         60, fill=255)
    lienzo.alpha_composite(_capa(lienzo.size, color, ms.filter(ImageFilter.GaussianBlur(22))
                                 .point(lambda v: int(v * 0.55))))
    lienzo.alpha_composite(_rect_gradiente((ancho * S, alto * S), 60, (24, 58, 32), VERDE_OSCURO),
                           dest=(M * S, M * S))
    ImageDraw.Draw(lienzo).rounded_rectangle(
        (M * S, M * S, (M + ancho) * S - 1, (M + alto) * S - 1), 60, outline=color, width=9)
    lienzo = lienzo.resize((ancho + 2 * M, alto + 2 * M), Image.LANCZOS)
    ic = _icono(icono, 96, color)
    lienzo.alpha_composite(ic, dest=((lienzo.width - 96) // 2, M + 34))
    t = render_texto(titulo.upper(), 38, ancho - 50, relleno=BLANCO, borde=NEGRO, borde_w=3,
                     sombra=False, rol="cuerpo")
    y = M + 140
    lienzo.alpha_composite(t, dest=((lienzo.width - t.width) // 2, y))
    if sub:
        s = render_texto(sub, 30, ancho - 40, relleno=color, sombra=False, rol="cuerpo")
        lienzo.alpha_composite(s, dest=((lienzo.width - s.width) // 2, y + t.height - 14))
    return lienzo


def render_pastilla(texto, ancho=960, alto=120):
    """Pastilla verde con borde dorado: '★ TEXTO ★'."""
    M, S = 26, 2
    W2, H2 = (ancho + 2 * M) * S, (alto + 2 * M) * S
    lienzo = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    ms = Image.new("L", (W2, H2), 0)
    ImageDraw.Draw(ms).rounded_rectangle((M * S, M * S, (M + ancho) * S, (M + alto) * S),
                                         alto * S // 2, fill=255)
    lienzo.alpha_composite(_capa(lienzo.size, ORO, ms.filter(ImageFilter.GaussianBlur(18))
                                 .point(lambda v: int(v * 0.5))))
    lienzo.alpha_composite(_rect_gradiente((ancho * S, alto * S), alto * S // 2,
                                           (22, 56, 30), VERDE_OSCURO), dest=(M * S, M * S))
    ImageDraw.Draw(lienzo).rounded_rectangle(
        (M * S, M * S, (M + ancho) * S - 1, (M + alto) * S - 1), alto * S // 2,
        outline=ORO, width=8)
    lienzo = lienzo.resize((ancho + 2 * M, alto + 2 * M), Image.LANCZOS)
    t = render_texto(texto.upper(), 46, ancho - 120, relleno=BLANCO, borde=NEGRO, borde_w=2,
                     sombra=False, rol="cuerpo", max_lineas=1)
    lienzo.alpha_composite(t, dest=((lienzo.width - t.width) // 2, (lienzo.height - t.height) // 2))
    for sx in (M + 56, M + ancho - 56):
        e = _icono("estrella", 34, ORO_CLARO)
        lienzo.alpha_composite(e, dest=(sx - 17, lienzo.height // 2 - 17))
    return lienzo


def render_confianza(items, ancho=980):
    """Panel con 4 mini-iconos y su texto: [(icono, 'Texto'), ...]."""
    n = max(1, len(items))
    alto = 190
    M, S = 20, 2
    W2, H2 = (ancho + 2 * M) * S, (alto + 2 * M) * S
    lienzo = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    lienzo.alpha_composite(_rect_gradiente((ancho * S, alto * S), 60, (16, 40, 22), VERDE_OSCURO),
                           dest=(M * S, M * S))
    ImageDraw.Draw(lienzo).rounded_rectangle(
        (M * S, M * S, (M + ancho) * S - 1, (M + alto) * S - 1), 60, outline=ORO_OSCURO, width=6)
    lienzo = lienzo.resize((ancho + 2 * M, alto + 2 * M), Image.LANCZOS)
    col_w = ancho / n
    for i, (ico, txt) in enumerate(items):
        cx = int(M + col_w * (i + 0.5))
        lienzo.alpha_composite(_icono(ico, 62, ORO_CLARO), dest=(cx - 31, M + 26))
        t = render_texto(txt.upper(), 25, int(col_w - 24), relleno=BLANCO, sombra=False,
                         rol="cuerpo", max_lineas=2)
        lienzo.alpha_composite(t, dest=(cx - t.width // 2, M + 92))
    return lienzo


def render_insignia(d=240):
    """Moneda dorada con estrella (simétrica, para que se vea bien al girar)."""
    S = 3
    n = d * S
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    dr.ellipse((0, 0, n - 1, n - 1), fill=ORO_OSCURO)
    dr.ellipse((n * .03, n * .03, n * .97, n * .97), fill=ORO)
    dr.ellipse((n * .09, n * .09, n * .91, n * .91), fill=VERDE_OSCURO)
    dr.ellipse((n * .13, n * .13, n * .87, n * .87), outline=ORO_CLARO, width=int(n * .025))
    img = img.resize((d, d), Image.LANCZOS)
    img.alpha_composite(_icono("estrella", int(d * .52), ORO_CLARO),
                        dest=(int(d * .24), int(d * .24)))
    return img


class ElemGiro(ElemCapa):
    """Capa que gira sin parar sobre su eje vertical (moneda). Mira de frente al reposo."""

    def __init__(self, capa, cx, cy, t_in, vel=0.55, **kw):
        super().__init__(capa, cx, cy, t_in, **kw)
        self.vel = vel
        self._espejo = ImageOps.mirror(capa)

    def pintar(self, frame, t):
        s = self._estado(t)
        if s is None or s["alpha"] < 0.02:
            return
        tl = t - self.t_in
        a = ((max(0.0, tl - 0.3) * self.vel) % 1.0) * 360 - 180
        base = self.capa if abs(a) <= 90 else self._espejo
        ang = a if abs(a) <= 90 else (a - 180 if a > 0 else a + 180)
        img = flip3d(base, ang, dist=2.2) if abs(ang) > 0.5 else base
        if img is None:
            return
        if abs(s["escala"] - 1) > 0.002:
            img = img.resize((max(2, int(img.width * s["escala"])),
                              max(2, int(img.height * s["escala"]))), Image.BILINEAR)
        if s["alpha"] < 0.995:
            img = _con_alpha(img, s["alpha"])
        x = int(self.cx + s["dx"] - img.width / 2)
        y = int(self.cy + s["dy"] - img.height / 2)
        frame.paste(img, (x, y), img)



# ----------------------------------------------------------------------------
# Fuego: llamas animadas que salen de las letras de una palabra
# ----------------------------------------------------------------------------

PALETAS_FUEGO = {
    "fuego":  [(0.0, (60, 0, 0)), (0.28, (160, 20, 0)), (0.52, (255, 100, 0)),
               (0.78, (255, 200, 40)), (1.0, (255, 252, 215))],
    "azul":   [(0.0, (0, 5, 60)), (0.28, (15, 40, 170)), (0.52, (30, 120, 255)),
               (0.78, (100, 225, 255)), (1.0, (240, 255, 255))],
    "verde":  [(0.0, (0, 40, 5)), (0.28, (10, 120, 20)), (0.52, (40, 210, 60)),
               (0.78, (170, 255, 90)), (1.0, (245, 255, 220))],
    "morado": [(0.0, (40, 0, 60)), (0.28, (110, 20, 170)), (0.52, (190, 70, 255)),
               (0.78, (255, 140, 255)), (1.0, (255, 235, 255))],
}

# Colores de la palabra que lleva el efecto: relleno arriba, relleno abajo, resplandor, borde
ESTILO_PALABRA = {
    "fuego":  dict(relleno=(255, 250, 215), relleno2=(255, 170, 40), glow_color=(255, 90, 0),
                   borde=(70, 15, 0)),
    "azul":   dict(relleno=(240, 255, 255), relleno2=(100, 200, 255), glow_color=(30, 110, 255),
                   borde=(0, 15, 70)),
    "verde":  dict(relleno=(245, 255, 225), relleno2=(120, 240, 80), glow_color=(30, 200, 60),
                   borde=(0, 50, 10)),
    "morado": dict(relleno=(255, 240, 255), relleno2=(210, 120, 255), glow_color=(170, 60, 255),
                   borde=(40, 0, 70)),
}


def _lut(puntos):
    xs = [p for p, _ in puntos]
    lut = np.zeros((256, 3), np.float32)
    for c in range(3):
        lut[:, c] = np.interp(np.linspace(0, 1, 256), xs, [col[c] for _, col in puntos])
    return lut


class ElemFuego(ElemCapa):
    """
    Capa de UNA palabra con llamas y brasas que suben desde las letras.
    Mide lo mismo (centrada) que la capa del resto del texto, así se anima junta con ella.
    """

    def __init__(self, capa, cx, cy, t_in, paleta="fuego", semilla=0, **kw):
        w0, h0 = capa.size
        bb = capa.getchannel("A").point(lambda v: 255 if v > 40 else 0).getbbox() or (0, 0, w0, h0)
        self.alto_llama = int(min(190, max(80, (bb[3] - bb[1]) * 0.72)))
        px, py = 50, self.alto_llama + 40
        W, H = w0 + 2 * px, h0 + 2 * py
        lienzo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        lienzo.alpha_composite(capa, dest=(px, py))
        super().__init__(lienzo, cx, cy, t_in, **kw)
        self.txt, self.W, self.H = lienzo, W, H
        self.lut = _lut(PALETAS_FUEGO.get(paleta, PALETAS_FUEGO["fuego"]))
        self.paleta = paleta

        # zona de trabajo (solo alrededor de la palabra, para que sea rápido)
        self.x0, self.x1 = max(0, bb[0] + px - 40), min(W, bb[2] + px + 40)
        self.y0, self.y1 = max(0, bb[1] + py - self.alto_llama - 10), min(H, bb[3] + py + 12)

        m = (np.asarray(lienzo.getchannel("A")).astype(np.float32) > 90).astype(np.float32)
        m = m[self.y0:self.y1, self.x0:self.x1]
        env = m.copy()
        L = self.alto_llama
        for k in range(3, L, 3):
            sh = np.zeros_like(m)
            sh[:-k] = m[k:]
            env = np.maximum(env, sh * (1 - k / L) ** 1.15)
        env = np.asarray(Image.fromarray((env * 255).astype(np.uint8))
                         .filter(ImageFilter.GaussianBlur(5))).astype(np.float32) / 255.0
        self.env = env
        hh, ww = env.shape

        self.vel = 340.0
        rng = np.random.default_rng(semilla + 11)
        Hn = hh + int(self.vel * 9)

        def octava(hs, vs):
            g = rng.random((Hn // vs + 2, ww // hs + 2)).astype(np.float32)
            im = Image.fromarray((g * 255).astype(np.uint8)).resize((ww, Hn), Image.BICUBIC)
            return np.asarray(im).astype(np.float32) / 255.0

        self.ruido = 0.6 * octava(18, 46) + 0.4 * octava(8, 22)
        self.ruido = (self.ruido - self.ruido.min()) / (np.ptp(self.ruido) + 1e-6)

        r = random.Random(semilla + 3)
        self.brasas = [dict(x=r.uniform(bb[0] + px, bb[2] + px), v=r.uniform(110, 230),
                            fase=r.uniform(0, 3), rad=r.choice([3, 4, 5, 6]),
                            der=r.uniform(-25, 25)) for _ in range(16)]
        self.base_brasa = bb[1] + py + (bb[3] - bb[1]) * 0.4

    def _imagen(self, t):
        tl = max(0.0, t - self.t_in)
        hh, ww = self.env.shape
        o = min(int(tl * self.vel), self.ruido.shape[0] - hh)
        n = self.ruido[o:o + hh]
        fl = 1.0 + 0.07 * math.sin(t * 17.0) + 0.05 * math.sin(t * 29.0)
        heat = self.env * 1.30 * fl + (n - 0.5) * 0.95
        heat *= np.clip(self.env * 5.0, 0, 1)
        heat = np.clip(heat, 0, 1)
        alpha = np.clip((heat - 0.20) / 0.20, 0, 1)
        col = self.lut[np.clip(heat * 255 * 0.92, 0, 255).astype(np.uint8)]
        rgba = np.dstack([col, alpha * 255]).astype(np.uint8)
        capa = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        capa.paste(Image.fromarray(rgba, "RGBA"), (self.x0, self.y0))

        # brasas que suben y se apagan
        br = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(br)
        c_br = tuple(int(v) for v in self.lut[200])
        for b in self.brasas:
            ciclo = (self.alto_llama * 1.6) / b["v"]
            ph = ((tl + b["fase"]) % ciclo) / ciclo
            y = self.base_brasa - ph * self.alto_llama * 1.6
            x = b["x"] + b["der"] * ph + 8 * math.sin(tl * 5 + b["fase"] * 3)
            a = int(255 * (1 - ph) ** 1.2)
            rr = b["rad"] * (1 - 0.6 * ph)
            if a > 10 and y > 4:
                d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=c_br + (a,))
        capa.alpha_composite(br)
        capa.alpha_composite(self.txt)
        return capa


# ----------------------------------------------------------------------------
# Objetos 3D (gema y moneda) dibujados con perspectiva real y luz
# ----------------------------------------------------------------------------


def _malla_gema():
    n = 8
    gir = [(math.cos(2 * math.pi * i / n + math.pi / 8), 0.12,
            math.sin(2 * math.pi * i / n + math.pi / 8)) for i in range(n)]
    mesa = [(0.55 * x, 0.55, 0.55 * z) for x, _, z in gir]
    apex = (0.0, -1.05, 0.0)
    caras = [(mesa, 1.12, None)]
    for i in range(n):
        j = (i + 1) % n
        caras.append(([gir[i], gir[j], mesa[j], mesa[i]], 1.0 if i % 2 else 0.88, None))
        caras.append(([gir[j], gir[i], apex], 0.95 if i % 2 else 0.78, None))
    return caras


def _malla_moneda(n=28, h=0.16, color_estrella=None):
    ring_f = [(math.cos(2 * math.pi * i / n), math.sin(2 * math.pi * i / n), h) for i in range(n)]
    ring_b = [(x, y, -h) for x, y, _ in ring_f]
    caras = [(ring_f, 1.0, (0, 0, 1)), (list(reversed(ring_b)), 0.95, (0, 0, -1))]
    for i in range(n):
        j = (i + 1) % n
        caras.append(([ring_f[i], ring_f[j], ring_b[j], ring_b[i]], 0.70 + 0.3 * (i % 2), None))
    # estrella en relieve (calcomanía) al frente y atrás
    pts = []
    for i in range(10):
        r = 0.58 if i % 2 == 0 else 0.24
        a = -math.pi / 2 + i * math.pi / 5
        pts.append((r * math.cos(a), -r * math.sin(a)))
    caras.append(([(x, y, h * 1.02) for x, y in pts], "estrella", (0, 0, 1)))
    caras.append(([(-x, y, -h * 1.02) for x, y in reversed(pts)], "estrella", (0, 0, -1)))
    return caras


def _rotar(p, yaw, tilt):
    x, y, z = p
    c, s = math.cos(yaw), math.sin(yaw)
    x, z = x * c + z * s, -x * s + z * c
    c, s = math.cos(tilt), math.sin(tilt)
    y, z = y * c - z * s, y * s + z * c
    return x, y, z


def render_objeto3d(caras, color, yaw, tilt, size, ss=2, estrella=(150, 96, 20), ambiente=0.28):
    S = size * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    D, esc = 4.2, S * 0.36
    luz = np.array([-0.40, 0.65, 0.65])
    luz /= np.linalg.norm(luz)
    cam = np.array([0.0, 0.0, D])
    lista = []
    for verts, factor, normal in caras:
        rv = [_rotar(v, yaw, tilt) for v in verts]
        pts = np.array(rv)
        c = pts.mean(axis=0)
        if normal is not None:
            nrm = np.array(_rotar(normal, yaw, tilt))
        else:
            nrm = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            ln = np.linalg.norm(nrm)
            if ln < 1e-9:
                continue
            nrm = nrm / ln
            if np.dot(nrm, c) < 0:
                nrm = -nrm
        if np.dot(nrm, cam - c) <= 0:
            continue
        lista.append((c[2], rv, factor, nrm))
    lista.sort(key=lambda x: x[0])
    for _, rv, factor, nrm in lista:
        luzv = max(0.0, float(np.dot(nrm, luz)))
        if factor == "estrella":
            base, k = estrella, 0.55 + 0.45 * luzv
            fill = tuple(int(min(255, v * k)) for v in base)
        else:
            k = (ambiente + (1 - ambiente) * luzv) * factor
            esp = (luzv ** 16) * 150
            fill = tuple(int(min(255, v * k + esp)) for v in color)
        poly = []
        for x, y, z in rv:
            kk = D / (D - z)
            poly.append((S / 2 + x * kk * esc, S / 2 - y * kk * esc))
        borde = tuple(int(min(255, v * 0.55 + 70)) for v in fill) if factor != "estrella" else fill
        d.polygon(poly, fill=fill + (255,), outline=borde + (255,))
    return img.resize((size, size), Image.LANCZOS)


class Elem3D(ElemCapa):
    """Objeto 3D giratorio ('gema' o 'moneda') con resplandor y flotando."""

    def __init__(self, tipo, color, cx, cy, t_in, size=420, vel=0.42, **kw):
        self.tipo, self.color, self.size, self.vel = tipo, tuple(color), size, vel
        self.caras = _malla_gema() if tipo == "gema" else _malla_moneda()
        yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
        dist = np.sqrt((xx - size / 2) ** 2 + (yy - size / 2) ** 2)
        d = dist / (size * 0.30)
        a = np.exp(-d ** 2) * 0.55 * 255 * np.clip((1 - dist / (size / 2)) * 4, 0, 1)
        halo = np.zeros((size, size, 4), np.uint8)
        for i in range(3):
            halo[..., i] = color[i]
        halo[..., 3] = a.astype(np.uint8)
        self.halo = Image.fromarray(halo, "RGBA")
        super().__init__(Image.new("RGBA", (size, size), (0, 0, 0, 0)), cx, cy, t_in, **kw)

    def _imagen(self, t):
        tl = max(0.0, t - self.t_in)
        yaw = tl * self.vel * 2 * math.pi + 0.6
        tilt = (0.30 + 0.07 * math.sin(t * 1.3)) if self.tipo == "gema" \
            else 0.12 * math.sin(t * 1.1)
        capa = self.halo.copy()
        capa.alpha_composite(render_objeto3d(self.caras, self.color, yaw, tilt, self.size,
                                             ambiente=0.28 if self.tipo == "gema" else 0.55))
        return capa



class ElemSticker(ElemCapa):
    """GIF / sticker animado (o imagen fija) que entra con rebote y se mueve suave."""

    def __init__(self, datos, cx, cy, t_in, lado=300, **kw):
        frames = datos["frames"]
        w, h = frames[0].size
        k = lado / max(w, h)
        self.frames = [f.resize((max(2, int(w * k)), max(2, int(h * k))), Image.LANCZOS)
                       for f in frames]
        self.durs = datos["durs"]
        self.total = max(0.05, sum(self.durs))
        kw.setdefault("idle_rot", 6.0)
        kw.setdefault("idle_dy", 9.0)
        super().__init__(self.frames[0], cx, cy, t_in, **kw)

    def _imagen(self, t):
        tl = max(0.0, t - self.t_in) % self.total
        acc = 0.0
        for f, d in zip(self.frames, self.durs):
            acc += d
            if tl < acc:
                return f
        return self.frames[-1]


# ----------------------------------------------------------------------------
# Partículas
# ----------------------------------------------------------------------------

_sprites = {}


def _sprite(radio, nivel):
    clave = (radio, nivel)
    if clave in _sprites:
        return _sprites[clave]
    n = radio * 2 + 1
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
    d = np.sqrt((xx - radio) ** 2 + (yy - radio) ** 2)
    halo = np.exp(-((d / (radio * 0.55)) ** 2))
    nucleo = np.exp(-((d / (radio * 0.18)) ** 2))
    arr = np.zeros((n, n, 4), np.float32)
    for i in range(3):
        arr[..., i] = ORO_CLARO[i] * (1 - nucleo) + 255 * nucleo
    arr[..., 3] = 255 * np.clip(halo * 0.9 + nucleo, 0, 1) * (nivel / 6.0)
    img = Image.fromarray(arr.astype(np.uint8), "RGBA")
    _sprites[clave] = img
    return img


class Chispas:
    """Polvo dorado que flota y titila."""

    def __init__(self, n=24, semilla=0):
        r = random.Random(semilla)
        self.p = [dict(x=r.uniform(0, ANCHO), y=r.uniform(0, ALTO), v=r.uniform(20, 70),
                       r=r.choice([8, 11, 15]), fase=r.uniform(0, 6.28),
                       f=r.uniform(1.2, 3.4), der=r.uniform(-30, 30)) for _ in range(n)]

    def pintar(self, frame, t):
        for c in self.p:
            y = (c["y"] - c["v"] * t) % ALTO
            x = c["x"] + c["der"] * math.sin(t * 0.8 + c["fase"])
            tw = 0.5 + 0.5 * math.sin(t * c["f"] + c["fase"])
            nivel = 1 + int(tw * 5)
            sp = _sprite(c["r"], nivel)
            frame.paste(sp, (int(x - c["r"]), int(y - c["r"])), sp)


# ----------------------------------------------------------------------------
# Fondo con cámara y acabado
# ----------------------------------------------------------------------------


class Fondo:
    """Imagen de fondo con zoom/paneo suave, temblor de mano y golpes de impacto."""

    MARGEN = 1.28

    def __init__(self, imagen, z0=1.0, z1=1.15, px=(0.0, 0.0), py=(0.0, 0.0), semilla=0, impactos=()):
        base = imagen.convert("RGB")
        s = max(ANCHO * self.MARGEN / base.width, ALTO * self.MARGEN / base.height)
        self.src = base.resize((int(base.width * s), int(base.height * s)), Image.LANCZOS)
        self.z0, self.z1, self.px, self.py = z0, z1, px, py
        r = random.Random(semilla)
        self.f = [r.uniform(0, 6.28) for _ in range(4)]
        self.impactos = list(impactos)

    def frame(self, t, dur):
        p = clamp(t / dur)
        sw, sh = self.src.size
        e = ease_in_out(p)
        z = self.z0 + (self.z1 - self.z0) * e
        dx = sw * (self.px[0] + (self.px[1] - self.px[0]) * e) \
            + 5 * math.sin(t * 2.3 + self.f[0]) + 3 * math.sin(t * 5.1 + self.f[1])
        dy = sh * (self.py[0] + (self.py[1] - self.py[0]) * e) \
            + 5 * math.sin(t * 1.9 + self.f[2]) + 3 * math.sin(t * 4.7 + self.f[3])
        for ti in self.impactos:
            if t >= ti:
                k = math.exp(-9 * (t - ti))
                dx += 22 * k * math.sin(55 * (t - ti))
                dy += 30 * k * math.cos(48 * (t - ti))
        vw, vh = ANCHO / z, ALTO / z
        x0 = clamp(sw / 2 + dx - vw / 2, 0, sw - vw)
        y0 = clamp(sh / 2 + dy - vh / 2, 0, sh - vh)
        return self.src.transform((ANCHO, ALTO), Image.AFFINE,
                                  (1 / z, 0, x0, 0, 1 / z, y0), resample=Image.BILINEAR)


class Acabado:
    """Viñeta + scrim (oscurece arriba/abajo para leer el texto) + grano de película."""

    def __init__(self, semilla=0, grano=3):
        yy, xx = np.mgrid[0:ALTO, 0:ANCHO].astype(np.float32)
        r = np.sqrt(((xx - ANCHO / 2) / (ANCHO / 2)) ** 2 + ((yy - ALTO / 2) / (ALTO / 2)) ** 2)
        vineta = 1 - 0.42 * np.clip(r - 0.45, 0, 1) ** 1.4
        y = yy / ALTO
        scrim = 1 - 0.30 * np.clip(1 - y / 0.30, 0, 1) - 0.42 * np.clip((y - 0.62) / 0.38, 0, 1)
        mult = np.clip(vineta * scrim * 255, 0, 255).astype(np.uint8)
        self.mult_img = Image.fromarray(mult).convert("RGB")
        rng = np.random.default_rng(semilla)
        self.g = grano
        self.ruido = [Image.fromarray(rng.integers(0, 2 * grano + 1, size=(ALTO, ANCHO),
                                                   dtype=np.uint8)).convert("RGB")
                      for _ in range(4)]

    def oscurecer(self, img):
        return ImageChops.multiply(img, self.mult_img)

    def grano(self, img, i):
        return ImageChops.add(img, self.ruido[i % 4], 1.0, -self.g)


# ----------------------------------------------------------------------------
# Escena
# ----------------------------------------------------------------------------

_NEGRO = Image.new("RGB", (ANCHO, ALTO), (0, 0, 0))
_BLANCO = Image.new("RGB", (ANCHO, ALTO), (255, 255, 255))


def _escalar_centro(img, s):
    k = 1 / s
    return img.transform(img.size, Image.AFFINE,
                         (k, 0, ANCHO / 2 * (1 - k), 0, k, ALTO / 2 * (1 - k)),
                         resample=Image.BILINEAR)


_DIAG = None


def _barrido_dorado(img, p):
    """Franja dorada diagonal que cruza la pantalla (p de 0 a 1)."""
    global _DIAG
    if _DIAG is None:
        yy, xx = np.mgrid[0:ALTO, 0:ANCHO].astype(np.float32)
        _DIAG = xx + yy * 0.45
    pos = -300 + p * (ANCHO + ALTO * 0.45 + 600)
    banda = np.exp(-(((_DIAG - pos) / 150.0) ** 2))
    arr = np.asarray(img).astype(np.float32)
    for i in range(3):
        arr[..., i] = np.minimum(255, arr[..., i] + ORO_CLARO[i] * 0.85 * banda)
    return Image.fromarray(arr.astype(np.uint8))


def _glitch_frame(img, p):
    """Transición glitch: separación RGB + franjas desplazadas que se calman (p: 0 -> 1)."""
    f = 1 - p
    arr = np.asarray(img).copy()
    rng = np.random.default_rng(int(p * 40) + 3)
    k = int(8 + 40 * f)
    out = arr.copy()
    out[..., 0] = np.roll(arr[..., 0], k, axis=1)
    out[..., 2] = np.roll(arr[..., 2], -k, axis=1)
    for _ in range(6):
        y0 = int(rng.integers(0, ALTO - 40))
        y1 = min(ALTO, y0 + int(rng.integers(20, 220)))
        out[y0:y1] = np.roll(out[y0:y1], int(rng.integers(-140, 140) * f), axis=1)
    return Image.fromarray(out)


def _zoom_blur(img, p):
    """Transición de zoom con desenfoque radial (p: 0 -> 1)."""
    f = (1 - p) ** 1.5 * 0.20
    acc = np.asarray(img).astype(np.float32)
    n = 5
    for i in range(1, n + 1):
        acc += np.asarray(_escalar_centro(img, 1 + f * i / n)).astype(np.float32)
    return Image.fromarray((acc / (n + 1)).astype(np.uint8))


class Escena:
    DUR_CORTE = 0.38

    def __init__(self, fondo, elementos, duracion, chispas=None, entrada="zoom",
                 salida="fundido", dur_salida=0.25, destellos=(), acabado=None, corte=True,
                 sfx=()):
        self.fondo, self.elementos, self.duracion = fondo, elementos, duracion
        self.chispas, self.entrada, self.salida = chispas, entrada, salida
        self.dur_salida, self.destellos = dur_salida, list(destellos)
        self.acabado = acabado or Acabado()
        self.corte = corte          # False | True/"barrido" | "glitch" | "zoomblur"
        self.sfx = list(sfx)        # [(segundo, "whoosh"|"impacto"|"pop"|"brillo"), ...]
        if corte:
            # flash blanco + golpe de cámara justo al empezar la escena
            self.destellos.insert(0, (0.0, 0.7))
            self.fondo.impactos.insert(0, 0.0)

    def _transicion(self, img, t):
        if self.entrada and t < 0.4:
            if self.entrada == "zoom":
                img = _escalar_centro(img, 1 + 0.10 * (1 - ease_out_cubic(t / 0.4)))
            a = clamp(t / 0.22)
            if a < 1:
                img = Image.blend(_NEGRO, img, a)
        if self.salida and t > self.duracion - self.dur_salida:
            q = (t - (self.duracion - self.dur_salida)) / self.dur_salida
            img = Image.blend(img, _NEGRO, clamp(q))
        if self.corte and t < self.DUR_CORTE:
            p = t / self.DUR_CORTE
            if self.corte == "glitch":
                img = _glitch_frame(img, p)
            elif self.corte == "zoomblur":
                img = _zoom_blur(img, p)
            else:
                img = _barrido_dorado(img, p)
        for t0, k in self.destellos:
            if t >= t0:
                a = k * math.exp(-(t - t0) * 14)
                if a > 0.01:
                    img = Image.blend(img, _BLANCO, min(0.85, a))
        return img

    def clip(self):
        def make_frame(t):
            t = min(t, self.duracion - 1e-3)
            img = self.acabado.oscurecer(self.fondo.frame(t, self.duracion))
            if self.chispas:
                self.chispas.pintar(img, t)
            for el in self.elementos:
                el.pintar(img, t)
            img = self._transicion(img, t)
            return np.asarray(self.acabado.grano(img, int(t * FPS)))

        return VideoClip(make_frame, duration=self.duracion)