"""
Diseños verticales 9:16 hechos con ffmpeg. La misma receta sirve para la galería (muchos diseños a la vez, en
chiquito), la vista previa que se reproduce y el clip final en 1080x1920.

    cine       fondo desenfocado del mismo video + el clip al centro
    enfoque    pantalla completa recortada (tú eliges hacia dónde mirar con `foco`, 0 = izq, 1 = der)
    dividido   cámara del streamer arriba + juego abajo (`cam` = recuadro de la cámara en el original)
    neon       cine + marco de neón + barra de progreso
    titulo     fondo negro, TÍTULO grande arriba y el clip al centro (estilo podcast)
    blanco     fondo blanco, título negro arriba (estilo noticia / Twitter)
    zoom       pantalla completa con zoom lento hacia adentro
    drama      blanco y negro con mucho contraste y viñeta
    retro      VHS: colores corridos, grano y tonos viejos
    pop        colores vivos y marco grueso de color
    polaroid   fondo claro desenfocado y el clip con borde blanco
    cinema     franjas negras de cine y colores cálidos
"""
import subprocess
from pathlib import Path

from . import ALTO, ANCHO
from .utilidades import ffmpeg

DISENOS = {
    "cine":     "Fondo desenfocado y el clip al centro. Funciona con todo.",
    "enfoque":  "Pantalla completa recortada. Ideal para gameplay o cámara.",
    "dividido": "Cámara arriba, juego abajo (como los clips de streamers).",
    "neon":     "Marco de neón y barra de progreso.",
    "titulo":   "Fondo negro con el título grande arriba (estilo podcast).",
    "blanco":   "Fondo blanco con el título en negro (estilo noticia).",
    "zoom":     "Pantalla completa con zoom lento hacia adentro.",
    "drama":    "Blanco y negro con mucho contraste.",
    "retro":    "Look VHS: colores corridos y grano.",
    "pop":      "Colores vivos y marco grueso de color.",
    "polaroid": "Fondo claro y el clip con borde blanco.",
    "cinema":   "Franjas de cine y colores cálidos.",
}
NOMBRES = {"cine": "Cine", "enfoque": "Enfoque", "dividido": "Dividido", "neon": "Neón", "titulo": "Título",
           "blanco": "Noticia", "zoom": "Zoom", "drama": "Drama B/N", "retro": "Retro VHS", "pop": "Pop",
           "polaroid": "Polaroid", "cinema": "Cinema"}
CON_TITULO = ("titulo", "blanco")

OPCIONES = dict(foco=0.5, cam=(0.70, 0.02, 0.28, 0.30), color_marco="F0BC4E", subtitulos=True, titulo="")
FUENTE_TITULO = "fuentes/Anton-Regular.ttf"       # relativo a la carpeta donde corre ffmpeg (ver _preparar)


def _par(n):
    return max(2, int(round(n / 2)) * 2)


def _lineas_titulo(titulo, max_car=18, max_lineas=3):
    palabras, lineas, act = str(titulo or "").upper().split(), [], ""
    for p in palabras:
        if act and len(act) + 1 + len(p) > max_car:
            lineas.append(act)
            act = p
        else:
            act = (act + " " + p).strip()
    if act:
        lineas.append(act)
    return lineas[:max_lineas]


def _esc(t):
    return (str(t).replace("\\", "").replace(":", r"\:").replace("'", "’").replace("%", r"\%")
            .replace(",", r"\,").replace("[", "(").replace("]", ")").replace(";", " "))


def _titulo_drawtext(titulo, W, H, y0, color="white", borde="black", tam=None, caja_alto=None):
    lineas = _lineas_titulo(titulo)
    if not lineas:
        return ""
    tam = tam or _par(W * 0.085)
    alto = caja_alto or H * 0.22
    total = len(lineas) * tam * 1.25
    y = y0 + (alto - total) / 2
    out = []
    for i, ln in enumerate(lineas):
        out.append(f"drawtext=fontfile='{FUENTE_TITULO}':text='{_esc(ln)}':fontsize={tam}:fontcolor={color}:"
                   f"borderw={max(1, int(tam * 0.06))}:bordercolor={borde}:x=(w-text_w)/2:y={y + i * tam * 1.25:.0f}")
    return "," + ",".join(out)


