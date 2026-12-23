"""
LETRA DE LA CANCIÓN palabra por palabra, en la PC (faster-whisper): no gasta peticiones de ninguna API.

    from tools import letra
    r = letra.palabras("cancion.mp3")
    # {"hay_voz": True, "palabras": [{"w": "winner", "t0": 12.31, "t1": 12.80, "p": 0.93}, ...], "motivo": "..."}

¿Tiene voz? Whisper, con una pista instrumental, «inventa» palabras con muy poca seguridad. Se queda solo con las
palabras de tramos que Whisper cree que son habla (no_speech_prob bajo) y con buena probabilidad; si quedan muy
pocas, la canción se trata como instrumental y NO se le pone letra (mejor nada que palabras inventadas).
Los beats que genera Luna (tools/ritmos.py) son instrumentales: ni se transcriben.
"""
import hashlib
import json
import re
import os
import tempfile
from pathlib import Path

CACHE = Path(tempfile.gettempdir()) / "luna_letra"
# «base» y no «small»: probado con Gold en esta PC (8 GB), «small» ni siquiera carga con ~1 GB libre (mkl_malloc
# falla) y «base» saca la letra reconocible con un pico de ~340 MB. LUNA_WHISPER_LOCAL=small para cambiarlo.
MODELO = os.getenv("LUNA_WHISPER_LOCAL", "base")       # ya descargado en la caché de huggingface
# al CARGAR reserva bastante más de lo que después usa (medido: pasó con 499 MB libres y falló al cargar)
NECESITA_MB = {"tiny": 450, "base": 700, "small": 1500, "medium": 3000}
VERSION = 12
MIN_PALABRAS = 4
MIN_PROB = 0.45
MAX_NO_VOZ = 0.6
_modelo = None


