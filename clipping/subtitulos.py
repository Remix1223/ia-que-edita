"""
Subtítulos animados (archivo .ass que ffmpeg quema en el video), con MUCHOS estilos de letra.

Cada estilo = fuente + colores + animación:
    resalta   la palabra que se dice cambia de color y "salta" (el clásico de los clips)
    una       una sola palabra gigante a la vez, con golpe
    caja      la palabra que se dice va dentro de una cajita de color
    aparece   las palabras van apareciendo una por una (máquina de escribir)
    frase     la frase completa, elegante, sin resaltar

Las fuentes están en tools/fuentes (el nombre aquí es el nombre de la familia de la fuente).
"""
from pathlib import Path

# nombre: (etiqueta, fuente, tamaño, color, activo, borde, animación, extra)
ESTILOS = {
    "oro":       dict(nombre="Oro",         fuente="Anton", tam=92, color="FFFFFF", activo="F0BC4E", borde="000000", modo="resalta"),
    "neon":      dict(nombre="Neón",        fuente="Tilt Neon", tam=86, color="FFFFFF", activo="FFE600", borde="7A1CFF", modo="resalta", brillo=True),
    "limpio":    dict(nombre="Limpio",      fuente="Poppins ExtraBold", tam=80, color="FFFFFF", activo="7CFF6B", borde="000000", modo="resalta"),
    "comic":     dict(nombre="Cómic",       fuente="Luckiest Guy", tam=98, color="FFFFFF", activo="FF8A1F", borde="000000", modo="resalta"),
    "gigante":   dict(nombre="Una gigante", fuente="Anton", tam=150, color="FFFFFF", activo="FFFFFF", borde="000000", modo="una"),
    "golpe":     dict(nombre="Golpe rojo",  fuente="Bebas Neue", tam=170, color="FFFFFF", activo="FF2E2E", borde="000000", modo="una"),
    "caja":      dict(nombre="Caja amarilla", fuente="Archivo Black", tam=78, color="FFFFFF", activo="000000", borde="000000", modo="caja", caja="FFE600"),
    "caja_rosa": dict(nombre="Caja rosa",   fuente="Poppins ExtraBold", tam=80, color="FFFFFF", activo="FFFFFF", borde="000000", modo="caja", caja="FF3D8B"),
    "militar":   dict(nombre="Militar",     fuente="Black Ops One", tam=84, color="FFFFFF", activo="FF3B3B", borde="000000", modo="resalta"),
    "oswald":    dict(nombre="Noticia",     fuente="Oswald", tam=96, color="FFFFFF", activo="3DD6FF", borde="000000", modo="resalta", negrita=True),
    "maquina":   dict(nombre="Máquina",     fuente="Courier Prime", tam=76, color="FFFFFF", activo="FFFFFF", borde="000000", modo="aparece", negrita=True),
    "elegante":  dict(nombre="Elegante",    fuente="Playfair Display", tam=84, color="FFFFFF", activo="FFFFFF", borde="000000", modo="frase", cursiva=True, minus=True),
    "cine":      dict(nombre="Cine dorado", fuente="Cinzel", tam=74, color="F3E3B5", activo="FFFFFF", borde="000000", modo="frase", negrita=True),
    "lobster":   dict(nombre="Lobster",     fuente="Lobster", tam=112, color="FFFFFF", activo="FF6FB5", borde="000000", modo="resalta", minus=True),
    "pacifico":  dict(nombre="Pacífico",    fuente="Pacifico", tam=100, color="FFFFFF", activo="FFD166", borde="1B1B1B", modo="aparece", minus=True),
    "serif":     dict(nombre="Revista",     fuente="DM Serif Display", tam=96, color="FFFFFF", activo="FFB703", borde="000000", modo="resalta", minus=True),
    "abril":     dict(nombre="Póster",      fuente="Abril Fatface", tam=100, color="FFFFFF", activo="E63946", borde="000000", modo="una", minus=True),
    "nunito":    dict(nombre="Suave",       fuente="Nunito", tam=88, color="FFFFFF", activo="00F5D4", borde="000000", modo="caja", caja="111111", negrita=True),
    "bebas":     dict(nombre="Bebas",       fuente="Bebas Neue", tam=118, color="FFFFFF", activo="00E676", borde="000000", modo="resalta"),
    "gotica":    dict(nombre="Alta",        fuente="Pathway Gothic One", tam=120, color="FFFFFF", activo="FFEA00", borde="000000", modo="resalta"),
}

# posiciones (margen desde abajo en un video de 1920 de alto)
POSICIONES = {"abajo": 470, "centro": 860, "arriba": 1350}


