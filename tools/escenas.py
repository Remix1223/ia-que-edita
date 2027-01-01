"""
BIBLIOTECA DE ESCENAS (Remotion): de una lista de escenas con sus datos a un .mp4 por escena.
Los dibujos están en remotion/src/escenas/; aquí se preparan las imágenes, se renderiza y se guarda en caché.

Una escena = {"tipo": "foto", "dur": segundos, ...sus datos}. Las imágenes van como rutas del PC en «imagen» (una),
«imagenes» (varias) o «clip» {"ruta", "desde"} (un trozo de video de fondo): aquí se copian para que Chrome las vea.
"""
import hashlib
import json
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from tools.memoria import PocaMemoria
from tools.proyecto import ErrorEdicion

VERSION = 5
TEMAS = {   # fondo, texto, acento, letra normal, letra de los títulos
    "oscuro": {"fondo": ["#07070c", "#1a1a33"], "texto": "#ffffff", "acento": "#ffd400", "fuente": "poppins_xb", "fuenteTitulo": "anton"},
    "explica": {"fondo": ["#07070c", "#16162a"], "texto": "#ffffff", "acento": "#ff3b30", "fuente": "poppins_b", "fuenteTitulo": "archivoblack"},
}
LADO_FOTO = 2000


def _clave(*cosas):
    return hashlib.md5(json.dumps(cosas, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:14]


def _sello(ruta):
    st = Path(ruta).stat()
    return [str(ruta), st.st_size, st.st_mtime_ns]


def foto_lista(ruta, destino: Path):
    """La foto derecha (según la cámara), sin transparencia y de un tamaño razonable -> (w, h)."""
    from PIL import Image, ImageOps
    try:
        with Image.open(ruta) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                fondo = Image.new("RGB", im.size, (18, 18, 24))
                fondo.paste(im, mask=im.getchannel("A"))
                im = fondo
            im = im.convert("RGB")
            im.thumbnail((LADO_FOTO, LADO_FOTO))
            im.save(destino, quality=90)
            return im.size
    except (OSError, ValueError) as e:
        raise ErrorEdicion(f"no pude abrir la foto «{Path(ruta).name}» ({e}); mándala en JPG o PNG") from e


def encuadre(ruta, W, H):
    """Cómo poner una foto en el cuadro -> {"foco": [x, y] del recorte, "origen": [x, y] hacia donde va el zoom, "encaja"}.
    Llena la pantalla centrada en las caras; si no caben (foto de grupo, apaisada sin cara) va entera, con fondo borroso."""
    import numpy as np
    from PIL import Image, ImageOps
    with Image.open(ruta) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        im.thumbnail((640, 640))
        try:
            from tools import caras
            cs = [c for c in caras.detectar(np.asarray(im)) if c[3] - c[1] > 0.08]
        except Exception:  # noqa: BLE001  (sin detector se centra un poco arriba)
            cs = []
    vx, vy = min(1.0, (W / H) / (w / h)), min(1.0, (w / h) / (W / H))        # parte de la foto que se ve si llena
    if cs:
        x0, y0, x1, y1 = min(c[0] for c in cs), min(c[1] for c in cs), max(c[2] for c in cs), max(c[3] for c in cs)
    else:
        x0, y0, x1, y1 = 0.5, 0.4, 0.5, 0.4
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2

    def recorte(c, v):                                     # centro -> (posición del recorte, dónde queda en el cuadro)
        a = min(max(0.0, c - v / 2), 1 - v)
        return (a / (1 - v) if v < 0.999 else 0.5), (c - a) / v
    (px, ox), (py, oy) = recorte(cx, vx), recorte(cy, vy)
    encaja = bool(x1 - x0 > vx * 1.05 or y1 - y0 > vy * 1.05) if cs else min(vx, vy) < 0.52
    if encaja:
        px, py, ox, oy = 0.5, 0.5, 0.5, 0.5
    return {"foco": [round(float(px), 3), round(float(py), 3)], "origen": [round(float(ox), 3), round(float(oy), 3)], "encaja": encaja}


def _cuadros_clip(clip, frames, fps, carpeta: Path, W, H):
    """Un trozo de video -> un jpg por cuadro (Chrome no lee archivos del PC ni hace falta que decodifique video)."""
    from tools.agente_editor import _ffmpeg
    carpeta.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([_ffmpeg(), "-y", "-v", "error", "-ss", f"{float(clip.get('desde') or 0):.3f}", "-t", f"{frames / fps + 0.2:.3f}",
                        "-i", str(clip["ruta"]), "-vf", f"fps={fps},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}",
                        "-frames:v", str(frames), "-q:v", "4", "-threads", "2", str(carpeta / "%05d.jpg")],
                       capture_output=True, text=True, timeout=300)
    n = len(list(carpeta.glob("*.jpg")))
    if not n:
        raise ErrorEdicion(f"no pude sacar el clip de «{Path(clip['ruta']).name}»: {r.stderr[-150:]}")
    return n


def _medios(e, frames, fps, carpeta: Path, prefijo, W, H):
    """Copia las imágenes de la escena al paquete -> los datos que lee Remotion (src, clip…)."""
    d = {k: v for k, v in e.items() if k not in ("dur", "imagen", "imagenes", "clip", "voz")}
    carpeta.mkdir(parents=True, exist_ok=True)

    def copiar(ruta, i):
        foto_lista(ruta, carpeta / f"{i}.jpg")
        return f"{prefijo}/{i}.jpg"
    if e.get("imagen"):
        d["src"] = copiar(e["imagen"], 0)
        d = {**encuadre(e["imagen"], W, H), **d}
    if e.get("iconos"):
        from tools import motion
        d["svgs"] = [x for x in (motion.svg(i) for i in d.pop("iconos")) if x]
    if e.get("imagenes"):
        d["srcs"] = [copiar(x, i) for i, x in enumerate(e["imagenes"])]
    if e.get("clip"):
        d["clip"] = {"base": f"{prefijo}/clip", "n": _cuadros_clip(e["clip"], frames, fps, carpeta / "clip", W, H)}
    return d


def _node(paquete, trabajos, progreso, que):
    from tools import memoria
    from tools import remotion_letras as RL
    with memoria.paso("remotion", RL.REMOTION_BASE_MB + RL.REMOTION_PESTANA_MB, "animar con Remotion"):
        f = Path(tempfile.gettempdir()) / "luna_remotion" / f"trabajos_{_clave(trabajos)}.json"
        f.write_text(json.dumps({"concurrencia": min(2, RL.concurrencia()), "trabajos": trabajos}, ensure_ascii=False), encoding="utf-8")
        pr = subprocess.Popen([shutil.which("node"), "render_escenas.mjs", str(paquete), str(f)], cwd=RL.CARPETA,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        errores = []
        hilo = threading.Thread(target=lambda: errores.extend(pr.stderr), daemon=True)
        hilo.start()
        reloj = threading.Timer(1800, pr.kill)
        reloj.start()
        try:
            for linea in pr.stdout:
                if linea.startswith("P ") and progreso:
                    progreso(f"{que}… {int(100 * float(linea[2:]))}%")
            pr.wait()
        finally:
            reloj.cancel()
            if pr.poll() is None:
                pr.kill()
            f.unlink(missing_ok=True)
        hilo.join(2)
    if pr.returncode != 0:
        raise ErrorEdicion("Remotion falló: " + ("".join(errores)[-400:] or f"código {pr.returncode}"))


def _preparar(progreso):
    from tools import remotion_letras as RL
    ok, motivo = RL.preparar(progreso)
    if not ok:
        raise ErrorEdicion(motivo)
    return RL


def render(escenas, W, H, fps, carpeta, tema="oscuro", progreso=None, fotos=None):
    """-> [ruta .mp4 de cada escena], en orden. Las que no cambiaron salen de la caché (carpeta).
    fotos = {índice: cuadro}: en vez del video, un .jpg de ese cuadro (para enseñar o probar)."""
    RL = _preparar(progreso)
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    t = dict(TEMAS[tema] if isinstance(tema, str) else tema)
    fuentes = RL._fuentes([(None, None, t["fuente"]), (None, None, t["fuenteTitulo"])])
    hay = {x["nombre"] for x in fuentes}
    for k in ("fuente", "fuenteTitulo"):
        t[k] = f"luna_{t[k]}" if f"luna_{t[k]}" in hay else "sans-serif"
    salidas, faltan = [], []
    for i, e in enumerate(escenas):
        if fotos is not None and i not in fotos:
            salidas.append(None)
            continue
        rutas = [e.get("imagen"), *(e.get("imagenes") or []), (e.get("clip") or {}).get("ruta")]
        datos = {k: v for k, v in e.items() if k != "voz"}
        clave = _clave(VERSION, RL._huella(), datos, [_sello(r) for r in rutas if r], W, H, fps, t)
        ruta = carpeta / (f"esc_{clave}.mp4" if fotos is None else f"foto_{clave}_{fotos[i]}.jpg")
        salidas.append(ruta)
        if not ruta.is_file() and ruta not in [x[1] for x in faltan]:
            faltan.append((e, ruta, clave, None if fotos is None else fotos[i]))
    if faltan:
        paquete = Path(RL.paquete(progreso))
        if not (paquete / "index.html").is_file():
            raise ErrorEdicion("no pude preparar Remotion (falló al empaquetar las animaciones)")
        trabajos, tmps, mias = [], [], []
        try:
            for e, ruta, clave, foto in faltan:
                frames = max(2, int(round(float(e["dur"]) * fps)))
                pre = f"tmp_{clave}"
                mias.append(paquete / "public" / pre)
                datos = _medios(e, frames, fps, mias[-1], pre, W, H)
                tmp = ruta.with_name("parcial_" + ruta.name)
                tmps.append((tmp, ruta))
                trabajos.append({"props": {"width": W, "height": H, "fps": fps, "frames": frames, "fuentes": fuentes, "tema": t,
                                           "escena": dict(datos, frames=frames)}, "salida": str(tmp),
                                 **({} if foto is None else {"foto": max(0, min(frames - 1, int(foto)))})})
            try:
                _node(paquete, trabajos, progreso, "Dibujando las escenas")
            except PocaMemoria as e:
                raise ErrorEdicion(str(e)) from e
            for tmp, ruta in tmps:
                tmp.replace(ruta)
        finally:
            for m in mias:                               # copias temporales de tus fotos: no se quedan en el paquete
                shutil.rmtree(m, ignore_errors=True)
            for tmp, _r in tmps:
                tmp.unlink(missing_ok=True)
    return [str(s) if s else None for s in salidas]