def _cargar():
    global _modelo
    if _modelo is None:
        from faster_whisper import WhisperModel
        try:          # sin preguntar a internet: el modelo ya está en la caché (si no, tardaba ~1,5 min en revisar)
            _modelo = WhisperModel(MODELO, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4,
                                   local_files_only=True, num_workers=1)
        except Exception:  # noqa: BLE001  (primera vez: se descarga)
            _modelo = WhisperModel(MODELO, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
    return _modelo


def es_beat_generado(ruta) -> bool:
    try:
        from tools import ritmos
        return Path(ruta).resolve().parent == Path(ritmos.CACHE).resolve()
    except Exception:  # noqa: BLE001
        return False


def _afinar_inicios(ws, audio, desde):
    """Whisper adelanta ~0,2-0,4 s la PRIMERA palabra después de un silencio. Se corre al instante en que sube la
    energía en la banda de la voz (300-3400 Hz) cerca de ese punto."""
    import numpy as np
    from scipy.signal import butter, sosfilt
    if not ws:
        return
    sos = butter(4, [300, 3400], btype="bandpass", fs=16000, output="sos")
    banda = sosfilt(sos, audio.astype(np.float32))
    hop = 160                                             # 10 ms
    n = len(banda) // hop
    e = 10 * np.log10(np.mean(banda[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-10)
    previo = -1.0
    for w in ws:
        t0 = w["t0"] - desde
        if t0 - previo >= 0.25:                           # empieza frase (o hubo pausa)
            a, b = int((t0 - 0.4) * 100), int((t0 + 0.5) * 100)
            if a >= 0 and b < n:
                base = np.median(e[a: int(t0 * 100)])
                ventana = e[int((t0 - 0.05) * 100): b]
                sube = np.nonzero(ventana > base + 6)[0]
                if len(sube):
                    nuevo = (int((t0 - 0.05) * 100) + int(sube[0])) / 100.0
                    if nuevo < w["t1"] - desde - 0.08:
                        w["t0"] = round(nuevo + desde, 3)
        previo = w["t1"] - desde


def _juntar(segs, desde, max_no_voz, pistas):
    """Palabras que pasan los filtros. pistas = palabras del título («gold»): si Whisper oye algo que empieza igual
    («Goldhorn») se acepta como esa palabra, aunque dude (es el grito del estribillo)."""
    out, total = [], 0
    for s in segs:
        for w in s.words or []:
            total += 1
            txt = w.word.strip()
            limpio = re.sub(r"[^a-z]", "", txt.lower())
            pista = next((p for p in pistas if len(p) >= 3 and limpio.startswith(p) and len(limpio) <= len(p) + 5), None)
            ok = txt and s.no_speech_prob <= max_no_voz and (w.probability or 0) >= MIN_PROB
            if pista and not ok and s.no_speech_prob <= 0.95:
                txt, ok = pista.capitalize() + "!", True
            if ok:
                out.append({"w": txt, "t0": round(w.start + desde, 3), "t1": round(w.end + desde, 3),
                            "p": round(w.probability, 2)})
    return out, total


def _rellenar(base, otras, desde, largo, hueco=1.2):
    """base + las palabras de «otras» que caen en huecos de más de «hueco» s sin palabras en base."""
    bordes = [desde - 99] + [w["t0"] for w in base] + [desde + largo + 99]
    huecos = [(a, b) for a, b in zip(bordes, bordes[1:]) if b - a >= hueco]
    extra = [w for w in otras if any(a + 0.3 <= w["t0"] <= b - 0.3 for a, b in huecos)]
    return sorted(base + extra, key=lambda w: w["t0"])


def soltar():
    """Saca el modelo de la memoria (se vuelve a cargar la próxima vez: ~2 s)."""
    global _modelo
    _modelo = None
    from tools import memoria
    memoria.liberar()


def _tramo(ruta, desde, dur):
    """Solo el tramo de la canción que se usa, decodificado por ffmpeg a 16 kHz mono (no la canción entera)."""
    import subprocess
    import numpy as np
    import imageio_ffmpeg
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-ss", f"{max(0.0, desde):.3f}", "-i", str(ruta)]
    if dur:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=300,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or len(r.stdout) < 3200:       # sin esto, un error se guardaba como «no se oye voz»
        motivo = r.stderr.decode("utf-8", "replace").strip()[-200:] or "el tramo salió vacío"
        raise RuntimeError(f"no se pudo leer el audio de la canción ({motivo})")
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def palabras(ruta, idioma=None, progreso=None, desde=0.0, dur=None, pistas=()) -> dict:
    """Palabras con tiempos (segundos DE LA CANCIÓN). desde/dur: solo ese tramo (más rápido).
    pistas: palabras del título de la canción (ayudan a no perder el grito del estribillo)."""
    pistas = tuple(sorted({re.sub(r"[^a-z]", "", str(p).lower()) for p in pistas} - {""}))
    if es_beat_generado(ruta):
        return {"hay_voz": False, "palabras": [], "motivo": "es un beat instrumental generado por Luna"}
    st = os.stat(ruta)
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{idioma}|{desde}|{dur}|{MODELO}|{VERSION}|{pistas}"
                         .encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / f"{clave}.json"
    if cache.is_file():
        return json.loads(cache.read_text(encoding="utf-8"))
    if progreso:
        progreso("Escuchando la letra de la canción (en tu PC)…")
    from tools import memoria
    with memoria.paso("whisper", NECESITA_MB.get(MODELO, 600), "escuchar la letra de la canción"):
        try:
            r = _transcribir(ruta, idioma, desde, dur, pistas)
        except RuntimeError as e:
            if "alloc" in str(e).lower():          # mkl_malloc: el aviso claro, no el error de adentro
                raise memoria.PocaMemoria(memoria.sin_memoria("escuchar la letra de la canción")) from e
            raise
        finally:
            soltar()                       # el modelo no se queda ocupando memoria para Remotion y el render
    cache.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    return r


def _transcribir(ruta, idioma, desde, dur, pistas):
    audio = _tramo(ruta, desde, dur)
    segs, inf = _cargar().transcribe(audio, language=idioma, word_timestamps=True, vad_filter=True,
                                     condition_on_previous_text=False, beam_size=1, temperature=0.0)
    out, total = _juntar(list(segs), desde, MAX_NO_VOZ, pistas)
    # el detector de voz (VAD) y la «probabilidad de que no haya voz» de Whisper tiran partes CANTADAS con música
    # encima (a veces justo el grito del estribillo). Se vuelve a escuchar SOLO cada hueco (> 1,2 s sin palabras),
    # sin VAD, en trozos de hasta 8 s (con ventanas largas Whisper a veces no devuelve nada). Liviano: solo lo que falta.
    largo = len(audio) / 16000
    bordes = [0.0] + [w["t0"] - desde for w in out] + [largo]
    huecos = [(max(0.0, a - 0.5), min(largo, b + 0.3)) for a, b in zip(bordes, bordes[1:]) if b - a >= 1.2]
    extra, n2 = [], 0
    for a, b in huecos:
        t = a
        while t < b - 0.4:
            fin = min(b, t + 8.0)                     # 8 s: con ventanas más largas sale vacío
            sg, _i = _cargar().transcribe(audio[int(t * 16000): int(fin * 16000)], language=idioma,
                                          word_timestamps=True, vad_filter=False, condition_on_previous_text=False,
                                          beam_size=1, temperature=0.0, no_speech_threshold=None)   # que no los tire él solo
            ws, n = _juntar(list(sg), desde + t, 0.9, pistas)
            n2 += n
            extra += [w for w in ws if all(abs(w["t0"] - v["t0"]) > 0.15 for v in extra)]
            t = fin
    out = _rellenar(out, extra, desde, largo)
    total = max(total, n2)
    _afinar_inicios(out, audio, desde)
    hay = len(out) >= MIN_PALABRAS
    r = {"hay_voz": hay, "palabras": out if hay else [], "idioma": inf.language,
         "motivo": (f"{len(out)} palabras claras" if hay else
                    f"no se oye voz clara (solo {len(out)} palabras seguras de {total})")}
    return r
