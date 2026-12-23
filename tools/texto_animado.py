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
VERSION = 10         # súbelo si cambia el dibujo (invalida la caché de cuadros)
# palabras clave: la fuente cambia con la emoción (sección 3, estilo A del prompt)
FUENTE_EMOCION = {"fuerte": "anton", "solemne": "cinzel", "poetica": "pacifico"}
COLOR_EMOCION = {"fuerte": "rojo", "solemne": "amarillo", "poetica": "rojo"}
# «pop»: escala por cuadro (a 30 fps): crece de golpe, se pasa un poco y se asienta
ESCALA_POP = [0.55, 0.85, 1.12, 1.18, 1.08, 0.98, 1.0]


def _fuente(clave, size):
    from tools import tipografias as F
    return F._cargar_clave(clave if clave in F.CATALOGO else "anton", size)


GIGANTE_ANCHO = 0.85        # «gigante» = la línea más larga ocupa ~85 % del ancho del video
GIGANTE_MAX = 0.34          # …pero la letra nunca más alta que 34 % del ancho (palabras cortas: «NO»)


def tam_px(texto, W, tamano, fuente):
    """Tamaño de letra en píxeles. «gigante» se ajusta al texto para llenar ~85 % del ancho (no un tamaño fijo)."""
    if tamano not in ("gigante", "letra", "enorme"):
        return max(18, int(W * TAM.get(tamano, 0.11)))
    # «letra»: cada palabra de la canción grande (~62 % del ancho); «gigante»: ~85 % (palabras en un golpe);
    # «enorme»: la letra del AMV de referencia, que llena el cuadro (92 % del ancho y hasta 62 % de alto de letra)
    ancho_obj, tope = {"gigante": (GIGANTE_ANCHO, GIGANTE_MAX), "enorme": (0.92, 0.62)}.get(tamano, (0.62, 0.22))
    lo, hi = int(W * 0.05), int(W * tope)
    while hi - lo > 2:                                   # búsqueda binaria del tamaño más grande que entra
        mid = (lo + hi) // 2
        f = _fuente(fuente, mid)
        lineas = _lineas(texto, f, W * 0.86)
        alto = len(lineas) * mid * 1.18
        if max(f.getlength(li) for li in lineas) <= W * ancho_obj and alto <= W * 0.75:
            lo = mid
        else:
            hi = mid
    return lo


def _lineas(texto, f, ancho_max):
    if "\n" in str(texto):                              # cortes de línea pedidos («WIN\nNER»)
        return [li for parte in str(texto).split("\n") for li in _lineas(parte, f, ancho_max)]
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
    size = tam_px(texto, W, tamano, fuente)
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
    if t.get("corto"):                                  # letra de canción: chispazo rápido, no un encendido largo
        patron = [0.2, 1, 0, 1]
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
    size = tam_px(texto, W, tamano, fuente)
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
    caja = base.getchannel("A").getbbox()               # sin el lienzo vacío de alrededor: medir lo que se ve
    if caja:
        base = base.crop(caja)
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


# ----------------------------------------------------------------------------- final: palabra con glitch de fuentes
FUENTES_GLITCH = ["anton", "cinzel", "pacifico", "blackops", "dmserif", "archivoblack", "lobster", "courier",
                  "abril", "luckiest"]


def _separar_color(img, dx):
    """Glitch: copia roja corrida a un lado y cian al otro (como una señal que falla)."""
    a = img.getchannel("A")
    lienzo = Image.new("RGBA", (img.size[0] + 2 * abs(dx), img.size[1]), (0, 0, 0, 0))
    lienzo.alpha_composite(_colorear(a, (255, 0, 40), 0.7), (0, 0))
    lienzo.alpha_composite(_colorear(a, (0, 230, 255), 0.7), (2 * abs(dx), 0))
    lienzo.alpha_composite(img, (abs(dx), 0))
    return lienzo