def construir_filtro(diseno, dur, opc=None, W=ANCHO, H=ALTO, entrada="[0:v]", sfx=""):
    """Cadena de filtros que termina SIN etiqueta (quien la usa le pone la suya). `sfx` evita choques de nombres
    cuando se arman varios diseños en el mismo comando (la galería)."""
    o = dict(OPCIONES)
    o.update(opc or {})
    k = W / ANCHO                                   # 1 en el clip final; menos en la galería
    blur = max(2, int(32 * k))
    L = lambda n: f"[{n}{sfx}]"  # noqa: E731
    dur = max(1.0, float(dur))

    def cine(fondo_eq="eq=brightness=-0.12:saturation=1.15", fg_ancho=W, fondo_blur=blur):
        return (f"{entrada}split=2{L('a')}{L('b')};"
                f"{L('a')}scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                f"boxblur={fondo_blur}:6,{fondo_eq}{L('bg')};"
                f"{L('b')}scale={_par(fg_ancho)}:-2{L('fg')};{L('bg')}{L('fg')}overlay=(W-w)/2:(H-h)/2")

    def lleno(extra=""):
        return f"{entrada}scale=-2:{H},crop={W}:{H}:x='(iw-{W})*{float(o['foco']):.3f}':y=0" + extra

    if diseno == "enfoque":
        return lleno()
    if diseno == "zoom":
        n = int(dur * 30)
        return (f"{entrada}scale=-2:{H},crop={W}:{H}:x='(iw-{W})*{float(o['foco']):.3f}':y=0,"
                f"zoompan=z='1+0.18*on/{n}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps=30")
    if diseno == "drama":
        return lleno(",hue=s=0,eq=contrast=1.45:brightness=-0.03,vignette=PI/4")
    if diseno == "dividido":
        cx, cy, cw, ch = o["cam"]
        arriba = _par(H * 760 / ALTO)
        return (f"{entrada}split=3{L('a')}{L('b')}{L('c')};"
                f"{L('a')}crop=iw*{cw}:ih*{ch}:iw*{cx}:ih*{cy},scale={W}:{arriba}:force_original_aspect_ratio=increase,"
                f"crop={W}:{arriba}{L('cam')};"
                f"{L('b')}scale={W}:{H - arriba}:force_original_aspect_ratio=increase,crop={W}:{H - arriba},"
                f"boxblur={max(2, int(28 * k))}:5,eq=brightness=-0.15{L('fondo')};"
                f"{L('c')}scale={W}:-2{L('juego')};{L('fondo')}{L('juego')}overlay=(W-w)/2:(H-h)/2{L('abajo')};"
                f"{L('cam')}{L('abajo')}vstack=inputs=2")
    if diseno == "neon":
        col = o["color_marco"]
        return (cine() + f"{L('base')};{L('base')}drawbox=x=0:y=0:w={W}:h={H}:color=0x{col}@0.95:t={max(3, int(14 * k))}"
                f"{L('marco')};color=c=0x{col}:s={W}x{max(4, _par(22 * k))}:d={dur:.2f}{L('barra')};"
                f"{L('marco')}{L('barra')}overlay=x='-w+w*t/{dur:.2f}':y={int(H - 150 * k)}:shortest=1")
    if diseno in ("titulo", "blanco"):
        blanco = diseno == "blanco"
        fondo = "white" if blanco else "black"
        y_clip = int(H * 0.30)
        tit = _titulo_drawtext(o.get("titulo") or "MIRA ESTO", W, H, int(H * 0.07),
                               color="black" if blanco else "white", borde="white" if blanco else "black",
                               caja_alto=int(H * 0.21))
        return (f"color=c={fondo}:s={W}x{H}:d={dur:.2f}{L('lienzo')};"
                f"{entrada}scale={W}:-2{L('fg')};{L('lienzo')}{L('fg')}overlay=0:{y_clip}:shortest=1" + tit)
    if diseno == "retro":
        return (cine("eq=brightness=-0.08:saturation=0.9") +
                f",rgbashift=rh={max(1, int(6 * k))}:bh=-{max(1, int(6 * k))},noise=alls=14:allf=t,"
                "curves=preset=vintage,eq=contrast=1.08")
    if diseno == "pop":
        m = _par(36 * k)
        return (f"{entrada}scale=-2:{H - 2 * m},crop={W - 2 * m}:{H - 2 * m}:x='(iw-{W - 2 * m})*{float(o['foco']):.3f}':y=0,"
                f"eq=saturation=1.6:contrast=1.12,pad={W}:{H}:{m}:{m}:color=0x{o['color_marco']}")
    if diseno == "polaroid":
        b = _par(24 * k)
        return (f"{entrada}split=2{L('a')}{L('b')};"
                f"{L('a')}scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur={blur}:6,"
                f"eq=brightness=0.18:saturation=0.7{L('bg')};"
                f"{L('b')}scale={_par(W * 0.86)}:-2,pad=iw+{2 * b}:ih+{2 * b}:{b}:{b}:color=white{L('fg')};"
                f"{L('bg')}{L('fg')}overlay=(W-w)/2:(H-h)/2")
    if diseno == "cinema":
        barra = int(H * 0.11)
        return (lleno(",colorbalance=rs=0.08:gs=0.02:bs=-0.08,eq=saturation=1.1") +
                f",drawbox=x=0:y=0:w={W}:h={barra}:color=black:t=fill,"
                f"drawbox=x=0:y={H - barra}:w={W}:h={barra}:color=black:t=fill")
    return cine()


