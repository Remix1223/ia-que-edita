"""
Efectos de sonido generados por código (sin descargar nada, sin derechos de autor):
whoosh (cortes), impacto (el "pum" del letrero), pop (fichas), brillo (botón) y, para el estilo E (vlog con SFX):
swish, click, obturador, glitch, ding, golpe. Se guardan en sonidos/<nombre>.wav (se crean la primera vez).
"""
import wave
from pathlib import Path

import numpy as np

CARPETA = Path(__file__).resolve().parent.parent / "sonidos"

SR = 44100


def _ruido(n, rng):
    return rng.standard_normal(n).astype(np.float32)


def whoosh(dur=0.5, seed=1):
    n = int(SR * dur)
    rng = np.random.default_rng(seed)
    x = _ruido(n, rng)
    a = np.linspace(0.02, 0.55, n)
    y = np.zeros(n, np.float32)
    acc = 0.0
    for i in range(n):          # filtro que se va abriendo: "fiuuum"
        acc += a[i] * (x[i] - acc)
        y[i] = acc
    t = np.linspace(0, 1, n)
    env = np.sin(np.pi * t) ** 1.6
    y = y * env
    return y / (np.abs(y).max() + 1e-6)


def impacto(dur=0.8, seed=2):
    n = int(SR * dur)
    t = np.arange(n) / SR
    f = 38 + 60 * np.exp(-t * 14)                       # el tono baja rápido
    fase = 2 * np.pi * np.cumsum(f) / SR
    cuerpo = np.sin(fase) * np.exp(-t * 6.5)
    rng = np.random.default_rng(seed)
    r = _ruido(n, rng)
    suave = np.zeros(n, np.float32)
    acc = 0.0
    for i in range(min(n, int(SR * 0.25))):
        acc += 0.18 * (r[i] - acc)
        suave[i] = acc
    golpe = suave * np.exp(-t * 28)
    y = cuerpo + 1.4 * golpe
    return (y / (np.abs(y).max() + 1e-6)).astype(np.float32)


def pop(dur=0.16):
    n = int(SR * dur)
    t = np.arange(n) / SR
    f = 520 + 520 * (1 - np.exp(-t * 60))
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 26)
    return y.astype(np.float32)


def brillo(dur=0.7):
    n = int(SR * dur)
    t = np.arange(n) / SR
    y = sum(np.sin(2 * np.pi * f * t) * a for f, a in ((1760, 1.0), (2349, 0.7), (3136, 0.5)))
    y = y * np.exp(-t * 6) * (0.75 + 0.25 * np.sin(2 * np.pi * 14 * t))
    return (y / (np.abs(y).max() + 1e-6)).astype(np.float32)


def _filtro(x, a):
    """Pasa-bajos de un polo con coeficiente a (array o número)."""
    a = np.broadcast_to(np.asarray(a, np.float32), x.shape)
    y = np.zeros_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc += a[i] * (x[i] - acc)
        y[i] = acc
    return y


def swish(dur=0.28, seed=5):
    """Whoosh corto y agudo (cortes rápidos)."""
    n = int(SR * dur)
    rng = np.random.default_rng(seed)
    x = _ruido(n, rng)
    y = x - _filtro(x, np.linspace(0.05, 0.6, n))          # pasa-altos que se mueve: «fsss»
    t = np.linspace(0, 1, n)
    y = y * (np.sin(np.pi * t ** 0.7) ** 2)
    return (y / (np.abs(y).max() + 1e-6)).astype(np.float32)


