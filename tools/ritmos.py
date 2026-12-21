"""
Música de fondo hecha por código (sin derechos de autor, sin descargar nada).

    from tools import ritmos
    ruta = ritmos.generar("dembow", 30)            # -> .wav estéreo de 30 s en la carpeta de caché
    ruta = ritmos.generar("bachata", 45, bpm=128)
    genero = ritmos.elegir_genero("gameplay", "accion")   # -> "dembow"

El editor ya sabe usar una ruta de audio como `musica=`, así que basta con pasarle esa ruta:
    editor_video.editar(video, musica=ritmos.generar("dembow", 40))

Géneros: "dembow" (kick en cada tiempo + caja 3-3-2, bajo 808), "bachata" (guitarra arpegiada,
bongó, güira y bajo de tumbao), "phonk" (cencerro + 808 saturado, para PvP y edits), "trap",
"electro" (subida y caída épica) y "lofi" (tranquilo, para construir). Cada llamada con otra `semilla` varía la progresión y los adornos.
"""
import os
import tempfile
import wave
from pathlib import Path

import numpy as np

SR = 44100
CACHE = Path(os.getenv("LUNA_CACHE_RITMOS", tempfile.gettempdir())) / "luna_ritmos"

BPM_DEFECTO = {"dembow": 112, "bachata": 128, "phonk": 140, "trap": 140, "electro": 128, "lofi": 82,
               "ochentas": 74}

# Progresiones (grados de la escala menor natural desde la raíz, en semitonos) y acordes en semitonos
# Am-F-C-G (dembow) y Am-Dm-E-Am (bachata)
RAICES = {"A": 55.0, "D": 73.42, "E": 82.41, "F": 87.31, "C": 65.41, "G": 98.0}
PROG_DEMBOW = [("A", "m"), ("F", "M"), ("C", "M"), ("G", "M")]
PROG_BACHATA = [("A", "m"), ("D", "m"), ("E", "M"), ("A", "m")]
PROG_BACHATA_B = [("A", "m"), ("F", "M"), ("D", "m"), ("E", "M")]
ACORDES = {"m": (0, 3, 7), "M": (0, 4, 7)}


# ----------------------------------------------------------------------------
# Instrumentos
# ----------------------------------------------------------------------------

def _env(n, ataque=0.002, caida=8.0):
    t = np.arange(n) / SR
    a = np.minimum(1.0, t / max(ataque, 1e-4))
    return (a * np.exp(-t * caida)).astype(np.float32)


def kick(dur=0.32):
    n = int(SR * dur)
    t = np.arange(n) / SR
    f = 46 + 110 * np.exp(-t * 26)
    cuerpo = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9)
    click = np.random.default_rng(1).standard_normal(n) * np.exp(-t * 90) * 0.18
    return (cuerpo + click).astype(np.float32)


def caja(dur=0.20, seed=2):
    n = int(SR * dur)
    t = np.arange(n) / SR
    ruido = np.random.default_rng(seed).standard_normal(n)
    ruido = ruido - np.convolve(ruido, np.ones(6) / 6, mode="same")      # quita graves
    tono = np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30)
    return (ruido * np.exp(-t * 22) * 0.55 + tono * 0.45).astype(np.float32)


def rim(dur=0.07):
    n = int(SR * dur)
    t = np.arange(n) / SR
    return (np.sin(2 * np.pi * 820 * t) * np.exp(-t * 70) * 0.7
            + np.random.default_rng(3).standard_normal(n) * np.exp(-t * 110) * 0.2).astype(np.float32)


def hat(dur=0.05, seed=4, brillo=1.0):
    n = int(SR * dur)
    t = np.arange(n) / SR
    r = np.random.default_rng(seed).standard_normal(n)
    r = r - np.convolve(r, np.ones(10) / 10, mode="same")
    return (r * np.exp(-t * 85) * 0.35 * brillo).astype(np.float32)