def _cuadros_glitch(t, W, fps):
    """La palabra salta entre fuentes cada 2 cuadros (con algún cuadro vacío y desfase de color) ~1,2 s y se
    queda en su fuente final."""
    color = t.get("color") or "rojo"
    final = t.get("fuente") or "anton"
    tam = t.get("tamano", "gigante")
    tope = W * 0.9

    def dibujo(fuente):
        img = solido(t["texto"], W, tam, color, fuente)
        return _escalada(img, tope / img.size[0]) if img.size[0] > tope else img

    paso = 1.0 / fps
    dur = float(t["dur"])
    glitch = min(1.2, dur * 0.6)
    cs, k = [], 0
    usado = 0.0
    while usado < glitch - 1e-6:
        fuente = FUENTES_GLITCH[k % len(FUENTES_GLITCH)]
        img = dibujo(fuente)
        if k % 5 == 3:
            img = _desvanecer(img, 0.0)                    # parpadeo: un cuadro vacío
        elif k % 3 == 1:
            img = _separar_color(img, max(3, W // 140))
        d = min(2 * paso, glitch - usado)
        cs.append((img, d))
        usado += d
        k += 1
    cs.append((dibujo(final), max(paso, dur - usado)))
    return cs


# ----------------------------------------------------------------------------- glitch de color (estilo E)
def limpio(texto, W, tamano="gigante", color="blanco", fuente="anton"):
    """Letras lisas, sin borde (como el texto detrás de la persona en los vlogs), con una sombra muy suave."""
    size = tam_px(texto, W, tamano, fuente)
    margen = int(size * 0.2)
    letras = _mascara(texto, W, size, fuente, trazo=0, margen=margen)
    img = Image.new("RGBA", letras.size, (0, 0, 0, 0))
    img.alpha_composite(_colorear(letras.filter(ImageFilter.GaussianBlur(size * 0.06)), (0, 0, 0), 0.35))
    img.alpha_composite(_colorear(letras, COLORES.get(color, (255, 255, 255)), 1.0))
    return img


def _cuadros_glitch_color(t, W, fps):
    """Entra letra por letra con la señal fallando (copias roja y cian corridas que tiemblan) ~0,5 s, se asienta
    y cada ~0,9 s vuelve a fallar 2 cuadros. Cuadro a cuadro (dur = 1/fps): así se le puede quitar la persona."""
    texto = str(t["texto"])
    color, fuente, tam = t.get("color") or "blanco", t.get("fuente") or "anton", t.get("tamano", "gigante")
    tope = W * 0.92
    entero = limpio(texto, W, tam, color, fuente)
    f = min(1.0, tope / entero.size[0])
    entero = _escalada(entero, f) if f < 1 else entero
    paso = 1.0 / fps
    n = max(1, int(round(float(t["dur"]) * fps)))
    entrada = min(n, max(3, int(0.5 * fps)))
    letras = [i for i, ch in enumerate(texto) if not ch.isspace()]
    dx0 = max(4, W // 90)
    rng = np.random.default_rng(abs(hash(texto)) % (2 ** 32))
    cache_parcial = {}
    cs = []
    for k in range(n):
        if k < entrada and len(letras) > 1:            # letra por letra (las que faltan, transparentes)
            visibles = letras[min(len(letras) - 1, int(len(letras) * (k + 1) / entrada))]
            parcial = texto[:visibles + 1] + "".join(" " if ch.isspace() else "\u2007" for ch in texto[visibles + 1:])
            if parcial not in cache_parcial:
                # se dibuja el texto entero y se borra lo que aún no entra (así no se mueven las letras)
                img = entero.copy()
                corte = int(entero.size[0] * (visibles + 1) / len(texto))
                a = np.asarray(img.getchannel("A")).copy()
                a[:, corte:] = 0
                img.putalpha(Image.fromarray(a))
                cache_parcial[parcial] = img
            img = cache_parcial[parcial]
        else:
            img = entero
        fallo = k < entrada + 2 or (k - entrada) % max(1, int(0.9 * fps)) in (0, 1)
        if fallo:
            dx = int(dx0 * (1.6 if k < entrada else 1.0) * (0.5 + rng.random()))
            img = _separar_color(img, dx if rng.random() < 0.5 else -dx)
            if rng.random() < 0.35:                      # una franja horizontal corrida
                a = np.asarray(img).copy()
                y0 = int(rng.random() * a.shape[0] * 0.8)
                h = max(2, a.shape[0] // 9)
                a[y0:y0 + h] = np.roll(a[y0:y0 + h], int(dx * 2 * (rng.random() - 0.5) * 3), axis=1)
                img = Image.fromarray(a)
        cs.append((img, paso))
    return cs


# ----------------------------------------------------------------------------- letra palabra por palabra
# Alterna fuente y color según la palabra (estilo B del prompt): neón amarillo, bloque naranja, serif cursiva blanca
# con brillo, bloque rojo.
LOOKS_LETRA = [dict(estilo="neon", color="amarillo", fuente="tiltneon", mayus=True),
               dict(estilo="clave", color="naranja", fuente="anton", mayus=True),
               dict(estilo="neon", color="blanco", fuente="cormorant", mayus=False),
               dict(estilo="clave", color="rojo", fuente="archivoblack", mayus=True)]


def _partir(palabra):
    """Palabras largas en dos líneas: WINNER -> WIN / NER."""
    limpia = palabra.strip(" ,.;:!?¡¿\"'…")
    if len(limpia) >= 8:
        m = (len(limpia) + 1) // 2
        return limpia[:m] + "\n" + limpia[m:]
    return limpia


def _recortar(cs, dur):
    out, usado = [], 0.0
    for img, d in cs:
        if usado >= dur - 1e-4:
            break
        d = min(d, dur - usado)
        out.append((img, d))
        usado += d
    return out


def secuencia_letra(palabras, W, H, fps, carpeta: Path, total, tamano="gigante", golpes=(), todo_gigante=False) -> Path:
    """palabras = [{"texto", "en", "dur"}] (segundos de la línea de tiempo) -> .ffconcat de UNA sola entrada,
    lienzo W x 42% de H, con huecos transparentes entre palabras. golpes = segundos donde hay un golpe/drop:
    la palabra que cae ahí sale más grande."""
    clave = hashlib.md5(json.dumps([VERSION, palabras, W, H, fps, total, tamano, list(golpes), todo_gigante]).encode()).hexdigest()[:12]
    carpeta = Path(carpeta) / f"letra_{clave}"
    lista = carpeta / "lista.ffconcat"
    if lista.is_file():
        return lista
    carpeta.mkdir(parents=True, exist_ok=True)
    alto = int(H * 0.42) // 2 * 2
    vacio = carpeta / "vacio.png"
    Image.new("RGBA", (W, alto), (0, 0, 0, 0)).save(vacio)
    lineas = ["ffconcat version 1.0"]
    n_png = [0]

    def poner(img_o_ruta, dur):
        if dur <= 1e-4:
            return
        if isinstance(img_o_ruta, Path):
            ruta = img_o_ruta
        else:
            lienzo = Image.new("RGBA", (W, alto), (0, 0, 0, 0))
            img = img_o_ruta
            if img.size[0] > W or img.size[1] > alto:
                img = img.copy()
                img.thumbnail((W, alto))
            lienzo.alpha_composite(img, ((W - img.size[0]) // 2, (alto - img.size[1]) // 2))
            ruta = carpeta / f"p{n_png[0]:05d}.png"
            n_png[0] += 1
            lienzo.save(ruta, compress_level=1)
        lineas.extend([f"file '{ruta.as_posix()}'", f"duration {dur:.4f}"])

    t = 0.0
    for i, pw in enumerate(sorted(palabras, key=lambda x: x["en"])):
        en, dur = max(float(pw["en"]), t), float(pw["dur"])
        dur -= en - float(pw["en"])
        if dur < 0.06 or en >= total:
            continue
        dur = min(dur, total - en)
        poner(vacio, en - t)
        look = LOOKS_LETRA[i % len(LOOKS_LETRA)]
        txt = _partir(pw["texto"])
        txt = txt.upper() if look["mayus"] else txt
        golpe = any(abs(g - en) <= 0.12 for g in golpes)
        tam = "enorme" if todo_gigante else ("gigante" if golpe else
                                             ("letra" if tamano in ("grande", "gigante", "letra") else tamano))
        tt = {"texto": txt, "dur": dur, "tamano": tam, "color": look["color"], "fuente": look["fuente"],
              "estilo": look["estilo"], "animacion": "neon" if look["estilo"] == "neon" else "pop", "corto": True}
        cs = _recortar(cuadros(tt, W, fps), dur)
        if tam == "enorme":
            cs = _sin_margen(cs)
        if golpe:                                       # la palabra del golpe vibra unos cuadros
            cs = [(_vibrar(img, k), d) if k < 6 else (img, d) for k, (img, d) in enumerate(cs)]
        for img, d in cs:
            poner(img, d)
        t = en + dur
    poner(vacio, max(0.1, total - t + 0.5))
    lineas.append(f"file '{vacio.as_posix()}'")
    lista.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return lista


def _sin_margen(cs):
    """Recorta los cuadros de una palabra a lo que se VE (el neón trae un margen enorme para el brillo, y al
    encajarla en el video se achicaba). La misma caja para todos los cuadros: la animación no salta."""
    if len({img.size for img, _d in cs}) > 1:      # el «pop» cambia de tamaño y ya viene ajustado
        return cs
    caja = None
    for img, _d in cs:
        b = img.getchannel("A").point(lambda v: 255 if v > 110 else 0).getbbox()     # sin el brillo tenue
        if b:
            caja = b if caja is None else (min(caja[0], b[0]), min(caja[1], b[1]), max(caja[2], b[2]), max(caja[3], b[3]))
    if not caja:
        return cs
    w0, h0 = cs[0][0].size
    pad = max(4, (caja[3] - caja[1]) // 10)
    caja = (max(0, caja[0] - pad), max(0, caja[1] - pad), min(w0, caja[2] + pad), min(h0, caja[3] + pad))
    return [(img.crop(caja), d) for img, d in cs]


def _vibrar(img, k):
    """Corre la imagen unos píxeles (sacudida) en el cuadro k."""
    dx = [6, -5, 4, -4, 2, -1][k % 6]
    dy = [-3, 4, -2, 3, -1, 1][k % 6]
    lienzo = Image.new("RGBA", (img.size[0] + 16, img.size[1] + 16), (0, 0, 0, 0))
    lienzo.alpha_composite(img, (8 + dx, 8 + dy))
    return lienzo


# ----------------------------------------------------------------------------- secuencia para ffmpeg
def animado(t) -> bool:
    return t.get("estilo") in ("neon", "clave") or t.get("animacion") in ("neon", "parpadeo", "pop", "glitch_fuentes",
                                                                       "glitch_color")


def cuadros(t, W, fps):
    if t.get("animacion") == "glitch_fuentes":
        return _cuadros_glitch(t, W, fps)
    if t.get("animacion") == "glitch_color":
        return _cuadros_glitch_color(t, W, fps)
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