def nombre(estilo):
    return ESTILOS.get(estilo, ESTILOS["oro"])["nombre"]


def _bgr(rgb_hex):
    r, g, b = rgb_hex[0:2], rgb_hex[2:4], rgb_hex[4:6]
    return f"&H00{b}{g}{r}&"


def _t(seg):
    seg = max(0.0, seg)
    h, r = divmod(seg, 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _grupos(palabras, max_pal=3, max_dur=1.8):
    grupo, out = [], []
    for p in palabras:
        if grupo and (len(grupo) >= max_pal or p["t1"] - grupo[0]["t0"] > max_dur or p["t0"] - grupo[-1]["t1"] > 0.7):
            out.append(grupo)
            grupo = []
        grupo.append(p)
    if grupo:
        out.append(grupo)
    return out


def _txt(w, e):
    t = str(w).replace("{", "(").replace("}", ")").replace("\\", "")
    return t.lower() if e.get("minus") else t.upper()


def generar_ass(palabras, inicio, fin, ruta_salida, estilo="oro", w=1080, h=1920, margen_v=None, posicion="abajo"):
    """palabras = salida de transcripcion.transcribir (tiempos del video completo)."""
    e = ESTILOS.get(estilo, ESTILOS["oro"])
    modo = e["modo"]
    mv = margen_v if margen_v is not None else POSICIONES.get(posicion, 470)
    borde = 9 if modo == "una" else 7
    cab = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Luna,{e['fuente']},{e['tam']},{_bgr(e['color'])},{_bgr(e['color'])},{_bgr(e['borde'])},&H80000000&,{-1 if e.get('negrita') else 0},{-1 if e.get('cursiva') else 0},0,0,100,100,1,0,1,{borde},3,2,70,70,{mv},1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    dentro = [p for p in palabras if p["t1"] > inicio and p["t0"] < fin]
    brillo = r"{\blur4}" if e.get("brillo") else ""
    lineas = []

    def dlg(t0, t1, texto, capa=0):
        lineas.append(f"Dialogue: {capa},{_t(t0)},{_t(max(t0 + 0.06, t1))},Luna,,0,0,0,,{brillo}{texto}")

    if modo == "una":
        for i, p in enumerate(dentro):
            t0 = max(0.0, p["t0"] - inicio)
            t1 = (dentro[i + 1]["t0"] if i + 1 < len(dentro) and dentro[i + 1]["t0"] - p["t1"] < 0.6
                  else p["t1"] + 0.2) - inicio
            dlg(t0, t1, r"{\c" + _bgr(e["activo"]) + r"\fscx135\fscy135\t(0,110,\fscx100\fscy100)}" + _txt(p["w"], e))
    elif modo == "frase":
        for g in _grupos(dentro, max_pal=6, max_dur=2.8):
            t0, t1 = max(0.0, g[0]["t0"] - inicio), g[-1]["t1"] + 0.3 - inicio
            dlg(t0, t1, r"{\fad(120,120)}" + " ".join(_txt(q["w"], e) for q in g))
    else:
        for g in _grupos(dentro):
            for i, p in enumerate(g):
                t0 = max(0.0, p["t0"] - inicio)
                t1 = (g[i + 1]["t0"] if i + 1 < len(g) else p["t1"] + 0.25) - inicio
                partes = []
                for j, q in enumerate(g):
                    txt = _txt(q["w"], e)
                    if modo == "aparece":
                        if j <= i:
                            partes.append(txt)
                        else:                                    # todavía no se dice: invisible (guarda el lugar)
                            partes.append(r"{\alpha&HFF&}" + txt + r"{\alpha&H00&}")
                    elif j == i and modo == "caja":
                        partes.append(r"{\c" + _bgr(e["activo"]) + r"\3c" + _bgr(e["caja"]) + r"\bord18\shad0"
                                      r"\fscx108\fscy108\t(0,80,\fscx100\fscy100)}" + txt +
                                      r"{\c" + _bgr(e["color"]) + r"\3c" + _bgr(e["borde"]) + rf"\bord{borde}\shad3}}")
                    elif j == i:
                        partes.append(r"{\c" + _bgr(e["activo"]) + r"\fscx118\fscy118\t(0,90,\fscx100\fscy100)}"
                                      + txt + r"{\c" + _bgr(e["color"]) + r"\fscx100\fscy100}")
                    else:
                        partes.append(txt)
                dlg(t0, t1, " ".join(partes))
    Path(ruta_salida).write_text(cab + "\n".join(lineas) + "\n", encoding="utf-8")
    return str(ruta_salida), len(lineas)