def _correr(args, cwd):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg falló: " + (r.stderr or "")[-600:])


def _cadena(diseno, dur, opc, ass_nombre, W=ANCHO, H=ALTO):
    f = construir_filtro(diseno, dur, opc, W, H)
    if ass_nombre:
        f += f"[x];[x]ass={ass_nombre}:fontsdir=fuentes[v]"
    else:
        f += "[v]"
    return f, "[v]"


def _preparar(carpeta, ass, fuentes, nombre="subs.ass"):
    """ffmpeg corre en la carpeta del .ass para evitar problemas de rutas (Windows, tildes, espacios)."""
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    if ass:
        (carpeta / nombre).write_text(Path(ass).read_text(encoding="utf-8"), encoding="utf-8")
    if fuentes and Path(fuentes).exists():
        link = carpeta / "fuentes"
        if not link.exists():
            try:
                link.symlink_to(Path(fuentes).resolve(), target_is_directory=True)
            except OSError:
                import shutil
                shutil.copytree(fuentes, link)
    return nombre if ass else None


def vista_previa(ruta, inicio, dur, diseno, salida_png, t_rel=1.0, opc=None, ass=None, carpeta=None, fuentes=None):
    """Un solo cuadro del clip con el diseño aplicado."""
    carpeta = Path(carpeta or Path(salida_png).parent)
    nombre = _preparar(carpeta, ass, fuentes)
    f, _ = _cadena(diseno, dur, opc, nombre)
    t_rel = min(max(0.0, t_rel), max(0.0, dur - 0.1))
    _correr([ffmpeg(), "-v", "error", "-y", "-ss", f"{inicio:.2f}", "-i", str(Path(ruta).resolve()),
             "-t", f"{dur:.2f}", "-filter_complex", f, "-map", "[v]", "-ss", f"{t_rel:.2f}",
             "-frames:v", "1", str(Path(salida_png).resolve())], carpeta)
    return str(salida_png)


def vista_video(ruta, inicio, dur, diseno, salida_mp4, opc=None, ass=None, carpeta=None, fuentes=None,
                W=540, H=960):
    """Vista previa QUE SE REPRODUCE (con sonido), en chico para que salga rápido."""
    carpeta = Path(carpeta or Path(salida_mp4).parent)
    nombre = _preparar(carpeta, ass, fuentes)
    f, _ = _cadena(diseno, dur, opc, nombre, W, H)
    _correr([ffmpeg(), "-v", "error", "-y", "-ss", f"{inicio:.2f}", "-i", str(Path(ruta).resolve()),
             "-t", f"{dur:.2f}", "-filter_complex", f, "-map", "[v]", "-map", "0:a?",
             "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p", "-r", "30",
             "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(Path(salida_mp4).resolve())], carpeta)
    return str(salida_mp4)


def exportar(ruta, inicio, dur, diseno, salida_mp4, opc=None, ass=None, carpeta=None, fuentes=None, rapido=False):
    carpeta = Path(carpeta or Path(salida_mp4).parent)
    nombre = _preparar(carpeta, ass, fuentes)
    f, _ = _cadena(diseno, dur, opc, nombre)
    _correr([ffmpeg(), "-v", "error", "-y", "-ss", f"{inicio:.2f}", "-i", str(Path(ruta).resolve()),
             "-t", f"{dur:.2f}", "-filter_complex", f, "-map", "[v]", "-map", "0:a?",
             "-c:v", "libx264", "-preset", "veryfast" if rapido else "medium", "-crf", "20",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-r", "30", "-movflags", "+faststart",
             str(Path(salida_mp4).resolve())], carpeta)
    return str(salida_mp4)
