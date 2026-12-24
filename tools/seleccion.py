"""
SELECCIÓN DE PLANOS (regla fija de los edits): antes de usar un momento del video, se MIRA.

    from tools import seleccion as SEL
    r = SEL.puntuar([{"ruta": video, "t": 97.4, "fuerza": 2.8}, ...], pedir_json=..., estilo="amv")
    # r["items"][i] = {..., "estetica": 7, "accion": 9, "malo": "", "nota": 0.81}  (malo != "" -> no se usa)

1. En la PC (gratis): una miniatura de cada candidato; fuera los negros y los borrosos.
2. Gemini mira TODAS las miniaturas juntas en UNA hoja numerada (1 sola petición) y puntúa estética y acción,
   y marca los que no sirven (créditos, logos, texto en pantalla, transiciones, borrosos, negros).
3. Nota final = fuerza del momento (audio + movimiento) + acción + estética. Sin cuota de Gemini: solo 1.
"""
import io
import subprocess

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from tools.editor_libre import FFMPEG

LADO = 192                  # ancho de cada miniatura de la hoja
MAX_HOJA = 64               # miniaturas por hoja (8 x 8)
LUZ_MIN = 22                # brillo medio (0-255) por debajo: negro / casi negro
NITIDEZ_MIN = 0.35          # nitidez relativa a la mediana de los candidatos: por debajo, borroso
MALOS = ("borroso", "creditos", "logo", "texto", "negro", "transicion", "repetido")

PROMPT = """Eres editor de {estilo}. Te paso una HOJA de miniaturas numeradas: cada una es un momento candidato
del video para un plano corto del edit. Míralas TODAS y puntúa cada una:
- "estetica" 0-10: composición, color, que se entienda (personaje o acción clara, buen encuadre).
- "accion" 0-10: fuerza del momento (golpe, impacto, movimiento, expresión intensa). Plano quieto o vacío = bajo.
- "malo": "" si sirve; si no, UNO de: borroso, creditos, logo, texto, negro, transicion, repetido
  (créditos/títulos/logos/marcas de agua/texto grande en pantalla/fundidos o mezclas de dos planos no sirven).
Responde SOLO JSON: {{"m": [{{"n": 1, "estetica": 7, "accion": 8, "malo": ""}}, ...]}} con TODOS los números."""


