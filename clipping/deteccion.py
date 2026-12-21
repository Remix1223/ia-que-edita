"""
Detector de momentos clipeables.

Cada SEGUNDO del video recibe 4 puntuaciones de 0 a 1:
    audio (35%)    picos de volumen y saltos de energía (gritos, risas, explosiones)
    chat (30%)     mensajes por segundo (si hay chat)
    palabras (20%) exclamaciones y frases de hype en la transcripción
    movimiento (15%) cuánto cambia la imagen entre cuadros
Si falta una señal (sin chat, sin transcripción) su peso se reparte entre las demás.
Luego se buscan picos, se expanden hasta que baja la energía y se ordenan por puntaje.
"""
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field

import numpy as np

from .utilidades import duracion, ffmpeg

SR = 16000
PESOS = {"audio": 0.35, "chat": 0.30, "palabras": 0.20, "movimiento": 0.15}
ROTULOS = {"audio": "pico de audio", "chat": "chat explotó", "palabras": "palabras de hype",
           "movimiento": "mucha acción"}

HYPE = {"no puede ser", "no puede ser", "vamos", "dale", "clutch", "increible", "que locura",
        "mira eso", "wow", "omg", "no lo puedo creer", "gg", "ganamos", "ace", "pentakill", "boom",
        "dios mio", "por favor", "que paso", "lets go", "let's go", "no way", "insane", "crazy",
        "oh my god", "what", "bro", "jajaja", "callate", "mentira", "sorpresa", "increible"}


@dataclass
class Clip:
    inicio: float
    fin: float
    puntaje: float                      # 0 a 100
    razon: str = ""
    senales: dict = field(default_factory=dict)
    titulo: str = ""
    hashtags: dict = field(default_factory=dict)
    fuente: str = ""                    # video propio del clip (clips del directo); vacío = el video analizado
    palabras: list = field(default_factory=list)
    miniatura: str = ""
    en_vivo: bool = False

    @property
    def dur(self):
        return self.fin - self.inicio


def _n(x):
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9' !?]", " ", x)


def _norm(v, n):
    """Lleva una serie a 0-1 con percentiles (robusto a un solo pico enorme)."""
    v = np.asarray(v, np.float32)
    if len(v) < n:
        v = np.pad(v, (0, n - len(v)))
    v = v[:n]
    lo, hi = np.percentile(v, 50), np.percentile(v, 99)
    if hi - lo < 1e-9:
        return np.zeros(n, np.float32)
    return np.clip((v - lo) / (hi - lo), 0, 1)


def _suave(v, k):
    if k <= 1 or len(v) == 0:
        return v
    ker = np.ones(k, np.float32) / k
    return np.convolve(v, ker, mode="same")


# ------------------------------------------------------------------ señales

def decodificar_audio(ruta, inicio=0.0, dur=None) -> np.ndarray:
    cmd = [ffmpeg(), "-v", "error", "-ss", str(inicio)]
    if dur:
        cmd += ["-t", str(dur)]
    cmd += ["-i", str(ruta), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=1800)
    return np.frombuffer(r.stdout, np.float32)


def senal_audio(audio: np.ndarray, n: int) -> np.ndarray:
    if len(audio) < SR:
        return np.zeros(n, np.float32)
    seg = len(audio) // SR
    x = audio[: seg * SR].reshape(seg, SR)
    rms = np.sqrt((x ** 2).mean(axis=1) + 1e-10)
    db = 20 * np.log10(rms + 1e-6)
    base = np.array([np.median(db[max(0, i - 30): i + 31]) for i in range(seg)])
    salto = np.clip(db - base, 0, None)                    # qué tanto sube sobre lo normal
    energia = np.clip(db - np.percentile(db, 20), 0, None)
    return _norm(0.6 * salto + 0.4 * energia, n)


