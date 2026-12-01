"""
Plantillas de las 4 escenas del reel. Cada video elige animaciones distintas
al azar (entradas, salidas, cámara), así que no todos salen iguales.

  1. Gancho      -> fondo + texto grande (una palabra puede llevar FUEGO) + objeto 3D
  2. Solución    -> MISMO plano: cae el letrero con el producto ("pum")
  3. Beneficios  -> 3 fichas que entran con giro 3D / barrido + fila de confianza
  4. Cierre      -> título 3D (con palabra en fuego) + botón con brillo + marca

Las opciones de estilo llegan en el diccionario `op`:
  op["efecto"]   -> None | "fuego" | "azul" | "verde" | "morado"
  op["palabra"]  -> palabra del gancho que lleva el efecto
  op["palabra2"] -> palabra del cierre que lleva el efecto
  op["objeto"]   -> None | (tipo, color)   tipo: "gema" | "moneda"
  op["stickers"] -> {"gancho": [datos, ...], "solucion": [...], "beneficios": [...], "cierre": [...]}
                    (datos = salida de tools.stickers.cargar_sticker)
"""
from tools.animaciones import (ALTO, ANCHO, Chispas, ElemCapa, ElemFuego, ElemGiro, ElemLetrero,
                               Elem3D, ElemSticker, ESTILO_PALABRA, Escena, Fondo, palabra_en_texto,
                               render_boton, render_chip, render_confianza, render_insignia,
                               render_pastilla, render_texto)
from tools.motion_pro import NUEVAS_ENTRADAS, activar, fondo_pro, titulo_palabras
from tools.marca import (BLANCO, COLORES_CHIPS, CONFIANZA, CTA_BOTON, ICONOS_CHIPS,
                         NOMBRE_TIENDA, ORO, ORO_CLARO, ORO_OSCURO, SLOGAN)

activar()   # motion blur, entradas con resorte, bloom (tools/motion_pro.py)

ENTRADAS_TEXTO = ["pop", "subir", "zoom", "elastico", "revelar", "giro3d", "glitch", "rebote"] + NUEVAS_ENTRADAS
SALIDAS_TEXTO = ["fade", "bajar", "zoom_out", "izq", "der", "encoger"]

# Duración mínima de cada escena (segundos) para que se alcancen a ver las animaciones
DURACION_MIN = [3.3, 3.4, 4.6, 3.9]


def _marca_agua(op=None):
    """Marca de agua arriba a la izquierda; si hay banner, el banner ocupa su lugar (arriba y centrado)."""
    banner = (op or {}).get("banner")
    if banner is not None:
        return ElemCapa(banner, ANCHO / 2, 40 + banner.height / 2, t_in=0.1, entrada="subir", salida="fade")
    capa = render_texto(NOMBRE_TIENDA.upper(), 40, 700, relleno=ORO_CLARO, relleno2=ORO,
                        borde=(20, 12, 0), borde_w=3, rol="cuerpo", max_lineas=1)
    return ElemCapa(capa, 30 + capa.width / 2, 60 + capa.height / 2, t_in=0.15,
                    entrada="subir", salida="fade")


def _insignia(cx, cy, t_in=0.35, d=230):
    """Moneda dorada plana que entra con rebote y gira en 3D sin parar."""
    return ElemGiro(render_insignia(d), cx, cy, t_in=t_in, entrada="elastico", salida="fade",
                    dur_in=0.8, idle_dy=7)


def _hero(op, cx, cy, size, t_in, salida_en=None):
    """Objeto 3D giratorio (gema o moneda). Lista vacía si no hay."""
    if not op or not op.get("objeto"):
        return []
    tipo, color = op["objeto"]
    return [Elem3D(tipo, color, cx, cy, t_in=t_in, size=size, entrada="pop", salida="fade",
                   dur_in=0.7, t_out=salida_en, idle_dy=10)]


# (x, y, lado) como fracción de ancho/alto: huecos libres de cada escena para los stickers
SLOTS = {
    "gancho":     [(0.13, 0.47, 270), (0.87, 0.47, 270)],
    "solucion":   [(0.14, 0.70, 280), (0.86, 0.30, 260)],
    "beneficios": [(0.86, 0.79, 300), (0.14, 0.82, 280)],
    "cierre":     [(0.15, 0.83, 300), (0.86, 0.80, 300)],
}
CORTES = ["barrido", "glitch", "zoomblur"]


