"""
Galería de diseños: el MISMO clip con muchos diseños y tipos de letra a la vez, en un solo video que se reproduce
(con sonido), para elegir con cuál te quedas. Tocas el cuadrito y ese queda elegido.

    combos = galeria.pagina("disenos")      # [(diseno, estilo_subs), ...]  12 por página
    ruta = galeria.render(video, inicio, dur, palabras, combos, opc, carpeta, fuentes)
"""
import random
import re
import subprocess
from pathlib import Path

from . import LOG

from . import disenos as DS
from . import subtitulos as SB
from .utilidades import ffmpeg

COLUMNAS, FILAS = 4, 3
CELDA_W, CELDA_H = 270, 480          # 9:16 en chiquito (la galería entera = 1080 x 1440)
SEGUNDOS = 8.0

_LETRAS_VARIADAS = ["oro", "comic", "caja", "gigante", "neon", "militar", "elegante", "oswald", "caja_rosa",
                    "golpe", "maquina", "serif", "lobster", "bebas", "cine", "pacifico", "abril", "nunito",
                    "gotica", "limpio"]


def pagina(tipo="disenos", diseno_actual="cine", estilo_actual="oro", n=COLUMNAS * FILAS, semilla=0):
    """
    disenos  -> los 12 diseños, cada uno con un tipo de letra distinto
    letras   -> TU diseño actual con 12 tipos de letra distintos
    mezcla   -> combinaciones al azar (cada vez distintas)
    """
    disenos = list(DS.DISENOS)
    letras = [e for e in _LETRAS_VARIADAS if e in SB.ESTILOS]
    if tipo == "letras":
        rot = semilla * n % len(letras)
        orden = letras[rot:] + letras[:rot]
        if estilo_actual in orden:
            orden.remove(estilo_actual)
        return [(diseno_actual, e) for e in ([estilo_actual] + orden)[:n]]
    if tipo == "mezcla":
        r = random.Random(semilla)
        vistos, out = set(), []
        while len(out) < n and len(vistos) < len(disenos) * len(letras):
            c = (r.choice(disenos), r.choice(letras))
            if c not in vistos:
                vistos.add(c)
                out.append(c)
        return out
    return [(d, letras[i % len(letras)]) for i, d in enumerate(disenos[:n])]


def etiqueta(combo):
    d, e = combo
    return f"{DS.NOMBRES.get(d, d)} + {SB.nombre(e)}"


def _esc(t):
    return (str(t).replace("\\", "").replace(":", r"\:").replace("'", "’").replace("%", r"\%")
            .replace(",", r"\,").replace("+", r"\+"))


def render(video, inicio, dur, palabras, combos, opc, carpeta, fuentes, salida=None, segundos=SEGUNDOS,
           subtitulos=True, progreso=None):
    """Arma la galería en un solo comando de ffmpeg (el video se lee una vez). -> ruta del mp4"""
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    DS._preparar(carpeta, None, fuentes)
    seg = min(float(dur), float(segundos))
    n = len(combos)
    cols = COLUMNAS
    filas = (n + cols - 1) // cols
    salida = Path(salida or carpeta / "galeria.mp4")
    if progreso:
        progreso(f"Armando la galería con {n} diseños…")
    partes = [f"[0:v]fps=24,scale=-2:{CELDA_H * 2},split={n}" + "".join(f"[s{k}]" for k in range(n))]
    for k, (d, e) in enumerate(combos):
        f = DS.construir_filtro(d, seg, opc, CELDA_W, CELDA_H, entrada=f"[s{k}]", sfx=f"_{k}")
        ass = ""
        if subtitulos and palabras:
            nombre = f"g{k}.ass"
            _r, lineas = SB.generar_ass(palabras, inicio, inicio + seg, carpeta / nombre, e)
            if lineas:
                ass = f",ass={nombre}:fontsdir=fuentes"
        rotulo = (f",drawbox=x=0:y=ih-34:w=iw:h=34:color=black@0.6:t=fill,"
                  f"drawtext=fontfile='fuentes/Anton-Regular.ttf':text='{k + 1}  {_esc(etiqueta((d, e)))}':"
                  f"fontsize=19:fontcolor=white:x=8:y=h-28")
        partes.append(f"{f}{ass},fps=24,setsar=1{rotulo}[c{k}]")
    faltan = cols * filas - n
    for j in range(faltan):
        partes.append(f"color=c=0x0B1410:s={CELDA_W}x{CELDA_H}:d={seg:.2f}:r=24[c{n + j}]")
    lay = "|".join(f"{(k % cols) * CELDA_W}_{(k // cols) * CELDA_H}" for k in range(cols * filas))
    partes.append("".join(f"[c{k}]" for k in range(cols * filas)) +
                  f"xstack=inputs={cols * filas}:layout={lay}:fill=black[v]")
    p = subprocess.Popen([ffmpeg(), "-v", "error", "-stats", "-y", "-ss", f"{inicio:.2f}", "-t", f"{seg:.2f}",
                          "-i", str(Path(video).resolve()), "-filter_complex", ";".join(partes),
                          "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "27",
                          "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-t", f"{seg:.2f}",
                          "-movflags", "+faststart", str(salida.resolve())],
                         cwd=carpeta, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    err, trozo, ultimo = [], b"", -1
    while True:                                  # se lee el avance de ffmpeg («time=00:00:03.20») para el %
        b = p.stderr.read(200)
        if not b:
            break
        trozo += b
        partes_txt = re.split(rb"[\r\n]", trozo)
        trozo = partes_txt.pop()
        for l in partes_txt:
            t = l.decode("utf-8", "ignore")
            m = re.search(r"time=(\d+):(\d+):(\d+\.?\d*)", t)
            if m:
                hecho = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
                pct = int(min(99, 100 * hecho / max(seg, 0.1)))
                if progreso and pct != ultimo:
                    ultimo = pct
                    progreso(f"Armando {n} diseños… {pct}%")
            elif t.strip():
                err.append(t)
    p.wait()
    if p.returncode != 0:
        stderr = "\n".join(err)
        LOG.error("galería falló: %s", stderr)
        lineas = [l for l in stderr.splitlines() if l.strip()]
        ultima = lineas[-1][:200] if lineas else "error de ffmpeg"
        raise RuntimeError("No pude armar la galería: " + ultima)
    return str(salida)


def celda_en(x, y, ancho_widget, alto_widget, n, cols=COLUMNAS):
    """Qué cuadrito tocaste (o None), teniendo en cuenta las franjas negras al ajustar el video al recuadro."""
    filas = (n + cols - 1) // cols
    vw, vh = cols * CELDA_W, filas * CELDA_H
    esc = min(ancho_widget / vw, alto_widget / vh)
    ox, oy = (ancho_widget - vw * esc) / 2, (alto_widget - vh * esc) / 2
    cx, cy = (x - ox) / esc, (y - oy) / esc
    if not (0 <= cx < vw and 0 <= cy < vh):
        return None
    k = int(cy // CELDA_H) * cols + int(cx // CELDA_W)
    return k if k < n else None
