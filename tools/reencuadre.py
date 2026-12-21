"""
Vertical que SIGUE a la persona (o a quien está hablando), en vez de poner el video chiquito con fondo borroso.

    from tools import reencuadre as RE
    RE.reencuadrar("podcast.mp4", "podcast_vertical.mp4")           # 1080x1920 siguiendo a quien habla
    RE.reencuadrar("tutorial.mp4", "tut_v.mp4", modo="accion")       # sigue lo que se mueve (el ratón, la mano)
    pista = RE.analizar("video.mp4")                                 # dónde está cada persona en el tiempo

Cómo encuentra a las personas (usa lo primero que haya en tu PC):
  1) caras con OpenCV (los detectores que trae opencv-python),
  2) silueta de personas con rembg (modelo u2net_human_seg, el mismo de los stickers),
  3) si no hay nada de eso: sigue el movimiento (lo que cambia en la imagen).
Con 2 o más personas (podcast, entrevista) elige a la que está HABLANDO: la que mueve más la boca/cabeza,
y cambia de una a otra con corte (como en los podcasts), sin saltar a cada rato.
También guarda la pista (dónde está cada persona) para el texto que sigue al personaje.
"""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

CACHE = Path(tempfile.gettempdir()) / "luna_reencuadre"
ANCHO_ANALISIS = 480
_SESION_SEG = None


def _cv2():
    import cv2
    return cv2