def _stickers(op, escena, rnd, t0):
    """Elementos de sticker/GIF de una escena + sus sonidos. Devuelve (elementos, sfx)."""
    datos = ((op or {}).get("stickers") or {}).get(escena) or []
    els, sfx = [], []
    for i, (d, (fx, fy, lado)) in enumerate(zip(datos, SLOTS[escena])):
        t_in = t0 + i * 0.45
        els.append(ElemSticker(d, ANCHO * fx, ALTO * fy, t_in=t_in, lado=lado,
                               entrada=rnd.choice(["rebote", "pop", "elastico", "glitch"]),
                               salida="fade", dur_in=0.6))
        sfx.append((t_in, "pop"))
    return els, sfx


def _titulo(texto, palabra, efecto, estilo, cx, cy, semilla=0, **anim):
    """
    Texto grande. Si hay efecto y la palabra está en el texto, la palabra va en su propia capa
    con llamas (y DETRÁS del resto del texto para que no tape las letras de arriba).
    Devuelve la lista de elementos en orden de dibujo.
    """
    texto = texto.upper()
    tam, ancho = estilo.pop("size"), estilo.pop("ancho")
    brillo = anim.pop("brillo", False)
    if not efecto or not palabra_en_texto(texto, palabra):
        if not brillo and anim.get("entrada") in NUEVAS_ENTRADAS + ["pop", "elastico", "rebote"]:
            return titulo_palabras(texto, tam, ancho, estilo, cx, cy, **anim)   # palabra por palabra
        return [ElemCapa(render_texto(texto, tam, ancho, **estilo), cx, cy, brillo=brillo, **anim)]
    general = render_texto(texto, tam, ancho, omitir=palabra, **estilo)
    est_p = dict(estilo)
    est_p.update(ESTILO_PALABRA[efecto])
    est_p["rol"] = "acento"
    solo = render_texto(texto, tam, ancho, solo=palabra, **est_p)
    return [ElemFuego(solo, cx, cy, paleta=efecto, semilla=semilla, **anim),
            ElemCapa(general, cx, cy, brillo=brillo, **anim)]


def escena_gancho(imagen, texto, dur, rnd, acabado, semilla, giro, op=None):
    op = op or {}
    fondo = fondo_pro(imagen, z0=1.0, z1=1.13, px=(giro, giro + 0.03), semilla=semilla)
    estilo = dict(size=132, ancho=940, relleno=BLANCO, relleno2=(255, 236, 190),
                  borde=(0, 0, 0), borde_w=9, glow=16, glow_color=ORO)
    elementos = [_marca_agua(op)]
    hero = _hero(op, ANCHO / 2, ALTO * 0.67, 520, t_in=0.55)
    if not hero and not op.get("banner"):
        elementos.append(_insignia(ANCHO - 150, 170))
    elementos += hero
    elementos += _titulo(texto, op.get("palabra"), op.get("efecto"), estilo, ANCHO / 2, ALTO * 0.24,
                         semilla=semilla, t_in=0.3, t_out=dur - 0.5,
                         entrada=rnd.choice(ENTRADAS_TEXTO), salida=rnd.choice(SALIDAS_TEXTO),
                         dur_in=0.55, dur_out=0.4, idle_dy=6)
    st, sfx = _stickers(op, "gancho", rnd, 1.0)
    return Escena(fondo, elementos + st, dur, Chispas(16, semilla),
                  entrada="fundido", salida=None, acabado=acabado, corte=False,
                  sfx=[(0.3, "whoosh"), (0.55, "pop")] + sfx)


def escena_solucion(imagen, letrero, subletrero, dur, rnd, acabado, semilla, giro, op=None):
    op = op or {}
    let = ElemLetrero(letrero, subletrero, ANCHO / 2, ALTO * 0.50, t_in=0.2)
    fondo = fondo_pro(imagen, z0=1.13, z1=1.25, px=(giro + 0.03, giro + 0.06),
                  semilla=semilla, impactos=[let.t_impacto])
    elementos = [_marca_agua(op)]
    hero = _hero(op, ANCHO / 2, ALTO * 0.80, 440, t_in=0.0)
    if not hero and not op.get("banner"):
        elementos.append(_insignia(ANCHO - 150, 170, t_in=0.0))
    elementos += hero + [let]
    st, sfx = _stickers(op, "solucion", rnd, let.t_impacto + 0.5)
    return Escena(fondo, elementos + st, dur, Chispas(20, semilla + 1),
                  entrada=None, salida="fundido", destellos=[(let.t_impacto, 0.55)],
                  acabado=acabado, corte=False,
                  sfx=[(0.0, "whoosh"), (let.t_impacto, "impacto")] + sfx)


