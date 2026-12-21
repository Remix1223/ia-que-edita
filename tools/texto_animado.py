"""
TEXTOS ANIMADOS (sin IA, todo en la PC): neón con brillo, entrada «pop», parpadeo, cambio de fuentes…

Cada texto animado se dibuja como una secuencia corta de PNG (solo donde hay animación: al entrar y al salir) más un
cuadro fijo que dura el resto. Se le pasa a ffmpeg como UNA entrada (concat de imágenes con su duración).
Todos los cuadros de un texto tienen el MISMO tamaño (el lienzo más grande que necesite), así no se mueve de sitio.

    from tools import texto_animado as TA
    lista = TA.secuencia(texto, ancho_video=1080, fps=30, carpeta=cache)   # -> ruta del .ffconcat
"""
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

COLORES = {"blanco": (255, 255, 255), "amarillo": (255, 230, 40), "rojo": (240, 40, 40), "negro": (15, 15, 15),
           "azul": (60, 140, 255), "verde": (70, 230, 110), "naranja": (255, 140, 30), "rosa": (255, 90, 190),
           "dorado": (240, 190, 80), "morado": (170, 90, 255)}
# neón: el color del brillo y el del «tubo» encendido (casi blanco en el centro, como un neón de verdad)
NEON = {"amarillo": (255, 214, 30), "naranja": (255, 120, 10), "rojo": (255, 30, 45), "blanco": (190, 225, 255),
        "rosa": (255, 60, 200), "azul": (40, 140, 255), "verde": (40, 255, 120), "morado": (170, 60, 255),
        "dorado": (255, 190, 60)}
TAM = {"chico": 0.045, "mediano": 0.075, "grande": 0.11, "gigante": 0.16}
VERSION = 3          # súbelo si cambia el dibujo (invalida la caché de cuadros)
# palabras clave: la fuente cambia con la emoción (sección 3, estilo A del prompt)
FUENTE_EMOCION = {"fuerte": "anton", "solemne": "cinzel", "poetica": "pacifico"}
COLOR_EMOCION = {"fuerte": "rojo", "solemne": "amarillo", "poetica": "rojo"}
# «pop»: escala por cuadro (a 30 fps): crece de golpe, se pasa un poco y se asienta
ESCALA_POP = [0.55, 0.85, 1.12, 1.18, 1.08, 0.98, 1.0]


def _fuente(clave, size):
    from tools import tipografias as F
    return F._cargar_clave(clave if clave in F.CATALOGO else "anton", size)


def _lineas(texto, f, ancho_max):
    lineas, act = [], ""
    for p in str(texto).split():
        prueba = (act + " " + p).strip()
        if act and f.getlength(prueba) > ancho_max:
            lineas.append(act)
            act = p
        else:
            act = prueba
    lineas.append(act)
    return lineas


def _mascara(texto, W, size, fuente, trazo=0, margen=0):
    """Texto en blanco sobre transparente (canal alfa = la forma de las letras)."""
    f = _fuente(fuente, size)
    lineas = _lineas(texto, f, W * 0.86)
    alto_l = int(size * 1.18)
    w = int(max(f.getlength(li) for li in lineas)) + 2 * (trazo + margen) + 8
    h = alto_l * len(lineas) + 2 * (trazo + margen) + int(size * 0.25)
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    for i, li in enumerate(lineas):
        x = (w - f.getlength(li)) / 2
        d.text((x, margen + trazo + i * alto_l), li, font=f, fill=255, stroke_width=trazo, stroke_fill=255)
    return img


def _colorear(mascara, rgb, alfa=1.0):
    capa = Image.new("RGBA", mascara.size, rgb + (0,))
    capa.putalpha(mascara.point(lambda v: int(min(255, v * alfa))))
    return capa