def guira(dur=0.09, seed=5, fuerza=1.0):
    """Raspado metálico de la güira: ruido agudo con un pequeño 'zh'."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    r = np.random.default_rng(seed).standard_normal(n)
    r = r - np.convolve(r, np.ones(14) / 14, mode="same")
    sube = np.minimum(1.0, t / 0.012)
    return (r * sube * np.exp(-t * 45) * 0.30 * fuerza).astype(np.float32)


def bongo(alto=True, dur=0.14):
    n = int(SR * dur)
    t = np.arange(n) / SR
    f0 = 330 if alto else 230
    f = f0 * (1 + 0.35 * np.exp(-t * 40))
    s = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 28)
    golpe = np.random.default_rng(6).standard_normal(n) * np.exp(-t * 160) * 0.12
    return ((s + golpe) * 0.55).astype(np.float32)


def bajo808(freq, dur):
    n = int(SR * dur)
    t = np.arange(n) / SR
    f = freq * (1 + 0.5 * np.exp(-t * 30))
    s = np.sin(2 * np.pi * np.cumsum(f) / SR)
    s = np.tanh(s * 1.8) * 0.7                                             # saturación suave
    atq = np.minimum(1.0, t / 0.004)
    sal = np.minimum(1.0, (dur - t) / 0.05)
    return (s * atq * sal * np.exp(-t * 1.6)).astype(np.float32)


def bajo_acustico(freq, dur=0.30):
    n = int(SR * dur)
    t = np.arange(n) / SR
    s = np.sin(2 * np.pi * freq * t) + 0.4 * np.sin(2 * np.pi * 2 * freq * t) + 0.15 * np.sin(2 * np.pi * 3 * freq * t)
    return (s * np.minimum(1.0, t / 0.005) * np.exp(-t * 7) * 0.5).astype(np.float32)


def pluck(freq, dur=0.55, seed=0):
    """Cuerda pulsada (Karplus-Strong): suena a guitarra de nylon."""
    n = int(SR * dur)
    largo = max(2, int(SR / freq))
    rng = np.random.default_rng(seed + int(freq))
    buf = rng.uniform(-1, 1, largo).astype(np.float32)
    out = np.empty(n, np.float32)
    for i in range(n):
        j = i % largo
        out[i] = buf[j]
        buf[j] = 0.4975 * (buf[j] + buf[(j + 1) % largo])
    return out * np.minimum(1.0, np.arange(n) / 80) * np.exp(-np.arange(n) / SR * 3.2)


def pad(freqs, dur, vol=0.10):
    n = int(SR * dur)
    t = np.arange(n) / SR
    s = np.zeros(n, np.float32)
    for f in freqs:
        s += np.sin(2 * np.pi * f * t) + 0.5 * np.sin(2 * np.pi * f * 2.003 * t)
    atq = np.minimum(1.0, t / 0.08)
    sal = np.minimum(1.0, (dur - t) / 0.12)
    return (s / max(1, len(freqs)) * vol * atq * sal).astype(np.float32)


def _poner(pista, muestra, t, ganancia=1.0, pan=0.0):
    """Suma `muestra` (mono) en `pista` (estéreo) en el segundo `t`."""
    i0 = int(t * SR)
    if i0 >= len(pista):
        return
    i1 = min(len(pista), i0 + len(muestra))
    seg = muestra[: i1 - i0] * ganancia
    pista[i0:i1, 0] += seg * (1 - max(0.0, pan))
    pista[i0:i1, 1] += seg * (1 + min(0.0, pan))


def _nota(raiz_hz, semitonos):
    return raiz_hz * (2 ** (semitonos / 12.0))


# ----------------------------------------------------------------------------
# Géneros
# ----------------------------------------------------------------------------

def _dembow(total, bpm, semilla):
    rng = np.random.default_rng(semilla)
    paso = 60.0 / bpm / 4                     # una semicorchea
    n_pasos = int(total / paso) + 16
    pista = np.zeros((int(SR * (total + 1.5)), 2), np.float32)
    k, c, r, h = kick(), caja(), rim(), hat()
    prog = PROG_DEMBOW if semilla % 2 == 0 else [PROG_DEMBOW[0], PROG_DEMBOW[3], PROG_DEMBOW[1], PROG_DEMBOW[2]]
    for p in range(n_pasos):
        t = p * paso
        if t >= total:
            break
        compas, s = divmod(p, 16)
        if s in (0, 4, 8, 12):                                # bombo en cada tiempo
            _poner(pista, k, t, 0.95)
        if s in (3, 6, 11, 14):                               # el "tun-ka tun-ka" del dembow (3+3+2)
            _poner(pista, c, t, 0.80, pan=0.05)
            if s in (6, 14):
                _poner(pista, r, t, 0.35, pan=-0.2)
        if s % 2 == 0:
            _poner(pista, h, t, 0.55 if s % 4 else 0.35, pan=0.25)
        if s in (2, 10) and rng.random() < 0.6:
            _poner(pista, h, t + paso * 0.5, 0.35, pan=-0.25)
        if s == 0:                                            # 808 sobre la raíz del compás
            raiz, tipo = prog[(compas // 2) % len(prog)]
            f = RAICES[raiz] * (2 if RAICES[raiz] < 60 else 1)
            _poner(pista, bajo808(f, 60 / bpm * 1.5), t, 0.75)
            _poner(pista, bajo808(f, 60 / bpm * 0.5), t + 60 / bpm * 2.5, 0.55)
        if s == 0 and compas % 2 == 0:                        # colchón de acordes
            raiz, tipo = prog[(compas // 2) % len(prog)]
            base = RAICES[raiz] * 4
            frecs = [_nota(base, st) for st in ACORDES[tipo]]
            _poner(pista, pad(frecs, 60 / bpm * 8, 0.09), t, 1.0, pan=0.0)
        if s in (0, 6, 10) and compas % 2 == 1:               # motivo de sintetizador (pluck agudo)
            raiz, tipo = prog[(compas // 2) % len(prog)]
            grado = ACORDES[tipo][[0, 2, 1][(s // 4) % 3]] + 12
            _poner(pista, pluck(_nota(RAICES[raiz] * 4, grado), 0.35, semilla), t, 0.30, pan=0.15)
    return pista


def _bachata(total, bpm, semilla):
    rng = np.random.default_rng(semilla)
    paso = 60.0 / bpm / 2                     # una corchea (8 por compás de 4 tiempos)
    n_pasos = int(total / paso) + 16
    pista = np.zeros((int(SR * (total + 1.5)), 2), np.float32)
    bg_alto, bg_bajo = bongo(True), bongo(False)
    prog = PROG_BACHATA if semilla % 2 == 0 else PROG_BACHATA_B
    arp_patron = [0, 2, 1, 2, 0, 2, 1, 2]                      # arpegio base de la guitarra
    for p in range(n_pasos):
        t = p * paso
        if t >= total:
            break
        compas, s = divmod(p, 8)
        raiz, tipo = prog[compas % len(prog)]
        notas = ACORDES[tipo]
        base = RAICES[raiz] * 4
        # güira: raspado en cada corchea, acento en los tiempos
        _poner(pista, guira(fuerza=1.15 if s % 2 == 0 else 0.7, seed=p), t, 0.8, pan=0.3)
        _poner(pista, guira(fuerza=0.6, seed=p + 99), t + paso * 0.5, 0.6, pan=0.3)
        # bongó: tumbao simple (golpe bajo en 1 y 3, alto en la y de 2 y 4)
        if s in (0, 4):
            _poner(pista, bg_bajo, t, 0.75, pan=-0.3)
        if s in (3, 7) or (s in (2, 6) and rng.random() < 0.5):
            _poner(pista, bg_alto, t, 0.65, pan=-0.3)
        # bajo: tumbao (raíz en 1, quinta sincopada en 2+)
        if s == 0:
            _poner(pista, bajo_acustico(RAICES[raiz] * 2, 0.55), t, 0.9)
        elif s == 3:
            _poner(pista, bajo_acustico(_nota(RAICES[raiz] * 2, 7), 0.28), t, 0.7)
        elif s == 4:
            _poner(pista, bajo_acustico(RAICES[raiz] * 2, 0.28), t, 0.7)
        elif s == 7 and rng.random() < 0.6:
            _poner(pista, bajo_acustico(_nota(RAICES[raiz] * 2, 7), 0.25), t, 0.55)
        # guitarra arpegiada (la voz principal de la bachata)
        g = notas[arp_patron[s]] + (12 if arp_patron[s] == 2 else 0)
        _poner(pista, pluck(_nota(base * 2, g), 0.55, semilla), t, 0.55, pan=0.12)
        if s in (0, 4):
            _poner(pista, pluck(_nota(base, notas[0]), 0.7, semilla + 1), t, 0.35, pan=-0.1)
        # solo de guitarra liviano cada 4 compases: la melodía "llora" en la escala menor
        if compas % 4 == 3 and s in (1, 3, 5):
            m = [0, 3, 7, 10, 12][int(rng.integers(0, 5))] + 12
            _poner(pista, pluck(_nota(RAICES["A"] * 8, m), 0.7, semilla + 5), t, 0.30, pan=0.2)
    return pista


# ----------------------------------------------------------------------------
# Géneros para gameplay y edits (phonk, trap, electro épico, lofi)
# ----------------------------------------------------------------------------

def cencerro(freq=800.0, dur=0.22):
    """El cowbell del phonk: dos cuadradas desafinadas con filtro y caída rápida."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    s = np.sign(np.sin(2 * np.pi * freq * t)) * 0.5 + np.sign(np.sin(2 * np.pi * freq * 1.48 * t)) * 0.5
    s = np.convolve(s, np.ones(4) / 4, mode="same")
    return (s * np.exp(-t * 14) * 0.32).astype(np.float32)


