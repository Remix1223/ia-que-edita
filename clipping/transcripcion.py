"""
Transcripción con marca de tiempo por palabra: [{"t0": s, "t1": s, "w": "palabra"}, ...]

Orden de intento: faster-whisper local (pip install faster-whisper)  ->  Groq Whisper (la clave que
Luna ya usa). Si ninguna está disponible devuelve [] y el clip sale sin subtítulos (no se rompe).
"""
import os
import subprocess
import tempfile

from .utilidades import duracion, ffmpeg

TROZO = 15 * 60          # segundos por pedido a Groq (límite de 25 MB por archivo)


def _audio_mp3(ruta, inicio, dur, destino):
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", str(inicio), "-t", str(dur), "-i", str(ruta),
                    "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", destino],
                   check=True, capture_output=True, timeout=600)


def _local(ruta, inicio, fin):
    from faster_whisper import WhisperModel
    modelo = WhisperModel(os.getenv("WHISPER_LOCAL", "small"), compute_type="int8")
    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, "a.mp3")
        _audio_mp3(ruta, inicio, fin - inicio, wav)
        segs, _ = modelo.transcribe(wav, word_timestamps=True, vad_filter=True,
                                    language=os.getenv("WHISPER_IDIOMA") or None)
        return [{"t0": inicio + w.start, "t1": inicio + w.end, "w": w.word.strip()}
                for s in segs for w in (s.words or []) if w.word.strip()]


def _groq(ruta, inicio, fin, client):
    out = []
    t = inicio
    with tempfile.TemporaryDirectory() as tmp:
        while t < fin:
            dur = min(TROZO, fin - t)
            mp3 = os.path.join(tmp, f"a{int(t)}.mp3")
            _audio_mp3(ruta, t, dur, mp3)
            with open(mp3, "rb") as f:
                r = client.audio.transcriptions.create(
                    file=(os.path.basename(mp3), f.read()), model="whisper-large-v3-turbo",
                    response_format="verbose_json", timestamp_granularities=["word"],
                    language=os.getenv("WHISPER_IDIOMA") or None)
            palabras = getattr(r, "words", None) or (r.get("words") if isinstance(r, dict) else None) or []
            for w in palabras:
                g = (lambda k: w[k] if isinstance(w, dict) else getattr(w, k))
                txt = str(g("word")).strip()
                if txt:
                    out.append({"t0": t + float(g("start")), "t1": t + float(g("end")), "w": txt})
            t += dur
    return out


def transcribir(ruta, inicio=0.0, fin=None, client=None, progreso=None) -> list:
    fin = fin or duracion(ruta)
    if progreso:
        progreso("Transcribiendo el audio…")
    for intento in ("local", "groq"):
        try:
            if intento == "local":
                return _local(ruta, inicio, fin)
            if client is not None:
                return _groq(ruta, inicio, fin, client)
        except Exception:  # noqa: BLE001
            continue
    return []