# ----------------------------------------------------------------------------- neón
def neon(texto, W, tamano="grande", color="amarillo", fuente="tiltneon"):
    """-> (encendido, apagado): dos RGBA del mismo tamaño. «apagado» = el tubo sin luz (se ve tenue)."""
    size = max(18, int(W * TAM.get(tamano, 0.11)))
    margen = int(size * 0.75)                           # espacio para que el brillo no se corte
    trazo = max(2, size // 22)
    tubo = _mascara(texto, W, size, fuente, trazo=trazo, margen=margen)
    nucleo = _mascara(texto, W, size, fuente, trazo=0, margen=margen + trazo)
    nucleo = nucleo.resize(tubo.size) if nucleo.size != tubo.size else nucleo
    rgb = NEON.get(color, COLORES.get(color, (255, 214, 30)))
    claro = tuple(int(c + (255 - c) * 0.72) for c in rgb)          # centro casi blanco
    encendido = Image.new("RGBA", tubo.size, (0, 0, 0, 0))
    for radio, fuerza in ((size * 0.55, 0.55), (size * 0.22, 0.9), (size * 0.07, 1.0)):   # brillo en capas
        halo = tubo.filter(ImageFilter.GaussianBlur(radio))
        encendido.alpha_composite(_colorear(halo, rgb, fuerza * 1.6))
    encendido.alpha_composite(_colorear(tubo, rgb, 1.0))
    encendido.alpha_composite(_colorear(nucleo.filter(ImageFilter.GaussianBlur(max(1, size * 0.015))), claro, 1.0))
    apagado = Image.new("RGBA", tubo.size, (0, 0, 0, 0))
    apagado.alpha_composite(_colorear(tubo, tuple(int(c * 0.35) for c in rgb), 0.55))
    return encendido, apagado


def _mezcla(encendido, apagado, nivel):
    """nivel 0 = apagado, 1 = encendido (el brillo crece con el nivel)."""
    if nivel >= 0.999:
        return encendido
    out = apagado.copy()
    if nivel > 0.001:
        e = encendido.copy()
        e.putalpha(e.getchannel("A").point(lambda v: int(v * nivel)))
        out.alpha_composite(e)
    return out


# patrón de encendido de un neón (un valor por cuadro a 30 fps): chispazo, apagón, titileo y queda prendido
ENCENDIDO_NEON = [0, 1, 0, 0, 1, 1, 0, 0, 0, 0.35, 0, 1, 1, 1, 0.5, 1, 1, 1]


def _cuadros_neon(t, W, fps):
    enc, apa = neon(t["texto"], W, t.get("tamano", "grande"), t.get("color", "amarillo"),
                    t.get("fuente") or "tiltneon")
    paso = 1.0 / fps
    cuadros = []                                        # [(imagen, segundos)]
    patron = ENCENDIDO_NEON if t.get("animacion", "neon") in ("neon", "parpadeo") else [1]
    escala = 30.0 / fps                                 # el patrón está pensado a 30 fps
    n = max(1, int(round(len(patron) / escala)))
    dur = float(t["dur"])
    entrada = min(n * paso, dur * 0.5)
    for i in range(int(round(entrada / paso))):
        cuadros.append((_mezcla(enc, apa, patron[min(len(patron) - 1, int(i * escala))]), paso))
    salida = min(0.2, dur * 0.2)
    resto = dur - entrada - salida
    if resto > 0:
        cuadros.append((enc, resto))
    k = max(1, int(round(salida / paso)))
    for i in range(k):                                  # se apaga rápido al final
        img = enc.copy()
        img.putalpha(img.getchannel("A").point(lambda v, a=1 - (i + 1) / (k + 1): int(v * a)))
        cuadros.append((img, salida / k))
    return cuadros


# ----------------------------------------------------------------------------- palabra clave con «pop»
def solido(texto, W, tamano="gigante", color="rojo", fuente="anton"):
    """Texto macizo con borde negro y sombra suave (legible sobre cualquier imagen)."""
    size = max(18, int(W * TAM.get(tamano, 0.16)))
    borde = max(2, size // 14)
    margen = int(size * 0.2)
    forma = _mascara(texto, W, size, fuente, trazo=borde, margen=margen)
    letras = _mascara(texto, W, size, fuente, trazo=0, margen=margen + borde)
    letras = letras.resize(forma.size) if letras.size != forma.size else letras
    img = Image.new("RGBA", forma.size, (0, 0, 0, 0))
    img.alpha_composite(_colorear(forma.filter(ImageFilter.GaussianBlur(size * 0.08)), (0, 0, 0), 0.7))
    img.alpha_composite(_colorear(forma, (0, 0, 0), 1.0))
    img.alpha_composite(_colorear(letras, COLORES.get(color, (240, 40, 40)), 1.0))
    return img


def _escalada(img, f):
    w, h = max(1, int(img.size[0] * f)), max(1, int(img.size[1] * f))
    return img.resize((w, h), Image.LANCZOS)


def _desvanecer(img, a):
    img = img.copy()
    img.putalpha(img.getchannel("A").point(lambda v: int(v * a)))
    return img


def _cuadros_pop(t, W, fps):
    emo = t.get("emocion")
    fuente = t.get("fuente") or FUENTE_EMOCION.get(emo, "anton")
    base = solido(t["texto"], W, t.get("tamano", "gigante"), t.get("color") or COLOR_EMOCION.get(emo, "rojo"), fuente)
    tope = W * 0.94 / max(ESCALA_POP)                   # que ni el pico del «pop» se salga del video
    if base.size[0] > tope:
        base = _escalada(base, tope / base.size[0])
    paso, escala = 1.0 / fps, 30.0 / fps
    dur = float(t["dur"])
    cs = []
    for i in range(max(1, int(round(len(ESCALA_POP) / escala)))):
        f = ESCALA_POP[min(len(ESCALA_POP) - 1, int(i * escala))]
        img = _escalada(base, f)
        if i == 0:
            img = _desvanecer(img, 0.6)
        cs.append((img, paso))
    if t.get("animacion") == "parpadeo":                 # 2-3 cuadros de parpadeo después de entrar
        for vis in (0, 1, 0, 1):
            cs.append((base if vis else _desvanecer(base, 0.0), paso))
    usado = sum(d for _c, d in cs)
    salida = min(0.15, dur * 0.15)
    if dur - usado - salida > 0:
        cs.append((base, dur - usado - salida))
    k = max(1, int(round(salida / paso)))
    for i in range(k):
        cs.append((_desvanecer(base, 1 - (i + 1) / (k + 1)), salida / k))
    return cs


# ----------------------------------------------------------------------------- secuencia para ffmpeg
def animado(t) -> bool:
    return t.get("estilo") in ("neon", "clave") or t.get("animacion") in ("neon", "parpadeo", "pop")


def cuadros(t, W, fps):
    if t.get("estilo") == "neon" or t.get("animacion") == "neon":
        return _cuadros_neon(t, W, fps)
    if t.get("estilo") == "clave" or t.get("animacion") in ("pop", "parpadeo"):
        return _cuadros_pop(t, W, fps)
    raise ValueError(f"animación desconocida: {t.get('animacion')}")


def secuencia(t, W, fps, carpeta: Path) -> Path:
    """Dibuja los cuadros (con caché) y escribe el .ffconcat. Todos los PNG quedan del mismo tamaño."""
    clave = hashlib.md5(json.dumps([VERSION, {k: t.get(k) for k in ("texto", "dur", "tamano", "color", "fuente",
                                                                     "animacion", "estilo", "emocion")}, W, fps],
                                   sort_keys=True).encode()).hexdigest()[:12]
    carpeta = Path(carpeta) / f"ta_{clave}"
    lista = carpeta / "lista.ffconcat"
    if lista.is_file():
        return lista
    carpeta.mkdir(parents=True, exist_ok=True)
    cs = cuadros(t, W, fps)
    w = max(c.size[0] for c, _d in cs)
    h = max(c.size[1] for c, _d in cs)
    lineas = ["ffconcat version 1.0"]
    vistos = {}
    for i, (img, dur) in enumerate(cs):
        if img.size != (w, h):                          # centrar en el lienzo común
            lienzo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            lienzo.alpha_composite(img, ((w - img.size[0]) // 2, (h - img.size[1]) // 2))
            img = lienzo
        h_img = hashlib.md5(np.asarray(img).tobytes()).hexdigest()[:10]
        ruta = vistos.get(h_img)
        if ruta is None:                                # cuadros repetidos = un solo PNG
            ruta = carpeta / f"c{i:04d}.png"
            img.save(ruta, compress_level=1)
            vistos[h_img] = ruta
        lineas += [f"file '{ruta.as_posix()}'", f"duration {dur:.4f}"]
    lineas.append(f"file '{ruta.as_posix()}'")         # el último se repite (si no, ffmpeg ignora su duración)
    lista.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return lista