def supersierra(freq, dur, vol=0.12, voces=5):
    """Acorde gordo de electrónica: varias sierras un poco desafinadas."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    s = np.zeros(n, np.float32)
    for k in range(voces):
        f = freq * (1 + (k - voces // 2) * 0.006)
        s += (2 * ((t * f) % 1.0) - 1).astype(np.float32)
    s = np.convolve(s / voces, np.ones(8) / 8, mode="same")
    atq = np.minimum(1.0, t / 0.01)
    sal = np.minimum(1.0, (dur - t) / 0.05)
    return (s * atq * sal * vol).astype(np.float32)


def piano_suave(freq, dur=1.2):
    n = int(SR * dur)
    t = np.arange(n) / SR
    s = np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(2 * np.pi * 2 * freq * t) + 0.1 * np.sin(2 * np.pi * 3 * freq * t)
    return (s * np.minimum(1.0, t / 0.01) * np.exp(-t * 2.2) * 0.22).astype(np.float32)


def _acorde(prog, compas, mult=4):
    raiz, tipo = prog[compas % len(prog)]
    return RAICES[raiz], [_nota(RAICES[raiz] * mult, st) for st in ACORDES[tipo]]


PROG_OSCURA = [("A", "m"), ("A", "m"), ("F", "M"), ("G", "M")]
PROG_EPICA = [("A", "m"), ("F", "M"), ("C", "M"), ("G", "M")]
PROG_LOFI = [("D", "m"), ("G", "M"), ("C", "M"), ("A", "m")]


def _phonk(total, bpm, semilla):
    """Drift phonk: 808 saturado, bombo duro, cencerro con melodía oscura y hats en tresillo."""
    rng = np.random.default_rng(semilla)
    paso = 60.0 / bpm / 4
    pista = np.zeros((int(SR * (total + 1.5)), 2), np.float32)
    k, c, h = kick(0.38), caja(0.22, seed=semilla + 2), hat(0.04, brillo=1.2)
    melodia = [0, 0, 3, 0, 7, 5, 3, 2] if semilla % 2 == 0 else [0, 3, 5, 3, 7, 3, 2, 0]
    for p in range(int(total / paso) + 16):
        t = p * paso
        if t >= total:
            break
        compas, s = divmod(p, 16)
        raiz, _ = _acorde(PROG_OSCURA, compas // 2, 1)
        if s in (0, 10) or (s == 7 and rng.random() < 0.4):
            _poner(pista, k, t, 1.0)
        if s in (4, 12):
            _poner(pista, c, t, 0.85, pan=0.05)
        if s % 2 == 0:                                          # hats con tresillos al final del compás
            _poner(pista, h, t, 0.45, pan=0.25)
            if s == 14:
                for j in range(1, 3):
                    _poner(pista, h, t + paso * 2 * j / 3, 0.35, pan=0.25)
        if s in (0, 10):
            f = raiz * (2 if raiz < 60 else 1)
            _poner(pista, np.tanh(bajo808(f, 60 / bpm * 1.6) * 2.5) * 0.6, t, 0.85)
        if s % 2 == 0:                                          # cencerro: la melodía del phonk
            st = melodia[(s // 2) % 8] + (12 if compas % 4 == 3 and s >= 8 else 0)
            _poner(pista, cencerro(_nota(raiz * 8, st)), t, 0.55, pan=-0.15)
    return pista


def _trap(total, bpm, semilla):
    """Trap: medio tiempo, hats rápidos con redobles, 808 largo y acordes oscuros."""
    rng = np.random.default_rng(semilla)
    paso = 60.0 / bpm / 4
    pista = np.zeros((int(SR * (total + 1.5)), 2), np.float32)
    k, c, h = kick(0.34), caja(0.24, seed=semilla + 7), hat(0.035)
    for p in range(int(total / paso) + 16):
        t = p * paso
        if t >= total:
            break
        compas, s = divmod(p, 16)
        raiz, frecs = _acorde(PROG_OSCURA, compas // 2)
        if s in (0, 11) or (s == 6 and rng.random() < 0.5):
            _poner(pista, k, t, 0.95)
        if s == 8:
            _poner(pista, c, t, 0.9)
        if rng.random() < 0.18 and s % 4 == 3:                  # redoble de hats
            for j in range(4):
                _poner(pista, h, t + paso * j / 4, 0.3, pan=0.3)
        else:
            _poner(pista, h, t, 0.42 if s % 2 == 0 else 0.25, pan=0.3)
        if s == 0:
            _poner(pista, bajo808(raiz * (2 if raiz < 60 else 1), 60 / bpm * 3.5), t, 0.8)
        if s == 0 and compas % 2 == 0:
            _poner(pista, pad(frecs, 60 / bpm * 8, 0.07), t)
        if s in (0, 3, 6) and compas % 2 == 1:
            _poner(pista, pluck(frecs[[0, 2, 1][s // 3]] * 2, 0.4, semilla), t, 0.25, pan=-0.2)
    return pista


def _electro(total, bpm, semilla):
    """Electro épico: subida de 4 compases y caída con bombo a negras, supersierra y bajo en contratiempo."""
    paso = 60.0 / bpm / 4
    pista = np.zeros((int(SR * (total + 1.5)), 2), np.float32)
    k, c, h = kick(0.3), caja(0.25, seed=semilla + 3), hat(0.06, brillo=1.3)
    intro = 4
    for p in range(int(total / paso) + 16):
        t = p * paso
        if t >= total:
            break
        compas, s = divmod(p, 16)
        raiz, frecs = _acorde(PROG_EPICA, compas)
        subida = compas < intro
        if subida:
            if s % 4 == 0:
                _poner(pista, pad(frecs, paso * 4, 0.08 + 0.03 * compas), t)
            if compas >= intro - 2 and (s % (4 if compas == intro - 2 else 2)) == 0:   # redoble que acelera
                _poner(pista, c, t, 0.35 + 0.15 * (compas - intro + 3))
            continue
        if s % 4 == 0:
            _poner(pista, k, t, 1.0)
        if s in (4, 12):
            _poner(pista, c, t, 0.7)
        if s % 4 == 2:
            _poner(pista, h, t, 0.5, pan=0.2)
            _poner(pista, bajo808(raiz * 2, paso * 1.8), t, 0.55)
        if s == 0:
            for f in frecs:
                _poner(pista, supersierra(f, 60 / bpm * 3.6, 0.10), t, 1.0, pan=0.0)
        if s in (0, 3, 6, 10, 12) and compas % 2 == 1:
            _poner(pista, pluck(frecs[s % 3] * 2, 0.3, semilla), t, 0.3, pan=0.25)
    return pista


def _lofi(total, bpm, semilla):
    """Lofi: piano suave con acordes de séptima, batería floja y crujido de vinilo. Para construir o relajarse."""
    rng = np.random.default_rng(semilla)
    paso = 60.0 / bpm / 4
    pista = np.zeros((int(SR * (total + 1.5)), 2), np.float32)
    k, c, h = kick(0.3), caja(0.18, seed=semilla + 4), hat(0.04, brillo=0.6)
    for p in range(int(total / paso) + 16):
        t = p * paso + (paso * 0.12 if p % 2 else 0.0)          # swing
        if t >= total:
            break
        compas, s = divmod(p, 16)
        raiz, frecs = _acorde(PROG_LOFI, compas, 4)
        if s in (0, 7, 10):
            _poner(pista, k, t, 0.6)
        if s in (4, 12):
            _poner(pista, c, t, 0.4)
        if s % 2 == 0:
            _poner(pista, h, t, 0.3, pan=0.2)
        if s == 0:
            for j, f in enumerate(frecs + [_nota(frecs[0], 10)]):        # acorde con séptima
                _poner(pista, piano_suave(f, 60 / bpm * 4), t + j * 0.015, 0.9, pan=-0.1 + 0.07 * j)
            _poner(pista, bajo_acustico(raiz * 2, 60 / bpm * 1.5), t, 0.6)
        if s in (6, 9, 14) and rng.random() < 0.55:
            _poner(pista, piano_suave(frecs[int(rng.integers(0, 3))] * 2, 0.8), t, 0.5, pan=0.2)
    crujido = np.random.default_rng(semilla).standard_normal(len(pista)).astype(np.float32)
    crujido *= (np.random.default_rng(semilla + 1).random(len(pista)) > 0.9993) * 0.25 + 0.004
    pista += crujido[:, None]
    return pista


def caja_ochentas(dur=0.32, seed=7):
    """La caja «gated reverb» de los 80: golpe + cola de ruido que se corta de golpe."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    ruido = rng.standard_normal(n).astype(np.float32)
    ruido = np.convolve(ruido, np.ones(6) / 6, mode="same")         # menos chillona
    cuerpo = np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30)
    cola = ruido * np.where(t < dur * 0.8, 0.55 * np.exp(-t * 2.5), 0.0)       # se corta en seco (gate)
    return ((cuerpo * 0.7 + cola) * np.minimum(1.0, t / 0.001) * 0.6).astype(np.float32)