def _miniatura(ruta, t):
    """JPEG chico del cuadro en t (segundos) o None."""
    r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(ruta), "-frames:v", "1",
                        "-vf", f"scale={LADO}:-2", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "-"],
                       capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not r.stdout:
        return None
    try:
        return Image.open(io.BytesIO(r.stdout)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def _medidas(img):
    """(brillo medio, nitidez) de una miniatura. Nitidez = varianza del laplaciano (bordes)."""
    g = np.asarray(img.convert("L"), dtype=np.float32)
    lap = (g[1:-1, :-2] + g[1:-1, 2:] + g[:-2, 1:-1] + g[2:, 1:-1] - 4 * g[1:-1, 1:-1])
    return float(g.mean()), float(lap.var())


def hoja(imgs, columnas=8):
    """Una imagen con las miniaturas numeradas (1..n) -> (PIL.Image, bytes JPEG)."""
    alto = max(i.height for i in imgs)
    filas = (len(imgs) + columnas - 1) // columnas
    lienzo = Image.new("RGB", (columnas * LADO, filas * alto), (20, 20, 20))
    d = ImageDraw.Draw(lienzo)
    try:
        fuente = ImageFont.truetype("arialbd.ttf", 22)
    except OSError:
        fuente = ImageFont.load_default()
    for k, im in enumerate(imgs):
        x, y = (k % columnas) * LADO, (k // columnas) * alto
        lienzo.paste(im, (x, y))
        d.rectangle([x, y, x + 34, y + 26], fill=(0, 0, 0))
        d.text((x + 4, y + 1), str(k + 1), fill=(255, 230, 0), font=fuente)
        d.rectangle([x, y, x + LADO - 1, y + alto - 1], outline=(0, 0, 0))
    buf = io.BytesIO()
    lienzo.save(buf, "JPEG", quality=82)
    return lienzo, buf.getvalue()


def puntuar(cands, pedir_json=None, estilo="AMV", guardar_hoja=None):
    """cands = [{"ruta", "t", "fuerza", ...}] (ruta = archivo del que se saca la miniatura, p. ej. la copia
    liviana). -> {"items": cands con estetica/accion/malo/nota, "gemini": bool, "descartados": {motivo: n}}.
    pedir_json(sistema, usuario, max_tokens, imagen=bytes) -> dict  (None: solo los filtros de la PC)."""
    items = [dict(c) for c in cands][:MAX_HOJA]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as ex:                    # 4 ffmpeg chicos a la vez (~4x más rápido)
        sacadas = list(ex.map(lambda c: _miniatura(c["ruta"], c["t"]), items))
    for c, im in zip(items, sacadas):
        c["_img"] = im
        if im is not None:
            c["luz"], c["nitidez"] = _medidas(im)
    nit = sorted(c["nitidez"] for c in items if "nitidez" in c)
    nit_med = nit[len(nit) // 2] if nit else 1.0
    for c in items:
        if c["_img"] is None:
            c["malo"] = "negro"
        elif c["luz"] < LUZ_MIN:
            c["malo"] = "negro"
        elif c["nitidez"] < NITIDEZ_MIN * nit_med:
            c["malo"] = "borroso"
        else:
            c["malo"] = ""
    vivos = [c for c in items if not c["malo"]]
    gemini = False
    if pedir_json and len(vivos) >= 3:
        imgs = [c["_img"] for c in vivos]
        lienzo, jpg = hoja(imgs)
        if guardar_hoja:
            lienzo.save(guardar_hoja)
        try:
            d = pedir_json("Eres editor de video. Responde SOLO JSON.", PROMPT.format(estilo=estilo), 6000,
                           imagen=jpg)
            filas = d.get("m") if isinstance(d, dict) else None
            for f in filas or []:
                try:
                    k = int(f.get("n")) - 1
                except (TypeError, ValueError, AttributeError):
                    continue
                if 0 <= k < len(vivos):
                    c = vivos[k]
                    c["estetica"] = _nota(f.get("estetica"))
                    c["accion"] = _nota(f.get("accion"))
                    malo = str(f.get("malo") or "").strip().lower()
                    if malo in MALOS:
                        c["malo"] = malo
            gemini = sum(1 for c in vivos if "accion" in c) >= len(vivos) * 0.6
        except Exception as e:  # noqa: BLE001  (sin cuota / sin red: quedan los filtros de la PC)
            if type(e).__name__ != "SinCuota":
                raise
    fmax = max([float(c.get("fuerza") or 0) for c in items] + [1e-6])
    for c in items:
        c.pop("_img", None)
        fuerza = float(c.get("fuerza") or 0) / fmax
        if "accion" in c:
            c["nota"] = round(0.35 * fuerza + 0.4 * c["accion"] / 10 + 0.25 * c["estetica"] / 10, 3)
        else:
            c["nota"] = round(fuerza, 3)
        if c["malo"]:
            c["nota"] = 0.0
    desc = {}
    for c in items:
        if c["malo"]:
            desc[c["malo"]] = desc.get(c["malo"], 0) + 1
    return {"items": items, "gemini": gemini, "descartados": desc}


def _nota(x):
    try:
        return max(0.0, min(10.0, float(x)))
    except (TypeError, ValueError):
        return 5.0


def resumen(r):
    """Texto corto para el usuario: «miré 64 momentos: 9 fuera (5 créditos, 4 borrosos)»."""
    n = len(r["items"])
    fuera = sum(r["descartados"].values())
    det = ", ".join(f"{v} {k}" for k, v in sorted(r["descartados"].items(), key=lambda x: -x[1]))
    quien = "Gemini miró" if r["gemini"] else "miré en tu PC"
    return f"{quien} {n} momentos candidatos" + (f": {fuera} fuera ({det})" if fuera else ": todos sirven")

