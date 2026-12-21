"""
De un video largo (podcast, stream, clase, vlog de 1 hora) saca los MEJORES momentos como clips cortos,
ya verticales, siguiendo a quien habla, con subtítulos y título.

    from tools import clips as CL
    r = CL.hacer_clips("podcast.mp4", n=6, llm_json=llm)     # -> {"clips": [{"archivo","inicio","fin","titulo"}], ...}

Cómo elige los momentos:
  · con IA (Gemini/Groq) y la transcripción: le pide los momentos con mejor gancho (frase fuerte al inicio,
    historia completa, final que deja algo) y respeta el inicio/fin de frase;
  · sin IA: por la energía del audio, cuántas palabras se dicen y risas/preguntas.
"""
import os
import re
import subprocess
from pathlib import Path

import numpy as np

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

RISAS = ("jaja", "jajaja", "jeje", "risa", "jajajaja", "haha", "lol")


def _mm(t):
    return f"{int(t // 60)}:{int(t % 60):02d}"


def _energia(ruta, sr=8000):
    p = subprocess.run([FFMPEG, "-v", "error", "-i", str(ruta), "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
                       capture_output=True, timeout=3600)
    a = np.frombuffer(p.stdout, np.int16).astype(np.float32) / 32768.0
    n = len(a) // sr
    if n == 0:
        return np.zeros(1)
    return np.sqrt((a[: n * sr].reshape(n, sr) ** 2).mean(axis=1) + 1e-12)       # energía por segundo


def _ajustar_a_frases(a, b, palabras):
    """Que el clip empiece al inicio de una frase y termine al final de otra (no a media palabra)."""
    if not palabras:
        return a, b
    inicios = [p["t0"] for i, p in enumerate(palabras)
               if i == 0 or p["t0"] - palabras[i - 1]["t1"] > 0.45 or str(palabras[i - 1]["w"])[-1:] in ".?!"]
    finales = [p["t1"] for i, p in enumerate(palabras)
               if i == len(palabras) - 1 or palabras[i + 1]["t0"] - p["t1"] > 0.45 or str(p["w"])[-1:] in ".?!"]
    if inicios:
        a2 = min(inicios, key=lambda t: abs(t - a))
        if abs(a2 - a) < 6:
            a = a2
    if finales:
        b2 = min(finales, key=lambda t: abs(t - b))
        if abs(b2 - b) < 6:
            b = b2
    return max(0.0, a - 0.15), b + 0.25


def momentos_heuristica(ruta, n, largo_min, largo_max, palabras=None):
    """Sin IA: ventanas con más energía, más palabras y risas/preguntas. -> [(inicio, fin, titulo)]"""
    e = _energia(ruta)
    dur = len(e)
    largo = int((largo_min + largo_max) / 2)
    if dur <= largo + 2:
        return [(0.0, float(dur), "")]
    dens = np.zeros(dur)
    extra = np.zeros(dur)
    for p in palabras or []:
        i = int(p["t0"])
        if 0 <= i < dur:
            dens[i] += 1
            w = str(p["w"]).lower()
            if any(r in w for r in RISAS) or w.endswith("?"):
                extra[i] += 3
    k = np.ones(largo)
    ener = np.convolve(e / (e.mean() + 1e-9), k, "valid")
    var = np.convolve(np.abs(np.diff(e, prepend=e[0])) / (e.mean() + 1e-9), k, "valid")
    pal = np.convolve(dens, k, "valid")
    ex = np.convolve(extra, k, "valid")
    punt = ener / ener.max() + var / (var.max() + 1e-9) + (pal / (pal.max() + 1e-9) if pal.max() else 0) + \
        (ex / (ex.max() + 1e-9) if ex.max() else 0)
    elegidos = []
    orden = np.argsort(-punt)
    for i in orden:
        if all(abs(int(i) - a) > largo for a, _b, _t in elegidos):
            a, b = _ajustar_a_frases(float(i), float(i + largo), palabras)
            elegidos.append((a, b, ""))
        if len(elegidos) >= n:
            break
    return sorted(elegidos)


def momentos_ia(palabras, dur, n, largo_min, largo_max, llm_json):
    """Con IA: los momentos con mejor gancho. -> [(inicio, fin, titulo)]"""
    lineas, frase, t0 = [], [], None
    for p in palabras:
        t0 = p["t0"] if t0 is None else t0
        frase.append(str(p["w"]))
        if len(frase) >= 14 or str(p["w"])[-1:] in ".?!":
            lineas.append(f"[{t0:.0f}] " + " ".join(frase))
            frase, t0 = [], None
    if frase:
        lineas.append(f"[{t0:.0f}] " + " ".join(frase))
    texto = "\n".join(lineas)
    sistema = (f"Eres editor de clips virales (TikTok, Reels, Shorts). Te paso la transcripción de un video largo con "
               f"el segundo de cada frase. Elige los {n} MEJORES momentos para clips de {largo_min:.0f} a "
               f"{largo_max:.0f} segundos: que empiecen con una frase fuerte (gancho), se entiendan solos y "
               f"terminen bien. No se pueden encimar. Devuelve SOLO JSON: "
               '{"clips":[{"inicio":segundo,"fin":segundo,"titulo":"máximo 6 palabras, llamativo, en español",'
               '"por_que":"corto"}]} ordenados del mejor al peor.')
    out = []
    # en videos muy largos, por partes de ~25 min para no pasarse del límite de la IA
    max_chars = 14000
    trozos = [texto] if len(texto) <= max_chars else \
        ["\n".join(lineas[i:i + 260]) for i in range(0, len(lineas), 260)]
    por_trozo = max(1, int(np.ceil(n / len(trozos))) + (1 if len(trozos) > 1 else 0))
    for tz in trozos:
        try:
            r = llm_json(sistema.replace(f"los {n} MEJORES", f"los {por_trozo} MEJORES"), tz[:max_chars], 1500)
        except Exception:  # noqa: BLE001
            r = None
        for c in (r or {}).get("clips", []) if isinstance(r, dict) else []:
            try:
                a, b = float(c["inicio"]), float(c["fin"])
            except (KeyError, TypeError, ValueError):
                continue
            if b - a < largo_min * 0.7:
                b = a + largo_min
            if b - a > largo_max * 1.2:
                b = a + largo_max
            if 0 <= a < dur and b <= dur + 1:
                a, b = _ajustar_a_frases(a, min(b, dur), palabras)
                if all(b <= x[0] or a >= x[1] for x in out):
                    out.append((a, b, str(c.get("titulo") or "").strip()[:60]))
    return sorted(out[: max(n, 1)])[:n] if len(out) <= n else sorted(out[:n])


def hacer_clips(ruta, n=5, largo_min=20.0, largo_max=60.0, salida=None, llm_json=None, llm_vision=None,
                progreso=None, limpiar=True, portada=False, subtitulos=True, estilo_subs="color"):
    """
    -> {"clips": [{"archivo","inicio","fin","titulo","portada"}], "carpeta", "avisos", "metodo"}
    """
    from tools import editor_video as ED
    from tools import reencuadre as RE
    avisos = []
    d = RE.info(ruta)
    dur = d["dur"]
    carpeta = Path(salida or (ED.SALIDA / ("clips_" + re.sub(r"[^\w-]", "_", Path(ruta).stem)[:30])))
    carpeta.mkdir(parents=True, exist_ok=True)
    palabras = []
    if d["audio"]:
        try:
            palabras = ED.transcribir(ruta, progreso)
        except Exception as e:  # noqa: BLE001
            avisos.append(f"Sin transcripción ({str(e)[:90]}): elijo los momentos por el audio y sin subtítulos.")
    if progreso:
        progreso(f"Buscando los {n} mejores momentos de los {dur / 60:.0f} min…")
    momentos, metodo = [], "audio"
    if llm_json is not None and len(palabras) >= 40:
        momentos = momentos_ia(palabras, dur, n, largo_min, largo_max, llm_json)
        metodo = "ia"
    if len(momentos) < n:
        extra = momentos_heuristica(ruta, n * 2, largo_min, largo_max, palabras)
        for m in extra:
            if len(momentos) >= n:
                break
            if all(m[1] <= x[0] or m[0] >= x[1] for x in momentos):
                momentos.append(m)
        momentos.sort()
    res = []
    for k, (a, b, titulo) in enumerate(momentos, 1):
        if progreso:
            progreso(f"Armando el clip {k} de {len(momentos)} ({_mm(a)}–{_mm(b)})…")
        base = carpeta / f"clip{k:02d}"
        try:
            crudo = str(base) + "_crudo.mp4"
            subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{a:.2f}", "-t", f"{b - a:.2f}", "-i", str(ruta),
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-b:a", "192k",
                            crudo], check=True, capture_output=True, timeout=1800)
            fuente = crudo
            if limpiar and d["audio"]:
                try:
                    from tools import limpieza as LZ
                    trozo = [dict(p, t0=p["t0"] - a, t1=p["t1"] - a) for p in palabras if a <= p["t0"] < b]
                    fuente, _inf = LZ.limpiar(crudo, str(base) + "_limpio.mp4", palabras=trozo or None)
                except Exception as e:  # noqa: BLE001
                    avisos.append(f"Clip {k}: no lo pude limpiar ({str(e)[:60]}).")
            try:
                fuente, _desc = RE.reencuadrar(fuente, str(base) + "_vertical.mp4", modo="auto", progreso=progreso)
            except Exception as e:  # noqa: BLE001
                avisos.append(f"Clip {k}: vertical con fondo borroso ({str(e)[:60]}).")
            r = ED.editar(fuente, ("vertical",), progreso=progreso, llm_json=llm_json, llm_vision=llm_vision,
                          subtitulos=subtitulos and bool(palabras), estilo_subs=estilo_subs, posicion_subs="centro",
                          zoom="suave", transiciones="ninguna", ritmo="normal", emojis=True, stickers=False,
                          memes="ninguna", titulo=titulo or "", salida=str(carpeta), semilla=k)
            arch = r["archivos"].get("vertical") or next(iter(r["archivos"].values()))
            nombre = re.sub(r"[^\w]+", "_", titulo or "momento")[:30]
            final = carpeta / f"clip{k:02d}_{nombre}.mp4"
            os.replace(arch, final)
            item = {"archivo": str(final), "inicio": round(a, 1), "fin": round(b, 1), "titulo": titulo}
            if portada:
                try:
                    from tools import portada as PO
                    item["portada"] = PO.crear(str(final), titulo, carpeta, formatos=("vertical",))["vertical"]
                except Exception as e:  # noqa: BLE001
                    avisos.append(f"Clip {k}: sin portada ({str(e)[:60]}).")
            res.append(item)
        except Exception as e:  # noqa: BLE001
            avisos.append(f"Clip {k} ({_mm(a)}–{_mm(b)}) falló: {str(e)[:100]}")
        finally:
            for suf in ("_crudo.mp4", "_limpio.mp4", "_vertical.mp4"):
                try:
                    os.remove(str(base) + suf)
                except OSError:
                    pass
    return {"clips": res, "carpeta": str(carpeta), "avisos": avisos, "metodo": metodo}
