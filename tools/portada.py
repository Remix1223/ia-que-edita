"""
Portada (miniatura) del video: elige el mejor cuadro, lo encuadra a la persona y le pone un título grande.

    from tools import portada as PO
    r = PO.crear("video.mp4", "ME COMÍ 100 GALLETAS", carpeta)     # -> {"vertical": png, "horizontal": png, ...}
    PO.agregar_al_inicio("video.mp4", r["vertical"], "video_con_portada.mp4")   # (opcional) la pone de 1er cuadro

El título va DETRÁS de la persona cuando se puede (la persona tapa un poquito las letras, estilo YouTube):
para eso usa rembg si lo tienes; si no, el título va encima normal.
"""
import os
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

AMARILLO = (255, 222, 40)
BLANCO = (255, 255, 255)


def _info(ruta):
    from tools import reencuadre as RE
    return RE.info(ruta)


def _cuadro(ruta, t, ancho=None):
    vf = ["-vf", f"scale={ancho}:-2"] if ancho else []
    p = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", str(ruta), "-frames:v", "1"] + vf +
                       ["-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=120)
    if not p.stdout:
        return None
    import io
    return Image.open(io.BytesIO(p.stdout)).convert("RGB")


def _mascara_persona(img):
    """Silueta de la persona (0..255) o None si no hay rembg."""
    try:
        from tools import reencuadre as RE
        ses = RE._sesion_siluetas()
        if not ses:
            return None
        from rembg import remove
        m = remove(img, session=ses, only_mask=True)
        m = m if isinstance(m, Image.Image) else Image.fromarray(np.asarray(m))
        return m.convert("L").resize(img.size)
    except Exception:  # noqa: BLE001
        return None


def elegir_cuadro(ruta, n=24, analisis=None):
    """El cuadro más bonito: nítido, bien iluminado, con color y (si se puede) con alguien en él. -> (t, img)"""
    import cv2
    d = _info(ruta)
    dur = d["dur"] or 1.0
    tiempos = [dur * (0.06 + 0.88 * i / max(1, n - 1)) for i in range(n)]
    # los momentos que la IA marcó como más fuertes también entran
    for m in (analisis or {}).get("momentos") or []:
        try:
            if float(m.get("intensidad", 0)) >= 7:
                tiempos.append((float(m["inicio"]) + float(m["fin"])) / 2)
        except (KeyError, TypeError, ValueError):
            pass
    cands = []
    for t in tiempos:
        if not 0 <= t < dur:
            continue
        im = _cuadro(ruta, t, 480)
        if im is None:
            continue
        a = np.asarray(im)
        g = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY)
        nitidez = float(cv2.Laplacian(g, cv2.CV_64F).var())
        luz = float(g.mean())
        rg = a[:, :, 0].astype(float) - a[:, :, 1]
        yb = (a[:, :, 0].astype(float) + a[:, :, 1]) / 2 - a[:, :, 2]
        color = float(np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2))
        p_luz = 1.0 - min(1.0, abs(luz - 125) / 125)
        cands.append((np.log1p(nitidez) * (0.4 + p_luz) * (0.5 + color / 60), t, im))
    if not cands:
        raise RuntimeError("no pude leer cuadros del video")
    cands.sort(key=lambda c: -c[0])
    # entre los 5 mejores, gana el que tiene a una persona grande y centrada
    mejor = cands[0]
    mejor_p = -1.0
    for c in cands[:5]:
        m = _mascara_persona(c[2])
        bonus = 0.0
        if m is not None:
            ma = np.asarray(m) > 128
            frac = float(ma.mean())
            if 0.06 < frac < 0.7:
                bonus = 1.0 + min(frac, 0.35)
        p = c[0] * (1.0 + bonus)
        if p > mejor_p:
            mejor, mejor_p = c, p
    return mejor[1], _cuadro(ruta, mejor[1])


def _encuadre(img, W, H, mascara=None):
    """Recorta a W:H con la persona centrada (o el centro si no hay persona)."""
    w, h = img.size
    obj = W / H
    if w / h > obj:
        cw, ch = int(h * obj), h
    else:
        cw, ch = w, int(w / obj)
    cx, cy = w / 2, h / 2
    if mascara is not None:
        ma = np.asarray(mascara.resize((w, h))) > 128
        if ma.mean() > 0.02:
            ys, xs = np.nonzero(ma)
            cx = float(xs.mean())
            cy = float(np.percentile(ys, 30))           # más cerca de la cara que del centro del cuerpo
    x0 = int(max(0, min(w - cw, cx - cw / 2)))
    y0 = int(max(0, min(h - ch, cy - ch * 0.42)))
    caja = (x0, y0, x0 + cw, y0 + ch)
    return img.crop(caja).resize((W, H), Image.LANCZOS), caja