def escena_beneficios(imagen, encabezado, puntos, dur, rnd, acabado, semilla, op=None):
    sentido = rnd.choice([-1, 1])
    fondo = fondo_pro(imagen, z0=1.0, z1=1.10, px=(-0.04 * sentido, 0.04 * sentido), semilla=semilla)
    enc = render_texto(encabezado.upper(), 100, 940, relleno=ORO_CLARO, relleno2=ORO,
                       borde=(40, 25, 0), borde_w=6, extrusion=10, color_ext=ORO_OSCURO,
                       max_lineas=2)
    elementos = [_marca_agua(op),
                 ElemCapa(enc, ANCHO / 2, ALTO * 0.17, t_in=0.2,
                          entrada=rnd.choice(["zoom", "pop", "subir", "elastico"]),
                          salida="fade", idle_dy=5),
                 ElemCapa(render_pastilla(f"{NOMBRE_TIENDA}"), ANCHO / 2, ALTO * 0.285,
                          t_in=0.55, entrada="revelar", salida="fade", dur_in=0.6)]
    # 3 fichas con borde de color: los beneficios del guion
    entradas = rnd.sample(["izq", "der", "giro3d", "pop", "subir", "elastico"], 3)
    for i, punto in enumerate(puntos[:3]):
        chip = render_chip(punto, COLORES_CHIPS[i % 3], ICONOS_CHIPS[i % 3])
        elementos.append(ElemCapa(chip, ANCHO / 2 + (i - 1) * 352, ALTO * 0.43,
                                  t_in=0.9 + i * 0.35, entrada=entradas[i], salida="fade",
                                  dur_in=0.65, idle_dy=5))
    # fila de confianza
    elementos.append(ElemCapa(render_confianza(CONFIANZA), ANCHO / 2, ALTO * 0.615,
                              t_in=2.1, entrada="subir", salida="fade", dur_in=0.6))
    st, sfx = _stickers(op, "beneficios", rnd, 2.6)
    return Escena(fondo, elementos + st, dur, Chispas(18, semilla + 2),
                  entrada="zoom", salida="fundido", acabado=acabado,
                  corte=rnd.choice(CORTES),
                  sfx=[(0.0, "whoosh"), (0.9, "pop"), (1.25, "pop"), (1.6, "pop"),
                       (2.1, "whoosh")] + sfx)


def escena_cierre(imagen, texto, dur, rnd, acabado, semilla, op=None):
    op = op or {}
    fondo = fondo_pro(imagen, z0=1.12, z1=1.0, px=(0.03, -0.03), semilla=semilla)
    marca = render_texto(NOMBRE_TIENDA.upper(), 70, 940, relleno=BLANCO, borde=(0, 0, 0),
                         borde_w=5, glow=10, glow_color=ORO, max_lineas=1)
    slogan = render_texto(SLOGAN, 48, 900, relleno=BLANCO, borde=(0, 0, 0), borde_w=3,
                          rol="cuerpo", max_lineas=2)
    estilo = dict(size=150, ancho=960, relleno=ORO_CLARO, relleno2=ORO, borde=(40, 25, 0),
                  borde_w=8, extrusion=16, color_ext=ORO_OSCURO)
    elementos = [ElemCapa(marca, ANCHO / 2, ALTO * 0.20, t_in=0.25, entrada="subir",
                          salida="fade")]
    if op.get("banner") is not None:
        elementos.insert(0, _marca_agua(op))
    elementos += _titulo(texto, op.get("palabra2"), op.get("efecto"), estilo, ANCHO / 2,
                         ALTO * 0.40, semilla=semilla + 5, t_in=0.5,
                         entrada=rnd.choice(["giro3d", "zoom", "elastico"]), salida="fade",
                         dur_in=0.8, idle_ry=11, idle_dy=8, brillo=True)
    elementos += [
        ElemCapa(render_boton(CTA_BOTON), ANCHO / 2, ALTO * 0.58, t_in=1.1,
                 entrada="elastico", salida="fade", dur_in=0.8, pulso=0.03, brillo=True),
        ElemCapa(slogan, ANCHO / 2, ALTO * 0.68, t_in=1.5, entrada="subir", salida="fade"),
    ]
    hero = _hero(op, ANCHO / 2, ALTO * 0.865, 360, t_in=1.8)
    elementos += hero if hero else [_insignia(ANCHO / 2, ALTO * 0.80, t_in=1.8, d=210)]
    st, sfx = _stickers(op, "cierre", rnd, 1.3)
    return Escena(fondo, elementos + st, dur, Chispas(22, semilla + 3),
                  entrada="zoom", salida="fundido", dur_salida=0.6, acabado=acabado,
                  corte=rnd.choice(CORTES),
                  sfx=[(0.0, "whoosh"), (0.5, "pop"), (1.1, "brillo")] + sfx)