"""
COLOR CON LUT por estilo (regla fija de los edits) + nitidez suave.

    from tools import luts
    luts.filtro("amv", 1.0)       # -> 'lut3d=file=...:interp=tetrahedral,unsharp=...' (para ffmpeg)
    luts.medir("preview.mp4")     # -> {"brillo", "saturacion", "calido"} (igual que medir_referencia)
    luts.corregir_fuerza("amv", fuerza, medido, objetivo)   # -> fuerza nueva o None si ya cumple

Cada estilo es una LUT 3D (.cube, 25x25x25) hecha aquí con una receta de colorista: curva en S (contraste),
saturación, sombras y luces teñidas (p. ej. sombras azul verdoso y luces cálidas). «fuerza» (0,3-2) escala toda la
receta: con eso se corrige si el preview queda lejos del color MEDIDO de tu referencia.
Los .cube se guardan en %TEMP%/luna_luts (se rehacen solos si faltan).
"""
import hashlib
import subprocess
import tempfile
from pathlib import Path

import numpy as np

N = 25
VERSION = 2                 # sube si cambia cómo se calcula la LUT (los .cube viejos no se reusan)
CARPETA = Path(tempfile.gettempdir()) / "luna_luts"
# contraste: fuerza de la S; sat: ganancia de saturación; sombras/luces: tinte RGB sumado; negro: negros levantados
RECETAS = {
    "amv": {"contraste": 0.22, "sat": 1.35, "sombras": (-0.02, 0.0, 0.035), "luces": (0.035, 0.01, -0.03),
            "negro": 0.0, "nitidez": 0.55},
    "cinematico": {"contraste": 0.16, "sat": 0.82, "sombras": (-0.03, 0.015, 0.05), "luces": (0.05, 0.02, -0.04),
                   "negro": 0.035, "nitidez": 0.4},
    "viaje": {"contraste": 0.12, "sat": 1.18, "sombras": (0.01, 0.0, -0.01), "luces": (0.06, 0.03, -0.05),
              "negro": 0.02, "nitidez": 0.4},
    "vlog": {"contraste": 0.08, "sat": 1.1, "sombras": (0.02, 0.01, 0.0), "luces": (0.04, 0.02, -0.03),
             "negro": 0.04, "nitidez": 0.35},
}
ESTILOS = tuple(RECETAS)
TOLERANCIA = {"saturacion": 0.22, "calido": 14.0}       # cuánto se puede alejar el preview de la referencia
SAT_MIN, SAT_MAX = 0.35, 1.6                              # nunca gris ni chillón, aunque la referencia lo sea


def _aplicar(rgb, r, fuerza, calido=0.0, sat_mult=1.0):
    """rgb (..., 3) en 0-1 -> rgb graduado. calido: corrimiento de R-B (en 0-255) para acercarse a la referencia."""
    k = float(fuerza)
    x = np.clip(rgb, 0, 1)
    # curva en S alrededor de 0,5 (contraste) y negros levantados (look de cine)
    c = r["contraste"] * k
    x = x + c * (x - 0.5) * (1 - np.abs(2 * x - 1))
    x = r["negro"] * k + x * (1 - r["negro"] * k)
    # saturación (sobre la luminancia)
    lum = (x * np.array([0.2126, 0.7152, 0.0722])).sum(-1, keepdims=True)
    sat = (1 + (r["sat"] - 1) * k) * float(sat_mult)
    x = lum + (x - lum) * sat
    # tinte en sombras y en luces (peso según la luminancia)
    w_luz = np.clip((lum - 0.35) / 0.65, 0, 1)
    w_sombra = np.clip((0.55 - lum) / 0.55, 0, 1)
    x = x + k * (w_sombra * np.array(r["sombras"]) + w_luz * np.array(r["luces"]))
    # calidez PROPORCIONAL al brillo (un corrimiento fijo «tiñe» las sombras y les sube mucho la saturación)
    x = x * (1 + np.array([1.0, 0.0, -1.0]) * (float(calido) / 255.0))
    return np.clip(x, 0, 1)


def crear(estilo, fuerza=1.0, calido=0.0, sat_mult=1.0) -> Path:
    """Escribe (si falta) la LUT .cube del estilo con esa fuerza (+ corrimiento cálido y saturación medidos contra
    la referencia) y devuelve su ruta."""
    r = RECETAS[estilo]
    fuerza = round(max(0.3, min(2.0, float(fuerza))), 2)
    calido = round(max(-60.0, min(60.0, float(calido or 0))), 1)
    sat_mult = round(max(SAT_MIN, min(SAT_MAX, float(sat_mult or 1))), 2)
    clave = hashlib.md5(repr((VERSION, sorted(r.items()), fuerza, calido, sat_mult, N)).encode()).hexdigest()[:8]
    ruta = CARPETA / f"{estilo}_{fuerza:.2f}_{clave}.cube"
    if ruta.is_file():
        return ruta
    CARPETA.mkdir(parents=True, exist_ok=True)
    g = np.linspace(0, 1, N)
    # orden .cube: R cambia más rápido, después G, después B
    b, gg, rr = np.meshgrid(g, g, g, indexing="ij")
    rgb = np.stack([rr, gg, b], -1).reshape(-1, 3)
    out = _aplicar(rgb, r, fuerza, calido, sat_mult)
    lineas = [f"TITLE \"Luna {estilo} {fuerza}\"", f"LUT_3D_SIZE {N}", "DOMAIN_MIN 0 0 0", "DOMAIN_MAX 1 1 1"]
    lineas += [f"{a:.5f} {b_:.5f} {c:.5f}" for a, b_, c in out]
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text("\n".join(lineas) + "\n", encoding="ascii")
    tmp.replace(ruta)
    return ruta