def _lineas(titulo, fuente, ancho_max):
    palabras, lineas, act = titulo.split(), [], ""
    for p in palabras:
        prueba = (act + " " + p).strip()
        if act and fuente.getlength(prueba) > ancho_max:
            lineas.append(act)
            act = p
        else:
            act = prueba
    if act:
        lineas.append(act)
    return lineas


def _titulo(lienzo, titulo, zona, fuente_clave="anton"):
    """Dibuja el título en `zona` (x0, y0, x1, y1): mayúsculas, borde negro grueso, una línea amarilla."""
    from tools import tipografias as F
    x0, y0, x1, y1 = zona
    titulo = " ".join(titulo.upper().split())
    ancho, alto = x1 - x0, y1 - y0
    size = int(alto * 0.36)
    while size > 24:
        f = F._cargar_clave(fuente_clave, size)
        ls = _lineas(titulo, f, ancho * 0.94)
        if len(ls) <= 3 and len(ls) * size * 1.08 <= alto:
            break
        size = int(size * 0.9)
    f = F._cargar_clave(fuente_clave, size)
    ls = _lineas(titulo, f, ancho * 0.94)
    capa = Image.new("RGBA", lienzo.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    borde = max(3, size // 9)
    alto_txt = len(ls) * size * 1.08
    y = y0 + (alto - alto_txt) / 2
    destacada = max(range(len(ls)), key=lambda i: len(ls[i])) if len(ls) > 1 else 0
    for i, li in enumerate(ls):
        x = x0 + (ancho - f.getlength(li)) / 2
        color = AMARILLO if i == destacada else BLANCO
        d.text((x, y), li, font=f, fill=color + (255,), stroke_width=borde, stroke_fill=(0, 0, 0, 255))
        y += size * 1.08
    sombra = capa.getchannel("A").filter(ImageFilter.GaussianBlur(size * 0.12))
    fondo = Image.new("RGBA", lienzo.size, (0, 0, 0, 0))
    fondo.putalpha(sombra.point(lambda v: int(v * 0.7)))
    fondo.alpha_composite(capa)
    return fondo


def _mejorar(img):
    img = ImageEnhance.Contrast(img).enhance(1.12)
    img = ImageEnhance.Color(img).enhance(1.25)
    img = ImageEnhance.Sharpness(img).enhance(1.3)
    w, h = img.size                                      # viñeta suave para que resalte el centro
    yy, xx = np.mgrid[0:h, 0:w]
    r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
    v = np.clip(1.0 - 0.28 * np.clip(r - 0.55, 0, None), 0.6, 1.0)[..., None]
    return Image.fromarray((np.asarray(img).astype(np.float32) * v).clip(0, 255).astype(np.uint8))


def crear(ruta, titulo="", carpeta=None, formatos=("vertical", "horizontal"), con_texto=True, analisis=None,
          t=None, progreso=None):
    """
    -> {"vertical": png, "horizontal": png, "segundo": t, "titulo": titulo}
    con_texto=False: solo la imagen bonita (sin título).
    """
    if progreso:
        progreso("Haciendo la portada…")
    if t is None:
        t, img = elegir_cuadro(ruta, analisis=analisis)
    else:
        img = _cuadro(ruta, t)
    if img is None:
        raise RuntimeError("no pude sacar un cuadro del video para la portada")
    carpeta = Path(carpeta or Path(ruta).parent)
    carpeta.mkdir(parents=True, exist_ok=True)
    mascara = _mascara_persona(img)
    base = Path(ruta).stem[:40]
    res = {"segundo": round(float(t), 2), "titulo": titulo if con_texto else ""}
    for fmt in formatos:
        W, H = (1080, 1920) if fmt == "vertical" else (1280, 720)
        iw, ih = img.size
        al_lado = fmt == "horizontal" and iw / ih < 0.9     # video vertical -> portada horizontal: al costado
        if al_lado:
            fondo = img.resize((W, int(W * ih / iw))).crop((0, 0, W, H)).filter(ImageFilter.GaussianBlur(28))
            fondo = ImageEnhance.Brightness(fondo).enhance(0.55)
            alto_fg = H
            fg = _mejorar(img.resize((int(alto_fg * iw / ih), alto_fg), Image.LANCZOS))
            lienzo = fondo.convert("RGBA")
            lienzo.alpha_composite(fg.convert("RGBA"), (W - fg.width - int(W * 0.04), 0))
            caja = None
        else:
            lienzo, caja = _encuadre(img, W, H, mascara)
            lienzo = _mejorar(lienzo).convert("RGBA")
        if con_texto and titulo.strip():
            if fmt == "vertical":
                zona = (int(W * 0.05), int(H * 0.08), int(W * 0.95), int(H * 0.36))
            else:
                zona = (int(W * 0.04), int(H * 0.08), int(W * 0.62), int(H * 0.92))
            txt = _titulo(lienzo, titulo, zona)
            lienzo.alpha_composite(txt)
            if mascara is not None and caja is not None:  # la persona va ENCIMA del título (efecto detrás)
                m = mascara.crop(caja).resize((W, H))
                tapa = float((np.asarray(m) > 128)[zona[1]:zona[3], zona[0]:zona[2]].mean())
                if 0.02 < tapa < 0.09:                    # que tape un poquito, no que no se lea
                    persona = _mejorar(img.crop(caja).resize((W, H), Image.LANCZOS)).convert("RGBA")
                    persona.putalpha(m.filter(ImageFilter.GaussianBlur(1.2)))
                    lienzo.alpha_composite(persona)
        destino = carpeta / f"portada_{base}_{'v' if fmt == 'vertical' else 'h'}.png"
        lienzo.convert("RGB").save(destino, quality=95)
        res[fmt] = str(destino)
    return res


def agregar_al_inicio(video, png, destino, dur=0.5):
    """Pone la portada como primeros `dur` segundos del video (así TikTok/Reels la toman de portada sola)."""
    d = _info(video)
    W, H, fps = d["w"], d["h"], d["fps"]
    r = subprocess.run([FFMPEG, "-v", "error", "-y", "-loop", "1", "-t", f"{dur:.2f}", "-i", str(png),
                        "-f", "lavfi", "-t", f"{dur:.2f}", "-i", "anullsrc=r=44100:cl=stereo", "-i", str(video),
                        "-filter_complex",
                        f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={fps:.3f},format=yuv420p[p];"
                        f"[2:v]setsar=1,fps={fps:.3f},format=yuv420p[v];"
                        f"[2:a]aformat=sample_rates=44100:channel_layouts=stereo[a];"
                        f"[p][1:a][v][a]concat=n=2:v=1:a=1[vo][ao]",
                        "-map", "[vo]", "-map", "[ao]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
                        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(destino)],
                       capture_output=True, timeout=3600)
    if r.returncode != 0:
        # sin audio en el video original
        r = subprocess.run([FFMPEG, "-v", "error", "-y", "-loop", "1", "-t", f"{dur:.2f}", "-i", str(png), "-i", str(video),
                            "-filter_complex",
                            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={fps:.3f},format=yuv420p[p];"
                            f"[1:v]setsar=1,fps={fps:.3f},format=yuv420p[v];[p][v]concat=n=2:v=1:a=0[vo]",
                            "-map", "[vo]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", str(destino)],
                           capture_output=True, timeout=3600)
        if r.returncode != 0:
            raise RuntimeError("no pude poner la portada al inicio del video")
    return str(destino)


def titulo_sugerido(analisis=None, palabras=None, llm_json=None, nombre=""):
    """Un título corto y llamativo: el de Gemini, o la IA con lo que se dice, o el nombre del archivo."""
    t = (analisis or {}).get("titulo") or ""
    if t:
        return t[:60]
    if llm_json is not None and palabras:
        texto = " ".join(str(p["w"]) for p in palabras[:400])
        try:
            r = llm_json("Escribe un título de portada para este video: MÁXIMO 5 palabras, en español, muy "
                         'llamativo (estilo YouTube), sin comillas. Devuelve SOLO JSON {"titulo": "..."}',
                         texto[:4000], 120)
            t = str((r or {}).get("titulo") or "").strip() if isinstance(r, dict) else ""
        except Exception:  # noqa: BLE001
            t = ""
    if not t and nombre:
        import re
        t = re.sub(r"[_\-]+", " ", Path(nombre).stem)
        t = re.sub(r"\b(video|by|whatsapp|\d{3,})\b", " ", t, flags=re.I)
        t = " ".join(t.split()[:5])
    return t[:60]
