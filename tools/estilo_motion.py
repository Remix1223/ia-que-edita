"""
Estilo "motion graphics" (sin cámara): fondo crema, titular de dos tonos, tarjetas que entran una
por una, subtítulos en píldora sincronizados con la voz y barra de progreso al pie.
Inspirado en los reels de explicación de marcas.

Usa el MISMO guion (`sb`) que ya genera video_pipeline:
    gancho{texto, narracion}  solucion{letrero, subletrero, narracion}
    beneficios{encabezado, puntos[3], narracion}  cierre{texto, narracion}

No usa moviepy: dibuja cada cuadro con Pillow y lo manda a ffmpeg (el que ya trae moviepy).
No necesita internet ni IA: todo el diseño sale de código.

Opcionales (todo en la raíz del proyecto, junto a main.py):
    mascota.png   -> imagen con fondo transparente que sale en las tarjetas grandes
    imagenes=     -> tus imágenes (carpeta imagenes/): salen como foto principal de las tarjetas
    stickers=     -> GIFs/stickers animados (carpeta gifs/): aparecen en las esquinas de las tarjetas
    personaje=    -> personaje en video SIN fondo (carpeta personajes/): de pie sobre las tarjetas
    banner=       -> imagen que va arriba de todo el video (reemplaza la cabecera con el logo)
    musica        -> ruta de un audio para ponerlo bajito de fondo (parámetro `musica`)
"""
import math
import os
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from tools import fuentes as F
from tools import sfx as SFX
from tools.marca import CONFIANZA, CTA_BOTON, NOMBRE_TIENDA, SLOGAN

W, H, FPS = 1080, 1920, 30
SR = 44100
M = 70                                   # margen lateral
RAIZ = Path(__file__).resolve().parent.parent

# Paleta (verde de la marca sobre crema, acento ámbar)
CREMA = (246, 242, 233)
TINTA = (15, 27, 19)
VERDE_T = (17, 42, 25)
BEIGE = (232, 223, 203)
BEIGE_CLARO = (242, 235, 219)
ACENTO = (236, 142, 22)
ACENTO_T = (201, 112, 8)
GRIS = (112, 106, 95)
BLANCO = (255, 255, 255)

ICONO_PRODUCTO = {
    "diamantes_free_fire": "gema", "robux": "moneda", "gamepass_xbox": "mando",
    "gamepass_ps": "mando", "spotify": "nota", "nitro": "cohete", "boost_nitro": "cohete",
}
KICKERS = ["DIRECTO AL GRANO", "LA SOLUCIÓN", "ASÍ DE FÁCIL", "TU PRÓXIMO PASO"]
DURACION_MIN = [3.7, 3.7, 5.4, 4.2]
INICIO_VOZ = 0.35


# ----------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------

def _c(x):
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def _out_cubic(x):
    return 1 - (1 - _c(x)) ** 3


def _out_back(x, s=1.45):
    x = _c(x)
    return 1 + (s + 1) * (x - 1) ** 3 + s * (x - 1) ** 2


def _fuente(clave, size):
    return F._cargar_clave(clave, int(size))


def _ancho(f, txt, tracking=0):
    return f.getlength(txt) + tracking * max(0, len(txt) - 1)


def _envolver(txt, f, ancho_max, tracking=0):
    lineas, act = [], ""
    for p in txt.split():
        prueba = (act + " " + p).strip()
        if _ancho(f, prueba, tracking) <= ancho_max or not act:
            act = prueba
        else:
            lineas.append(act)
            act = p
    if act:
        lineas.append(act)
    return lineas


