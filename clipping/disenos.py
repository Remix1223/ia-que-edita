"""
Diseños verticales 9:16 (1080x1920) hechos con ffmpeg: rápidos, y la misma receta sirve para la
vista previa en vivo (un cuadro) y para exportar el clip final.

    cine      fondo desenfocado del mismo video + el clip centrado
    enfoque   pantalla completa recortada (tú eliges hacia dónde mirar con `foco`, 0 = izq, 1 = der)
    dividido  cámara del streamer arriba + juego abajo (`cam` = recuadro de la cámara en el original)
    neon      cine + marco de neón + barra de progreso animada
"""
import subprocess
from pathlib import Path

from . import ALTO, ANCHO
from .utilidades import ffmpeg

DISENOS = {
    "cine":     "Fondo desenfocado y el clip al centro. Funciona con todo.",
    "enfoque":  "Pantalla completa recortada. Ideal para gameplay o cámara.",
    "dividido": "Cámara arriba, juego abajo (como los clips de streamers).",
    "neon":     "Marco de neón y barra de progreso animada.",
}

OPCIONES = dict(foco=0.5, cam=(0.70, 0.02, 0.28, 0.30), color_marco="F0BC4E", subtitulos=True)


def _fg_cine():
    return ("[0:v]split=2[a][b];"
            f"[a]scale={ANCHO}:{ALTO}:force_original_aspect_ratio=increase,crop={ANCHO}:{ALTO},"
            "boxblur=32:6,eq=brightness=-0.12:saturation=1.15[bg];"
            f"[b]scale={ANCHO}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2")


def construir_filtro(diseno, dur, opc=None):
    o = dict(OPCIONES)
    o.update(opc or {})
    if diseno == "enfoque":
        return (f"[0:v]scale=-2:{ALTO},crop={ANCHO}:{ALTO}:x='(iw-{ANCHO})*{float(o['foco']):.3f}':y=0")
    if diseno == "dividido":
        cx, cy, cw, ch = o["cam"]
        return (f"[0:v]split=3[a][b][c];"
                f"[a]crop=iw*{cw}:ih*{ch}:iw*{cx}:ih*{cy},scale={ANCHO}:760:force_original_aspect_ratio=increase,"
                f"crop={ANCHO}:760[cam];"
                f"[b]scale={ANCHO}:{ALTO - 760}:force_original_aspect_ratio=increase,crop={ANCHO}:{ALTO - 760},"
                "boxblur=28:5,eq=brightness=-0.15[fondo];"
                f"[c]scale={ANCHO}:-2[juego];[fondo][juego]overlay=(W-w)/2:(H-h)/2[abajo];"
                f"[cam][abajo]vstack=inputs=2")
    if diseno == "neon":
        col = o["color_marco"]
        return (_fg_cine() + f"[base];[base]drawbox=x=0:y=0:w={ANCHO}:h={ALTO}:color=0x{col}@0.95:t=14[marco];"
                f"color=c=0x{col}:s={ANCHO}x22:d={max(1.0, dur):.2f}[barra];"
                f"[marco][barra]overlay=x='-w+w*t/{max(1.0, dur):.2f}':y={ALTO - 150}")
    return _fg_cine()


def _correr(args, cwd):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg falló: " + (r.stderr or "")[-600:])


def _cadena(diseno, dur, opc, ass_nombre):
    f = construir_filtro(diseno, dur, opc)
    ultimo = "[v]"
    if ass_nombre:
        f += f"[x];[x]ass={ass_nombre}:fontsdir=fuentes[v]"
    else:
        f += "[v]"
    return f, ultimo


def _preparar(carpeta, ass, fuentes):
    """ffmpeg corre en la carpeta del .ass para evitar problemas de rutas (Windows, tildes, espacios)."""
    carpeta = Path(carpeta)
    if ass:
        (carpeta / "subs.ass").write_text(Path(ass).read_text(encoding="utf-8"), encoding="utf-8")
    if fuentes and Path(fuentes).exists():
        link = carpeta / "fuentes"
        if not link.exists():
            try:
                link.symlink_to(Path(fuentes).resolve(), target_is_directory=True)
            except OSError:
                import shutil
                shutil.copytree(fuentes, link)
    return "subs.ass" if ass else None


def vista_previa(ruta, inicio, dur, diseno, salida_png, t_rel=1.0, opc=None, ass=None, carpeta=None, fuentes=None):
    """Un solo cuadro del clip con el diseño aplicado (es lo que se ve en vivo en el panel)."""
    carpeta = Path(carpeta or Path(salida_png).parent)
    nombre = _preparar(carpeta, ass, fuentes)
    f, _ = _cadena(diseno, dur, opc, nombre)
    t_rel = min(max(0.0, t_rel), max(0.0, dur - 0.1))
    _correr([ffmpeg(), "-v", "error", "-y", "-ss", f"{inicio:.2f}", "-i", str(Path(ruta).resolve()),
             "-t", f"{dur:.2f}", "-filter_complex", f, "-map", "[v]", "-ss", f"{t_rel:.2f}",
             "-frames:v", "1", str(Path(salida_png).resolve())], carpeta)
    return str(salida_png)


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
