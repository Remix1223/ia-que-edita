"""
Intro 3D con Blender (gratis, blender.org): un título en 3D con relieve, luz y brillo que gira y entra hacia la
cámara (2 segundos), y Luna lo pone al principio del video.

Necesita Blender instalado. Luna lo busca solo; si no lo encuentra, pon en el .env:
    LUNA_BLENDER=C:\\Program Files\\Blender Foundation\\Blender 4.2\\blender.exe
"""
import glob
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

SCRIPT = r'''
import bpy, math, sys
args = sys.argv[sys.argv.index("--") + 1:]
texto, salida, color = args[0], args[1], [float(c) for c in args[2].split(",")]
bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in [e.identifier for e in
    bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items] else "BLENDER_EEVEE"
esc.render.resolution_x, esc.render.resolution_y = 1080, 1920
esc.render.fps, esc.frame_start, esc.frame_end = 30, 1, 60
esc.render.film_transparent = False
esc.world = bpy.data.worlds.new("fondo")
esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs[0].default_value = (0.01, 0.01, 0.02, 1)
bpy.ops.object.text_add(location=(0, 0, 0))
t = bpy.context.object
t.data.body = texto
t.data.align_x, t.data.align_y = "CENTER", "CENTER"
t.data.extrude, t.data.bevel_depth = 0.12, 0.02
t.data.size = min(1.6, 9.0 / max(4, len(texto)))
mat = bpy.data.materials.new("titulo")
mat.use_nodes = True
bsdf = mat.node_tree.nodes["Principled BSDF"]
bsdf.inputs["Base Color"].default_value = (*color, 1)
for nombre in ("Emission Color", "Emission"):
    if nombre in bsdf.inputs:
        bsdf.inputs[nombre].default_value = (*color, 1)
if "Emission Strength" in bsdf.inputs:
    bsdf.inputs["Emission Strength"].default_value = 2.5
bsdf.inputs["Metallic"].default_value = 0.6
t.data.materials.append(mat)
t.rotation_euler = (math.radians(70), 0, math.radians(-35))
t.location = (0, 6, 0)
t.keyframe_insert("rotation_euler", frame=1)
t.keyframe_insert("location", frame=1)
t.rotation_euler = (math.radians(90), 0, 0)
t.location = (0, 0, 0)
t.keyframe_insert("rotation_euler", frame=26)
t.keyframe_insert("location", frame=26)
t.location = (0, -0.6, 0)
t.keyframe_insert("location", frame=60)
bpy.ops.object.camera_add(location=(0, -9, 0), rotation=(math.radians(90), 0, 0))
esc.camera = bpy.context.object
bpy.context.object.data.lens = 35
bpy.ops.object.light_add(type="AREA", location=(3, -5, 4))
bpy.context.object.data.energy = 900
bpy.ops.object.light_add(type="POINT", location=(-3, -3, -2))
bpy.context.object.data.energy = 400
bpy.context.object.data.color = (*color,)
esc.render.image_settings.file_format = "PNG"
esc.render.filepath = salida + "/f_"
bpy.ops.render.render(animation=True)
'''


def buscar_blender():
    p = os.getenv("LUNA_BLENDER")
    if p and os.path.exists(p):
        return p
    p = shutil.which("blender")
    if p:
        return p
    for patron in (r"C:\Program Files\Blender Foundation\Blender*\blender.exe",
                   "/Applications/Blender.app/Contents/MacOS/Blender"):
        hallados = sorted(glob.glob(patron))
        if hallados:
            return hallados[-1]
    return None


def intro(texto, color=(1.0, 0.75, 0.2), progreso=None):
    """-> (ruta_mp4 | None, motivo). 2 s de título 3D, 1080x1920."""
    blender = buscar_blender()
    if not blender:
        return None, "no encontré Blender (instálalo gratis desde blender.org o pon LUNA_BLENDER en el .env)"
    trabajo = Path(tempfile.mkdtemp(prefix="luna_blender_"))
    script = trabajo / "intro.py"
    script.write_text(SCRIPT, encoding="utf-8")
    if progreso:
        progreso("Blender está haciendo la intro 3D… (1-3 minutos)")
    r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(script), "--", texto.upper()[:24], str(trabajo),
                        ",".join(str(c) for c in color)], capture_output=True, text=True, timeout=1800)
    pngs = sorted(trabajo.glob("f_*.png"))
    if not pngs:
        return None, "Blender falló: " + (r.stderr or r.stdout)[-200:]
    salida = trabajo / "intro.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-framerate", "30", "-i", str(trabajo / "f_%04d.png"), "-f", "lavfi",
                    "-i", "anullsrc=r=44100:cl=stereo", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(salida)], capture_output=True, timeout=300)
    return (str(salida), "") if salida.exists() else (None, "no pude armar el video de la intro")


def poner_intro(intro_mp4, video, destino):
    """Pega la intro al principio del video (con un corte limpio)."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", intro_mp4, "-i", video, "-filter_complex",
                    "[0:v]scale=1080:1920,setsar=1,fps=30[a];[1:v]scale=1080:1920,setsar=1,fps=30[b];"
                    "[0:a]aresample=44100[x];[1:a]aresample=44100[y];[a][x][b][y]concat=n=2:v=1:a=1[v][au]",
                    "-map", "[v]", "-map", "[au]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                    "-c:a", "aac", "-b:a", "192k", str(destino)], capture_output=True, timeout=900)
    return str(destino) if Path(destino).exists() else None