def senal_movimiento(ruta, n, progreso=None, limite=90.0) -> np.ndarray:
    """Cuánto cambia la imagen. Para ir rápido en cualquier PC solo se decodifican los cuadros clave
    (-skip_frame nokey), en miniatura gris. Si aun así tarda más de `limite` segundos, se usa lo que haya."""
    import time
    W, H = 160, 90
    try:
        p = subprocess.Popen([ffmpeg(), "-v", "error", "-threads", "0", "-skip_frame", "nokey", "-i", str(ruta),
                              "-an", "-sn", "-vf", f"fps=2,scale={W}:{H},format=gray", "-f", "rawvideo", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001
        return np.zeros(n, np.float32)
    vals, prev, i = np.zeros(n, np.float32), None, 0
    tam = W * H
    t0 = ultimo = time.time()
    while True:
        buf = p.stdout.read(tam)
        if len(buf) < tam:
            break
        g = np.frombuffer(buf, np.uint8).astype(np.float32)
        if prev is not None:
            s = min(n - 1, i // 2)
            vals[s] = max(vals[s], float(np.abs(g - prev).mean()))
        prev, i = g, i + 1
        ahora = time.time()
        if progreso and ahora - ultimo > 3:
            ultimo = ahora
            progreso(f"Analizando el movimiento… {i // 2 // 60}:{i // 2 % 60:02d} de {n // 60}:{n % 60:02d}")
        if ahora - t0 > limite:                     # PC lenta: se sigue con lo que hay (audio y voz pesan más)
            break
    try:
        p.kill()
    except Exception:  # noqa: BLE001
        pass
    p.wait()
    # Solo hay cuadros clave cada pocos segundos: se reparte el cambio a los segundos vecinos.
    if n > 4:
        vals = np.maximum.reduce([np.roll(vals, k) for k in (-2, -1, 0, 1, 2)])
    return _norm(vals, n)


def senal_chat(mensajes, n) -> np.ndarray:
    if not mensajes:
        return None
    c = np.zeros(n, np.float32)
    for t, _ in mensajes:
        if 0 <= t < n:
            c[int(t)] += 1
    return _norm(_suave(c, 5), n)


def senal_palabras(palabras, n) -> np.ndarray:
    if not palabras:
        return None
    s = np.zeros(n, np.float32)
    texto = [(_n(p["w"]).strip(), p) for p in palabras]
    for i, (w, p) in enumerate(texto):
        t = int(p["t0"])
        if not 0 <= t < n:
            continue
        bruto = p["w"]
        if "!" in bruto or bruto.isupper() and len(bruto) > 2:
            s[t] += 1.0
        for ventana in (w, " ".join(x[0] for x in texto[i: i + 2]), " ".join(x[0] for x in texto[i: i + 3])):
            if ventana in HYPE:
                s[t] += 2.0
                break
    return _norm(_suave(s, 4), n)


def combinar(senales: dict, n: int, pesos=None) -> tuple:
    """-> (puntaje_por_segundo 0-1, pesos_usados)."""
    pesos = dict(pesos or PESOS)
    usadas = {k: v for k, v in senales.items() if v is not None and np.any(v > 0) and k in pesos}
    if not usadas:
        return np.zeros(n, np.float32), {}
    tot = sum(pesos[k] for k in usadas)
    total = np.zeros(n, np.float32)
    for k, v in usadas.items():
        total += v[:n] * (pesos[k] / tot)
    return total, {k: pesos[k] / tot for k in usadas}


# ------------------------------------------------------------------ elegir clips

def elegir_clips(total, senales, n_clips=8, dur_min=15, dur_max=60, pre=4.0, post=3.0) -> list:
    """Busca los picos más altos, los expande y devuelve Clip(s) ordenados por puntaje."""
    n = len(total)
    if n < 5:
        return []
    sm = _suave(total, 5)
    libre = np.ones(n, bool)
    clips = []
    for _ in range(n_clips * 8):
        cand = np.where(libre, sm, -1)
        p = int(np.argmax(cand))
        if cand[p] <= 0.08:
            break
        umbral = max(0.12, sm[p] * 0.45)
        a = p
        while a > 0 and sm[a - 1] >= umbral and p - a < dur_max * 0.6:
            a -= 1
        b = p
        while b < n - 1 and sm[b + 1] >= umbral and b - p < dur_max * 0.6:
            b += 1
        ini = max(0.0, a - pre)
        fin = min(float(n), b + post)
        if fin - ini < dur_min:                                   # alargar hasta la duración mínima
            falta = dur_min - (fin - ini)
            ini = max(0.0, ini - falta * 0.6)
            fin = min(float(n), fin + falta * 0.4 + max(0.0, falta * 0.6 - ini))
        if fin - ini > dur_max:
            ini, fin = max(0.0, p - dur_max * 0.55), min(float(n), p - dur_max * 0.55 + dur_max)
        libre[max(0, int(ini) - 8): int(fin) + 8] = False
        pico = {k: float(v[min(len(v) - 1, p)]) for k, v in senales.items() if v is not None}
        orden = sorted(pico.items(), key=lambda kv: -kv[1])
        razon = " + ".join(ROTULOS[k] for k, v in orden[:2] if v > 0.35) or "momento destacado"
        clips.append(Clip(round(ini, 1), round(fin, 1), round(float(sm[p]) * 100, 1), razon, pico))
        if len(clips) >= n_clips:
            break
    clips.sort(key=lambda c: -c.puntaje)
    return clips


def clips_automaticos(n_seg: int) -> int:
    """Cuántos clips buscar si no pides un número: ~1 cada 3 minutos (1 hora = 20 clips), mínimo 3."""
    return int(min(80, max(3, round(n_seg / 180))))


def analizar(ruta, mensajes=None, palabras=None, n_clips=None, dur_min=15, dur_max=60,
             pesos=None, progreso=None) -> tuple:
    """Todo el análisis. -> (lista de Clip, puntaje_por_segundo para dibujar la línea de tiempo).
    n_clips=None (o 0) = automático según la duración del video."""
    def av(m):
        if progreso:
            progreso(m)
    n = int(duracion(ruta))
    n_clips = int(n_clips) if n_clips else clips_automaticos(n)
    av("Analizando el audio…")
    s_audio = senal_audio(decodificar_audio(ruta), n)
    av("Analizando el movimiento…")
    s_mov = senal_movimiento(ruta, n, progreso)
    senales = {"audio": s_audio, "movimiento": s_mov,
               "chat": senal_chat(mensajes, n), "palabras": senal_palabras(palabras, n)}
    av("Buscando los mejores momentos…")
    total, _ = combinar(senales, n, pesos)
    return elegir_clips(total, senales, n_clips, dur_min, dur_max), total
