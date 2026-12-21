"""
Exportar el edit para terminarlo a mano en un programa profesional.

- DaVinci Resolve / Premiere Pro: un .xml (formato Final Cut 7, lo abren los dos) con TODOS los cortes ya puestos
  sobre la música, cada uno con su punto de entrada y salida del video original. Abrir: Archivo → Importar →
  Línea de tiempo (Resolve) o Archivo → Importar (Premiere).
- CapCut: una carpeta con los clips numerados en orden (ya cortados y con su velocidad), la música desde donde
  empieza y la letra en .srt, para arrastrarlos a CapCut y aplicar una plantilla encima.

    from tools import exportar
    carpeta = exportar.todo(resultado_del_amv, "Mi edit")
"""
import os
import re
import shutil
import subprocess
from pathlib import Path
from xml.sax.saxutils import escape

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"


def _url(ruta):
    return Path(ruta).resolve().as_uri()


def _seg_tc(s):
    h, s = divmod(max(0.0, s), 3600)
    m, s = divmod(s, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int(round((s - int(s)) * 1000)):03d}"


def srt(palabras, destino):
    """La letra en subtítulos .srt (una palabra por línea, con su tiempo)."""
    lineas = []
    for i, (t0, t1, w, *_r) in enumerate(palabras, 1):
        lineas += [str(i), f"{_seg_tc(t0)} --> {_seg_tc(t1)}", str(w), ""]
    Path(destino).write_text("\n".join(lineas), encoding="utf-8")
    return str(destino)


def xml_fcp7(r, destino, nombre="Edit de Luna", ancho=1080, alto=1920):
    """Línea de tiempo con los cortes (video del original) y la música, para Resolve y Premiere."""
    fps = int(r.get("fps", 30))
    fuente, musica = r["fuente"], r["musica"]
    total = sum(s[3] for s in r["segmentos"])
    clips, pos = [], 0
    for i, (a, b, v, frames) in enumerate(r["segmentos"], 1):
        ent = int(round(a * fps))
        sal = ent + max(1, int(round(frames * max(v, 0.05))))
        vel = "" if abs(v - 1) < 0.01 else (
            f"<filter><effect><name>Time Remap</name><effectid>timeremap</effectid><effecttype>motion</effecttype>"
            f"<mediatype>video</mediatype><parameter><parameterid>speed</parameterid><name>speed</name>"
            f"<value>{max(v, 0.01) * 100:.1f}</value></parameter></effect></filter>")
        clips.append(f"""<clipitem id="c{i}"><name>plano {i}</name><duration>{total}</duration>
<rate><timebase>{fps}</timebase></rate><start>{pos}</start><end>{pos + frames}</end><in>{ent}</in><out>{sal}</out>
<file id="f1"/>{vel}</clipitem>""")
        pos += frames
    ini_m = int(round(float(r.get("inicio_musica", 0)) * fps))
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmeml>
<xmeml version="5"><sequence id="seq1"><name>{escape(nombre)}</name><duration>{total}</duration>
<rate><timebase>{fps}</timebase></rate>
<media><video><format><samplecharacteristics><width>{ancho}</width><height>{alto}</height></samplecharacteristics></format>
<track>
<clipitem id="c0" ><name>(definición del archivo)</name><duration>{total}</duration><rate><timebase>{fps}</timebase></rate>
<start>-1</start><end>-1</end><in>0</in><out>1</out>
<file id="f1"><name>{escape(Path(fuente).name)}</name><pathurl>{escape(_url(fuente))}</pathurl>
<rate><timebase>{fps}</timebase></rate><media><video/><audio/></media></file></clipitem>
{''.join(clips)}
</track></video>
<audio><track><clipitem id="m1"><name>{escape(Path(musica).name)}</name><duration>{total + ini_m}</duration>
<rate><timebase>{fps}</timebase></rate><start>0</start><end>{total}</end><in>{ini_m}</in><out>{ini_m + total}</out>
<file id="f2"><name>{escape(Path(musica).name)}</name><pathurl>{escape(_url(musica))}</pathurl>
<media><audio/></media></file></clipitem></track></audio></media></sequence></xmeml>"""
    # el clip c0 solo define el archivo: se quita para no dejar un hueco raro
    xml = re.sub(r'<clipitem id="c0" >.*?</clipitem>\n', "", xml, flags=re.S)
    xml = xml.replace('<file id="f1"/>', f'<file id="f1"><name>{escape(Path(fuente).name)}</name>'
                      f'<pathurl>{escape(_url(fuente))}</pathurl><rate><timebase>{fps}</timebase></rate>'
                      f'<media><video/><audio/></media></file>', 1)
    Path(destino).write_text(xml, encoding="utf-8")
    return str(destino)


def clips_capcut(r, carpeta, progreso=None):
    """Cada plano como un clip aparte (con su velocidad), la música recortada y la letra .srt."""
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    fps = r.get("fps", 30)
    for i, (a, b, v, frames) in enumerate(r["segmentos"], 1):
        if progreso and i % 5 == 1:
            progreso(f"Preparando los clips para CapCut… {i}/{len(r['segmentos'])}")
        dur = frames / fps
        if v <= 0:
            vf = f"trim=start={a:.3f}:end={a + 0.1:.3f},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={dur:.3f}"
        else:
            vf = f"trim=start={a:.3f}:end={b:.3f},setpts=(PTS-STARTPTS)/{v:.4f}"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", r["fuente"], "-vf", vf + f",fps={fps}", "-t", f"{dur:.3f}",
                        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                        str(carpeta / f"{i:03d}_plano.mp4")], capture_output=True, timeout=300)
    total = sum(s[3] for s in r["segmentos"]) / fps
    subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{float(r.get('inicio_musica', 0)):.3f}", "-t", f"{total:.3f}",
                    "-i", r["musica"], "-c:a", "libmp3lame", "-b:a", "256k", str(carpeta / "000_musica.mp3")],
                   capture_output=True, timeout=300)
    if r.get("palabras_ev"):
        srt(r["palabras_ev"], carpeta / "000_letra.srt")
    return str(carpeta)


def todo(r, nombre="edit_luna", progreso=None):
    """Exporta para Resolve/Premiere (.xml) y CapCut (clips). -> carpeta"""
    limpio = re.sub(r"[^\w-]", "_", nombre)[:40]
    base = Path(r["archivos"]["vertical"]).parent / f"exportado_{limpio}"
    if base.exists():
        shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    xml_fcp7(r, base / "para_DaVinci_y_Premiere.xml", nombre)
    if r.get("palabras_ev"):
        srt(r["palabras_ev"], base / "letra.srt")
    clips_capcut(r, base / "para_CapCut", progreso)
    shutil.copy(r["archivos"]["vertical"], base / Path(r["archivos"]["vertical"]).name)
    (base / "LEEME.txt").write_text(
        "DaVinci Resolve: Archivo > Importar > Línea de tiempo > para_DaVinci_y_Premiere.xml\n"
        "Premiere Pro: Archivo > Importar > para_DaVinci_y_Premiere.xml\n"
        "CapCut: arrastra los clips de la carpeta para_CapCut EN ORDEN (001, 002…) y la música 000_musica.mp3.\n"
        "La letra está en letra.srt (puedes importarla como subtítulos).\n"
        "No muevas el video original de su carpeta: el .xml lo busca ahí.\n", encoding="utf-8")
    return str(base)
