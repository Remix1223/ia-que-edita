"""
Personajes en VIDEO (carpeta `personajes/`, junto a main.py): se les quita TODO el fondo y queda solo
el personaje, animado, para ponerlo encima del reel.

    1) Si el video tiene fondo liso (pantalla verde, blanco, negro...) lo borra por código.
    2) Si el fondo es un escenario (juego, calle...) usa rembg, una IA LOCAL y gratis:
           pip install rembg onnxruntime
       (la primera vez descarga su modelo, ~170 MB, y por cada cuadro tarda un par de segundos;
        el resultado se guarda en `personajes_cache/` y la próxima vez es instantáneo.)
    3) Si no puede quitar el fondo, NO lo pone (no sale el video con el fondo feo) y te avisa.

Se usan los primeros 6 segundos del clip, a 12 cuadros por segundo, en bucle.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from tools import biblioteca as BIB
from tools import stickers as ST

CACHE = BIB.RAIZ / "personajes_cache"
FPS = 12
LADO = 480
MAX_SEG = 6.0


def _ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def _clave(ruta):
    st = os.stat(ruta)
    base = f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{FPS}|{LADO}|{MAX_SEG}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def _extraer(ruta, destino):
    cmd = [_ffmpeg(), "-v", "error", "-y", "-i", str(ruta), "-t", str(MAX_SEG),
           "-vf", f"fps={FPS},scale={LADO}:{LADO}:force_original_aspect_ratio=decrease",
           os.path.join(destino, "f%04d.png")]
    subprocess.run(cmd, check=True, capture_output=True, timeout=180)
    return sorted(Path(destino).glob("f*.png"))


def _recortar_al_personaje(frames):
    """Quita los márgenes vacíos (el mismo recorte para todos los cuadros, así no 'baila')."""
    caja = None
    for f in frames:
        b = f.getchannel("A").point(lambda v: 255 if v > 24 else 0).getbbox()
        if b:
            caja = b if caja is None else (min(caja[0], b[0]), min(caja[1], b[1]),
                                           max(caja[2], b[2]), max(caja[3], b[3]))
    if not caja:
        return frames
    m = 6
    caja = (max(0, caja[0] - m), max(0, caja[1] - m), min(frames[0].width, caja[2] + m),
            min(frames[0].height, caja[3] + m))
    return [f.crop(caja) for f in frames]


def cargar(ruta, progreso=None):
    """
    {"frames": [RGBA...], "durs": [seg...], "tarjeta": False, "ok": bool, "motivo": str}
    ok=False -> no se pudo quitar el fondo (frames vacío).
    """
    ruta = str(ruta)

    def avisar(m):
        if progreso:
            try:
                progreso(m)
            except Exception:  # noqa: BLE001
                pass

    carpeta = CACHE / _clave(ruta)
    meta = carpeta / "meta.json"
    if meta.exists():
        try:
            n = json.loads(meta.read_text())["n"]
            frames = [Image.open(carpeta / f"f{i:04d}.png").convert("RGBA") for i in range(n)]
            return {"frames": frames, "durs": [1.0 / FPS] * n, "tarjeta": False, "ok": True, "motivo": ""}
        except Exception:  # noqa: BLE001
            shutil.rmtree(carpeta, ignore_errors=True)

    tmp = tempfile.mkdtemp(prefix="personaje_")
    try:
        avisar("Preparando el video del personaje…")
        try:
            archivos = _extraer(ruta, tmp)
        except Exception as e:  # noqa: BLE001
            return {"frames": [], "durs": [], "tarjeta": False, "ok": False,
                    "motivo": f"No pude leer el video ({e.__class__.__name__})."}
        if not archivos:
            return {"frames": [], "durs": [], "tarjeta": False, "ok": False, "motivo": "El video salió vacío."}
        frames = [Image.open(a).convert("RGBA") for a in archivos]
        for f in frames:
            f.load()
        avisar("Quitando el fondo del personaje…")
        nuevos, ok = ST.quitar_fondo(frames, progreso=avisar, preferir_ia=True)
        if not ok:
            aviso = ("Su fondo no es liso y no tienes la IA para recortarlo. Instala:  "
                     "pip install rembg onnxruntime  y vuelve a pedirlo."
                     if not ST.rembg_disponible() else "No logré separar al personaje del fondo.")
            return {"frames": [], "durs": [], "tarjeta": False, "ok": False, "motivo": aviso}
        nuevos = _recortar_al_personaje(nuevos)
        carpeta.mkdir(parents=True, exist_ok=True)
        for i, f in enumerate(nuevos):
            f.save(carpeta / f"f{i:04d}.png")
        meta.write_text(json.dumps({"n": len(nuevos)}))
        return {"frames": nuevos, "durs": [1.0 / FPS] * len(nuevos), "tarjeta": False, "ok": True, "motivo": ""}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)