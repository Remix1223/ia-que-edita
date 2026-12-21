"""
Motor de efectos visuales, ritmo, golpes, cámara lenta y análisis de escenas
para edits dinámicos (anime, películas, GTA V / gameplay).
"""
import base64
import hashlib
import json
import math
import os
import random
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

MODELO_VISION = os.getenv("MODELO_VISION", "meta-llama/llama-4-scout-17b-16e-instruct")

EFECTOS_PROC = {"destello", "rayos", "impacto", "aura", "destellos", "velocidad"}

COLORES = {
    "rojo": (255, 55, 55),
    "azul": (60, 175, 255),
    "verde": (75, 245, 120),
    "dorado": (255, 210, 45),
    "morado": (185, 85, 255),
    "naranja": (255, 130, 35),
    "cian": (0, 235, 255),
    "amarillo": (255, 235, 55),
    "rosa": (255, 95, 195),
    "blanco": (255, 255, 255),
}


def color_de(nombre):
    return COLORES.get(str(nombre or "").strip().lower(), (255, 210, 45))


def cadena_atempo(vel):
    """Construye filtros atempo encadenados de ffmpeg para velocidades fuera de [0.5, 2.0]."""
    v = float(vel or 1.0)
    if abs(v - 1.0) < 1e-3:
        return ""
    partes = []
    while v > 2.0:
        partes.append("atempo=2.0")
        v /= 2.0
    while v < 0.5:
        partes.append("atempo=0.5")
        v *= 2.0
    partes.append(f"atempo={v:.4f}")
    return ",".join(partes)


def detectar_golpes(voz, sr, total):
    """
    Detecta picos de energía/impacto en el audio (golpes, explosiones, drops de música,
    disparos, cambios bruscos de volumen) para sincronizar zooms, sacudidas y flashes.
    Devuelve lista de tiempos [(t, fuerza), ...] con fuerza en [0.4, 1.0].
    """
    if voz is None or len(voz) < max(1, int(sr * 0.5)):
        return []
    mono = voz.mean(axis=1) if voz.ndim > 1 else voz
    mono = mono.astype(np.float32)
    paso = max(1, int(sr * 0.05))  # ventanas de 50 ms
    n = len(mono) // paso
    if n < 6:
        return []
    rms = np.sqrt((mono[: n * paso].reshape(n, paso) ** 2).mean(axis=1) + 1e-12)
    diff = np.maximum(0.0, np.diff(rms, prepend=rms[0]))
    umbral_rms = float(np.percentile(rms, 78))
    umbral_diff = float(np.percentile(diff, 82))
    max_diff = float(diff.max()) or 1.0

    golpes = []
    ultimo = -9.0
    for i in range(1, n - 1):
        t = i * 0.05
        if t < 0.25 or t > total - 0.35:
            continue
        es_pico = rms[i] >= rms[i - 1] and rms[i] >= rms[i + 1]
        if es_pico and rms[i] >= umbral_rms and diff[i] >= umbral_diff and (t - ultimo) >= 1.1:
            fuerza = min(1.0, max(0.4, 0.4 + 0.6 * (float(diff[i]) / max_diff)))
            golpes.append((round(t, 3), round(fuerza, 2)))
            ultimo = t
    return golpes


def sacudida(t, t0, dur, w, amp=1.0):
    """
    Desplazamiento (dx, dy) amortiguado para simular impacto/golpe de cámara.
    """
    if t < t0 or t > t0 + dur or dur <= 0:
        return 0.0, 0.0
    p = (t - t0) / dur
    env = math.exp(-5.5 * p) * (1.0 - p)
    mag = max(4.0, w * 0.022) * float(amp) * env
    dx = math.sin(p * 38.0) * mag
    dy = math.cos(p * 29.0) * mag * 0.75
    return dx, dy


def aplicar_velocidades(segs, tramos, fps=30.0):
    """
    Divide los segmentos conservados [(a, b), ...] aplicando tramos de cámara lenta
    o aceleración [(t0, t1, vel), ...], devolviendo [(a, b, vel), ...].
    """
    if not segs or not tramos:
        return [(s[0], s[1], s[2] if len(s) > 2 else 1.0) for s in segs]

    limpios = []
    for tr in sorted(tramos, key=lambda x: x[0]):
        t0, t1 = float(tr[0]), float(tr[1])
        vel = max(0.35, min(2.2, float(tr[2])))
        if t1 - t0 >= 0.25 and abs(vel - 1.0) >= 0.08:
            limpios.append((t0, t1, vel))
    if not limpios:
        return [(s[0], s[1], s[2] if len(s) > 2 else 1.0) for s in segs]

    salida = []
    min_dur = max(0.2, 2.0 / max(1.0, fps))
    for seg in segs:
        a, b = float(seg[0]), float(seg[1])
        v_base = float(seg[2]) if len(seg) > 2 else 1.0
        cur = a
        for t0, t1, vel in limpios:
            if t1 <= cur or t0 >= b:
                continue
            ini = max(cur, t0)
            fin = min(b, t1)
            if ini - cur >= min_dur:
                salida.append((round(cur * fps) / fps, round(ini * fps) / fps, v_base))
            if fin - ini >= min_dur:
                salida.append((round(ini * fps) / fps, round(fin * fps) / fps, vel))
            cur = fin
        if b - cur >= min_dur:
            salida.append((round(cur * fps) / fps, round(b * fps) / fps, v_base))
    return salida or [(s[0], s[1], s[2] if len(s) > 2 else 1.0) for s in segs]


