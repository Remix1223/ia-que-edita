"""
APERTURA CON PANELES (estilo D, viaje cinematográfico; medido en plantillas/viaje_cinematico.json):
fondo negro y N paneles verticales que entran uno a uno de izquierda a derecha (~0,45 s cada uno), cada panel
un clip distinto que se mueve. Luego el edit sigue a pantalla completa con un flash y el título.

Se genera como un video aparte (con caché) que se pone como primer clip del proyecto.

    from tools import apertura as AP
    ruta = AP.paneles([(video, segundo), ...], 1080, 1920, carpeta)
"""
import hashlib
import json
import subprocess
from pathlib import Path

VERSION = 1


def _ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def duracion(n, cada=0.45, quieto=0.4):
    return round(n * cada + quieto, 3)


def paneles(fuentes, W, H, carpeta, cada=0.45, quieto=0.4, fps=30) -> Path:
    """fuentes: [(ruta_video, segundo)] uno por panel (de 3 a 9). -> ruta del mp4 (sin audio) de W x H."""
    fuentes = list(fuentes)[:9]
    n = len(fuentes)
    if n < 3:
        raise ValueError("hacen falta al menos 3 momentos distintos para los paneles")
    dur = duracion(n, cada, quieto)
    clave = hashlib.md5(json.dumps([VERSION, [(str(r), round(float(t), 2)) for r, t in fuentes], W, H, cada,
                                    quieto, fps]).encode()).hexdigest()[:12]
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    salida = carpeta / f"apertura_{clave}.mp4"
    if salida.is_file() and salida.stat().st_size > 1000:
        return salida
    pw = W // n // 2 * 2
    x0 = (W - pw * n) // 2                              # los paneles juntos, centrados (sobra 1-2 px)
    sube = int(H * 0.06)                                # cada panel entra subiendo un poco mientras aparece
    args = ["-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={fps}:d={dur:.3f}"]
    g = []
    for k, (ruta, t) in enumerate(fuentes):
        entra = k * cada
        args += ["-ss", f"{max(0.0, float(t)):.3f}", "-t", f"{dur - entra + 0.1:.3f}", "-i", str(ruta)]
        g.append(f"[{k + 1}:v]fps={fps},scale=-2:{H},crop={pw}:{H},setsar=1,format=rgba,"
                 f"fade=t=in:st=0:d=0.22:alpha=1,setpts=PTS-STARTPTS+{entra:.3f}/TB[p{k}]")
    base = "0:v"
    for k in range(n):
        entra = k * cada
        y = f"'if(lt(t,{entra:.3f}),{H},{sube}*max(0,1-(t-{entra:.3f})/0.25))'"
        g.append(f"[{base}][p{k}]overlay=x={x0 + k * pw}:y={y}:eof_action=pass[o{k}]")
        base = f"o{k}"
    g.append(f"[{base}]format=yuv420p,trim=duration={dur:.3f}[v]")
    tmp = salida.with_suffix(".tmp.mp4")
    r = subprocess.run([_ffmpeg(), "-v", "error", "-y", *args, "-filter_complex", ";".join(g), "-map", "[v]",
                        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                        str(tmp)], capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or not tmp.is_file():
        raise RuntimeError(f"no pude armar la apertura de paneles: {r.stderr[-300:]}")
    tmp.replace(salida)
    return salida