def saxo(freq, dur, vol=0.16):
    """Lead tipo saxo de sintetizador: sierra filtrada con vibrato que entra poco a poco."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    vib = 1 + 0.006 * np.sin(2 * np.pi * 5.2 * t) * np.minimum(1.0, t / 0.4)
    fase = np.cumsum(freq * vib / SR)
    s = (2 * (fase % 1.0) - 1).astype(np.float32)
    s = np.convolve(s, np.ones(10) / 10, mode="same")
    atq = np.minimum(1.0, t / 0.05)
    sal = np.minimum(1.0, (dur - t) / 0.08)
    return (s * atq * sal * vol).astype(np.float32)


def campana(freq, dur=0.35):
    """Arpegio brillante tipo DX7."""
    n = int(SR * dur)
    t = np.arange(n) / SR
    s = np.sin(2 * np.pi * freq * t + 1.5 * np.sin(2 * np.pi * freq * 3.5 * t) * np.exp(-t * 6))
    return (s * np.exp(-t * 7) * 0.12).astype(np.float32)


PROG_80 = [("A", "m"), ("F", "M"), ("C", "M"), ("G", "M")]


def _ochentas(total, bpm, semilla):
    """Pop de los 80 (synthpop / new wave, estilo balada épica): caja con gated reverb, bajo de sintetizador en
    corcheas, colchón de acordes, arpegio brillante y un lead tipo saxo. Para edits nostálgicos o épicos."""
    rng = np.random.default_rng(semilla)
    paso = 60.0 / bpm / 4
    pista = np.zeros((int(SR * (total + 2.0)), 2), np.float32)
    k, c, h = kick(0.35), caja_ochentas(seed=semilla + 7), hat(0.05, brillo=0.8)
    frase = [int(x) for x in rng.permutation([0, 1, 2, 1, 2, 0, 2, 1])]
    for p in range(int(total / paso) + 16):
        t = p * paso
        if t >= total:
            break
        compas, s_ = divmod(p, 16)
        raiz, frecs = _acorde(PROG_80, compas, 4)
        if s_ in (0, 8) or (s_ == 10 and compas % 2):
            _poner(pista, k, t, 0.85)
        if s_ in (4, 12):
            _poner(pista, c, t, 0.75)
        if s_ % 2 == 0:
            _poner(pista, h, t, 0.25, pan=0.3)
        if s_ % 2 == 0:                                                     # bajo en corcheas
            _poner(pista, supersierra(raiz * 2, paso * 1.8, vol=0.22, voces=2), t, 1.0)
        if s_ == 0:                                                         # colchón de acordes
            for j, f in enumerate(frecs):
                _poner(pista, supersierra(f, paso * 16, vol=0.05, voces=3), t, 1.0, pan=-0.3 + 0.3 * j)
        _poner(pista, campana(frecs[s_ % 3] * 2 * (2 if s_ % 4 == 3 else 1)), t, 0.8, pan=0.4 * (1 if s_ % 2 else -1))
        if compas % 4 >= 2 and s_ % 4 == 0:                                 # el «saxo» en la segunda mitad
            f = frecs[frase[(compas * 4 + s_ // 4) % len(frase)]] * 2
            _poner(pista, saxo(f, paso * (6 if s_ == 12 else 3.6)), t, 1.0, pan=0.05)
    # eco suave (sala grande)
    d = int(SR * 0.23)
    eco = np.zeros_like(pista)
    eco[d:] = pista[:-d] * 0.28
    return pista + eco


GENERADORES = {"dembow": _dembow, "bachata": _bachata, "phonk": _phonk, "trap": _trap,
               "electro": _electro, "lofi": _lofi, "ochentas": _ochentas}


# ----------------------------------------------------------------------------
# API
# ----------------------------------------------------------------------------

def _guardar_wav(ruta, audio):
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(ruta), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def generar(genero="dembow", dur=30.0, bpm=None, semilla=0, ruta=None, volumen=0.8):
    """Crea una pista de `dur` segundos (con entrada y salida suaves) y devuelve la ruta del .wav."""
    genero = genero if genero in BPM_DEFECTO else "dembow"
    bpm = int(bpm or BPM_DEFECTO[genero])
    dur = float(max(4.0, dur))
    CACHE.mkdir(parents=True, exist_ok=True)
    ruta = Path(ruta) if ruta else CACHE / f"{genero}_{bpm}_{int(dur)}_{semilla}.wav"
    if ruta.exists() and ruta.stat().st_size > 1000:
        return str(ruta)
    pista = GENERADORES[genero](dur, bpm, semilla)
    pista = pista[: int(SR * dur)]
    # compresión suave y volumen parejo
    pico = float(np.abs(pista).max()) or 1.0
    pista = np.tanh(pista / pico * 1.6) / np.tanh(1.6) * volumen
    f_in, f_out = int(SR * 0.4), int(SR * min(1.5, dur / 4))
    pista[:f_in] *= np.linspace(0, 1, f_in)[:, None]
    pista[-f_out:] *= np.linspace(1, 0, f_out)[:, None]
    _guardar_wav(ruta, pista)
    return str(ruta)


def elegir_genero(tipo_video="general", mood="") -> str:
    """Dembow para acción, juegos y humor; bachata para historias, drama, anime emotivo y escenas calmadas."""
    t, m = f"{tipo_video} {mood}".lower(), mood.lower()
    calmado = any(k in t for k in ("romant", "triste", "drama", "emotiv", "calm", "paisaje", "historia", "amor",
                                   "nostalg", "pelicula", "relaj"))
    activo = any(k in t for k in ("accion", "gameplay", "juego", "minecraft", "roblox", "fortnite", "free fire",
                                  "gta", "pelea", "meme", "humor", "gracioso", "clutch", "hype", "carrera"))
    if calmado and not activo:
        return "bachata"
    return "dembow"


def bpm_para_video(tempo_video=None, genero="dembow") -> int:
    """Ajusta el BPM al ritmo de cortes del video si se conoce (los dos géneros aceptan un rango)."""
    rango = {"dembow": (96, 128), "bachata": (118, 138), "phonk": (125, 160), "trap": (130, 150),
             "electro": (120, 132), "lofi": (70, 92), "ochentas": (66, 84)}.get(genero, (90, 140))
    if not tempo_video:
        return BPM_DEFECTO[genero]
    return int(min(max(tempo_video, rango[0]), rango[1]))


if __name__ == "__main__":
    import sys
    g = sys.argv[1] if len(sys.argv) > 1 else "dembow"
    print(generar(g, float(sys.argv[2]) if len(sys.argv) > 2 else 20.0))
