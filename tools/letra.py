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
import os
import tempfile
from pathlib import Path

CACHE = Path(tempfile.gettempdir()) / "luna_letra"
MODELO = os.getenv("LUNA_WHISPER_LOCAL", "small")      # ya descargado en la caché de huggingface
VERSION = 3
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
                                   local_files_only=True)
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


def palabras(ruta, idioma=None, progreso=None, desde=0.0, dur=None) -> dict:
    """Palabras con tiempos (segundos DE LA CANCIÓN). desde/dur: solo ese tramo (más rápido)."""
    if es_beat_generado(ruta):
        return {"hay_voz": False, "palabras": [], "motivo": "es un beat instrumental generado por Luna"}
    st = os.stat(ruta)
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{idioma}|{desde}|{dur}|{MODELO}|{VERSION}"
                         .encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / f"{clave}.json"
    if cache.is_file():
        return json.loads(cache.read_text(encoding="utf-8"))
    if progreso:
        progreso("Escuchando la letra de la canción (en tu PC)…")
    from faster_whisper.audio import decode_audio
    audio = decode_audio(str(ruta), sampling_rate=16000)
    a = int(max(0.0, desde) * 16000)
    audio = audio[a: a + int(dur * 16000)] if dur else audio[a:]
    segs, inf = _cargar().transcribe(audio, language=idioma, word_timestamps=True, vad_filter=True,
                                     condition_on_previous_text=False, beam_size=1)
    segs = list(segs)
    if sum(len(s.words or []) for s in segs) < MIN_PALABRAS * 2:
        # el detector de voz (VAD) a veces tira las voces CANTADAS con música encima: se escucha todo
        segs, inf = _cargar().transcribe(audio, language=idioma, word_timestamps=True, vad_filter=False,
                                         condition_on_previous_text=False, beam_size=1)
        segs = list(segs)
    out, total, descartadas = [], 0, 0
    for s in segs:
        for w in s.words or []:
            total += 1
            ok = s.no_speech_prob <= MAX_NO_VOZ and (w.probability or 0) >= MIN_PROB and w.word.strip()
            if ok:
                out.append({"w": w.word.strip(), "t0": round(w.start + desde, 3), "t1": round(w.end + desde, 3),
                            "p": round(w.probability, 2)})
            else:
                descartadas += 1
    _afinar_inicios(out, audio, desde)
    hay = len(out) >= MIN_PALABRAS
    r = {"hay_voz": hay, "palabras": out if hay else [], "idioma": inf.language,
         "motivo": (f"{len(out)} palabras claras" if hay else
                    f"no se oye voz clara (solo {len(out)} palabras seguras de {total})")}
    cache.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    return r