def _escapar(ruta: Path) -> str:
    """Ruta para un filtro de ffmpeg (Windows: C\\:/... y comillas por los espacios y paréntesis)."""
    s = str(ruta).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return f"'{s}'"


def filtro(estilo, fuerza=1.0, escala=1.0, calido=0.0, sat_mult=1.0) -> str:
    """Cadena de filtros de ffmpeg: la LUT + nitidez suave (unsharp chico, más chico en el preview)."""
    r = RECETAS[estilo]
    nit = round(r["nitidez"] * max(0.4, min(1.0, escala)), 2)
    return f"lut3d=file={_escapar(crear(estilo, fuerza, calido, sat_mult))}:interp=tetrahedral,unsharp=5:5:{nit}:5:5:0"


def medir(video, n=16):
    """Color medio del video como en medir_referencia: brillo (0-255), saturación HSV (0-255), cálido (R-B)."""
    import cv2
    c = cv2.VideoCapture(str(video))
    total = int(c.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    vals = []
    for i in range(n):
        if total:
            c.set(cv2.CAP_PROP_POS_FRAMES, int((i + 0.5) * total / n))
        ok, f = c.read()
        if not ok:
            continue
        peq = cv2.resize(f, (160, 90), interpolation=cv2.INTER_AREA)
        gris = cv2.cvtColor(peq, cv2.COLOR_BGR2GRAY).astype(np.float32)
        if gris.mean() < 12:                      # cuadros negros (fundidos) no cuentan
            continue
        hsv = cv2.cvtColor(peq, cv2.COLOR_BGR2HSV).astype(np.float32)
        b, _g, r = [peq[..., k].astype(np.float32) for k in range(3)]
        vals.append((gris.mean(), hsv[..., 1].mean(), (r - b).mean()))
    c.release()
    if not vals:
        return None
    a = np.array(vals)
    return {"brillo": round(float(a[:, 0].mean()), 1), "saturacion": round(float(a[:, 1].mean()), 1),
            "calido": round(float(a[:, 2].mean()), 1)}


def cumple(medido, objetivo):
    """-> (bool, lista de motivos) comparando saturación y calidez con la referencia."""
    if not medido or not objetivo:
        return True, []
    motivos = []
    rel = (medido["saturacion"] - objetivo["saturacion"]) / max(1.0, objetivo["saturacion"])
    if abs(rel) > TOLERANCIA["saturacion"]:
        motivos.append(f"saturación {medido['saturacion']:.0f} (referencia {objetivo['saturacion']:.0f})")
    if abs(medido["calido"] - objetivo["calido"]) > TOLERANCIA["calido"]:
        motivos.append(f"calidez {medido['calido']:.0f} (referencia {objetivo['calido']:.0f})")
    return not motivos, motivos


def corregir(sat_mult, calido, medido, objetivo):
    """-> (sat_mult, calido) nuevos para acercar saturación y calidez a la referencia, o None si ya cumple.
    Solo se toca lo que no cumple (la receta del estilo, su contraste y sus tintes, se quedan)."""
    ok, _m = cumple(medido, objetivo)
    if ok:
        return None
    nuevo_s, nuevo_c = sat_mult, calido
    rel = (medido["saturacion"] - objetivo["saturacion"]) / max(1.0, objetivo["saturacion"])
    if abs(rel) > TOLERANCIA["saturacion"]:              # la saturación escala casi en proporción
        nuevo_s = round(max(SAT_MIN, min(SAT_MAX, sat_mult * objetivo["saturacion"] / max(1.0, medido["saturacion"]))), 2)
    if abs(medido["calido"] - objetivo["calido"]) > TOLERANCIA["calido"]:
        nuevo_c = round(max(-60.0, min(60.0, calido + (objetivo["calido"] - medido["calido"]) * 0.45)), 1)
    if abs(nuevo_s - sat_mult) < 0.04 and abs(nuevo_c - calido) < 3:
        return None
    return nuevo_s, nuevo_c


def probar(video, estilo, salida):
    """Una imagen con antes / después (para mirar a ojo). -> ruta."""
    from tools.editor_libre import FFMPEG
    subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", "5", "-i", str(video), "-frames:v", "1", "-filter_complex",
                    f"[0:v]scale=480:-2,split[a][b];[b]{filtro(estilo)}[c];[a][c]hstack", str(salida)],
                   check=True, capture_output=True)
    return salida