def _texto(txt, clave, size, color, tracking=0, ancho_max=None, max_lineas=3,
           alinear="left", interlinea=1.2):
    """Texto en una imagen RGBA del tamaño justo."""
    f = _fuente(clave, size)
    lineas = _envolver(txt, f, ancho_max, tracking) if ancho_max else [txt]
    lineas = lineas[:max_lineas]
    lh = int(size * interlinea)
    asc, desc = f.getmetrics()
    wmax = max(int(_ancho(f, l, tracking)) for l in lineas) + 4
    img = Image.new("RGBA", (wmax, lh * (len(lineas) - 1) + asc + desc + 6), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, l in enumerate(lineas):
        lw = _ancho(f, l, tracking)
        x0 = 0 if alinear == "left" else (wmax - lw) / 2 if alinear == "center" else wmax - lw
        if tracking:
            x = x0
            for ch in l:
                d.text((x, i * lh), ch, font=f, fill=tuple(color) + (255,))
                x += f.getlength(ch) + tracking
        else:
            d.text((x0, i * lh), l, font=f, fill=tuple(color) + (255,))
    return img


def _rr(w, h, r, fill, borde=None, bw=0):
    """Rectángulo redondeado suave (dibujado al triple y reducido)."""
    ss = 3
    im = Image.new("RGBA", (int(w * ss), int(h * ss)), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle(
        (0, 0, w * ss - 1, h * ss - 1), r * ss, fill=tuple(fill) + (255,),
        outline=(tuple(borde) + (255,)) if borde else None, width=int(bw * ss))
    return im.resize((int(w), int(h)), Image.LANCZOS)


def _circulo(d, color):
    ss = 3
    im = Image.new("RGBA", (d * ss, d * ss), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((0, 0, d * ss - 1, d * ss - 1), fill=tuple(color) + (255,))
    return im.resize((d, d), Image.LANCZOS)


def _icono(nombre, size, color, detalle=CREMA):
    """Icono vectorial sencillo (sin emojis ni fuentes)."""
    S = 4
    n = size * S
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    col, det = tuple(color) + (255,), tuple(detalle) + (255,)
    c = n / 2

    def P(*pts):
        return [(x * n, y * n) for x, y in pts]

    if nombre == "gema":
        d.polygon(P((.22, .12), (.78, .12), (.95, .38), (.05, .38)), fill=col)
        d.polygon(P((.05, .38), (.95, .38), (.5, .93)), fill=col)
        for a, b in (((.22, .12), (.35, .38)), ((.78, .12), (.65, .38)), ((.35, .38), (.5, .93)),
                     ((.65, .38), (.5, .93)), ((.05, .38), (.95, .38))):
            d.line(P(a, b), fill=det, width=int(n * .035))
    elif nombre == "moneda":
        d.ellipse((n * .04, n * .04, n * .96, n * .96), fill=col)
        d.ellipse((n * .17, n * .17, n * .83, n * .83), outline=det, width=int(n * .05))
        pts = []
        for i in range(10):
            r = n * .17 if i % 2 == 0 else n * .07
            a = -math.pi / 2 + i * math.pi / 5
            pts.append((c + r * math.cos(a), c + r * math.sin(a)))
        d.polygon(pts, fill=det)
    elif nombre == "mando":
        d.rounded_rectangle((n * .04, n * .26, n * .96, n * .80), int(n * .22), fill=col)
        cx, cy = n * .27, n * .53
        d.rectangle((cx - n * .09, cy - n * .025, cx + n * .09, cy + n * .025), fill=det)
        d.rectangle((cx - n * .025, cy - n * .09, cx + n * .025, cy + n * .09), fill=det)
        for bx, by in ((.70, .46), (.80, .58)):
            d.ellipse((n * (bx - .05), n * (by - .05), n * (bx + .05), n * (by + .05)), fill=det)
    elif nombre == "nota":
        d.ellipse((n * .14, n * .64, n * .46, n * .88), fill=col)
        d.ellipse((n * .56, n * .54, n * .88, n * .78), fill=col)
        d.rectangle((n * .40, n * .20, n * .46, n * .76), fill=col)
        d.rectangle((n * .82, n * .10, n * .88, n * .66), fill=col)
        d.polygon(P((.40, .20), (.88, .10), (.88, .26), (.40, .36)), fill=col)
    elif nombre == "cohete":
        d.polygon(P((.5, .04), (.70, .30), (.70, .66), (.30, .66), (.30, .30)), fill=col)
        d.polygon(P((.30, .50), (.12, .76), (.30, .70)), fill=col)
        d.polygon(P((.70, .50), (.88, .76), (.70, .70)), fill=col)
        d.polygon(P((.38, .70), (.62, .70), (.5, .96)), fill=col)
        d.ellipse((n * .42, n * .26, n * .58, n * .42), fill=det)
    elif nombre == "flecha":
        d.line(P((.14, .5), (.78, .5)), fill=col, width=int(n * .12))
        d.line(P((.56, .22), (.86, .5), (.56, .78)), fill=col, width=int(n * .12), joint="curve")
    elif nombre == "estrella":
        pts = []
        for i in range(10):
            r = n * .46 if i % 2 == 0 else n * .19
            a = -math.pi / 2 + i * math.pi / 5
            pts.append((c + r * math.cos(a), c + r * math.sin(a)))
        d.polygon(pts, fill=col)
    elif nombre == "rayo":
        d.polygon(P((.58, .04), (.20, .56), (.46, .56), (.38, .96), (.80, .38), (.54, .38)), fill=col)
    elif nombre == "check":
        d.ellipse((n * .06, n * .06, n * .94, n * .94), outline=col, width=int(n * .09))
        d.line(P((.28, .52), (.44, .68), (.74, .34)), fill=col, width=int(n * .10), joint="curve")
    elif nombre == "diamante":
        d.polygon(P((.5, .06), (.92, .38), (.5, .94), (.08, .38)), fill=col)
        d.line(P((.08, .38), (.92, .38)), fill=det, width=int(n * .04))
    elif nombre == "escudo":
        d.polygon(P((.5, .05), (.88, .20), (.82, .62), (.5, .95), (.18, .62), (.12, .20)),
                  outline=col, width=int(n * .08))
        d.line(P((.32, .50), (.45, .63), (.68, .36)), fill=col, width=int(n * .08), joint="curve")
    elif nombre == "candado":
        d.rounded_rectangle((n * .18, n * .42, n * .82, n * .92), int(n * .08), fill=col)
        d.arc((n * .28, n * .06, n * .72, n * .66), 180, 360, fill=col, width=int(n * .09))
    else:
        d.ellipse((n * .1, n * .1, n * .9, n * .9), fill=col)
    return img.resize((size, size), Image.LANCZOS)


def _componer(base, img, x, y):
    base.alpha_composite(img, dest=(int(x), int(y)))


# ----------------------------------------------------------------------------
# Elementos animados
# ----------------------------------------------------------------------------

class El:
    """Imagen RGBA que entra (subir / izq / der / pop / revelar), se queda y sale con fundido."""

    def __init__(self, img, x, y, t0, t1, anim="subir", dur_in=0.55, idle=0.0, sale=True):
        self.img, self.x, self.y = img, x, y
        self.t0, self.t1, self.anim, self.dur_in, self.idle = t0, t1, anim, dur_in, idle
        self.sale = sale
        self.rgb = img.convert("RGB")
        self.alfa = img.getchannel("A")

    def pintar(self, frame, t):
        if t < self.t0 or t > self.t1 + 0.01:
            return
        p = (t - self.t0) / self.dur_in
        sal = _c((t - (self.t1 - 0.26)) / 0.26) if self.sale else 0.0
        a = (_c(p * 1.6) if self.anim != "pop" else _c(p * 3)) * (1 - sal)
        if a <= 0.003:
            return
        x, y = self.x, self.y + (-24 * _out_cubic(sal) if self.sale else 0)
        rgb, alfa = self.rgb, self.alfa
        w, h = self.img.size
        if self.anim == "subir":
            y += (1 - _out_cubic(p)) * 70
        elif self.anim == "izq":
            x -= (1 - _out_back(p, 1.1)) * (self.x + w + 30)
        elif self.anim == "der":
            x += (1 - _out_back(p, 1.1)) * (W - self.x + 30)
        elif self.anim == "pop":
            s = 0.55 + 0.45 * _out_back(p, 1.9)
            nw, nh = max(2, int(w * s)), max(2, int(h * s))
            rgb, alfa = rgb.resize((nw, nh), Image.BILINEAR), alfa.resize((nw, nh), Image.BILINEAR)
            x += (w - nw) / 2
            y += (h - nh) / 2
        elif self.anim == "revelar":
            q = _out_cubic(p)
            cw = max(1, int(w * q))
            rgb, alfa = rgb.crop((0, 0, cw, h)), alfa.crop((0, 0, cw, h))
            y += (1 - q) * 38
        if self.idle:
            y += self.idle * math.sin((t - self.t0) * 2.3)
        if a < 0.999:
            alfa = alfa.point([int(i * a) for i in range(256)])
        frame.paste(rgb, (int(round(x)), int(round(y))), alfa)


class ElAnim(El):
    """Igual que El, pero con varios cuadros (GIF): cambia de cuadro con el tiempo."""

    def __init__(self, frames, durs, x, y, t0, t1, anim="pop", dur_in=0.6, idle=6.0):
        super().__init__(frames[0], x, y, t0, t1, anim, dur_in, idle)
        self.imgs = frames
        self.rgbs = [f.convert("RGB") for f in frames]
        self.alfas = [f.getchannel("A") for f in frames]
        self.durs = list(durs) if durs and len(durs) == len(frames) else [0.08] * len(frames)
        self.ciclo = max(0.05, sum(self.durs))

    def pintar(self, frame, t):
        if self.t0 <= t <= self.t1 + 0.01:
            u, acc, i = (t - self.t0) % self.ciclo, 0.0, 0
            for k, dd in enumerate(self.durs):
                acc += dd
                if u < acc:
                    i = k
                    break
            self.img, self.rgb, self.alfa = self.imgs[i], self.rgbs[i], self.alfas[i]
        super().pintar(frame, t)


def cargar_imagen(ruta, max_lado=1100):
    """Abre una imagen tuya (png, jpg, webp...) como RGBA, sin pasarse de tamaño."""
    im = Image.open(ruta)
    im.load()
    im = im.convert("RGBA")
    k = min(1.0, max_lado / max(im.size))
    if k < 1.0:
        im = im.resize((max(2, int(im.width * k)), max(2, int(im.height * k))), Image.LANCZOS)
    return im


def _foto_en(img, caja_w, caja_h, radio=34):
    """Ajusta tu imagen dentro de una caja. Si no tiene transparencia: esquinas redondeadas + borde blanco."""
    k = min(caja_w / img.width, caja_h / img.height)
    im = img.resize((max(2, int(img.width * k)), max(2, int(img.height * k))), Image.LANCZOS)
    if np.asarray(im.getchannel("A")).min() > 250:
        w, h = im.size
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radio, fill=255)
        im.putalpha(mask)
        marco = Image.new("RGBA", (w + 16, h + 16), (0, 0, 0, 0))
        ImageDraw.Draw(marco).rounded_rectangle((0, 0, w + 15, h + 15), radio + 6, fill=BLANCO + (255,))
        marco.alpha_composite(im, dest=(8, 8))
        return marco
    return im


def _sticker_el(datos, cx, cy, lado, t0, t1):
    """GIF/sticker animado centrado en (cx, cy)."""
    frames = datos["frames"]
    k = lado / max(frames[0].size)
    tam = (max(2, int(frames[0].width * k)), max(2, int(frames[0].height * k)))
    frames = [f.resize(tam, Image.LANCZOS) for f in frames]
    return ElAnim(frames, datos.get("durs"), cx - tam[0] / 2, cy - tam[1] / 2, t0, t1, "pop", 0.6, 6.0)


def _personaje_el(datos, t0, t1, alto=440, ancho=300, base=1505):
    """Personaje (video sin fondo) de pie en la esquina derecha; `base` = donde apoya los pies."""
    frames = datos["frames"]
    k = min(alto / frames[0].height, ancho / frames[0].width)
    tam = (max(2, int(frames[0].width * k)), max(2, int(frames[0].height * k)))
    frames = [f.resize(tam, Image.LANCZOS) for f in frames]
    x = W - M + 10 - tam[0]
    y = base - tam[1]
    return ElAnim(frames, datos.get("durs"), x, y, t0, t1, "subir", 0.6, 0.0)


# ----------------------------------------------------------------------------
# Piezas de diseño
# ----------------------------------------------------------------------------

_DY = 0          # cuánto se baja el contenido cuando hay banner arriba


def _banner_img(banner):
    k = min((W - 2 * M) / banner.width, 190 / banner.height)
    b = banner.convert("RGBA").resize((max(2, int(banner.width * k)), max(2, int(banner.height * k))),
                                      Image.LANCZOS)
    if np.asarray(b.getchannel("A")).min() > 250:          # sin transparencia: esquinas redondeadas
        mask = Image.new("L", b.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, b.width - 1, b.height - 1), 22, fill=255)
        b.putalpha(mask)
    return b


def _base_estatica(nombre_corto, banner=None):
    """Fondo crema + cabecera (o tu banner) + pie (lo que NO se mueve entre escenas)."""
    global _DY
    im = Image.new("RGBA", (W, H), CREMA + (255,))
    if banner is not None:
        b = _banner_img(banner)
        _componer(im, b, (W - b.width) // 2, 62)
        _DY = max(0, 62 + b.height + 28 - 208)
    else:
        _DY = 0
        lado = 62                                           # marca (cuadrito + nombre)
        _componer(im, _rr(lado, lado, 16, TINTA), M, 78)
        ini = _texto(NOMBRE_TIENDA[:1].upper(), "poppins_xb", 40, CREMA)
        _componer(im, ini, M + (lado - ini.width) // 2, 78 + (lado - 40 * 1.2) // 2 - 2)
        _componer(im, _circulo(14, ACENTO), M + lado - 10, 78 - 4)
        nom = _texto(NOMBRE_TIENDA.upper(), "poppins_xb", 34, TINTA, tracking=1)
        _componer(im, nom, M + lado + 20, 78 + (lado - nom.height) // 2 + 2)
        der = _texto(f"{nombre_corto.upper()}  |  COLMADO DIGITAL", "poppins_sb", 21, GRIS, tracking=2)
        _componer(im, der, W - M - der.width, 78 + (lado - der.height) // 2 + 4)
        ImageDraw.Draw(im).line((M, 168, W - M, 168), fill=TINTA + (46,), width=2)
    d = ImageDraw.Draw(im)
    pie = _texto(f"{NOMBRE_TIENDA.upper()}  ·  {SLOGAN.upper()}", "poppins_sb", 20, GRIS, tracking=2,
                 ancho_max=W - 2 * M, max_lineas=1)
    _componer(im, pie, M, 1776)
    d.line((M, 1836, W - M, 1836), fill=TINTA + (30,), width=4)
    return im.convert("RGB")


def _dividir_titular(texto):
    pal = texto.split()
    if len(pal) <= 1:
        return [texto.strip()]
    mejor, mejor_d = 1, 1e9
    for k in range(1, len(pal)):
        a, b = " ".join(pal[:k]), " ".join(pal[k:])
        dif = abs(len(a) - len(b)) + (3 if len(a) > len(b) else 0)
        if dif < mejor_d:
            mejor, mejor_d = k, dif
    return [" ".join(pal[:mejor]), " ".join(pal[mejor:])]


def _titular(lineas, t0, t1):
    """Titular de dos tonos: 1ª línea tinta, 2ª línea acento. Devuelve elementos."""
    ancho = W - 2 * M
    lineas = [l for l in lineas if l]
    els = []
    y = 262 + _DY
    for i, l in enumerate(lineas[:2]):
        size = 126
        while size > 60 and _ancho(_fuente("poppins_xb", size), l) > ancho:
            size -= 4
        img = _texto(l, "poppins_xb", size, TINTA if i == 0 else ACENTO_T, ancho_max=ancho + 40,
                     max_lineas=1, interlinea=1.0)
        els.append(El(img, M, y, t0 + 0.32 + i * 0.16, t1, "revelar", dur_in=0.55))
        y += int(size * 1.1)
    return els, y


def _kicker(texto, t0, t1):
    img = _texto(texto, "poppins_sb", 27, GRIS, tracking=3, ancho_max=W - 2 * M, max_lineas=1)
    return El(img, M, 208 + _DY, t0 + 0.12, t1, "subir", dur_in=0.45)


def _trozos(narracion, maximo=6):
    """Parte la narración en frases cortas para los subtítulos."""
    pal, trozos, act = narracion.split(), [], []
    for p in pal:
        act.append(p)
        fin = p[-1] in ".?!;:,…"
        if len(act) >= maximo or (fin and len(act) >= 3):
            trozos.append(" ".join(act))
            act = []
    if act:
        if trozos and len(act) <= 2:
            trozos[-1] += " " + " ".join(act)
        else:
            trozos.append(" ".join(act))
    return trozos


def _subtitulos(narracion, t_ini, t_fin, t1):
    """Píldora oscura con el texto de la voz, cambiando por frases (sincronizada con el audio)."""
    trozos = _trozos(narracion)
    if not trozos:
        return []
    pesos = [max(1, len(t)) for t in trozos]
    total = float(sum(pesos))
    els, t = [], t_ini
    for i, (tr, pz) in enumerate(zip(trozos, pesos)):
        dur = (t_fin - t_ini) * pz / total
        txt = _texto(tr, "poppins_sb", 44, BLANCO, ancho_max=W - 2 * M - 110, max_lineas=2,
                     alinear="center", interlinea=1.22)
        pw, ph = min(W - 2 * M, txt.width + 110), txt.height + 52
        pill = _rr(pw, ph, 30, TINTA)
        _componer(pill, txt, (pw - txt.width) // 2, 24)
        fin = t + dur if i < len(trozos) - 1 else t1
        els.append(El(pill, (W - pw) // 2, 1590 - ph // 2 + 20, t, fin, "subir", dur_in=0.3,
                      sale=(i == len(trozos) - 1)))
        t += dur
    return els


def _mascota(alto):
    ruta = RAIZ / "mascota.png"
    if not ruta.exists():
        return None
    try:
        im = Image.open(ruta).convert("RGBA")
        k = alto / im.height
        return im.resize((max(2, int(im.width * k)), alto), Image.LANCZOS)
    except Exception:  # noqa: BLE001
        return None


def _tarjeta_hero(icono, nombre_corto, h=740, foto=None):
    """Tarjeta beige con tu imagen (o tu mascota, o el ícono del producto) y etiqueta oscura."""
    w = W - 2 * M
    card = _rr(w, h, 44, BEIGE)
    if foto is not None:
        f = _foto_en(foto, w - 150, h - 190)
        _componer(card, f, (w - f.width) // 2, (h - 90 - f.height) // 2 + 10)
        masc = None
    else:
        halo = int(h * 0.78)
        _componer(card, _circulo(halo, BEIGE_CLARO), (w - halo) // 2, (h - halo) // 2 - 20)
        masc = _mascota(int(h * 0.74))
    if foto is not None:
        pass
    elif masc is not None:
        _componer(card, masc, (w - masc.width) // 2, (h - masc.height) // 2 - 28)
    else:
        isz = int(h * 0.46)
        _componer(card, _icono(icono, isz, ACENTO_T, BEIGE_CLARO), (w - isz) // 2, (h - isz) // 2 - 28)
    for (cx, cy) in ((34, 34), (w - 34, 34), (34, h - 34), (w - 34, h - 34)):   # "manijas"
        _componer(card, _rr(22, 22, 4, ACENTO, BLANCO, 3), cx - 11, cy - 11)
    tag = _texto(nombre_corto.upper() + ".", "poppins_b", 30, BLANCO, tracking=2, ancho_max=w - 160,
                 max_lineas=1)
    tw, th = tag.width + 56, tag.height + 24
    pill = _rr(tw, th, 14, TINTA)
    _componer(pill, tag, 28, 10)
    _componer(card, pill, 40, h - th - 44)
    return card


# ----------------------------------------------------------------------------
# Escenas
# ----------------------------------------------------------------------------

def _foto(ctx, i):
    """Imagen tuya para la escena i (None si no hay)."""
    ims = ctx.get("imagenes") or []
    if not ims:
        return None
    if i == 0:
        return ims[0]
    if i == 1:
        return ims[1] if len(ims) > 1 else None
    return ims[2] if len(ims) > 2 else ims[0]


def _personaje_escena(ctx, t0, t1, **kw):
    if not ctx.get("personaje"):
        return [], []
    return [_personaje_el(ctx["personaje"], t0, t1, **kw)], [(t0, "pop")]


def _sticker_escena(ctx, escena, cx, cy, lado, t0, t1):
    """Reparte los GIFs: el 1º en la escena 1, el 2º en la 4 y el 3º en la 2."""
    orden = {0: 0, 3: 1, 1: 2}
    k = orden.get(escena)
    sts = ctx.get("stickers") or []
    if k is None or k >= len(sts):
        return [], []
    return [_sticker_el(sts[k], cx, cy, lado, t0, t1)], [(t0, "pop")]


def _voz_ventana(a, d):
    """(inicio, fin) de la voz dentro de la escena. `a` = duración del audio o None."""
    if a:
        return INICIO_VOZ, INICIO_VOZ + a
    return 0.9, max(1.5, d - 0.5)


def _escena_gancho(sb, ctx, s, d, a):
    t1 = s + d
    els = [_kicker(KICKERS[0], s, t1)]
    tit, y = _titular(_dividir_titular(sb["gancho"]["texto"]), s, t1)
    els += tit
    card = _tarjeta_hero(ctx["icono"], ctx["corto"], h=720, foto=_foto(ctx, 0))
    y_card = max(y + 50, 640)
    els.append(El(card, M, y_card, s + 0.75, t1, "pop", dur_in=0.7, idle=7))
    cy_st = y_card + 25 if ctx.get("personaje") else y_card + 720 - 70      # con personaje, el GIF sube
    st, fx = _sticker_escena(ctx, 0, (M + 100) if ctx.get("personaje") else (W - M - 100), cy_st, 300, s + 1.3, t1)
    els += st
    pe, pfx = _personaje_escena(ctx, s + 1.0, t1)
    els += pe
    fx = fx + pfx
    v0, v1 = _voz_ventana(a, d)
    els += _subtitulos(sb["gancho"]["narracion"], s + v0, s + v1, t1)
    sfx = [(s, "whoosh"), (s + 0.75, "pop")] + fx
    return els, sfx


def _escena_solucion(sb, ctx, s, d, a):
    t1 = s + d
    sol = sb["solucion"]
    els = [_kicker(KICKERS[1], s, t1)]
    tit, y = _titular([sol["letrero"], sol["subletrero"]], s, t1)
    els += tit
    w, h = W - 2 * M, 700
    card = _rr(w, h, 44, VERDE_T)
    lab = _texto(NOMBRE_TIENDA.upper(), "poppins_b", 26, ACENTO, tracking=3, max_lineas=1)
    _componer(card, lab, 50, 46)
    dia = 360
    foto = _foto(ctx, 1)
    if foto is not None:
        f = _foto_en(foto, 480, 300, radio=30)
        if np.asarray(foto.getchannel("A")).min() <= 250:      # logo con transparencia: placa clara detrás
            placa = _rr(f.width + 70, f.height + 70, 44, BEIGE_CLARO)
            _componer(card, placa, (w - placa.width) // 2, 120 + (dia - placa.height) // 2)
        _componer(card, f, (w - f.width) // 2, 120 + (dia - f.height) // 2)
    else:
        _componer(card, _circulo(dia, ACENTO), (w - dia) // 2, 120)
        isz = 210
        _componer(card, _icono(ctx["icono"], isz, VERDE_T, ACENTO), (w - isz) // 2, 120 + (dia - isz) // 2)
    nom = _texto(ctx["corto"], "poppins_xb", 72, BLANCO, ancho_max=w - 100, max_lineas=1,
                 alinear="center")
    _componer(card, nom, (w - nom.width) // 2, 530)
    y_card = max(y + 50, 640)
    els.append(El(card, M, y_card, s + 0.7, t1, "pop", dur_in=0.65, idle=6))
    cy_st = y_card + 25 if ctx.get("personaje") else y_card + 700 - 60
    st, fx = _sticker_escena(ctx, 1, (M + 100) if ctx.get("personaje") else (W - M - 100), cy_st, 280, s + 1.3, t1)
    els += st
    pe, pfx = _personaje_escena(ctx, s + 1.0, t1)
    els += pe
    fx = fx + pfx
    v0, v1 = _voz_ventana(a, d)
    els += _subtitulos(sol["narracion"], s + v0, s + v1, t1)
    return els, [(s, "whoosh"), (s + 0.7, "impacto")] + fx


def _escena_beneficios(sb, ctx, s, d, a):
    t1 = s + d
    ben = sb["beneficios"]
    els = [_kicker(KICKERS[2], s, t1)]
    tit, y = _titular(_dividir_titular(ben["encabezado"]), s, t1)
    els += tit
    w, hc, gap = W - 2 * M, 200, 24
    estilos = [(VERDE_T, BLANCO, ACENTO, ACENTO, VERDE_T),
               (ACENTO, TINTA, TINTA, TINTA, ACENTO),
               (BEIGE, TINTA, ACENTO_T, TINTA, BEIGE)]
    iconos = ["rayo", "check", "estrella"]
    y0 = max(y + 40, 600)
    sfx = [(s, "whoosh")]
    v0, v1 = _voz_ventana(a, d)
    paso = max(0.5, (v1 - v0) * 0.24)
    for i, punto in enumerate(ben["puntos"][:3]):
        fondo, c_txt, c_num, c_ico, c_det = estilos[i]
        card = _rr(w, hc, 34, fondo)
        num = _texto(f"0{i + 1}", "poppins_b", 24, c_num, tracking=3, max_lineas=1)
        _componer(card, num, 44, 34)
        tx = _texto(punto, "poppins_xb", 50, c_txt, ancho_max=w - 270, max_lineas=2, interlinea=1.08)
        _componer(card, tx, 44, 74)
        caja = 118
        _componer(card, _rr(caja, caja, 28, c_txt if i != 1 else TINTA), w - caja - 40, (hc - caja) // 2)
        isz = 66
        _componer(card, _icono(iconos[i], isz, ACENTO if i != 1 else ACENTO, c_txt if i != 1 else TINTA),
                  w - caja - 40 + (caja - isz) // 2, (hc - isz) // 2)
        t_in = s + 0.9 + i * paso
        els.append(El(card, M, y0 + i * (hc + gap), t_in, t1, ["izq", "der", "izq"][i], dur_in=0.7))
        sfx.append((t_in + 0.12, "pop"))
    # fila de confianza
    yc = y0 + 3 * (hc + gap) + 16
    items = CONFIANZA[:4]
    for i, (ico, txt) in enumerate(items):
        celda = Image.new("RGBA", (w // 2, 58), (0, 0, 0, 0))
        _componer(celda, _icono(ico, 38, ACENTO_T, CREMA), 0, 8)
        _componer(celda, _texto(txt, "poppins_sb", 27, TINTA, ancho_max=w // 2 - 56, max_lineas=1), 54, 8)
        els.append(El(celda, M + (i % 2) * (w // 2), yc + (i // 2) * 62,
                      s + 0.9 + 3 * paso + 0.15 * i, t1, "subir", dur_in=0.45))
    els += _subtitulos(ben["narracion"], s + v0, s + v1, t1)
    return els, sfx


def _escena_cierre(sb, ctx, s, d, a):
    t1 = s + d
    cie = sb["cierre"]
    els = [_kicker(KICKERS[3], s, t1)]
    tit, y = _titular(_dividir_titular(cie["texto"]), s, t1)
    els += tit
    card = _tarjeta_hero(ctx["icono"], ctx["corto"], h=470, foto=_foto(ctx, 3))
    y_card = max(y + 40, 600)
    els.append(El(card, M, y_card, s + 0.65, t1, "pop", dur_in=0.65, idle=6))
    # botón de llamada a la acción
    w, h = W - 2 * M, 170
    btn = _rr(w, h, 40, ACENTO)
    tx = _texto(CTA_BOTON, "poppins_xb", 58, TINTA, tracking=2, max_lineas=1)
    _componer(btn, tx, 56, (h - tx.height) // 2 + 2)
    dia = 108
    _componer(btn, _circulo(dia, TINTA), w - dia - 32, (h - dia) // 2)
    _componer(btn, _icono("flecha", 56, ACENTO, ACENTO), w - dia - 32 + (dia - 56) // 2, (h - 56) // 2)
    y_btn = y_card + 470 + 40
    els.append(El(btn, M, y_btn, s + 1.25, t1, "pop", dur_in=0.7, idle=5))
    slo = _texto(SLOGAN, "poppins_sb", 34, GRIS, ancho_max=w, max_lineas=1, alinear="center")
    els.append(El(slo, (W - slo.width) // 2, y_btn + h + 34, s + 1.7, t1, "subir", dur_in=0.45))
    v0, v1 = _voz_ventana(a, d)
    cy_st = y_card + 25 if ctx.get("personaje") else y_card + 470 - 70
    st, fx = _sticker_escena(ctx, 3, (M + 90) if ctx.get("personaje") else (W - M - 90), cy_st, 260, s + 1.5, t1)
    els += st
    pe, pfx = _personaje_escena(ctx, s + 1.2, t1, alto=400, base=y_card + 470 - 14)
    els += pe
    fx = fx + pfx
    els += _subtitulos(cie["narracion"], s + v0, s + v1, t1)
    return els, [(s, "whoosh"), (s + 0.65, "pop"), (s + 1.25, "brillo")] + fx


# ----------------------------------------------------------------------------
# Audio
# ----------------------------------------------------------------------------

def _ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def _leer_audio(ruta):
    """Audio -> array float32 estéreo a 44.1 kHz."""
    cmd = [_ffmpeg(), "-v", "error", "-i", str(ruta), "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True, timeout=120).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).copy()


def _mezclar(total, voces_t, efectos, musica):
    """voces_t: [(t, array)]; efectos: [(t, nombre)]. Devuelve array estéreo o None."""
    if not voces_t and not efectos and not musica:
        return None
    out = np.zeros((int(SR * (total + 0.5)), 2), np.float32)

    def poner(t, a, g=1.0):
        i0 = max(0, int(t * SR))
        i1 = min(len(out), i0 + len(a))
        if i1 > i0:
            out[i0:i1] += a[: i1 - i0] * g

    if musica:
        try:
            m = _leer_audio(musica)
            if len(m):
                rep = int(np.ceil(len(out) / len(m)))
                m = np.tile(m, (rep, 1))[: len(out)] * 0.13
                f = int(SR * 1.5)
                m[:f] *= np.linspace(0, 1, f)[:, None]
                m[-f:] *= np.linspace(1, 0, f)[:, None]
                out += m
        except Exception:  # noqa: BLE001
            pass
    for t, a in voces_t:
        poner(t, a, 1.0)
    cache = {}
    for t, nombre in efectos:
        if nombre not in SFX._SONIDOS:
            continue
        if nombre not in cache:
            fn, g = SFX._SONIDOS[nombre]
            mono = fn() * g * 0.55
            cache[nombre] = np.stack([mono, mono], axis=1).astype(np.float32)
        poner(t, cache[nombre])
    pico = float(np.abs(out).max())
    if pico > 0.95:
        out *= 0.95 / pico
    return out[: int(SR * total)]


def _escribir_wav(ruta, a):
    with wave.open(str(ruta), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype("<i2").tobytes())


# ----------------------------------------------------------------------------
# Plan y render
# ----------------------------------------------------------------------------

class Plan:
    """Todo el video ya armado: `frame(t)` devuelve la imagen, `audio` la mezcla de sonido."""

    def __init__(self, sb, producto, nombre_corto, voces=None, sonidos=True, musica=None,
                 imagenes=None, stickers=None, personaje=None, banner=None):
        ctx = dict(icono=ICONO_PRODUCTO.get(producto, "estrella"), corto=nombre_corto,
                   imagenes=imagenes or [], stickers=stickers or [], personaje=personaje)
        self.base = _base_estatica(nombre_corto, banner)
        narr = [sb[k]["narracion"] for k in ("gancho", "solucion", "beneficios", "cierre")]
        voces = list(voces or [None] * 4)
        audios = []
        for i in range(4):
            r = voces[i] if i < len(voces) else None
            audios.append(_leer_audio(r) if r and os.path.exists(r) else None)
        durs_voz = [len(x) / SR if x is not None else None for x in audios]
        self.escenas, t = [], 0.0
        for i in range(4):
            if durs_voz[i]:
                d = max(DURACION_MIN[i], INICIO_VOZ + durs_voz[i] + 0.8)
            else:
                d = max(DURACION_MIN[i], INICIO_VOZ + len(narr[i].split()) * 0.40 + 0.8)
            self.escenas.append((t, d))
            t += d
        self.duracion = t
        fabricas = (_escena_gancho, _escena_solucion, _escena_beneficios, _escena_cierre)
        self.elementos, efectos, voces_t = [], [], []
        for i, fab in enumerate(fabricas):
            s, d = self.escenas[i]
            els, fx = fab(sb, ctx, s, d, durs_voz[i])
            self.elementos += els
            efectos += fx
            if audios[i] is not None:
                voces_t.append((s + INICIO_VOZ, audios[i]))
        self.audio = _mezclar(self.duracion, voces_t, efectos if sonidos else [], musica)

    def frame(self, t):
        fr = self.base.copy()
        for e in self.elementos:
            e.pintar(fr, t)
        # barra de progreso (naranja) sobre la línea del pie
        p = _c(t / self.duracion)
        ImageDraw.Draw(fr).line((M, 1836, M + int((W - 2 * M) * p), 1836), fill=ACENTO, width=6)
        return fr


def render(sb, producto, nombre_corto, voces, ruta_salida, sonidos=True, musica=None,
           imagenes=None, stickers=None, personaje=None, banner=None, progreso=None):
    """Genera el MP4 vertical 1080x1920. Devuelve la duración en segundos."""
    def avisar(msg):
        if progreso:
            try:
                progreso(msg)
            except Exception:  # noqa: BLE001
                pass

    avisar("Diseñando las escenas…")
    plan = Plan(sb, producto, nombre_corto, voces, sonidos, musica, imagenes, stickers, personaje, banner)
    ruta_salida = str(ruta_salida)
    os.makedirs(os.path.dirname(os.path.abspath(ruta_salida)), exist_ok=True)
    tmp = None
    cmd = [_ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-"]
    if plan.audio is not None:
        tmp = os.path.join(tempfile.gettempdir(), f"motion_audio_{os.getpid()}.wav")
        _escribir_wav(tmp, plan.audio)
        cmd += ["-i", tmp, "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-an"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", "-t", f"{plan.duracion:.3f}", ruta_salida]
    err = tempfile.TemporaryFile()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err)
    total = int(round(plan.duracion * FPS))
    ultimo = -1
    try:
        for n in range(total):
            proc.stdin.write(plan.frame(n / FPS).tobytes())
            pct = int(100 * n / total)
            if pct // 10 != ultimo:
                ultimo = pct // 10
                avisar(f"Renderizando el video… {pct}%")
        proc.stdin.close()
        proc.wait(timeout=300)
    except BrokenPipeError:
        pass
    if proc.returncode not in (0, None):
        err.seek(0)
        raise RuntimeError("ffmpeg falló: " + err.read().decode(errors="ignore")[-400:])
    if tmp and os.path.exists(tmp):
        try:
            os.remove(tmp)
        except OSError:
            pass
    return plan.duracion