def ver_video(ruta, dur, llm_vision, ffmpeg_bin, avisar=None, cache_dir=None):
    """
    Extrae fotogramas clave del video y usa visión por IA para detectar momentos de acción,
    golpes, choques, cambios de plano o emociones fuertes.
    Devuelve lista de dicts: [{"t": float, "descripcion": str, "intensidad": "alta"|"media"}, ...].
    """
    if not llm_vision or dur <= 0.5:
        return []
    ruta = str(ruta)
    cache_file = None
    if cache_dir:
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        st = os.stat(ruta)
        h = hashlib.sha1(f"vision|{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:16]
        cache_file = Path(cache_dir) / f"vision_{h}.json"
        if cache_file.exists():
            try:
                return json.loads(cache_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                pass

    if avisar:
        avisar("Analizando escenas del video para detectar momentos clave…")

    n_muestras = min(5, max(3, int(dur // 4)))
    tiempos = [round((i + 0.5) * dur / n_muestras, 2) for i in range(n_muestras)]
    imgs_b64 = []
    validos = []

    with tempfile.TemporaryDirectory() as tmp:
        for idx, t in enumerate(tiempos):
            out_jpg = os.path.join(tmp, f"f_{idx:02d}.jpg")
            cmd = [ffmpeg_bin, "-v", "error", "-ss", str(t), "-i", ruta, "-frames:v", "1",
                   "-vf", "scale=480:-2", "-q:v", "5", out_jpg]
            subprocess.run(cmd, capture_output=True, timeout=30)
            if os.path.exists(out_jpg):
                with open(out_jpg, "rb") as f:
                    imgs_b64.append(base64.b64encode(f.read()).decode("ascii"))
                validos.append(t)

    if not imgs_b64:
        return []

    prompt = (
        f"Estas son {len(imgs_b64)} capturas ordenadas en el tiempo (segundos: {validos}) de un video "
        f"que dura {dur:.1f} s. Identifica los momentos más intensos, dramáticos o de acción "
        "(golpes, impactos, choques, explosiones, giros bruscos, miradas épicas o remates). "
        'Responde SOLO un JSON válido: {"momentos": [{"t": numero, "tipo": "golpe"|"slowmo"|"destello", '
        '"intensidad": "alta"|"media", "detalle": "texto corto"}]}'
    )
    res = llm_vision(imgs_b64, prompt, max_tokens=900)
    momentos = []
    if isinstance(res, dict) and isinstance(res.get("momentos"), list):
        for m in res["momentos"]:
            if isinstance(m, dict) and "t" in m:
                try:
                    t_val = max(0.0, min(dur, float(m["t"])))
                    momentos.append({
                        "t": round(t_val, 2),
                        "tipo": str(m.get("tipo", "golpe")),
                        "intensidad": str(m.get("intensidad", "media")),
                        "detalle": str(m.get("detalle", ""))[:80],
                    })
                except (TypeError, ValueError):
                    continue

    if cache_file:
        try:
            cache_file.write_text(json.dumps(momentos, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    return momentos


def planear_accion(vistas, lineas, dur, llm_json=None, nivel_accion="media"):
    """
    Combina lo visto en el video con los tiempos de narración/diálogo para planear
    golpes de cámara, destellos y cámara lenta.
    Devuelve lista de eventos: [{"t": float, "dur": float, "efecto": str, "color": str, "slowmo": bool}, ...].
    """
    eventos = []
    colores_ciclo = ["dorado", "rojo", "azul", "cian", "morado"]
    ultimo = -9.0

    for i, v in enumerate(vistas or []):
        t = float(v.get("t", 0.0))
        if t < 0.3 or t > dur - 0.5 or (t - ultimo) < 2.2:
            continue
        tipo = str(v.get("tipo", "golpe")).lower()
        alta = str(v.get("intensidad", "")).lower() == "alta"
        efecto = "impacto" if tipo == "golpe" else ("rayos" if alta else "destello")
        eventos.append({
            "t": round(t, 2),
            "dur": 0.65 if alta else 0.45,
            "efecto": efecto,
            "color": colores_ciclo[i % len(colores_ciclo)],
            "slowmo": bool(tipo == "slowmo" or alta),
            "fuerza": 1.0 if alta else 0.7,
        })
        ultimo = t

    if not eventos and dur >= 4.0:
        paso = max(3.5, dur / 5.0)
        t = 1.5
        idx = 0
        while t < dur - 1.0:
            eventos.append({
                "t": round(t, 2),
                "dur": 0.45,
                "efecto": "destello",
                "color": colores_ciclo[idx % len(colores_ciclo)],
                "slowmo": False,
                "fuerza": 0.65,
            })
            t += paso
            idx += 1

    return eventos


class EfectoVisual:
    """
    Superpone destellos, rayos de impacto, ondas expansivas o clips de partículas
    sobre cada fotograma RGB en el intervalo [t0, t0 + dur].
    """

    def __init__(self, t0, dur, nombre, color, w, h, frames_clip=None):
        self.t0 = float(t0)
        self.dur = max(0.08, float(dur))
        self.t1 = self.t0 + self.dur
        self.nombre = str(nombre or "destello").lower()
        self.color = color if isinstance(color, tuple) else color_de(color)
        self.w = int(w)
        self.h = int(h)
        self.frames_clip = frames_clip or []
        self.fps = 24
        self._angulos = [random.Random(int(t0 * 100) + k).uniform(0, math.tau) for k in range(18)]

    def pintar(self, fr, t):
        if t < self.t0 or t > self.t1:
            return fr
        p = (t - self.t0) / self.dur
        intensidad = math.sin(min(1.0, p) * math.pi)

        if self.frames_clip:
            idx = min(len(self.frames_clip) - 1, int((t - self.t0) * self.fps))
            clip_fr = self.frames_clip[idx].resize(fr.size, Image.BILINEAR).convert("RGB")
            return Image.blend(fr, clip_fr, min(0.65, 0.55 * intensidad))

        w, h = fr.size
        cx, cy = w // 2, h // 2
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        r, g, b = self.color

        if self.nombre in ("impacto", "destello", "aura"):
            # Flash radial central + viñeta luminosa de impacto
            radio_max = int(math.hypot(cx, cy) * (0.35 + 0.55 * p))
            alpha_centro = int(145 * intensidad)
            draw.ellipse(
                [cx - radio_max, cy - radio_max, cx + radio_max, cy + radio_max],
                fill=(r, g, b, max(0, alpha_centro // 3)),
                outline=(255, 255, 255, alpha_centro),
                width=max(3, int(w * 0.008)),
            )

        if self.nombre in ("rayos", "impacto", "velocidad"):
            # Líneas de velocidad / rayos desde los bordes hacia el centro
            largo_base = math.hypot(cx, cy)
            for ang in self._angulos:
                r_ini = largo_base * (0.42 + 0.25 * (1.0 - p))
                r_fin = largo_base * 1.05
                x0 = cx + math.cos(ang) * r_ini
                y0 = cy + math.sin(ang) * r_ini
                x1 = cx + math.cos(ang) * r_fin
                y1 = cy + math.sin(ang) * r_fin
                draw.line([(x0, y0), (x1, y1)], fill=(r, g, b, int(190 * intensidad)), width=max(2, int(w * 0.005)))

        # Pulso ligero de brillo/contraste en el pico del impacto
        if intensidad > 0.25:
            fr = ImageEnhance.Contrast(fr).enhance(1.0 + 0.14 * intensidad)
            fr = ImageEnhance.Brightness(fr).enhance(1.0 + 0.10 * intensidad)

        base = fr.convert("RGBA")
        combinado = Image.alpha_composite(base, overlay)
        return combinado.convert("RGB")


class Rastreador:
    """
    Rastreador opcional de rostro/ojos/sable. Funciona en modo ligero sin bloquear
    el render cuando no hay modelos pesados instalados.
    """

    def __init__(self, ojos=None, sable=None, carpeta_modelos=None):
        self.ojos = (ojos if isinstance(ojos, tuple) else color_de(ojos)) if ojos else None
        self.sable = (sable if isinstance(sable, tuple) else color_de(sable)) if sable else None
        self.ok = bool(self.ojos or self.sable)
        self.motivo = "" if self.ok else "Sin efectos de rastreo activos."

    def pintar(self, fr, arr, t, on_o=False, on_s=False):
        if not self.ok or (not on_o and not on_s):
            return fr
        w, h = fr.size
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        pulso = 0.75 + 0.25 * math.sin(t * 14.0)

        if on_o and self.ojos:
            r, g, b = self.ojos
            y_ojos = int(h * 0.34)
            sep = int(w * 0.08)
            rad = max(6, int(w * 0.018))
            for x_o in (w // 2 - sep, w // 2 + sep):
                draw.ellipse([x_o - rad * 2, y_ojos - rad, x_o + rad * 2, y_ojos + rad],
                             fill=(r, g, b, int(110 * pulso)))
                draw.ellipse([x_o - rad, y_ojos - rad // 2, x_o + rad, y_ojos + rad // 2],
                             fill=(255, 255, 255, int(200 * pulso)))

        if on_s and self.sable:
            r, g, b = self.sable
            x0, y0 = int(w * 0.72), int(h * 0.78)
            x1, y1 = int(w * 0.36), int(h * 0.24)
            draw.line([(x0, y0), (x1, y1)], fill=(r, g, b, int(130 * pulso)), width=max(10, int(w * 0.025)))
            draw.line([(x0, y0), (x1, y1)], fill=(255, 255, 255, int(220 * pulso)), width=max(4, int(w * 0.009)))

        return Image.alpha_composite(fr.convert("RGBA"), overlay).convert("RGB")