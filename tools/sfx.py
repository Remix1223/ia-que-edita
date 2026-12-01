"""
Efectos de sonido generados por código (sin descargar nada, sin derechos de autor):
whoosh (cortes), impacto (el "pum" del letrero), pop (fichas), brillo (botón).
"""
import numpy as np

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


_SONIDOS = {"whoosh": (whoosh, 0.40), "impacto": (impacto, 0.95), "pop": (pop, 0.45),
            "brillo": (brillo, 0.30)}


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