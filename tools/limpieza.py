"""
Limpieza de videos donde la gente habla, y subtítulos traducidos.

    from tools import limpieza as LZ
    ruta, info = LZ.limpiar("podcast.mp4", "podcast_limpio.mp4")   # quita «eh», «este», repeticiones y silencios
                                                                    # + audio parejo y sin ruido
    palabras = LZ.traducir(palabras, "en", llm_json)                # subtítulos en otro idioma, con sus tiempos

Para encontrar las muletillas necesita la transcripción (GROQ_API_KEY). Sin ella, igual deja el audio limpio
y quita los silencios largos.
"""
import re
import subprocess
from pathlib import Path

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

# muletillas (sin tildes). Las de varias palabras se buscan como frase.
MULETILLAS = {"eh", "ehh", "ehhh", "em", "emm", "mmm", "mm", "hmm", "ehm", "este", "esteee", "ah", "ahh",
              "uh", "um", "umm", "erm", "o sea", "osea", "pues pues", "bueno bueno", "digamos", "tipo que"}
# «este» solo es muletilla si va suelto (no «este video»): se revisa la palabra siguiente
NO_DESPUES_DE_ESTE = {"video", "es", "fue", "año", "ano", "dia", "mes", "lugar", "tipo", "caso", "momento",
                      "producto", "libro", "juego", "tema", "chico", "señor", "senor", "canal", "proyecto"}


def _n(t):
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFD", str(t).lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9ñ ]", "", t).strip()


def cortes_muletillas(palabras):
    """-> lista de (inicio, fin) a quitar: muletillas y palabras repetidas seguidas («que que», «el el»)."""
    quitar = []
    ws = [_n(p.get("w", "")) for p in palabras]
    i = 0
    while i < len(palabras):
        w = ws[i]
        sig = ws[i + 1] if i + 1 < len(ws) else ""
        dos = f"{w} {sig}".strip()
        p = palabras[i]
        if dos in MULETILLAS and i + 1 < len(palabras):
            quitar.append((p["t0"], palabras[i + 1]["t1"]))
            i += 2
            continue
        hueco = (palabras[i + 1]["t0"] - p["t1"]) if i + 1 < len(palabras) else 1.0
        # «este» solo es muletilla si va suelto: «este… pues» (con pausa), no «este video»
        es_mul = w in MULETILLAS and not (w == "este" and (sig in NO_DESPUES_DE_ESTE or hueco < 0.25))
        if es_mul:
            quitar.append((p["t0"], p["t1"]))
        elif sig and w == sig and len(w) <= 6 and palabras[i + 1]["t0"] - p["t1"] < 0.6:   # «que que»
            quitar.append((p["t0"], palabras[i + 1]["t0"]))
        i += 1
    # se juntan los que están pegados y se deja un respiro de 30 ms a cada lado
    quitar.sort()
    unidos = []
    for a, b in quitar:
        a, b = a + 0.03, b - 0.03
        if b - a < 0.08:
            continue
        if unidos and a - unidos[-1][1] < 0.15:
            unidos[-1] = (unidos[-1][0], max(unidos[-1][1], b))
        else:
            unidos.append((a, b))
    return unidos


def silencios(ruta, minimo=0.7, ruido="-32dB"):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(ruta), "-af", f"silencedetect=noise={ruido}:d={minimo:.2f}",
                        "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="ignore",
                       timeout=1800)
    ini = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    fin = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    md = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    dur = int(md[1]) * 3600 + int(md[2]) * 60 + float(md[3]) if md else 0.0
    sil = [(a + 0.15, b - 0.15) for a, b in zip(ini, fin + [dur] * (len(ini) - len(fin))) if b - a > 0.45]
    return sil, dur


def _quedan(cortes, dur):
    cortes = sorted((max(0.0, a), min(dur, b)) for a, b in cortes if b > a)
    keep, t = [], 0.0
    for a, b in cortes:
        if a - t > 0.05:
            keep.append((t, a))
        t = max(t, b)
    if dur - t > 0.05:
        keep.append((t, dur))
    return keep


