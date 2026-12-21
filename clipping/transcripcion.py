"""
Transcripción con marca de tiempo por palabra: [{"t0": s, "t1": s, "w": "palabra"}, ...]

Orden de intento (lo más rápido primero):
  1. Groq Whisper (la clave que Luna ya usa): rápido, en trozos de 10 min, con progreso "3/8".
  2. faster-whisper local (pip install faster-whisper): modelo "base" por defecto (WHISPER_LOCAL
     para cambiarlo), en trozos de 5 min con progreso. Si va demasiado lento para la duración del
     video, se rinde a tiempo y el análisis sigue sin voz (audio + movimiento + chat).
Si nada funciona devuelve [] y los clips salen igual, solo que sin subtítulos (no se rompe).
"""
import os
import subprocess
import tempfile
import time

from .utilidades import duracion, ffmpeg

TROZO_GROQ = 10 * 60      # segundos por pedido a Groq (bien por debajo del límite de 25 MB)
TROZO_LOCAL = 5 * 60      # segundos por trozo con el modelo local (para poder mostrar progreso)
LIMITE_LOCAL = float(os.getenv("WHISPER_LIMITE", 240))   # segundos máximos para el modelo local

_MODELO = None


def _log(msg):
    try:
        with open("clipping.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + "[transcripcion] " + msg + "\n")
    except OSError:
        pass


def _audio_mp3(ruta, inicio, dur, destino):
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", str(inicio), "-t", str(dur), "-i", str(ruta),
                    "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", destino],
                   check=True, capture_output=True, timeout=600)


def _mm(s):
    s = int(s)
    return f"{s // 60}:{s % 60:02d}"


def _trozos(inicio, fin, tam):
    t = inicio
    while t < fin - 0.5:
        yield t, min(tam, fin - t)
        t += tam


def _groq(ruta, inicio, fin, client, progreso):
    out = []
    lista = list(_trozos(inicio, fin, TROZO_GROQ))
    with tempfile.TemporaryDirectory() as tmp:
        for i, (t, dur) in enumerate(lista, 1):
            if progreso and len(lista) > 1:
                progreso(f"Transcribiendo el audio… {i}/{len(lista)}")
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
    return out


def _modelo_local():
    global _MODELO
    if _MODELO is None:
        from faster_whisper import WhisperModel
        hilos = max(1, (os.cpu_count() or 2))
        _MODELO = WhisperModel(os.getenv("WHISPER_LOCAL", "base"), device="cpu",
                               compute_type="int8", cpu_threads=hilos)
    return _MODELO


class _Lento(Exception):
    pass


def _local(ruta, inicio, fin, progreso):
    if progreso:
        progreso("Preparando el reconocimiento de voz (la primera vez descarga el modelo)…")
    modelo = _modelo_local()
    out = []
    total = fin - inicio
    t_ini = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        for t, dur in _trozos(inicio, fin, TROZO_LOCAL):
            hecho = t - inicio
            if progreso:
                progreso(f"Transcribiendo el audio… {_mm(hecho)} de {_mm(total)}")
            mp3 = os.path.join(tmp, "a.mp3")
            _audio_mp3(ruta, t, dur, mp3)
            segs, _ = modelo.transcribe(mp3, word_timestamps=True, vad_filter=True, beam_size=1,
                                        language=os.getenv("WHISPER_IDIOMA") or None)
            for s in segs:
                for w in (s.words or []):
                    if w.word.strip():
                        out.append({"t0": t + w.start, "t1": t + w.end, "w": w.word.strip()})
                # ¿Va a tardar demasiado? Se calcula con lo que lleva y se rinde a tiempo.
                gastado = time.time() - t_ini
                avance = (t + s.end) - inicio
                if gastado > 20 and avance > 0 and gastado / avance * total > LIMITE_LOCAL:
                    raise _Lento(f"va lento: {gastado:.0f}s para {avance:.0f}s de audio")
    return out


def transcribir(ruta, inicio=0.0, fin=None, client=None, progreso=None) -> list:
    fin = fin or duracion(ruta)
    if progreso:
        progreso("Transcribiendo el audio…")
    if client is not None:
        try:
            return _groq(ruta, inicio, fin, client, progreso)
        except Exception as e:  # noqa: BLE001
            _log(f"Groq falló: {e}")
    try:
        return _local(ruta, inicio, fin, progreso)
    except _Lento as e:
        _log(str(e))
        if progreso:
            progreso("La voz tarda mucho en este equipo: busco los momentos por audio y movimiento…")
    except Exception as e:  # noqa: BLE001
        _log(f"Local falló: {e}")
    return []
