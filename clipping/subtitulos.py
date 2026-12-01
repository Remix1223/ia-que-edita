"""
Subtítulos animados palabra por palabra (archivo .ass que ffmpeg quema en el video).
La palabra que se dice se resalta y "salta" un poco; el resto queda en blanco.
"""
from pathlib import Path

ESTILOS = {
    "oro":    dict(fuente="Anton", tam=92, color="FFFFFF", activo="F0BC4E", borde="000000"),
    "neon":   dict(fuente="Bungee", tam=78, color="FFFFFF", activo="FFE600", borde="5B00FF"),
    "limpio": dict(fuente="Poppins ExtraBold", tam=80, color="FFFFFF", activo="7CFF6B", borde="000000"),
    "fuego":  dict(fuente="Bangers", tam=100, color="FFFFFF", activo="FF6B2A", borde="000000"),
}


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


def generar_ass(palabras, inicio, fin, ruta_salida, estilo="oro", w=1080, h=1920, margen_v=470):
    """palabras = salida de transcripcion.transcribir (tiempos del video completo)."""
    e = ESTILOS.get(estilo, ESTILOS["oro"])
    cab = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Luna,{e['fuente']},{e['tam']},{_bgr(e['color'])},{_bgr(e['color'])},{_bgr(e['borde'])},&H80000000&,-1,0,0,0,100,100,1,0,1,7,3,2,60,60,{margen_v},1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    dentro = [p for p in palabras if p["t1"] > inicio and p["t0"] < fin]
    lineas = []
    for g in _grupos(dentro):
        for i, p in enumerate(g):
            t0 = max(0.0, p["t0"] - inicio)
            t1 = (g[i + 1]["t0"] if i + 1 < len(g) else p["t1"] + 0.25) - inicio
            partes = []
            for j, q in enumerate(g):
                txt = q["w"].upper().replace("{", "(").replace("}", ")")
                if j == i:
                    partes.append(r"{\c" + _bgr(e["activo"]) + r"\fscx118\fscy118\t(0,90,\fscx100\fscy100)}"
                                  + txt + r"{\c" + _bgr(e["color"]) + r"\fscx100\fscy100}")
                else:
                    partes.append(txt)
            lineas.append(f"Dialogue: 0,{_t(t0)},{_t(max(t0 + 0.06, t1))},Luna,,0,0,0,,{' '.join(partes)}")
    Path(ruta_salida).write_text(cab + "\n".join(lineas) + "\n", encoding="utf-8")
    return str(ruta_salida), len(lineas)