def info(ruta):
    import re
    p = subprocess.run([FFMPEG, "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60)
    t = p.stderr.decode(errors="ignore")
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", t)
    w, h = (int(m[1]), int(m[2])) if m else (0, 0)
    md = re.search(r"Duration: (\d+):(\d+):([\d.]+)", t)
    dur = int(md[1]) * 3600 + int(md[2]) * 60 + float(md[3]) if md else 0.0
    mf = re.search(r"(\d+(?:\.\d+)?) fps", t)
    fps = float(mf[1]) if mf else 30.0
    rot = re.search(r"rotate\s*:\s*(-?\d+)|rotation of (-?\d+)", t)
    if rot and abs(int(rot[1] or rot[2] or 0)) in (90, 270):
        w, h = h, w
    return {"w": w, "h": h, "dur": dur, "fps": fps if 5 <= fps <= 120 else 30.0, "audio": "Audio:" in t}


def _cuadros(ruta, fps, ancho=ANCHO_ANALISIS):
    """Cuadros en RGB, de uno en uno. -> (generador, (ancho, alto))"""
    d = info(ruta)
    alto = max(2, int(round(ancho * d["h"] / max(1, d["w"]) / 2)) * 2)
    p = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(ruta), "-an", "-vf", f"fps={fps},scale={ancho}:{alto}",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    tam = ancho * alto * 3

    def gen():
        try:
            while True:
                b = p.stdout.read(tam)
                if len(b) < tam:
                    break
                yield np.frombuffer(b, np.uint8).reshape(alto, ancho, 3)
        finally:
            try:
                p.stdout.close()
                p.kill()
            except Exception:  # noqa: BLE001
                pass
    return gen(), (ancho, alto)


# ----------------------------------------------------------------------------
# Detectores (se usa el primero que haya)
# ----------------------------------------------------------------------------

def _detector_caras():
    """Haar de OpenCV si viene con tu opencv (opencv-python lo trae; el «headless» a veces no)."""
    try:
        cv2 = _cv2()
        base = getattr(cv2, "data", None)
        carpeta = getattr(base, "haarcascades", "") if base else ""
        for nombre in ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt2.xml"):
            p = os.path.join(carpeta, nombre)
            if carpeta and os.path.exists(p):
                c = cv2.CascadeClassifier(p)
                if not c.empty():
                    perfil = os.path.join(carpeta, "haarcascade_profileface.xml")
                    cp = cv2.CascadeClassifier(perfil) if os.path.exists(perfil) else None
                    return c, cp
    except Exception:  # noqa: BLE001
        pass
    return None


def _sesion_siluetas():
    global _SESION_SEG
    if _SESION_SEG is None:
        try:
            from rembg import new_session
            _SESION_SEG = new_session("u2net_human_seg")
        except Exception:  # noqa: BLE001
            _SESION_SEG = False
    return _SESION_SEG or None


def metodo_disponible():
    if _detector_caras():
        return "caras"
    if _sesion_siluetas():
        return "siluetas"
    return "movimiento"


def _cajas_caras(img, det):
    cv2 = _cv2()
    g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    g = cv2.equalizeHist(g)
    h, w = g.shape
    minimo = max(20, int(min(w, h) * 0.07))
    caras = list(det[0].detectMultiScale(g, 1.12, 5, minSize=(minimo, minimo)))
    if not caras and det[1] is not None:                     # de perfil (las dos direcciones)
        caras = list(det[1].detectMultiScale(g, 1.12, 5, minSize=(minimo, minimo)))
        caras += [(w - x - ww, y, ww, hh) for x, y, ww, hh in det[1].detectMultiScale(cv2.flip(g, 1), 1.12, 5,
                                                                                         minSize=(minimo, minimo))]
    out = []
    for x, y, ww, hh in caras:
        # de la cara se saca el cuerpo aproximado (para encuadrar a la persona, no solo la cara)
        out.append({"caja": (x / w, y / h, (x + ww) / w, (y + hh) / h), "cara": True})
    return out


def _cajas_siluetas(img, ses):
    cv2 = _cv2()
    from PIL import Image
    from rembg import remove
    pequeno = Image.fromarray(img)
    m = np.asarray(remove(pequeno, session=ses, only_mask=True))
    m = (m > 128).astype(np.uint8)
    h, w = m.shape
    n, _lab, st, _c = cv2.connectedComponentsWithStats(m, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, ww, hh, ar = st[i]
        if ar < 0.015 * w * h:
            continue
        # la cabeza: la parte de arriba de la silueta (ahí se mide quién habla)
        cab_h = max(4, int(min(hh, ww * 1.3) * 0.45))
        out.append({"caja": (x / w, y / h, (x + ww) / w, (y + hh) / h),
                    "cabeza": (x / w, y / h, (x + ww) / w, (y + cab_h) / h), "cara": False})
    return out


# ----------------------------------------------------------------------------
# Análisis: dónde está cada persona y quién habla
# ----------------------------------------------------------------------------

def _juntar_pistas(dets, umbral=0.18):
    """Une las detecciones de cada muestra en «personas» que se mantienen en el tiempo (por su centro x)."""
    personas = []                                  # [{"x": centro, "visto": [(i, det)]}]
    for i, ds in enumerate(dets):
        usadas = set()
        for d in sorted(ds, key=lambda d: -(d["caja"][2] - d["caja"][0])):
            cx = (d["caja"][0] + d["caja"][2]) / 2
            mejor, md = None, umbral
            for k, p in enumerate(personas):
                if k in usadas:
                    continue
                dist = abs(p["x"] - cx)
                if dist < md:
                    mejor, md = k, dist
            if mejor is None:
                personas.append({"x": cx, "visto": [(i, d)]})
                usadas.add(len(personas) - 1)
            else:
                p = personas[mejor]
                p["x"] = 0.8 * p["x"] + 0.2 * cx
                p["visto"].append((i, d))
                usadas.add(mejor)
    n = max(1, len(dets))
    # solo las que salen en buena parte del video (lo demás es gente de paso o detecciones falsas)
    buenas = sorted([p for p in personas if len(p["visto"]) >= max(2, 0.15 * n)], key=lambda p: -len(p["visto"]))
    unidas = []
    for p in buenas:                                 # dos pistas casi en el mismo lugar = la misma persona
        igual = next((q for q in unidas if abs(q["x"] - p["x"]) < 0.08), None)
        if igual is None:
            unidas.append(p)
        else:
            vistos = {i for i, _ in igual["visto"]}
            igual["visto"] += [(i, d) for i, d in p["visto"] if i not in vistos]
            igual["visto"].sort(key=lambda v: v[0])
    return unidas


def analizar(ruta, fps=4.0, progreso=None, metodo=None):
    """
    -> {"metodo", "fps", "n": muestras, "personas": [{"x", "cajas": [caja|None por muestra],
        "habla": [energía por muestra]}], "accion": [(cx, cy) por muestra], "w", "h", "dur"}
    Se guarda en caché (el mismo video no se analiza dos veces).
    """
    ruta = str(ruta)
    st = os.stat(ruta)
    metodo = metodo or metodo_disponible()
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{fps}|{metodo}".encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / f"{clave}.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    cv2 = _cv2()
    d = info(ruta)
    if progreso:
        progreso("Buscando a las personas del video para el vertical…")
    det = _detector_caras() if metodo == "caras" else None
    ses = _sesion_siluetas() if metodo == "siluetas" else None
    cada = 1 if metodo == "caras" else 2               # las siluetas son más lentas: una de cada 2 muestras
    gen, (aw, ah) = _cuadros(ruta, fps)
    dets, grises, accion = [], [], []
    prev = None
    ultimo = []
    for i, img in enumerate(gen):
        g = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY), (5, 5), 0)
        if i % cada == 0 or not ultimo:
            try:
                if det is not None:
                    ultimo = _cajas_caras(img, det)
                elif ses is not None:
                    ultimo = _cajas_siluetas(img, ses)
                else:
                    ultimo = []
            except Exception:  # noqa: BLE001
                ultimo = []
        dets.append(ultimo)
        # dónde hay movimiento (para tutoriales / sin personas): centro de lo que cambió
        if prev is not None:
            dif = cv2.absdiff(g, prev).astype(np.float32)
            dif[dif < 12] = 0
            s = float(dif.sum())
            if s > aw * ah * 0.4:
                ys, xs = np.mgrid[0:ah, 0:aw]
                accion.append((float((dif * xs).sum() / s / aw), float((dif * ys).sum() / s / ah)))
            else:
                accion.append(accion[-1] if accion else (0.5, 0.5))
        else:
            accion.append((0.5, 0.5))
        grises.append(cv2.resize(g, (aw // 2, ah // 2), interpolation=cv2.INTER_AREA))
        prev = g
        if progreso and i and i % int(fps * 60) == 0:
            progreso(f"Siguiendo a las personas… {i / fps / 60:.0f} min")
    n = len(dets)
    personas = _juntar_pistas(dets)
    res_personas = []
    for p in personas:
        cajas = [None] * n
        for i, dd in p["visto"]:
            cajas[i] = dd
        # rellena los huecos con la última posición conocida (la persona no desaparece por un cuadro)
        ult = None
        for i in range(n):
            if cajas[i] is None:
                cajas[i] = ult
            else:
                ult = cajas[i]
        prim = next((c for c in cajas if c is not None), None)
        cajas = [c if c is not None else prim for c in cajas]
        # energía de "habla": cuánto se mueve la boca (cara) o la cabeza (silueta) entre muestras
        habla = [0.0] * n
        for i in range(1, n):
            c = cajas[i]
            if c is None:
                continue
            if c.get("cara"):
                x0, y0, x1, y1 = c["caja"]
                y0 = y0 + (y1 - y0) * 0.55                  # mitad de abajo de la cara: la boca
                y1 = min(1.0, y1 + (y1 - y0) * 0.15)
            else:
                x0, y0, x1, y1 = c.get("cabeza") or c["caja"]
            gh, gw = grises[i].shape
            a0, b0, a1, b1 = int(x0 * gw), int(y0 * gh), max(int(x0 * gw) + 2, int(x1 * gw)), max(int(y0 * gh) + 2, int(y1 * gh))
            r1 = grises[i][b0:b1, a0:a1].astype(np.int16)
            r0 = grises[i - 1][b0:b1, a0:a1].astype(np.int16)
            if r1.size and r1.shape == r0.shape:
                habla[i] = float(np.abs(r1 - r0).mean())
        res_personas.append({"x": float(p["x"]), "cajas": [c["caja"] if c else None for c in cajas],
                             "caras": [bool(c and c.get("cara")) for c in cajas], "habla": habla})
    res_personas.sort(key=lambda p: p["x"])
    res = {"metodo": metodo, "fps": fps, "n": n, "personas": res_personas, "accion": accion,
           "w": d["w"], "h": d["h"], "dur": d["dur"]}
    try:
        cache.write_text(json.dumps(res), encoding="utf-8")
    except OSError:
        pass
    return res


def _suavizar(xs, fuerza=0.82, zona_muerta=0.025):
    """Movimiento de cámara tranquilo: no se mueve por poquito y cuando se mueve, se mueve suave."""
    out, act = [], None
    for x in xs:
        if act is None:
            act = x
        elif abs(x - act) > zona_muerta:
            act = fuerza * act + (1 - fuerza) * x
        out.append(act)
    # y otra pasada al revés para que no vaya "tarde"
    back, act = [], None
    for x in reversed(out):
        act = x if act is None else 0.6 * act + 0.4 * x
        back.append(act)
    return list(reversed(back))


def plan_camara(an, W=1080, H=1920, modo="auto", min_toma=1.6):
    """
    -> (centros_x normalizados por muestra, centros_y, ancho_recorte_normalizado, descripcion)
    modo: "auto" (personas si hay, si no acción) | "persona" | "accion" | "centro"
    """
    n = an["n"]
    sw, sh = max(1, an["w"]), max(1, an["h"])
    ancho = min(1.0, (sh * W / H) / sw)                # qué fracción del ancho cabe en el vertical
    if n == 0 or ancho >= 0.999:
        return [0.5] * max(1, n), [0.5] * max(1, n), ancho, "sin cambio"
    personas = an["personas"]
    if modo == "centro":
        return [0.5] * n, [0.5] * n, ancho, "centrado"
    if modo == "accion" or (modo == "auto" and not personas):
        xs = _suavizar([a[0] for a in an["accion"]], 0.9, 0.04)
        return xs, [0.5] * n, ancho, "siguiendo la acción"
    centro = lambda c: (c[0] + c[2]) / 2                       # noqa: E731
    if len(personas) == 1:
        xs = [centro(c) if c else 0.5 for c in personas[0]["cajas"]]
        return _suavizar(xs), [0.5] * n, ancho, "siguiendo a la persona"
    # dos o más: quien habla (con histéresis y tomas mínimas)
    fps = an["fps"]
    k_ven = max(1, int(fps * 0.8))
    energia = []
    for p in personas:
        h = np.array(p["habla"], np.float32)
        energia.append(np.convolve(h, np.ones(k_ven) / k_ven, mode="same"))
    energia = np.stack(energia)                          # personas x muestras
    actual = int(np.argmax(energia[:, : max(1, int(fps * 2))].mean(axis=1)))
    elegido, desde, reto = [], 0, 0
    min_m = int(min_toma * fps)
    for i in range(n):
        otro = int(np.argmax(energia[:, i]))
        if otro != actual and energia[otro, i] > 1.35 * energia[actual, i] + 0.3 and i - desde >= min_m:
            reto += 1
            if reto >= max(2, int(fps * 0.6)):          # que gane un rato, no un cuadro
                actual, desde, reto = otro, i, 0
        else:
            reto = 0
        elegido.append(actual)
    xs, tomas = [], 0
    previo = None
    for i in range(n):
        p = personas[elegido[i]]
        c = p["cajas"][i]
        x = centro(c) if c else p["x"]
        # si los dos caben juntos en el recorte, mejor mostrar a los dos
        cs = [q["cajas"][i] for q in personas if q["cajas"][i]]
        if len(cs) >= 2:
            izq, der = min(q[0] for q in cs), max(q[2] for q in cs)
            if der - izq < ancho * 0.92:
                x = (izq + der) / 2
        xs.append(x)
        if previo is not None and elegido[i] != previo:
            tomas += 1
        previo = elegido[i]
    # suavizado SOLO dentro de cada toma (entre tomas: corte seco, como en los podcasts)
    out, ini = [], 0
    for i in range(1, n + 1):
        if i == n or elegido[i] != elegido[i - 1]:
            out += _suavizar(xs[ini:i])
            ini = i
    return out, [0.5] * n, ancho, f"siguiendo a quien habla ({len(personas)} personas, {tomas} cambios)"


def reencuadrar(ruta, destino, W=1080, H=1920, modo="auto", progreso=None, crf=19):
    """
    Pasa el video a vertical siguiendo a la persona / a quien habla / la acción. -> (ruta, descripcion)
    Si el video ya es vertical, lo devuelve igual.
    """
    cv2 = _cv2()
    d = info(ruta)
    if not d["w"] or d["w"] / max(1, d["h"]) <= W / H * 1.05:
        return str(ruta), "ya era vertical"
    an = analizar(ruta, progreso=progreso)
    xs, _ys, ancho, desc = plan_camara(an, W, H, modo)
    sw, sh = d["w"], d["h"]
    cw = int(round(ancho * sw / 2)) * 2
    ch = sh
    fps = d["fps"]
    if progreso:
        progreso(f"Armando el vertical ({desc})…")
    n_m = max(1, len(xs))
    t_m = np.arange(n_m) / an["fps"]
    dec = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(ruta), "-an", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-r", f"{fps:.3f}", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    Path(destino).parent.mkdir(parents=True, exist_ok=True)
    enc = subprocess.Popen([FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", f"{fps:.3f}", "-i", "-", "-i", str(ruta), "-map", "0:v", "-map", "1:a?",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(destino)],
                           stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    tam = sw * sh * 3
    k = 0
    try:
        while True:
            b = dec.stdout.read(tam)
            if len(b) < tam:
                break
            fr = np.frombuffer(b, np.uint8).reshape(sh, sw, 3)
            t = k / fps
            cx = float(np.interp(t, t_m, xs)) if n_m > 1 else xs[0]
            # entre tomas distintas de un podcast: corte seco (no se interpola un barrido)
            j = min(n_m - 1, int(t * an["fps"]))
            if j + 1 < n_m and abs(xs[j + 1] - xs[j]) > 0.12:
                cx = xs[j]
            x0 = int(round(cx * sw - cw / 2))
            x0 = max(0, min(sw - cw, x0))
            rec = fr[0:ch, x0:x0 + cw]
            enc.stdin.write(cv2.resize(rec, (W, H), interpolation=cv2.INTER_CUBIC if cw < W else cv2.INTER_AREA).tobytes())
            k += 1
    finally:
        try:
            enc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        enc.wait()
        dec.kill()
    if enc.returncode != 0 or not os.path.exists(destino):
        raise RuntimeError("no pude armar el vertical que sigue a la persona")
    return str(destino), desc


# ----------------------------------------------------------------------------
# Texto que sigue al personaje
# ----------------------------------------------------------------------------

def pista_persona(ruta, persona=0, progreso=None):
    """-> (tiempos, cajas) de una persona (0 = la de la izquierda) para pegarle un texto encima."""
    an = analizar(ruta, progreso=progreso)
    if not an["personas"]:
        return None
    p = an["personas"][min(persona, len(an["personas"]) - 1)]
    t = [i / an["fps"] for i in range(an["n"])]
    return t, p["cajas"]


def texto_que_sigue(ruta, destino, texto, inicio=0.0, fin=None, persona=0, color=(255, 255, 255), flecha=True,
                    progreso=None):
    """
    Un texto (nombre, etiqueta) que va pegado ENCIMA de la persona y se mueve con ella. -> ruta
    persona: 0 = la de la izquierda, 1 = la siguiente… (si solo hay una, es esa).
    """
    cv2 = _cv2()
    from PIL import Image, ImageDraw
    from tools import tipografias as F
    d = info(ruta)
    pista = pista_persona(ruta, persona, progreso)
    if not pista:
        raise RuntimeError("no encontré a ninguna persona en ese video para pegarle el texto")
    tiempos, cajas = pista
    sw, sh, fps = d["w"], d["h"], d["fps"]
    fin = d["dur"] if fin is None else float(fin)
    size = max(22, int(min(sw, sh) * 0.06))
    f = F._cargar_clave("anton", size)
    borde = max(2, size // 12)
    tw = int(f.getlength(texto)) + borde * 4 + 8
    th = int(size * 1.35) + borde * 4
    etiqueta = Image.new("RGBA", (tw, th + (int(size * 0.7) if flecha else 0)), (0, 0, 0, 0))
    dr = ImageDraw.Draw(etiqueta)
    dr.text((borde * 2 + 4, borde), texto, font=f, fill=tuple(color) + (255,), stroke_width=borde,
            stroke_fill=(0, 0, 0, 255))
    if flecha:                                           # triangulito que apunta a la persona
        cx, y0 = tw // 2, th
        dr.polygon([(cx - size // 3, y0), (cx + size // 3, y0), (cx, y0 + int(size * 0.6))],
                   fill=tuple(color) + (255,), outline=(0, 0, 0, 255))
    et = np.asarray(etiqueta).astype(np.float32)
    alfa = et[:, :, 3:4] / 255.0
    rgb = et[:, :, :3]
    eh, ew = et.shape[:2]
    xs = [((c[0] + c[2]) / 2 if c else None) for c in cajas]
    ys = [(c[1] if c else None) for c in cajas]
    validos = [i for i, x in enumerate(xs) if x is not None]
    if not validos:
        raise RuntimeError("no pude seguir a la persona")
    tv = np.array([tiempos[i] for i in validos])
    xs_s = _suavizar([xs[i] for i in validos], 0.7, 0.01)
    ys_s = _suavizar([ys[i] for i in validos], 0.7, 0.01)
    dec = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(ruta), "-an", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-r", f"{fps:.3f}", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    enc = subprocess.Popen([FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{sw}x{sh}",
                            "-r", f"{fps:.3f}", "-i", "-", "-i", str(ruta), "-map", "0:v", "-map", "1:a?",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
                            "-c:a", "copy", "-shortest", "-movflags", "+faststart", str(destino)],
                           stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    tam = sw * sh * 3
    k = 0
    try:
        while True:
            b = dec.stdout.read(tam)
            if len(b) < tam:
                break
            t = k / fps
            fr = np.frombuffer(b, np.uint8).reshape(sh, sw, 3)
            if inicio <= t <= fin:
                fr = fr.copy()
                cx = float(np.interp(t, tv, xs_s)) * sw
                cy = float(np.interp(t, tv, ys_s)) * sh
                x0 = int(cx - ew / 2)
                y0 = int(cy - eh - sh * 0.01)
                x0, y0 = max(0, min(sw - ew, x0)), max(0, min(sh - eh, y0))
                zona = fr[y0:y0 + eh, x0:x0 + ew].astype(np.float32)
                hh, ww = zona.shape[:2]
                a = alfa[:hh, :ww]
                fr[y0:y0 + hh, x0:x0 + ww] = (zona * (1 - a) + rgb[:hh, :ww] * a).astype(np.uint8)
            enc.stdin.write(fr.tobytes())
            k += 1
    finally:
        try:
            enc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        enc.wait()
        dec.kill()
    if enc.returncode != 0:
        raise RuntimeError("no pude poner el texto que sigue a la persona")
    return str(destino)