def cortar(ruta, destino, quitar, dur, audio_limpio=True):
    """Quita los tramos (inicio, fin) y une lo que queda, con mini-fundidos de audio para que no se oiga el corte."""
    keep = _quedan(quitar, dur)
    if not keep:
        raise RuntimeError("no quedaría nada del video")
    partes, etq = [], ""
    for i, (a, b) in enumerate(keep):
        partes.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]")
        partes.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,"
                      f"afade=t=in:d=0.015,afade=t=out:st={max(0.0, b - a - 0.015):.3f}:d=0.015[a{i}]")
        etq += f"[v{i}][a{i}]"
    partes.append(f"{etq}concat=n={len(keep)}:v=1:a=1[v][ac]")
    af = "[ac]highpass=f=80,afftdn=nf=-25,loudnorm=I=-16:TP=-1.5:LRA=11[a]" if audio_limpio else "[ac]anull[a]"
    partes.append(af)
    Path(destino).parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(ruta), "-filter_complex", ";".join(partes),
                        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                        str(destino)], capture_output=True, timeout=3600)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="ignore")[-300:])
    return str(destino), keep


def limpiar(ruta, destino, palabras=None, idioma=None, quitar_silencios=True, progreso=None):
    """
    Quita muletillas, repeticiones y silencios largos, y deja el audio parejo y sin ruido.
    -> (ruta, {"muletillas": n, "silencios": n, "segundos": quitados, "aviso": ""})
    """
    info = {"muletillas": 0, "silencios": 0, "segundos": 0.0, "aviso": ""}
    if palabras is None:
        try:
            from tools import editor_video as ED
            palabras = ED.transcribir(ruta, progreso, idioma)
        except Exception as e:  # noqa: BLE001
            palabras = []
            info["aviso"] = f"no quité muletillas ({str(e)[:80]})"
    if progreso:
        progreso("Quitando los «eh», las repeticiones y los silencios…")
    m = cortes_muletillas(palabras or [])
    sil, dur = silencios(ruta) if quitar_silencios else ([], 0.0)
    if not dur:
        from tools import editor_libre as EL
        dur = EL.info(ruta)["dur"]
    info["muletillas"], info["silencios"] = len(m), len(sil)
    r, keep = cortar(ruta, destino, m + sil, dur)
    info["segundos"] = round(dur - sum(b - a for a, b in keep), 1)
    return r, info


# ----------------------------------------------------------------------------
# Subtítulos traducidos
# ----------------------------------------------------------------------------

IDIOMAS = {"es": "español", "en": "inglés", "pt": "portugués", "fr": "francés", "it": "italiano", "de": "alemán",
           "ja": "japonés", "ko": "coreano"}


def frases(palabras, max_pal=9, pausa=0.55):
    out, act = [], []
    for p in palabras:
        if act and (len(act) >= max_pal or p["t0"] - act[-1]["t1"] > pausa or str(act[-1]["w"])[-1:] in ".?!"):
            out.append(act)
            act = []
        act.append(p)
    if act:
        out.append(act)
    return out


def traducir(palabras, destino="es", llm_json=None):
    """
    Traduce los subtítulos frase por frase y reparte los tiempos entre las palabras nuevas.
    -> palabras traducidas [{"w","t0","t1"}] (las mismas si no hay IA).
    """
    if llm_json is None or not palabras:
        return palabras
    grupos = frases(palabras)
    textos = [" ".join(str(p["w"]) for p in g) for g in grupos]
    salida = []
    lote = 40
    for k in range(0, len(textos), lote):
        trozo = textos[k:k + lote]
        sistema = (f"Traduce cada frase al {IDIOMAS.get(destino, destino)}, natural y corta, como subtítulos. "
                   'Devuelve SOLO JSON: {"t":["frase traducida", ...]} con el MISMO número de frases y en el mismo orden.')
        usuario = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(trozo))
        try:
            r = llm_json(sistema, usuario, 2500)
            tr = [str(x) for x in (r or {}).get("t", [])] if isinstance(r, dict) else []
        except Exception:  # noqa: BLE001
            tr = []
        if len(tr) != len(trozo):
            tr = trozo                                   # si no cuadra, se queda el original en esa parte
        salida += tr
    if salida == textos:                                 # la IA no tradujo nada: los mismos subtítulos
        return palabras
    out = []
    for g, tx in zip(grupos, salida):
        ws = tx.split()
        if not ws:
            continue
        a, b = g[0]["t0"], g[-1]["t1"]
        largo = [max(1, len(w)) for w in ws]
        tot = float(sum(largo))
        t = a
        for w, L in zip(ws, largo):
            d = (b - a) * L / tot
            out.append({"w": w, "t0": round(t, 3), "t1": round(t + d, 3)})
            t += d
    return out