def click(dur=0.05, seed=6):
    n = int(SR * dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    y = _ruido(n, rng) * np.exp(-t * 400) + 0.6 * np.sin(2 * np.pi * 2300 * t) * np.exp(-t * 180)
    return (y / (np.abs(y).max() + 1e-6)).astype(np.float32)


def obturador(dur=0.22, seed=7):
    """Cámara de fotos: clic, ruidito mecánico y segundo clic («ka-sha»)."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    r = _ruido(n, rng)
    y = r * np.exp(-t * 300)
    i2 = int(0.085 * SR)
    t2 = np.clip(t - 0.085, 0, None)
    y[i2:] += (r[i2:] * np.exp(-t2[i2:] * 160) * 0.9)
    y += _filtro(r, 0.25) * np.exp(-t * 30) * 0.6 * (t < 0.12)
    return (y / (np.abs(y).max() + 1e-6)).astype(np.float32)


def glitch(dur=0.3, seed=8):
    """Señal que falla: trocitos de ruido «digital» y tonos cuadrados que se cortan."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    bloque = int(SR * 0.018)
    y = np.zeros(n, np.float32)
    for i in range(0, n, bloque):
        if rng.random() < 0.7:
            f = rng.choice([180, 360, 720, 1400, 2900])
            seg = np.sign(np.sin(2 * np.pi * f * t[i:i + bloque])) * 0.5 + _ruido(len(t[i:i + bloque]), rng) * 0.5
            y[i:i + bloque] = np.round(seg * 4) / 4              # «bitcrush»
    y *= np.exp(-t * 4)
    return (y / (np.abs(y).max() + 1e-6)).astype(np.float32)


def ding(dur=1.2):
    n = int(SR * dur)
    t = np.arange(n) / SR
    y = sum(np.sin(2 * np.pi * f * t) * a * np.exp(-t * d) for f, a, d in
            ((1318.5, 1.0, 3.0), (1318.5 * 2.76, 0.35, 6.0), (1318.5 * 5.4, 0.15, 9.0)))
    y = y * (1 - np.exp(-t * 900))
    return (y / (np.abs(y).max() + 1e-6)).astype(np.float32)


def golpe(dur=0.35):
    return impacto(dur)


_SONIDOS = {"whoosh": (whoosh, 0.40), "impacto": (impacto, 0.95), "pop": (pop, 0.45),
            "brillo": (brillo, 0.30), "swish": (swish, 0.35), "click": (click, 0.45),
            "obturador": (obturador, 0.55), "glitch": (glitch, 0.30), "ding": (ding, 0.35),
            "golpe": (golpe, 0.75)}
NOMBRES = tuple(_SONIDOS)


def archivo(nombre) -> Path:
    """sonidos/<nombre>.wav (lo genera la primera vez). Sonidos hechos por código: sin derechos de nadie."""
    if nombre not in _SONIDOS:
        raise ValueError(f"no hay un sonido «{nombre}»; hay: {', '.join(_SONIDOS)}")
    ruta = CARPETA / f"{nombre}.wav"
    if not ruta.is_file():
        CARPETA.mkdir(exist_ok=True)
        fn, g = _SONIDOS[nombre]
        _escribir(ruta, fn() * g)
    return ruta


def _escribir(ruta, mono):
    pcm = (np.clip(mono, -1, 1) * 32767).astype("<i2")
    with wave.open(str(ruta), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def _leer(ruta):
    with wave.open(str(ruta), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32767
        return x if w.getnchannels() == 1 else x.reshape(-1, w.getnchannels()).mean(1)


def duracion(nombre) -> float:
    return len(_leer(archivo(nombre))) / SR


def mezcla_wav(eventos, total, destino, volumen=1.0):
    """eventos [{"nombre", "en", "volumen"}] -> UN wav con todos los SFX (una sola entrada para ffmpeg)."""
    out = np.zeros(int(SR * (total + 0.5)), np.float32)
    cache = {}
    for e in eventos:
        if e["nombre"] not in cache:
            cache[e["nombre"]] = _leer(archivo(e["nombre"]))
        s = cache[e["nombre"]] * float(e.get("volumen", 1.0))
        i0 = max(0, int(float(e["en"]) * SR))
        i1 = min(len(out), i0 + len(s))
        if i1 > i0:
            out[i0:i1] += s[: i1 - i0]
    _escribir(destino, np.tanh(out[: int(SR * total)] * volumen * 1.2) / 1.2)
    return destino


def pista(eventos, total, volumen=0.55):
    """
    eventos: [(segundo, nombre)]  ->  AudioArrayClip estéreo de `total` segundos
    (o None si no hay eventos).
    """
    if not eventos:
        return None
    from moviepy.audio.AudioClip import AudioArrayClip
    out = np.zeros(int(SR * (total + 1.0)), np.float32)
    cache = {}
    for t, nombre in eventos:
        if nombre not in _SONIDOS:
            continue
        if nombre not in cache:
            fn, g = _SONIDOS[nombre]
            cache[nombre] = fn() * g
        s = cache[nombre]
        i0 = max(0, int(t * SR))
        i1 = min(len(out), i0 + len(s))
        if i1 > i0:
            out[i0:i1] += s[: i1 - i0]
    out = np.clip(out * volumen, -1, 1)[: int(SR * total)]
    return AudioArrayClip(np.stack([out, out], axis=1), fps=SR)