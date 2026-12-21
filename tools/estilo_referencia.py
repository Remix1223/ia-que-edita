"""
Copiar el ESTILO de un video que te guste: ritmo de cortes, colores (saturación, contraste, tinte) y, con Gemini,
fuentes, transiciones y efectos. Se guarda como plantilla en la carpeta «estilos» y Luna edita "como ese video".

    from tools import estilo_referencia as ER
    est = ER.analizar("mi_edit_favorito.mp4")      # y queda guardado en estilos/<nombre>.json
    ER.listar()                                     # plantillas guardadas
"""
import json
import os
import re
import subprocess
from pathlib import Path

import numpy as np

CARPETA = Path(__file__).resolve().parent.parent / "estilos"

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

PROMPT = """Eres un editor profesional. Describe el ESTILO de edición de este video para poder copiarlo.
Responde SOLO JSON: {"resumen": "una frase", "tipo_letra": "serif|sans gruesa|neón|manuscrita|3d|ninguna",
 "colores_texto": ["#hex", ...], "transiciones": ["flash|zoom|glitch|corte seco|barrido|giro"],
 "efectos": ["camara lenta|rampas|sacudida|aberracion|lineas manga|grano|brillo"], "energia": 1-10}"""


def _cuadros(ruta, fps=6, w=96, h=54, max_seg=120):
    p = subprocess.run([FFMPEG, "-v", "error", "-t", str(max_seg), "-i", str(ruta), "-an", "-vf",
                        f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, timeout=600)
    a = np.frombuffer(p.stdout, np.uint8)
    n = len(a) // (w * h * 3)
    return a[: n * w * h * 3].reshape(n, h, w, 3).astype(np.float32), fps


def analizar(ruta, progreso=None, nombre=None):
    if progreso:
        progreso("Estudiando el estilo de ese video (cortes y colores)…")
    fr, fps = _cuadros(ruta)
    if len(fr) < 6:
        raise RuntimeError("No pude leer ese video.")
    gris = fr.mean(axis=3)
    dif = np.abs(np.diff(gris, axis=0)).mean(axis=(1, 2))
    umbral = max(18.0, float(np.percentile(dif, 90)) * 0.8)
    cortes = int((dif > umbral).sum())
    dur = len(fr) / fps
    rgb = fr.reshape(-1, 3)
    media = rgb.mean(axis=0)
    mx, mn = rgb.max(axis=1), rgb.min(axis=1)
    sat = float(((mx - mn) / np.maximum(mx, 1)).mean())
    contraste = float(gris.std() / 64.0)
    brillo = float(gris.mean() / 255.0)
    tinte = (media / max(1.0, media.mean())).tolist()
    # el «LUT» copiado: se lleva la imagen hacia la saturación, contraste y tinte del video de referencia
    eq = (f"eq=contrast={min(1.4, max(0.9, 0.85 + contraste * 0.35)):.2f}:"
          f"saturation={min(1.6, max(0.6, sat / 0.35)):.2f}:brightness={max(-0.12, min(0.08, (brillo - 0.42) * 0.3)):.3f},"
          f"colorbalance=rm={(tinte[0] - 1) * 0.5:.3f}:gm={(tinte[1] - 1) * 0.5:.3f}:bm={(tinte[2] - 1) * 0.5:.3f}")
    est = {"nombre": nombre or re.sub(r"[^\w\- ]", "", Path(ruta).stem)[:40] or "estilo",
           "cortes_por_seg": round(cortes / max(1.0, dur), 2), "saturacion": round(sat, 3),
           "contraste": round(contraste, 3), "brillo": round(brillo, 3), "tinte": [round(t, 3) for t in tinte],
           "grado_eq": eq}
    try:
        from tools import gemini as GM
        if GM.disponible():
            if progreso:
                progreso("Gemini está mirando las letras, transiciones y efectos de ese video…")
            arch = GM.subir(GM._version_ligera(ruta), progreso)
            d = GM._generar([{"file_data": {"mime_type": arch["mime"], "file_uri": arch["uri"]}}, {"text": PROMPT}],
                            None, True, 1500)
            if isinstance(d, dict):
                est["ia"] = d
    except Exception:  # noqa: BLE001
        pass
    CARPETA.mkdir(parents=True, exist_ok=True)
    (CARPETA / f"{est['nombre']}.json").write_text(json.dumps(est, ensure_ascii=False, indent=1), encoding="utf-8")
    return est


def listar():
    if not CARPETA.exists():
        return []
    out = []
    for f in sorted(CARPETA.glob("*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            continue
    return out


def describir(est):
    partes = [f"{est['cortes_por_seg']} cortes por segundo", f"saturación {int(est['saturacion'] * 100)} %"]
    ia = est.get("ia") or {}
    if ia.get("resumen"):
        partes.insert(0, ia["resumen"])
    if ia.get("transiciones"):
        partes.append("transiciones: " + ", ".join(ia["transiciones"][:3]))
    if ia.get("efectos"):
        partes.append("efectos: " + ", ".join(ia["efectos"][:4]))
    return " · ".join(partes)
