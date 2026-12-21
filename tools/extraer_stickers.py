"""
EXTRAER STICKERS DE TUS VIDEOS: Luna mira el video, busca los mejores cuadros del personaje (nítidos, completos y
distintos entre sí), les quita el fondo con IA y los guarda con borde blanco de sticker en tu carpeta `gifs/`,
de donde los usa en tus edits. También puede sacar stickers ANIMADOS (WebP con transparencia de ~2 s).

    python -m tools.extraer_stickers                         # todos los videos de tu carpeta videos/
    python -m tools.extraer_stickers "C:\\mis videos\\ippo.mp4" --cuantos 12 --animados 3
    python -m tools.extraer_stickers videos --estilo anime    # anime | personas | general | auto

Desde el chat de Luna:  «extrae los stickers de mis videos»  /  «sácale stickers a este video».

Qué hace por cada video:
  1. Mira ~2 cuadros por segundo (en miniatura) y se queda con los más nítidos de cada escena.
  2. Les quita el fondo (rápido) y se queda con los que muestran un personaje claro: ni diminuto, ni pegado
     a todo el cuadro, ni cortado por los bordes.
  3. Descarta los repetidos (el mismo personaje en el mismo plano).
  4. A los mejores les quita el fondo con el modelo bueno, limpia los bordes, recorta, y les pone el borde blanco.
"""
import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

RAIZ = Path(__file__).resolve().parent.parent
HOJAS = RAIZ / "stickers_hojas"
EXT_VIDEO = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv", ".wmv", ".ts")

MODELOS = {"anime": "isnet-anime", "personas": "u2net_human_seg", "general": "isnet-general-use", "rapido": "u2net"}
LADO_ESTATICO = 768          # lado mayor del sticker guardado
LADO_ANIMADO = 420
MUESTRA_W, MUESTRA_H = 256, 144

_SESIONES = {}


def _sesion(modelo):
    if modelo not in _SESIONES:
        from rembg import new_session
        _SESIONES[modelo] = new_session(modelo)
    return _SESIONES[modelo]


def disponible():
    """(ok, motivo). Hace falta rembg y opencv."""
    try:
        import cv2  # noqa: F401
        import rembg  # noqa: F401
        return True, ""
    except ImportError as e:
        return False, ('Para extraer stickers instala: pip install "rembg[cpu]" opencv-python  '
                       f"(falta {e.name})")


def _cv2():
    import cv2
    return cv2


# ----------------------------------------------------------------------------
# Leer el video
# ----------------------------------------------------------------------------

def _duracion(ruta) -> float:
    import re
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr.decode(errors="ignore"))
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def _muestrear(ruta, dur, fps_max=2.0, max_n=900):
    """Cuadros en miniatura repartidos por TODO el video. -> (array n×H×W×3, fps)"""
    fps = min(fps_max, max_n / max(dur, 1.0))
    p = subprocess.run([FFMPEG, "-v", "error", "-i", str(ruta), "-an", "-vf",
                        f"fps={fps:.5f},scale={MUESTRA_W}:{MUESTRA_H}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, timeout=3600)
    tam = MUESTRA_W * MUESTRA_H * 3
    n = len(p.stdout) // tam
    if n < 2:
        return np.zeros((0, MUESTRA_H, MUESTRA_W, 3), np.uint8), fps
    return np.frombuffer(p.stdout[: n * tam], np.uint8).reshape(n, MUESTRA_H, MUESTRA_W, 3), fps


def _cuadro(ruta, t, lado=1080):
    """Un cuadro del video, a buena calidad (lado mayor `lado`)."""
    p = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(ruta), "-frames:v", "1",
                        "-vf", f"scale='if(gt(iw,ih),min({lado},iw),-2)':'if(gt(iw,ih),-2,min({lado},ih))'",
                        "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=120)
    if not p.stdout:
        return None
    import io
    return Image.open(io.BytesIO(p.stdout)).convert("RGB")


def _cuadros_ventana(ruta, t0, dur, fps=12, lado=LADO_ANIMADO):
    import io
    p = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{max(0.0, t0):.3f}", "-t", f"{dur:.3f}", "-i", str(ruta),
                        "-an", "-vf", f"fps={fps},scale='if(gt(iw,ih),min({lado},iw),-2)':'if(gt(iw,ih),-2,min({lado},ih))'",
                        "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=300)
    datos, out, pos = p.stdout, [], 0
    firma = b"\x89PNG\r\n\x1a\n"
    idx = [i for i in range(len(datos)) if datos.startswith(firma, i)] if datos else []
    for a, b in zip(idx, idx[1:] + [len(datos)]):
        try:
            out.append(Image.open(io.BytesIO(datos[a:b])).convert("RGB"))
        except Exception:  # noqa: BLE001
            pass
    del pos
    return out


# ----------------------------------------------------------------------------
# Máscaras
# ----------------------------------------------------------------------------

def _mascara_cruda(img, modelo):
    from rembg import remove
    m = remove(img.convert("RGB"), session=_sesion(modelo), only_mask=True)
    return np.asarray(m.convert("L"), np.uint8)


def _limpiar(a, conservar=0.12):
    """Deja el personaje principal (y sus partes grandes: espada, capa…), sin motas ni agujeros chicos."""
    cv2 = _cv2()
    _r, b = cv2.threshold(a, 127, 255, cv2.THRESH_BINARY)
    n, lab, st, _c = cv2.connectedComponentsWithStats(b, connectivity=8)
    if n <= 1:
        return None, None
    areas = st[1:, cv2.CC_STAT_AREA]
    grande = int(areas.max())
    ok = np.zeros_like(b)
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] >= grande * conservar:
            ok[lab == i] = 255
    # agujeros chicos adentro (menos del 1% de la figura) se rellenan
    inv = cv2.bitwise_not(ok)
    n2, lab2, st2, _c2 = cv2.connectedComponentsWithStats(inv, connectivity=4)
    h, w = ok.shape
    for i in range(1, n2):
        x, y, ww, hh, ar = st2[i]
        toca = x == 0 or y == 0 or x + ww >= w or y + hh >= h
        if not toca and ar < ok.sum() / 255 * 0.03:
            ok[lab2 == i] = 255
    # principal = el componente más grande (para medir su caja y si toca los bordes)
    n3, lab3, st3, _c3 = cv2.connectedComponentsWithStats(ok, connectivity=8)
    k = 1 + int(np.argmax(st3[1:, cv2.CC_STAT_AREA]))
    x, y, ww, hh, ar = st3[k]
    return ok, {"caja": (int(x), int(y), int(x + ww), int(y + hh)), "area": int(ok.sum() // 255), "h": h, "w": w}


def _medir(info):
    """(cobertura, bordes_tocados) de una máscara limpia."""
    x0, y0, x1, y1 = info["caja"]
    w, h = info["w"], info["h"]
    cob = info["area"] / float(w * h)
    mx, my = max(2, int(w * 0.012)), max(2, int(h * 0.012))
    toca = int(x0 <= mx) + int(x1 >= w - mx) + int(y0 <= my) + int(y1 >= h - my)
    return cob, toca


def _puntaje(cob, toca, nitidez, caja=None, negro=0.0):
    """0..1: qué tan buen sticker sería (tamaño razonable, completo, nítido, forma compacta, sin manchas negras)."""
    if cob < 0.04 or cob > 0.75:
        return 0.0
    ideal = 1.0 - min(1.0, abs(cob - 0.28) / 0.40)
    p = ideal * (0.55 + 0.45 * nitidez) * (1.0, 0.85, 0.6, 0.3, 0.15)[min(4, toca)]   # cortado por el borde = feo
    if caja is not None:
        w, h = max(1, caja[2] - caja[0]), max(1, caja[3] - caja[1])
        asp = w / h
        if asp > 2.2 or asp < 0.28:                            # franjas largas (cuerdas, rayas): no son un personaje
            p *= 0.4
    if negro > 0.30:                                           # grandes manchas negras = fondo mal quitado
        p *= 0.4
    return p


def _negro(img_rgb, ok):
    """Qué parte del recorte es casi negra (el fondo oscuro que se coló)."""
    g = np.asarray(img_rgb.convert("L").resize((ok.shape[1], ok.shape[0])), np.uint8)
    dentro = ok > 127
    return float((g[dentro] < 24).mean()) if dentro.any() else 0.0


def cv2_resize(m, ancho=320):
    cv2 = _cv2()
    h, w = m.shape
    return cv2.resize(m, (ancho, max(2, int(ancho * h / w))), interpolation=cv2.INTER_NEAREST)


def _iou(a, b):
    """Qué tanto coinciden dos máscaras (0..1): si dos modelos opinan distinto, el recorte no es de fiar."""
    cv2 = _cv2()
    b = cv2.resize(b, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_NEAREST)
    x, y = a > 127, b > 127
    u = (x | y).sum()
    return float((x & y).sum() / u) if u else 0.0


def _huella(img_rgb, mascara):
    """Huella chica de lo que se ve DENTRO del personaje (para no repetir el mismo plano)."""
    cv2 = _cv2()
    g = cv2.cvtColor(np.asarray(img_rgb), cv2.COLOR_RGB2GRAY)
    ys, xs = np.where(mascara > 127)
    if len(xs) < 10:
        return None
    rec = g[ys.min(): ys.max() + 1, xs.min(): xs.max() + 1]
    rec = cv2.resize(rec, (9, 8), interpolation=cv2.INTER_AREA)
    return (rec[:, 1:] > rec[:, :-1]).flatten()


# ----------------------------------------------------------------------------
# Convertir en sticker
# ----------------------------------------------------------------------------

def _afinar_alfa(alfa_bin, suave=1.1):
    """Borde limpio: se achica 1 px (quita el halo del fondo) y se suaviza."""
    cv2 = _cv2()
    er = cv2.erode(alfa_bin, np.ones((3, 3), np.uint8), iterations=1)
    a = cv2.GaussianBlur(er, (0, 0), suave)
    a = np.clip((a.astype(np.float32) - 40) / 175 * 255, 0, 255).astype(np.uint8)
    return a


def _sticker(img_rgb, alfa, caja=None, borde=True, lado=LADO_ESTATICO, pad=0.05):
    """RGB + alfa -> sticker RGBA recortado (con borde blanco y sombra suave)."""
    w, h = img_rgb.size
    if caja is None:
        ys, xs = np.where(alfa > 20)
        if len(xs) == 0:
            return None
        caja = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    x0, y0, x1, y1 = caja
    ancho_caja, alto_caja = x1 - x0, y1 - y0
    m = int(max(ancho_caja, alto_caja) * pad) + (int(max(ancho_caja, alto_caja) * 0.035) + 3 if borde else 0)
    x0, y0, x1, y1 = x0 - m, y0 - m, x1 + m, y1 + m
    rgba = Image.merge("RGBA", (*img_rgb.split(), Image.fromarray(alfa, "L")))
    lienzo = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
    lienzo.paste(rgba, (-x0, -y0))
    if borde:
        r = max(3, int(max(ancho_caja, alto_caja) * 0.028))
        a = lienzo.getchannel("A")
        grueso = a.filter(ImageFilter.MaxFilter(2 * (r // 2) + 1)).filter(ImageFilter.GaussianBlur(1.0))
        grueso = grueso.point(lambda v: 255 if v > 110 else int(v * 2.3))
        blanco = Image.new("RGBA", lienzo.size, (255, 255, 255, 0))
        blanco.putalpha(grueso)
        sombra = Image.new("RGBA", lienzo.size, (0, 0, 0, 0))
        sombra.putalpha(grueso.filter(ImageFilter.GaussianBlur(max(2, r * 0.8))).point(lambda v: int(v * 0.35)))
        sombra = ImageChops.offset(sombra, 0, max(1, r // 3))
        base = Image.new("RGBA", lienzo.size, (0, 0, 0, 0))
        base.alpha_composite(sombra)
        base.alpha_composite(blanco)
        base.alpha_composite(lienzo)
        lienzo = base
    k = min(1.0, lado / max(lienzo.size))
    if k < 1.0:
        lienzo = lienzo.resize((max(2, int(lienzo.width * k)), max(2, int(lienzo.height * k))), Image.LANCZOS)
    return lienzo


def _guardar_png(st, destino):
    st.save(destino, optimize=True)
    return str(destino)


# ----------------------------------------------------------------------------
# Elegir los mejores cuadros
# ----------------------------------------------------------------------------

def _candidatos(cuadros, fps, quiere):
    """
    Un candidato por bloque de tiempo (el cuadro más nítido que no esté pegado a un corte ni sea negro/título),
    repartidos por TODO el video. -> [(indice, t, nitidez 0..1, bloque)]
    """
    cv2 = _cv2()
    n = len(cuadros)
    gris = [cv2.cvtColor(c, cv2.COLOR_RGB2GRAY) for c in cuadros]
    nit = np.array([cv2.Laplacian(g, cv2.CV_32F).var() for g in gris], np.float32)
    dif = np.zeros(n, np.float32)
    for i in range(1, n):
        dif[i] = float(np.abs(gris[i].astype(np.int16) - gris[i - 1].astype(np.int16)).mean())
    mala = np.zeros(n, bool)
    for i in range(n):
        oscuro = float((gris[i] < 30).mean())
        if oscuro > 0.55 or gris[i].std() < 14:               # negro, títulos sobre negro, cuadros lisos
            mala[i] = True
        if dif[i] > 20 or (i + 1 < n and dif[i + 1] > 20):    # pegado a un corte (transición)
            mala[i] = True
    nit_n = np.clip(nit / (np.percentile(nit, 90) + 1e-6), 0, 1)
    max_cand = int(min(200, max(40, quiere * 10)))
    por_bloque = max(1.5, (n / fps) / max_cand)                # segundos por bloque
    paso = max(2, int(round(por_bloque * fps)))
    out = []
    for b0 in range(0, n, paso):
        idx = [i for i in range(b0, min(n, b0 + paso)) if not mala[i]]
        if idx:
            i = max(idx, key=lambda j: nit_n[j])
            out.append((int(i), i / fps, float(nit_n[i]), b0 // paso))
    return out


def _elegir(ruta, cuadros, fps, cuantos, modelo_rapido, progreso=None):
    """-> [(t, puntaje, huella)] los mejores y distintos entre sí."""
    cands = _candidatos(cuadros, fps, cuantos)
    pun = []
    if progreso:
        progreso(f"Buscando personajes en {len(cands)} cuadros…")
    for k, (i, t, nit, esc) in enumerate(cands):
        if progreso and k % 6 == 0:
            progreso(f"Buscando personajes… {int(100 * k / max(1, len(cands)))}%")
        c = Image.fromarray(cuadros[i])
        try:
            a = _mascara_cruda(c.resize((320, int(320 * c.height / c.width))), modelo_rapido)
        except Exception:  # noqa: BLE001
            continue
        ok, info = _limpiar(a)
        if ok is None:
            continue
        cob, toca = _medir(info)
        chico = c.resize((320, int(320 * c.height / c.width)))
        p = _puntaje(cob, toca, nit, info["caja"], _negro(chico, ok))
        if p <= 0.12:
            continue
        pun.append((p, t, _huella(chico, ok), ok))
    pun.sort(key=lambda x: -x[0])
    elegidos = []
    for p, t, h, ok in pun:
        if h is None:
            continue
        if any(abs(t - t2) < 1.5 for _p, t2, _h, _m in elegidos):
            continue
        if any(int((h != h2).sum()) <= 10 for _p, _t, h2, _m in elegidos):          # el mismo plano ya está
            continue
        elegidos.append((p, t, h, ok))
        if len(elegidos) >= cuantos:
            break
    return elegidos


# ----------------------------------------------------------------------------
# API
# ----------------------------------------------------------------------------

def _nombre_base(ruta):
    import re
    base = re.sub(r"[^\w-]+", "_", Path(ruta).stem).strip("_")[:28] or "video"
    h = hashlib.sha1(str(Path(ruta).resolve()).encode()).hexdigest()[:4]
    return f"{base}_{h}"


def _modelo_de(estilo):
    estilo = (estilo or "auto").lower()
    if estilo in MODELOS:
        return MODELOS[estilo]
    return os.getenv("LUNA_MODELO_STICKERS", MODELOS["anime"])


def extraer(ruta, salida=None, cuantos=10, animados=0, estilo="auto", borde=True, calidad="alta", progreso=None):
    """
    Saca stickers de UN video. -> {"estaticos": [rutas], "animados": [rutas], "avisos": [str], "carpeta": str}
    estilo: anime | personas | general | auto (anime).   calidad: alta (modelo bueno) | rapida (más veloz).
    """
    ok, motivo = disponible()
    res = {"estaticos": [], "animados": [], "avisos": [], "carpeta": ""}
    if not ok:
        res["avisos"].append(motivo)
        return res
    from tools import biblioteca as BIB
    carpeta = Path(salida) if salida else BIB.CARPETA_GIFS
    carpeta.mkdir(parents=True, exist_ok=True)
    res["carpeta"] = str(carpeta)
    avisar = progreso or (lambda m: None)
    base = _nombre_base(ruta)
    modelo = _modelo_de(estilo)
    modelo_final = MODELOS["rapido"] if calidad == "rapida" else modelo
    dur = _duracion(ruta)
    if dur < 1:
        res["avisos"].append(f"No pude leer {Path(ruta).name}.")
        return res
    avisar(f"Mirando «{Path(ruta).name}» ({dur / 60:.1f} min)…")
    cuadros, fps = _muestrear(ruta, dur)
    if len(cuadros) < 4:
        res["avisos"].append(f"{Path(ruta).name}: no pude sacar cuadros.")
        return res
    quiere = max(cuantos, animados)
    # se piden de más: algunos se descartan al recortar con el modelo bueno
    elegidos = _elegir(ruta, cuadros, fps, int(quiere * 2.2) + 4, MODELOS["rapido"], avisar)
    if not elegidos:
        res["avisos"].append(f"{Path(ruta).name}: no encontré un personaje claro (¿es solo paisaje o menús?).")
        return res
    # --- estáticos
    malos, n_ok = 0, 0
    for p, t, _h, m_rapida in elegidos:
        if n_ok >= cuantos:
            break
        avisar(f"Recortando sticker {n_ok + 1} de {cuantos} ({modelo_final})…")
        img = _cuadro(ruta, t)
        if img is None:
            continue
        try:
            ok_m, info = _limpiar(_mascara_cruda(img, modelo_final))
        except Exception as e:  # noqa: BLE001
            res["avisos"].append(f"No pude recortar un cuadro ({e.__class__.__name__}).")
            continue
        if ok_m is None:
            malos += 1
            continue
        cob, toca = _medir(info)
        if cob < 0.03 or cob > 0.80 or (modelo_final != MODELOS["rapido"] and _iou(ok_m, m_rapida) < 0.55) \
                or _puntaje(cob, toca, 1.0, info["caja"], _negro(img, cv2_resize(ok_m))) < 0.2:
            malos += 1                                          # los dos modelos no coinciden o salió feo
            continue
        st = _sticker(img, _afinar_alfa(ok_m), info["caja"], borde)
        if st is None:
            continue
        n_ok += 1
        res["estaticos"].append(_guardar_png(st, carpeta / f"{base}_{n_ok:02d}.png"))
    if malos:
        res["avisos"].append(f"{Path(ruta).name}: descarté {malos} recortes que no quedaron limpios.")
    # --- animados
    n_an = 0
    for p, t, _h, _m in elegidos:
        if n_an >= animados:
            break
        avisar(f"Sticker animado {n_an + 1} de {animados}…")
        ruta_a = _animado(ruta, t, carpeta / f"{base}_anim{n_an + 1:02d}.webp", MODELOS["rapido"], borde, avisar)
        if ruta_a:
            n_an += 1
            res["animados"].append(ruta_a)
    if res["estaticos"] or res["animados"]:
        try:                       # la hoja para VER los stickers va aparte (en gifs/ Luna la usaría como sticker)
            HOJAS.mkdir(parents=True, exist_ok=True)
            res["hoja"] = _hoja(res["estaticos"] + res["animados"], HOJAS / f"hoja_{base}.png")
        except Exception:  # noqa: BLE001
            pass
    return res


def _animado(ruta, t, destino, modelo, borde, avisar, fps=12, dur=2.0):
    """Sticker animado: ~2 s alrededor del cuadro elegido. None si el personaje no se sostiene."""
    cv2 = _cv2()
    cuadros = _cuadros_ventana(ruta, max(0.0, t - 0.4), dur, fps)
    if len(cuadros) < 10:
        return None
    # cortar en el primer cambio de plano
    gris = [cv2.cvtColor(np.asarray(c.resize((96, 54))), cv2.COLOR_RGB2GRAY).astype(np.int16) for c in cuadros]
    fin = len(cuadros)
    for i in range(1, len(gris)):
        if float(np.abs(gris[i] - gris[i - 1]).mean()) > 28:
            fin = i
            break
    cuadros = cuadros[:fin]
    if len(cuadros) < 10:
        return None
    alfas, cajas = [], []
    for c in cuadros:
        try:
            ok_m, info = _limpiar(_mascara_cruda(c, modelo))
        except Exception:  # noqa: BLE001
            return None
        if ok_m is None:
            return None
        cob, _toca = _medir(info)
        if cob < 0.03 or cob > 0.85:
            return None
        alfas.append(_afinar_alfa(ok_m))
        cajas.append(info["caja"])
    cx = np.array([(a + c) / 2 for a, _b, c, _d in cajas])
    if float(np.ptp(cx)) > cuadros[0].width * 0.45:          # el personaje salta de lugar: no es el mismo plano
        return None
    caja = (min(c[0] for c in cajas), min(c[1] for c in cajas), max(c[2] for c in cajas), max(c[3] for c in cajas))
    frames = []
    for c, a in zip(cuadros, alfas):
        st = _sticker(c, a, caja, borde, LADO_ANIMADO)
        if st is None:
            return None
        frames.append(st)
    # todos del mismo tamaño
    w, h = frames[0].size
    frames = [f if f.size == (w, h) else f.resize((w, h), Image.LANCZOS) for f in frames]
    frames[0].save(destino, save_all=True, append_images=frames[1:], duration=int(1000 / fps), loop=0,
                   lossless=False, quality=88, method=4, exact=True)
    return str(destino)


def _hoja(rutas, destino, col=6, lado=200):
    """Hoja de contacto: los stickers sobre un fondo de cuadros (para ver bien la transparencia)."""
    n = len(rutas)
    filas = (n + col - 1) // col
    hoja = Image.new("RGB", (col * lado, filas * lado), (40, 42, 54))
    d = ImageDraw.Draw(hoja)
    for y in range(0, hoja.height, 20):
        for x in range(0, hoja.width, 20):
            if (x // 20 + y // 20) % 2:
                d.rectangle((x, y, x + 19, y + 19), fill=(54, 56, 70))
    for i, r in enumerate(rutas):
        im = Image.open(r).convert("RGBA")
        im.thumbnail((lado - 16, lado - 16))
        hoja.paste(im, ((i % col) * lado + (lado - im.width) // 2, (i // col) * lado + (lado - im.height) // 2), im)
    hoja.save(destino)
    return str(destino)


def videos_de(origen):
    """Una carpeta o un video -> lista de videos."""
    p = Path(origen)
    if p.is_file():
        return [str(p)]
    if p.is_dir():
        return sorted(str(f) for f in p.rglob("*") if f.suffix.lower() in EXT_VIDEO and not f.name.startswith("."))
    return []


def extraer_varios(videos, salida=None, cuantos=10, animados=0, estilo="auto", borde=True, calidad="alta",
                   progreso=None):
    """Varios videos seguidos. -> {"por_video": {nombre: res}, "total_estaticos", "total_animados", "avisos", "carpeta"}"""
    total = {"por_video": {}, "total_estaticos": 0, "total_animados": 0, "avisos": [], "carpeta": ""}
    for k, v in enumerate(videos, 1):
        def prog(m, k=k):
            if progreso:
                progreso(f"[{k}/{len(videos)}] {m}")
        try:
            r = extraer(v, salida, cuantos, animados, estilo, borde, calidad, prog)
        except Exception as e:  # noqa: BLE001
            r = {"estaticos": [], "animados": [], "avisos": [f"{Path(v).name}: falló ({e.__class__.__name__}: {str(e)[:100]})"],
                 "carpeta": ""}
        total["por_video"][Path(v).name] = r
        total["total_estaticos"] += len(r["estaticos"])
        total["total_animados"] += len(r["animados"])
        total["avisos"] += r["avisos"]
        total["carpeta"] = total["carpeta"] or r.get("carpeta", "")
    return total


# ----------------------------------------------------------------------------
# STICKERS PEGADOS ENCIMA del video (memes, emojis, caras…): se detectan porque se quedan QUIETOS mientras
# el video de fondo se mueve. Salen con su tiempo, para que sepas dónde está cada uno.
# ----------------------------------------------------------------------------

COB_MIN = 0.58      # cuánto del contorno tiene que ser borde fijo para llamarlo marco de sticker
HUECO = 4           # cuadros seguidos que se pueden perder sin cortar el sticker


def _info_video(ruta):
    import re
    info = subprocess.run([FFMPEG, "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60).stderr.decode(errors="ignore")
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", info)
    w0, h0 = (int(m[1]), int(m[2])) if m else (540, 960)
    return w0, h0


def _flujo_gris(ruta, fps=10, ancho=270):
    """Los cuadros en gris, de uno en uno (así un video de 30 min no llena la memoria). -> (generador, (W0,H0), (w,h))"""
    w0, h0 = _info_video(ruta)
    alto = max(2, int(round(ancho * h0 / w0 / 2)) * 2)
    p = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(ruta), "-an", "-vf", f"fps={fps},scale={ancho}:{alto}",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    tam = ancho * alto

    def gen():
        try:
            while True:
                b = p.stdout.read(tam)
                if len(b) < tam:
                    break
                yield np.frombuffer(b, np.uint8).reshape(alto, ancho)
        finally:
            try:
                p.stdout.close()
                p.kill()
            except Exception:  # noqa: BLE001
                pass
    return gen(), (w0, h0), (ancho, alto)


def _leer_gris(ruta, fps=10, ancho=270):
    g, (w0, h0), _ = _flujo_gris(ruta, fps, ancho)
    cuadros = list(g)
    return (np.stack(cuadros) if cuadros else np.zeros((0, 2, 2), np.uint8)), (w0, h0)


def _rect_quieto(rango, tope=10.0):
    """El rectángulo quieto más grande. rango = cuánto cambió cada pixel en una ventana de ~0.4 s."""
    cv2 = _cv2()
    crudo = (rango < tope).astype(np.uint8) * 255
    quieto = cv2.morphologyEx(crudo, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    quieto = cv2.morphologyEx(quieto, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    h, w = rango.shape
    if quieto.mean() / 255.0 > 0.5:                 # casi todo quieto: video congelado, no hay sticker que detectar
        return None
    n, _lab, st, _c = cv2.connectedComponentsWithStats(quieto, connectivity=8)
    mejor = None
    for i in range(1, n):
        x, y, ww, hh, ar = st[i]
        if ar < 0.012 * w * h or ar > 0.45 * w * h:
            continue
        if ar / float(ww * hh) < 0.72 or not 0.35 < ww / float(hh) < 2.8:     # tiene que ser casi un rectángulo
            continue
        if float((crudo[y: y + hh, x: x + ww] > 0).mean()) < 0.85:           # un letrero solo tiene trazos quietos
            continue
        if mejor is None or ar > mejor[4]:
            mejor = (int(x), int(y), int(x + ww), int(y + hh), int(ar))
    return mejor[:4] if mejor else None


def _borde_cuadro(f):
    """Bordes verticales y horizontales de un cuadro gris (ensanchados 1 px: el video tiembla un poco)."""
    cv2 = _cv2()
    b = cv2.GaussianBlur(f, (3, 3), 0)
    gx = np.clip(np.abs(cv2.Sobel(b, cv2.CV_16S, 1, 0, ksize=3)), 0, 255).astype(np.uint8)
    gy = np.clip(np.abs(cv2.Sobel(b, cv2.CV_16S, 0, 1, ksize=3)), 0, 255).astype(np.uint8)
    return cv2.dilate(gx, np.ones((1, 3), np.uint8)), cv2.dilate(gy, np.ones((3, 1), np.uint8))


def _rect_bordes(px, py, lado_min, lado_max, paso=8, minimo=None):
    """
    El rectángulo cuyo contorno es un borde CONTINUO que no se movió en toda la ventana (el marco de un sticker).
    px/py = mapas binarios de borde vertical/horizontal que duraron toda la ventana. -> (cobertura 0..1, caja)
    Con `minimo`: -> lista [(cobertura, caja)] del mejor rectángulo de cada tamaño que pasa ese mínimo.
    """
    todos = []
    cv2 = _cv2()
    ix = cv2.integral(px.astype(np.float32)).astype(np.float32)
    iy = cv2.integral(py.astype(np.float32)).astype(np.float32)
    H, W = px.shape
    mejor = (0.0, None)
    for ww in range(lado_min, min(lado_max, W - 2) + 1, paso):
        t = (iy[1:H + 1, ww:W + 1] - iy[1:H + 1, 0:W + 1 - ww] - iy[0:H, ww:W + 1] + iy[0:H, 0:W + 1 - ww]) / ww
        for hh in range(lado_min, min(lado_max, H - 2) + 1, paso):
            top = t[:H - hh + 1, :]
            bot = t[hh - 1:, :][: top.shape[0]]
            hs = np.minimum(top, bot)
            if hs.size == 0 or hs.max() < (minimo if minimo is not None else mejor[0] + 1e-9):
                continue
            vs = (ix[hh:H + 1, 1:W + 1] - ix[0:H - hh + 1, 1:W + 1] - ix[hh:H + 1, 0:W] + ix[0:H - hh + 1, 0:W]) / hh
            izq = vs[:, : W - ww + 1]
            der = vs[:, ww - 1: ww - 1 + W - ww + 1]
            sc = np.minimum(hs, np.minimum(izq, der))
            k = np.unravel_index(int(np.argmax(sc)), sc.shape)
            caja = (int(k[1]), int(k[0]), int(k[1] + ww), int(k[0] + hh))
            if minimo is not None and sc[k] >= minimo:
                todos.append((float(sc[k]), caja))
            if sc[k] > mejor[0]:
                mejor = (float(sc[k]), caja)
    return todos if minimo is not None else mejor


def _marco_aislado(px, py, rango, caja, cob):
    """¿Es de verdad un cuadrito pegado? Alrededor el video se MUEVE y no hay otras líneas fijas paralelas
    (en una escena quieta de anime todo tiene bordes fijos y saldrían rectángulos falsos)."""
    H, W = px.shape
    x0, y0, x1, y1 = caja
    d = max(4, int(W * 0.025))
    X0, Y0, X1, Y1 = max(0, x0 - d), max(0, y0 - d), min(W, x1 + d), min(H, y1 + d)
    anillo = np.zeros((H, W), bool)
    anillo[Y0:Y1, X0:X1] = True
    anillo[max(0, y0 - 2):y1 + 2, max(0, x0 - 2):x1 + 2] = False
    if anillo.sum() < 20 or float((rango[anillo] > 12).mean()) < 0.2:      # alrededor no se mueve nada
        return False
    lados = []
    if y0 - d >= 0:
        lados.append(py[y0 - d, x0:x1].mean())
    if y1 - 1 + d < H:
        lados.append(py[y1 - 1 + d, x0:x1].mean())
    if x0 - d >= 0:
        lados.append(px[y0:y1, x0 - d].mean())
    if x1 - 1 + d < W:
        lados.append(px[y0:y1, x1 - 1 + d].mean())
    return not lados or float(np.mean(lados)) < 0.5 * cob


def _salta(mini, c0, c1, caja, ven):
    """¿Al empezar o al terminar, la caja cambia de golpe mucho más que el resto del cuadro?"""
    x0, y0, x1, y1 = caja
    n = len(mini)
    dentro = np.zeros(mini[0].shape, bool)
    dentro[y0:y1, x0:x1] = True
    if dentro.all() or not dentro.any():
        return True
    for a, b in ((c0 - ven - 2, c0 + ven), (c1 - ven, c1 + ven + 2)):
        if a < 0 or b >= n:
            continue
        d = np.abs(mini[b].astype(np.int16) - mini[a].astype(np.int16))
        adentro, afuera = float(d[dentro].mean()), float(d[~dentro].mean())
        if adentro > 12 and adentro > 1.6 * afuera + 2:
            return True
    return False


def _iou_caja(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u else 0.0


def _pistas(cajas, minimo, hueco_max=3, iou=0.5):
    """Une cuadros seguidos con la misma caja. cajas = [caja|None por cuadro] -> [{"cuadros","caja"}]"""
    res, act, hueco = [], None, 0
    for i, c in enumerate(cajas):
        if c is not None and act is not None and _iou_caja(c, act["caja"]) > iou:
            act["cuadros"].append(i)
            act["cajas"].append(c)
            act["caja"] = tuple(int(np.median([x[k] for x in act["cajas"]])) for k in range(4))
            hueco = 0
        elif act is not None and c is None and hueco < hueco_max:
            hueco += 1
        else:
            if act is not None:
                res.append(act)
            act = {"cuadros": [i], "cajas": [c], "caja": c} if c is not None else None
            hueco = 0
    if act is not None:
        res.append(act)
    return [p for p in res if len(p["cuadros"]) >= minimo]


def detectar_overlays(ruta, fps=None, progreso=None):
    """
    Busca los stickers/memes pegados encima del video. -> [{"inicio", "fin", "caja" (píxeles del video), "como"}]
    Dos pistas a la vez (se juntan):
      · MARCO: el contorno del rectángulo es un borde continuo que NO se mueve mientras el fondo sí (sirve aunque
        el sticker sea animado, blanco sobre claro o tenga el fondo casi quieto).
      · QUIETO: un rectángulo cuyos pixeles no cambian (sirve cuando el borde casi no se nota).
    Un sticker nuevo en el mismo lugar cuenta como otro (se separan por el cambio de imagen).
    """
    cv2 = _cv2()
    from collections import deque
    if progreso:
        progreso("Buscando los stickers pegados en el video…")
    dur = _duracion(ruta)
    if fps is None:
        fps = 10 if dur <= 180 else 5                    # videos largos: menos cuadros por segundo
    ven = 2 if fps >= 8 else 1                           # ventana de ~0.4 s
    flujo, (W0, H0), (w, h) = _flujo_gris(ruta, fps)
    lado_min, lado_max = max(24, int(w * 0.24)), int(w * 0.80)
    area_min = 0.07 * w * h
    bx, by, gris = deque(maxlen=2 * ven + 1), deque(maxlen=2 * ven + 1), deque(maxlen=2 * ven + 1)
    marco, quieto, miniaturas = [], [], []
    n = 0
    for f in flujo:
        gx, gy = _borde_cuadro(f)
        bx.append(gx), by.append(gy), gris.append(f)
        miniaturas.append(cv2.resize(f, (54, 96), interpolation=cv2.INTER_AREA))
        n += 1
        if len(gris) < 2 * ven + 1:
            marco.append(None)
            quieto.append(None)
            continue
        # pista MARCO
        px = np.min(np.stack(bx), axis=0) > 30
        py = np.min(np.stack(by), axis=0) > 30
        v = np.stack(gris)
        rango = v.max(axis=0).astype(np.int16) - v.min(axis=0).astype(np.int16)
        # el cuadrito MÁS GRANDE con marco fijo (los de adentro son dibujos del propio sticker)
        cands = [c for c in _rect_bordes(px, py, lado_min, lado_max, minimo=COB_MIN)
                 if (c[1][2] - c[1][0]) * (c[1][3] - c[1][1]) >= area_min]
        cands.sort(key=lambda c: -(c[1][2] - c[1][0]) * (c[1][3] - c[1][1]))
        marco.append(next((caja for cob, caja in cands[:12] if _marco_aislado(px, py, rango, caja, cob)), None))
        # pista QUIETO
        quieto.append(_rect_quieto(rango))
        if progreso and n % 600 == 0:
            progreso(f"Buscando stickers… {n / fps / 60:.1f} min revisados")
    # el resultado de una ventana va con su cuadro del centro (ven cuadros antes del último)
    marco = marco[ven:] + [None] * ven
    quieto = quieto[ven:] + [None] * ven
    minimo = max(4, int(fps * 0.5))
    pistas = [dict(p, como="marco") for p in _pistas(marco, minimo, HUECO)] + \
             [dict(p, como="quieto") for p in _pistas(quieto, max(5, int(fps * 0.6)))]
    # --- separar cuando la imagen de adentro cambia (otro sticker en el mismo lugar)
    segs = []
    sx, sy = 54.0 / w, 96.0 / h
    for pz in pistas:
        x0, y0, x1, y1 = pz["caja"]
        cuadros = pz["cuadros"]
        ax0, ay0, ax1, ay1 = int(x0 * sx), int(y0 * sy), max(int(x0 * sx) + 2, int(x1 * sx)), max(int(y0 * sy) + 2, int(y1 * sy))
        crops = [cv2.resize(miniaturas[i][ay0:ay1, ax0:ax1], (16, 16), interpolation=cv2.INTER_AREA).astype(np.int16)
                 for i in cuadros]
        ini, ref = 0, crops[0]
        for k in range(1, len(crops) + 1):
            cambio = k == len(crops) or (float(np.abs(crops[k] - ref).mean()) > 16 and
                                         float(np.abs(crops[min(k + 1, len(crops) - 1)] - ref).mean()) > 16)
            if cambio:
                if k - ini >= minimo:
                    sg = {"inicio": cuadros[ini] / fps, "fin": (cuadros[k - 1] + 1) / fps,
                          "caja": (x0, y0, x1, y1), "como": pz["como"]}
                    # un sticker APARECE o DESAPARECE de golpe: cambia lo de adentro y no lo de afuera
                    if pz["como"] == "quieto" or _salta(miniaturas, cuadros[ini], cuadros[k - 1], (ax0, ay0, ax1, ay1), ven):
                        segs.append(sg)
                ini = k
                if k < len(crops):
                    ref = crops[k]
    # --- juntar lo que vieron las dos pistas (mismo lugar y mismo rato = el mismo sticker)
    segs.sort(key=lambda s: s["inicio"])
    final = []
    for sg in segs:
        dup = next((f for f in final if _iou_caja(f["caja"], sg["caja"]) > 0.4 and
                    min(f["fin"], sg["fin"]) - max(f["inicio"], sg["inicio"]) > 0.4 *
                    min(f["fin"] - f["inicio"], sg["fin"] - sg["inicio"])), None)
        if dup is None:
            final.append(sg)
        else:                                            # se queda con el rango más amplio; la caja del MARCO es más exacta
            dup["inicio"], dup["fin"] = min(dup["inicio"], sg["inicio"]), max(dup["fin"], sg["fin"])
            if sg["como"] == "marco":
                dup["caja"] = sg["caja"]
            dup["como"] = "marco+quieto"
    # --- a pixeles del video original (con 1 px adentro, para no llevarse el marco)
    ex, ey = W0 / float(w), H0 / float(h)
    for sg in final:
        x0, y0, x1, y1 = sg["caja"]
        sg["caja"] = (int(x0 * ex) + 1, int(y0 * ey) + 1, int(x1 * ex) - 1, int(y1 * ey) - 1)
    return final


def extraer_overlays(ruta, salida, progreso=None):
    """Detecta los stickers pegados y los guarda como PNG (el centro del tramo, sin la mezcla de entrada/salida).
    -> [{"archivo", "inicio", "fin", "caja"}]"""
    segs = detectar_overlays(ruta, progreso=progreso)
    carpeta = Path(salida)
    carpeta.mkdir(parents=True, exist_ok=True)
    base = _nombre_base(ruta)
    out = []
    for k, sg in enumerate(segs, 1):
        dur = sg["fin"] - sg["inicio"]
        tiempos = [sg["inicio"] + dur * f for f in (0.35, 0.45, 0.55, 0.65)]
        crops = []
        for t in tiempos:
            im = _cuadro(ruta, t, lado=4000)
            if im is not None:
                x0, y0, x1, y1 = sg["caja"]
                crops.append(np.asarray(im.crop((x0, y0, x1, y1)), np.uint8))
        if not crops:
            continue
        med = np.median(np.stack(crops), axis=0).astype(np.uint8)
        ruta_png = carpeta / f"{base}_s{k:02d}.png"
        Image.fromarray(med).save(ruta_png)
        out.append({"archivo": str(ruta_png), "inicio": sg["inicio"], "fin": sg["fin"], "caja": sg["caja"]})
    return out


def _tiempo(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def extraer_pegados(videos, salida=None, progreso=None):
    """
    Saca los stickers/memes que ya vienen PEGADOS encima de tus videos (los que ves como un cuadrito con un meme),
    cada uno con el segundo donde sale. Se guardan en gifs/ (o en `salida`) y también como lista en un .txt.
    -> {"carpeta", "total", "por_video": {nombre: [{"archivo","inicio","fin","caja","como"}]}, "lista", "avisos"}
    """
    from tools import biblioteca as BIB
    carpeta = Path(salida) if salida else BIB.CARPETA_GIFS
    carpeta.mkdir(parents=True, exist_ok=True)
    res = {"carpeta": str(carpeta), "total": 0, "por_video": {}, "lista": "", "avisos": []}
    lineas = []
    for v in videos:
        nom = Path(v).name
        try:
            fs = extraer_overlays(v, carpeta, progreso)
        except Exception as e:  # noqa: BLE001
            res["avisos"].append(f"{nom}: no pude revisarlo ({e.__class__.__name__}).")
            continue
        res["por_video"][nom] = fs
        res["total"] += len(fs)
        lineas.append(f"{nom}")
        for k, f in enumerate(fs, 1):
            lineas.append(f"  {k:02d}. {_tiempo(f['inicio'])} – {_tiempo(f['fin'])}  ->  {Path(f['archivo']).name}")
        if not fs:
            lineas.append("  (no encontré stickers pegados)")
    res["lista"] = "\n".join(lineas)
    if lineas:
        try:
            (carpeta / "lista_stickers_pegados.txt").write_text(res["lista"] + "\n", encoding="utf-8")
        except OSError:
            pass
    return res


def main():
    ap = argparse.ArgumentParser(description="Extrae stickers (personajes sin fondo) de tus videos.")
    ap.add_argument("origen", nargs="?", default=None, help="un video o una carpeta (por defecto: videos/)")
    ap.add_argument("--cuantos", type=int, default=10, help="stickers fijos por video")
    ap.add_argument("--animados", type=int, default=0, help="stickers animados por video")
    ap.add_argument("--estilo", default="auto", choices=["auto", "anime", "personas", "general", "rapido"])
    ap.add_argument("--sin-borde", action="store_true", help="sin el borde blanco de sticker")
    ap.add_argument("--rapida", action="store_true", help="modelo más rápido, menos preciso")
    ap.add_argument("--salida", default=None, help="carpeta de salida (por defecto: gifs/)")
    ap.add_argument("--pegados", action="store_true", help="saca los memes/stickers que YA están pegados encima del video")
    a = ap.parse_args()
    from tools import biblioteca as BIB
    origen = a.origen or str(BIB.CARPETA_VIDEOS)
    vids = videos_de(origen)
    if not vids:
        print(f"No encontré videos en {origen}")
        sys.exit(1)
    if a.pegados:
        r = extraer_pegados(vids, a.salida, print)
        print(r["lista"], f"\n\nListo: {r['total']} stickers pegados en {r['carpeta']}")
        return
    r = extraer_varios(vids, a.salida, a.cuantos, a.animados, a.estilo, not a.sin_borde,
                       "rapida" if a.rapida else "alta", print)
    print(f"\nListo: {r['total_estaticos']} stickers y {r['total_animados']} animados en {r['carpeta']}")
    for av in r["avisos"]:
        print("  ⚠️", av)


if __name__ == "__main__":
    main()
