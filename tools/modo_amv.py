"""
MODO AMV: edits al ritmo de la música, como los de anime/gameplay de Instagram y TikTok.

Qué hace:
  1. Escucha la canción y encuentra el BEAT (tempo, golpes fuertes y las «caídas» / drops).
  2. Elige el tramo de la canción con más energía (con su caída) y lo alinea a un golpe.
  3. Busca los mejores momentos de tu video (movimiento + sonido) y los MONTA cortando sobre el beat:
     cortes cada 2 tiempos, cada tiempo tras una caída y una racha de cortes relámpago al caer;
     cámara lenta justo antes de la caída.
  4. Una PALABRA GIGANTE por golpe (con brillo, rebote y letra distinta), zoom en cada golpe, sacudida,
     aberración de color y destellos en la caída, viñeta.
  5. Mezcla la canción (con impacto en la caída) y exporta el video vertical 1080x1920.

Lo que NO hace (todavía): poner el texto DETRÁS de los personajes (hace falta recortar a cada persona).

Uso:
    from tools import modo_amv
    r = modo_amv.hacer_amv("gameplay.mp4", "cancion.mp3", "salida.mp4", frase="NO HAY VUELTA ATRÁS")
    musica, desc, avisos = modo_amv.resolver_musica("phonk", genero="dembow", largo=30)

Música: `resolver_musica` busca en TU carpeta musica/, luego en Jamendo (música libre, necesita
JAMENDO_CLIENT_ID) y, si no hay nada, genera dembow/bachata por código. No descarga canciones comerciales.
Prueba suelta:  python -m tools.modo_amv video.mp4 cancion.mp3 --frase "NO ME RINDO" --largo 25
"""
import hashlib
import json
import math
import os
import queue
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np
from PIL import ImageEnhance, Image, ImageChops, ImageDraw, ImageFilter

from tools import tipografias as F

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

SR = 22050           # análisis de la canción
SR_OUT = 44100       # audio del video final
HOP, NFFT = 512, 1024
FPS = 30
CACHE = Path(tempfile.gettempdir()) / "luna_amv"
MAX_CORTES = 120

ESTILOS_PALABRA = [      # (color, brillo, fuente, mayúsculas, borde negro, hueco/neón[, fuerza del brillo])
    # neón de tubo (RIVAL verde, ALL naranja, LOSER rojo)
    ((150, 255, 140), (0, 255, 70), "tiltneon", True, False, False),
    ((255, 175, 70), (255, 95, 0), "tiltneon", True, False, False),
    ((255, 80, 80), (255, 0, 40), "tiltneon", True, False, False),
    # neón cursivo (FRIEND amarillo, script rosa)
    ((255, 242, 110), (255, 205, 0), "neonderthaw", False, False, False),
    ((255, 140, 210), (255, 40, 170), "pacifico", False, False, False),
    # serifa cursiva elegante, blanca con brillo suave (WINNER, AND, TAKES)
    ((255, 255, 255), (150, 185, 255), "cormorant", True, False, False, 0.45),
    ((255, 255, 255), (255, 170, 90), "playfair", True, False, False, 0.45),
    # serifa negra con halo blanco (IT)
    ((18, 18, 18), (255, 255, 255), "abril", True, False, False),
    # bloque grueso rojo con borde (NO SOY NADIE / UN IMPOSTOR)
    ((235, 25, 25), (120, 0, 0), "luckiest", True, True, False),
    # serifa roja y cursiva roja (Exacto. / forjan al hombre)
    ((225, 25, 25), (150, 0, 0), "dmserif", False, False, False),
    ((225, 25, 25), (150, 0, 0), "lobster", False, False, False),
    # alta y estrecha amarilla (NO / ESTÁ / AQUÍ) y gruesa amarilla (THE)
    ((255, 238, 0), (255, 200, 0), "pathway", True, False, False),
    ((255, 230, 40), (255, 190, 0), "anton", True, False, False),
    # máquina de escribir roja (HIJO), sans redondeada azul (un héroe), sans fina blanca (THE en la esquina)
    ((235, 35, 35), (170, 0, 0), "courier", True, False, False),
    ((60, 70, 235), (130, 150, 255), "nunito", False, False, False),
    ((255, 255, 255), (160, 160, 160), "oswald", True, False, False, 0.5),
    # clásicas que se quedan
    ((255, 255, 255), (255, 160, 60), "cinzel", True, False, False, 0.6),
    ((255, 238, 70), (255, 200, 0), "blackops", True, True, False),
]

FRASES_DEFECTO = {
    "accion": "NO HAY VUELTA ATRÁS, ESTE ES MI MOMENTO",
    "epico": "NACÍ PARA ESTO, NADIE ME DETIENE",
    "gracioso": "NO PUEDE SER, OTRA VEZ",
    "calmado": "RESPIRA, SIGUE ADELANTE",
    "triste": "TODO PASA, ESTO TAMBIÉN",
    "misterio": "NADA ES LO QUE PARECE",
}


def _clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def _out_back(x, s=1.9):
    x = _clamp(x) - 1
    return 1 + (s + 1) * x ** 3 + s * x ** 2


# ----------------------------------------------------------------------------
# Audio: leer, ritmo, tramo
# ----------------------------------------------------------------------------

def _leer_audio(ruta, sr, inicio=0.0, dur=None, canales=1):
    cmd = [FFMPEG, "-v", "error"]
    if inicio:
        cmd += ["-ss", f"{inicio:.3f}"]
    if dur:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", str(ruta), "-vn", "-ac", str(canales), "-ar", str(sr), "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=900)
    a = np.frombuffer(r.stdout, np.float32)
    if canales == 1:
        return a
    return a[: len(a) // canales * canales].reshape(-1, canales)


def _fuerza_onsets(x):
    """Qué tan fuerte es el 'golpe' en cada instante (flujo espectral de graves y medios)."""
    if len(x) < NFFT * 4:
        return np.zeros(8, np.float32)
    n = 1 + (len(x) - NFFT) // HOP
    idx = np.arange(NFFT)[None, :] + HOP * np.arange(n)[:, None]
    mag = np.abs(np.fft.rfft(x[idx] * np.hanning(NFFT).astype(np.float32), axis=1))
    S = np.log1p(30 * mag[:, :200])                       # hasta ~4 kHz
    flujo = np.concatenate([[0.0], np.maximum(0, S[1:] - S[:-1]).sum(axis=1)])
    k = max(3, int(SR / HOP * 0.8))
    base = np.convolve(flujo, np.ones(k) / k, mode="same")
    env = np.maximum(0, flujo - base)
    p = np.percentile(env, 98) + 1e-9
    return np.clip(env / p, 0, 1.5).astype(np.float32)


def _tempo(env):
    fps = SR / HOP
    e = env - env.mean()
    n = len(e)
    ac = np.fft.irfft(np.abs(np.fft.rfft(e, 2 * n)) ** 2)[:n]
    ac = ac / (ac[0] + 1e-9)
    lmin, lmax = int(fps * 60 / 200), min(n - 2, int(fps * 60 / 60))
    lags = np.arange(lmin, lmax)
    bpm = 60 * fps / lags
    prior = np.exp(-0.5 * (np.log2(bpm / 118.0) / 0.9) ** 2)
    punt = ac[lmin:lmax] * prior
    i = int(np.argmax(punt))
    lag = float(lags[i])
    if 0 < lag < n - 1:
        y0, y1, y2 = ac[int(lag) - 1], ac[int(lag)], ac[int(lag) + 1]
        den = y0 - 2 * y1 + y2
        if den != 0:
            lag += float(np.clip(0.5 * (y0 - y2) / den, -0.5, 0.5))
    return lag


def _rejilla(env, lag):
    """Mejor fase y ajuste fino del periodo: devuelve las posiciones (en cuadros de análisis) de cada beat."""
    n = len(env)
    mejor = (-1.0, lag, 0.0)
    for ajuste in np.linspace(-0.012, 0.012, 25):
        L = lag * (1 + ajuste)
        for fase in np.arange(0, L, 0.5):
            pos = np.arange(fase, n - 2, L)
            ip = np.round(pos).astype(int)
            v = np.maximum(np.maximum(env[np.clip(ip - 1, 0, n - 1)], env[ip]), env[np.clip(ip + 1, 0, n - 1)])
            s = v.mean() if len(v) else 0.0
            if s > mejor[0]:
                mejor = (s, L, fase)
    _, L, fase = mejor
    return np.arange(fase, n - 2, L), L


def bpm_conocido(ruta_audio):
    """Las canciones que genera Luna (tools/ritmos.py) llevan el BPM exacto en el nombre: phonk_148_42_7.wav"""
    m = re.match(r"^(dembow|bachata|phonk|trap|electro|lofi)_(\d{2,3})_", Path(str(ruta_audio)).name)
    return float(m.group(2)) if m else None


def analizar_ritmo(ruta_audio, max_seg=300.0, bpm=None) -> dict:
    """-> {bpm, beats (s), fuerza (0-1 por beat), compas0, caidas (índices de beat), duracion, energia}
    `bpm`: si ya se sabe (música generada), se usa en vez de adivinarlo."""
    x = _leer_audio(ruta_audio, SR, 0.0, max_seg)
    dur = len(x) / SR
    if dur < 4:
        raise RuntimeError("La música es demasiado corta.")
    env = _fuerza_onsets(x)
    bpm = bpm or bpm_conocido(ruta_audio)
    lag = (SR / HOP) * 60.0 / bpm if bpm else _tempo(env)
    pos, L = _rejilla(env, lag)
    beats = pos * HOP / SR
    bpm = 60.0 / (L * HOP / SR)
    n = len(env)
    ip = np.round(pos).astype(int)
    fuerza = np.array([env[max(0, i - 2): min(n, i + 3)].max() for i in ip], np.float32)
    fuerza = np.clip(fuerza / (fuerza.max() + 1e-9), 0.15, 1.0)
    # energía (volumen) por beat
    per = int(L * HOP)
    energia = np.array([float(np.sqrt((x[int(b * SR): int(b * SR) + per] ** 2).mean() + 1e-12)) for b in beats], np.float32)
    # en qué beat de cada grupo de 4 cae el golpe más fuerte (el «uno» del compás)
    suma = [float(fuerza[r::4].sum()) for r in range(4)]
    compas0 = int(np.argmax(suma))
    # caídas: un «uno» donde la energía sube mucho respecto a los 4 beats anteriores
    caidas = []
    cand = []
    for i in range(4, len(beats) - 4):
        if (i - compas0) % 4 != 0:
            continue
        antes, despues = energia[i - 4: i].mean() + 1e-9, energia[i: i + 4].mean()
        cand.append((despues / antes, i))
    for razon, i in sorted(cand, reverse=True):
        if razon > 1.45 and all(abs(i - j) >= 8 for j in caidas):
            caidas.append(i)
        if len(caidas) >= 3:
            break
    return {"bpm": float(bpm), "beats": beats, "fuerza": fuerza, "compas0": compas0,
            "caidas": sorted(caidas), "duracion": dur, "energia": energia}


def elegir_inicio(ritmo, largo) -> float:
    """Segundo de la canción donde empieza el tramo más intenso (alineado a un «uno» del compás)."""
    beats, en = ritmo["beats"], ritmo["energia"]
    if ritmo["duracion"] <= largo + 1.0:
        return float(beats[ritmo["compas0"]]) if len(beats) > ritmo["compas0"] and beats[ritmo["compas0"]] < 1.5 else 0.0
    per = 60.0 / ritmo["bpm"]
    nb = max(4, int(largo / per))
    mejor, ini = -1.0, 0.0
    for i in range(ritmo["compas0"] % 4, len(beats) - nb, 4):
        if beats[i] + largo > ritmo["duracion"]:
            break
        puntaje = float(en[i: i + nb].mean())
        if any(i + 4 <= c <= i + nb * 0.6 for c in ritmo["caidas"]):
            puntaje *= 1.35
        if puntaje > mejor:
            mejor, ini = puntaje, float(beats[i])
    return ini


# ----------------------------------------------------------------------------
# Música: de dónde sale
# ----------------------------------------------------------------------------

def _descargar(url, destino):
    import requests
    destino = Path(destino)
    if destino.exists() and destino.stat().st_size > 5000:
        return str(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    r = requests.get(url, timeout=60, stream=True)
    r.raise_for_status()
    with open(destino, "wb") as f:
        for trozo in r.iter_content(65536):
            f.write(trozo)
    return str(destino)


def resolver_musica(consulta="", genero=None, largo=30.0, adjunto=None, semilla=0):
    """
    -> (ruta | None, descripcion, avisos)
    Orden: archivo que adjuntaste -> tu carpeta musica/ (por nombre) -> Jamendo (música libre) ->
    si no pediste una canción concreta: una de tu carpeta al azar o dembow/bachata generado.
    Si pediste una canción concreta y no está, devuelve None para que Luna te lo diga (no la descarga).
    """
    avisos = []
    if adjunto and os.path.exists(str(adjunto)):
        return str(adjunto), "tu archivo " + Path(adjunto).name, avisos
    try:
        from tools import musica as MU
    except Exception:  # noqa: BLE001
        MU = None
    consulta = (consulta or "").strip()
    if consulta and MU is not None:
        q = MU.consulta_limpia(consulta)
        if q:
            loc = MU.buscar_local(consulta)
            if loc:
                donde = "de tu carpeta musica/" if loc[0].get("fuente") != "pc" else \
                    f"de tu PC ({Path(loc[0]['ruta']).parent.name})"
                ruta = loc[0]["ruta"]
                if ruta.lower().endswith(getattr(MU, "EXT_VIDEO_CANCION", ())):   # la canción bajada como video
                    destino = CACHE / (hashlib.sha1(ruta.encode()).hexdigest()[:12] + ".m4a")
                    if not destino.exists():
                        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", ruta, "-vn", "-c:a", "aac",
                                            "-b:a", "192k", str(destino)], capture_output=True)
                        if r.returncode != 0 or not destino.exists():
                            avisos.append(f"«{Path(ruta).name}» no tiene sonido que pueda usar.")
                            return None, "", avisos
                    ruta = str(destino)
                return ruta, f"«{loc[0]['titulo']}» {donde}", avisos
            if os.getenv("JAMENDO_CLIENT_ID"):
                try:
                    for p in MU.buscar_jamendo(consulta, 6):
                        coincide = getattr(MU, "coincide", None)
                        cancion_concreta = (re.search(r"\bde\b|\bby\b| - ", consulta.lower())
                                            and len(q.split()) >= 2)       # «Gold de Spandau Ballet», no «lofi»
                        if coincide and cancion_concreta and not coincide(consulta, p.get("titulo", ""),
                                                                           p.get("artista", "")):
                            continue                  # se llama parecido pero NO es la que pediste
                        if p.get("url"):
                            ruta = _descargar(p["url"], CACHE / (hashlib.sha1(p["url"].encode()).hexdigest()[:12] + ".mp3"))
                            lic = p.get("licencia", "")
                            if p.get("uso_comercial") is False:
                                avisos.append(f"Ojo: la licencia ({lic}) no permite uso comercial.")
                            return ruta, f"«{p['titulo']}» de {p.get('artista', '')} (Jamendo, {lic})", avisos
                except Exception as e:  # noqa: BLE001
                    avisos.append(f"No pude buscar en Jamendo ({e.__class__.__name__}).")
            avisos.append(f"No encontré «{consulta}» en tu PC"
                          + (" ni en Jamendo" if os.getenv("JAMENDO_CLIENT_ID") else "")
                          + f". Busqué en: {MU.donde_busco()} (y sus subcarpetas), archivos de audio y videos "
                            "con ese nombre. Así que el archivo no está en tu PC o tiene otro nombre"
                          + (": lo más parecido que vi fue " + ", ".join(f"«{x}»" for x in MU.parecidos(consulta))
                             + " (dime ese nombre y lo uso)" if MU.parecidos(consulta) else "")
                          + ". Ojo: escucharla en YouTube no la guarda en tu PC. Pon el archivo (mp3, m4a, mp4…) "
                            "en la carpeta musica/ de Luna o adjúntalo con 📎 y lo uso.")
            return None, "", avisos
    # sin canción concreta: yo elijo
    if MU is not None:
        locales = MU.listar_local()
        if locales:
            p = random.Random(semilla).choice(locales)
            return p["ruta"], f"«{p['titulo']}» de tu carpeta musica/", avisos
    try:
        from tools import ritmos
        g = genero if genero in ("dembow", "bachata") else "dembow"
        return ritmos.generar(g, max(20.0, largo + 6), semilla=semilla), f"{g} generado por el programa", avisos
    except Exception as e:  # noqa: BLE001
        avisos.append(f"No pude generar música: {e}")
        return None, "", avisos


# ----------------------------------------------------------------------------
# Video: buscar los mejores momentos
# ----------------------------------------------------------------------------

def info_video(ruta) -> dict:
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60)
    t = r.stderr.decode(errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", t)
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0
    w = h = 0
    for linea in t.splitlines():
        if "Video:" in linea and not w:
            mm = re.search(r"(\d{2,5})x(\d{2,5})", linea.split("Video:")[1])
            if mm:
                w, h = int(mm[1]), int(mm[2])
    rot = re.search(r"rotation of (-?\d+(?:\.\d+)?)", t)
    if rot and abs(float(rot[1])) in (90.0, 270.0):
        w, h = h, w
    return {"duracion": dur, "ancho": w, "alto": h, "audio": "Audio:" in t}


def momentos_video(ruta, dur_video, n):
    """Los n mejores momentos [(inicio_s, puntaje)] por movimiento de imagen y cambios de sonido."""
    W_, H_, paso = 96, 54, 4
    paso_s = 1.0 / paso
    n_paso = max(1, int(dur_video * paso))
    mov = np.zeros(n_paso, np.float32)
    try:
        p = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(ruta), "-an", "-vf",
                              f"fps={paso},scale={W_}:{H_},format=gray", "-f", "rawvideo", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        prev, i = None, 0
        while True:
            buf = p.stdout.read(W_ * H_)
            if len(buf) < W_ * H_:
                break
            g = np.frombuffer(buf, np.uint8).astype(np.float32)
            if prev is not None and i < n_paso:
                mov[i] = float(np.abs(g - prev).mean())
            prev, i = g, i + 1
        p.wait()
    except Exception:  # noqa: BLE001
        pass
    aud = np.zeros(n_paso, np.float32)
    a = _leer_audio(ruta, 8000, 0.0, dur_video + 1)
    if len(a) > 2000:
        k = 8000 // paso
        m = len(a) // k
        rms = np.sqrt((a[: m * k].reshape(m, k) ** 2).mean(axis=1) + 1e-12)
        db = 20 * np.log10(rms + 1e-6)
        aud[: min(n_paso, m)] = np.maximum(0, db - np.median(db))[: n_paso]

    def norm(v):
        hi = np.percentile(v, 98) + 1e-9
        return np.clip(v / hi, 0, 1)
    score = 0.65 * norm(mov) + 0.35 * norm(aud)
    k = max(1, int(1.5 * paso))
    suave = np.convolve(score, np.ones(k) / k, mode="same")
    libres = np.ones(n_paso, bool)
    out = []
    # en videos largos los planos se separan más (que salgan de TODO el video, no de una sola escena)
    sep = int(paso * max(1.0, min(12.0, dur_video / max(1, n) / 6)))
    for _ in range(max(n, 1) * 4):
        c = np.where(libres, suave, -1)
        i = int(np.argmax(c))
        if c[i] < 0:
            break
        out.append((max(0.0, i * paso_s - 0.6), float(suave[i])))
        libres[max(0, i - sep): i + sep + 1] = False
        if len(out) >= n:
            break
    return out or [(0.0, 0.0)]


# ----------------------------------------------------------------------------
# Plan: cortes sobre el beat y palabras
# ----------------------------------------------------------------------------

def planear_cortes(ritmo, inicio, largo, denso=False, lento=False):
    """-> (cortes, beats_rel, fuerza_rel, caidas_rel, bordes_en_beat)
    cortes = [(t0, t1, velocidad)] en segundos de SALIDA (0 = primer segundo del tramo elegido)."""
    beats = ritmo["beats"] - inicio
    per = 60.0 / ritmo["bpm"]
    ok = np.where((beats >= -0.05) & (beats < largo - 0.2))[0]
    caidas = ritmo["caidas"]
    en_racha = lambda g: any(c <= g < c + 2 for c in caidas)
    en_golpe = lambda g: any(c + 2 <= g < c + 8 for c in caidas)
    fronteras = {0.0: False}                        # tiempo -> ¿cae justo en un beat?
    for g in ok:
        t = float(max(0.0, beats[g]))
        if en_racha(g):
            fronteras[t] = True
            fronteras[t + per / 2] = False
        elif en_golpe(g) or denso or (g - ritmo["compas0"]) % (4 if lento else 2) == 0:
            fronteras[t] = True
    tiempos = sorted(t for t in fronteras if t < largo - 0.1)
    limpios = [tiempos[0]]
    for t in tiempos[1:]:
        if t - limpios[-1] >= 0.14:
            limpios.append(t)
    while len(limpios) > MAX_CORTES:                 # demasiados cortes: se quitan los más cercanos entre sí
        d = [(limpios[i + 1] - limpios[i], i) for i in range(len(limpios) - 1)]
        _, i = min(d)
        del limpios[i + 1]
    limpios.append(float(largo))
    caida_t = [float(beats[c]) for c in caidas if 0 <= beats[c] < largo]
    cortes = []
    for i in range(len(limpios) - 1):
        a, b = limpios[i], limpios[i + 1]
        vel = 1.0
        if any(abs(b - ct) < 0.12 for ct in caida_t):           # el tramo justo antes de la caída va en cámara lenta
            vel = 0.5
        elif i % 7 == 5:
            vel = 0.75
        cortes.append((a, b, vel))
    fuerza = ritmo["fuerza"][ok]
    return cortes, beats[ok], fuerza, caida_t, [t for t in limpios[:-1] if fronteras.get(t, False)]


def secciones_mezcla(ruta_musica, inicio, largo, caidas_rel):
    """
    AMV + CINEMÁTICO: dónde va cada estilo según la energía de la música.
    Partes tranquilas (intro, valles, final) -> «cine»; partes fuertes (caída y golpes) -> «amv».
    -> [(t0, t1, "cine"|"amv")] en segundos de salida.
    """
    paso = 0.25
    a = _leer_audio(ruta_musica, 8000, inicio, largo)
    n = max(1, int(largo / paso))
    k = int(8000 * paso)
    e = np.zeros(n, np.float32)
    m = min(n, len(a) // k)
    if m:
        e[:m] = np.sqrt((a[: m * k].reshape(m, k) ** 2).mean(axis=1) + 1e-12)
    v = int(2.0 / paso)
    e = np.convolve(e, np.ones(v) / v, mode="same")
    umbral = float(np.percentile(e[:max(1, m)], 45))
    cine = e < umbral
    t = np.arange(n) * paso
    cine[t < max(2.5, largo * 0.15)] = True                     # empieza tranquilo (presentación)
    for c in caidas_rel:                                        # la caída y sus golpes siempre en AMV
        cine[(t >= c) & (t < c + 6.0)] = False
        if c > 3.0:
            cine[(t >= max(0.0, c - 2.5)) & (t < c)] = True      # justo antes: calma -> negro -> ¡golpe!
    cine[t >= largo - max(2.5, largo * 0.12)] = True            # final lento y emotivo
    # tramos demasiado cortos (< 2 s) se juntan con el de al lado
    secc, i = [], 0
    while i < n:
        j = i
        while j < n and cine[j] == cine[i]:
            j += 1
        secc.append([i * paso, min(largo, j * paso), "cine" if cine[i] else "amv"])
        i = j
    cambiado = True
    while cambiado and len(secc) > 1:
        cambiado = False
        for q, (a0, a1, tp) in enumerate(secc):
            if a1 - a0 < 2.0:
                vecino = q - 1 if q > 0 else q + 1
                secc[vecino][0], secc[vecino][1] = min(secc[vecino][0], a0), max(secc[vecino][1], a1)
                del secc[q]
                cambiado = True
                break
    unidas = []
    for a0, a1, tp in secc:
        if unidas and unidas[-1][2] == tp:
            unidas[-1][1] = a1
        else:
            unidas.append([a0, a1, tp])
    return [tuple(x) for x in unidas]


def tipo_en(secc, t):
    for a0, a1, tp in secc or []:
        if a0 <= t < a1:
            return tp
    return "amv"


def unir_cortes_cine(cortes, secc, minimo=1.8):
    """En los tramos de cine los planos duran más (se juntan cortes seguidos, siempre sobre el beat)."""
    out = []
    for a, b, v in cortes:
        if (out and tipo_en(secc, a) == "cine" and tipo_en(secc, out[-1][0]) == "cine"
                and out[-1][1] - out[-1][0] < minimo and tipo_en(secc, out[-1][0]) == tipo_en(secc, b - 0.01)):
            out[-1] = (out[-1][0], b, 1.0)
        else:
            out.append((a, b, 1.0 if tipo_en(secc, a) == "cine" else v))
    return out


def posiciones_mezcla(palabras, secc, semilla=1):
    """
    Palabras en los tramos de cine: chicas, elegantes y en las ESQUINAS (THE arriba a la izquierda…).
    -> {índice: {"x": 0..1, "y": 0..1, "ancla": "izq"|"der"}}
    """
    esquinas = [(0.07, 0.12, "izq"), (0.93, 0.86, "der"), (0.93, 0.12, "der"), (0.07, 0.86, "izq")]
    rnd = random.Random(semilla)
    out, k = {}, rnd.randrange(4)
    for i, (t0, _t1, _w, _e) in enumerate(palabras):
        if tipo_en(secc, t0) == "cine":
            x, y, ancla = esquinas[k % 4]
            out[i] = {"x": x, "y": y, "ancla": ancla}
            k += 1
    return out


ESTILOS_ESQUINA = (5, 6, 15, 16)          # cormorant, playfair, oswald fina, cinzel: elegantes para las esquinas


def frase_para(an=None, llm_json=None, texto=None) -> str:
    """El texto que sale en grande: el tuyo, uno de la IA según el video, o uno por defecto."""
    if texto and texto.strip():
        return texto.strip()
    an = an or {}
    if llm_json is not None:
        try:
            r = llm_json(
                "Escribe una frase corta y potente en español (de 4 a 9 palabras, en mayúsculas, sin emojis) para "
                "ponerla en letras gigantes en un edit al ritmo de la música. Que encaje con el video. "
                'Responde SOLO JSON: {"frase": "..."}',
                json.dumps({"tipo": an.get("tipo"), "juego": an.get("juego"), "ambiente": an.get("ambiente"),
                            "resumen": an.get("resumen")}, ensure_ascii=False), 200)
            f = str((r or {}).get("frase", "")).strip()
            if 3 <= len(f) <= 90:
                return f.upper()
        except Exception:  # noqa: BLE001
            pass
    return FRASES_DEFECTO.get(an.get("ambiente"), FRASES_DEFECTO["accion"])


def eventos_palabras(frase, bordes_en_beat, largo):
    """Una palabra por golpe, en orden, repitiendo la frase si hace falta. -> [(t0, t1, palabra, estilo)]"""
    palabras = [w for w in re.split(r"\s+", frase.strip()) if w]
    if not palabras or not bordes_en_beat:
        return []
    ev = []
    for i, t in enumerate(bordes_en_beat):
        fin = bordes_en_beat[i + 1] if i + 1 < len(bordes_en_beat) else largo
        w = palabras[i % len(palabras)]
        estilo = random.choice([k for k in range(len(ESTILOS_PALABRA)) if not ev or k != ev[-1][3]])
        ev.append((t, min(fin, t + 1.3), w, estilo))
    return ev


# palabras cortas que unen («de», «la», «the»…): en los edits buenos van chicas y en letra cursiva o elegante
CONECTORES = {"de", "la", "el", "y", "en", "mi", "tu", "que", "a", "un", "una", "lo", "se", "me", "te", "es",
              "los", "las", "del", "al", "por", "con", "su", "sus", "ni", "o", "the", "of", "and", "to", "is",
              "it", "i", "my", "you", "in", "on", "a", "an", "be", "for", "me", "we"}
FUENTES_SCRIPT = {"neonderthaw", "pacifico", "lobster", "cormorant", "playfair"}
FUENTES_DIFICILES = {"neonderthaw", "pacifico"}          # cursivas finas: no para palabras largas (no se leen)
FUENTES_CONECTOR = ("cormorant", "playfair", "lobster")   # cursivas que se leen bien en chico


def _limpia(w):
    return re.sub(r"[^a-z0-9áéíóúñü]", "", str(w).lower())


def repartir_estilos(palabras, semilla=1):
    """
    Reparte las FUENTES como una baraja: pasan todas antes de repetir una, nunca dos iguales seguidas,
    los conectores («de», «la», «the») en cursiva/elegante y las palabras largas en letras que se leen bien.
    -> la misma lista con el estilo cambiado.
    """
    rnd = random.Random(semilla * 7919 + 3)
    grupos = {}
    for k, e in enumerate(ESTILOS_PALABRA):
        grupos.setdefault(e[2], []).append(k)
    bolsa, prev, out = [], None, []
    for t0, t1, w, _e in palabras:
        limpio = _limpia(w)
        if limpio in CONECTORES:
            clave = rnd.choice([c for c in FUENTES_CONECTOR if c in grupos and c != prev] or list(grupos))
        else:
            if not bolsa:                   # las de impacto (bloque, neón) entran dos veces en la baraja
                bolsa = [c for c in grupos for _ in range(1 if c in FUENTES_SCRIPT else 2)]
                rnd.shuffle(bolsa)
            # la siguiente de la baraja que encaje (no la misma de antes; cursivas finas solo en palabras cortas)
            idx = next((j for j in range(len(bolsa) - 1, -1, -1)
                        if bolsa[j] != prev and not (len(limpio) > 8 and bolsa[j] in FUENTES_DIFICILES)), None)
            if idx is None:
                clave = rnd.choice([c for c in grupos if c != prev and c not in FUENTES_DIFICILES])
            else:
                clave = bolsa.pop(idx)
        out.append((t0, t1, w, rnd.choice(grupos[clave])))
        prev = clave
    return out


# ----------------------------------------------------------------------------
# Dibujo
# ----------------------------------------------------------------------------

def _render_palabra(texto, estilo, W, H, grande=False, partir=True):
    """
    Una palabra gigante con brillo. `grande`: casi todo el ancho (cuando va DETRÁS del personaje).
    Las palabras largas a veces se parten en dos líneas (WIN / NER), como en los AMV épicos.
    """
    color, brillo, clave, mayus, borde = ESTILOS_PALABRA[estilo][:5]
    hueco = len(ESTILOS_PALABRA[estilo]) > 5 and ESTILOS_PALABRA[estilo][5]
    txt = texto.upper() if mayus else texto
    fuerza = ESTILOS_PALABRA[estilo][6] if len(ESTILOS_PALABRA[estilo]) > 6 else 1.0
    lineas = [txt]
    if not partir:
        pass
    elif " " in txt.strip():                                       # frase: se parte por el espacio (NO SOY / NADIE)
        pal = txt.split()
        corte = min(range(1, len(pal)), key=lambda k: abs(len(" ".join(pal[:k])) - len(" ".join(pal[k:]))))
        lineas = [" ".join(pal[:corte]), " ".join(pal[corte:])]
    elif len(txt) >= 6 and estilo % 3 == 2 and clave not in ("neonderthaw", "pacifico", "lobster"):
        mitad = (len(txt) + 1) // 2                                # una palabra larga: WIN / NER
        lineas = [txt[:mitad], txt[mitad:]]
    maxw = W * (0.86 if grande else 0.84)          # margen: el brillo y el temblor no se salen del cuadro
    tam = int(min(H * (0.24 if grande else 0.17), W * (0.5 if grande else 0.36)) * (1.25 if len(lineas) > 1 else 1))
    while True:
        f = F._cargar_clave(clave, tam)
        if max(f.getlength(li) for li in lineas) <= maxw or tam <= 36:
            break
        tam -= 6
    sw = max(2, int(tam * 0.045)) if borde else 0
    sh = max(3, int(tam * 0.035))                                  # grosor del tubo de neón (hueco)
    cajas = [f.getbbox(li, stroke_width=sw + (sh if hueco else 0)) for li in lineas]
    alto_linea = max(b - t for _l, t, _r, b in cajas)
    ancho = max(r - l for l, _t, r, _b in cajas)
    pad = int(tam * 0.55)
    interlineado = int(alto_linea * 0.92)
    size = (ancho + 2 * pad, alto_linea + interlineado * (len(lineas) - 1) + 2 * pad)
    capa = Image.new("L", size, 0)
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    dc, di = ImageDraw.Draw(capa), ImageDraw.Draw(img)
    for k, (li, (l, t, r, b)) in enumerate(zip(lineas, cajas)):
        x = pad - l + (ancho - (r - l)) // 2 + (int(tam * 0.25) * (1 if k else -1) if len(lineas) > 1 else 0)
        y = pad - t + k * interlineado
        dc.text((x, y), li, font=f, fill=255, stroke_width=max(2, int(tam * 0.05)))
    halo = capa.filter(ImageFilter.GaussianBlur(tam * 0.13)).point(lambda v: min(255, int(v * 2.1 * fuerza)))
    glow = Image.new("RGBA", size, tuple(brillo) + (0,))
    glow.putalpha(halo)
    img.alpha_composite(glow)
    for k, (li, (l, t, r, b)) in enumerate(zip(lineas, cajas)):
        x = pad - l + (ancho - (r - l)) // 2 + (int(tam * 0.25) * (1 if k else -1) if len(lineas) > 1 else 0)
        y = pad - t + k * interlineado
        if hueco:                                                  # solo el contorno, como un tubo de neón
            di.text((x, y), li, font=f, fill=(0, 0, 0, 0), stroke_width=sh, stroke_fill=tuple(color) + (255,))
        else:
            di.text((x, y), li, font=f, fill=tuple(color) + (255,), stroke_width=sw, stroke_fill=(0, 0, 0, 255))
    solido = np.where((np.asarray(img)[..., 3] > 200).any(axis=0))[0]   # que ninguna letra se salga del cuadro
    if len(solido) and solido[-1] - solido[0] > maxw:
        k = maxw / float(solido[-1] - solido[0])
        img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)
    return img


class _Efectos:
    """Todo lo que se dibuja encima del montaje, guiado por los golpes de la música."""

    def __init__(self, W, H, n, beats_rel, fuerza, caidas_rel, bordes, palabras, recortador=None, fx=None):
        self.W, self.H, self.n = W, H, n
        fx = fx or {}
        z = np.zeros(n, np.float32)
        self.negro = fx.get("negro", z.astype(bool))           # cuadros en negro (antes de la caída)
        self.congelado = fx.get("congelado", z.astype(bool))   # imagen congelada: fondo B/N, líneas manga, brillo
        self.zoom_extra = fx.get("zoom", z + 1.0)              # «repetir»: el mismo golpe cada vez más cerca
        self.glitch = fx.get("glitch", set())                  # 2 cuadros de glitch fino en algunos cortes
        self.especial = fx.get("especial", z.astype(bool))     # brillo de bordes del personaje
        self._prev, self._s_prev, self._media = None, 1.0, None
        self.capa = fx.get("capa")                             # letras animadas de Remotion (ffmpeg -> rgba)
        self.cine = fx.get("cine", z.astype(bool))             # AMV + cine: partes tranquilas sin golpes ni temblor
        self.rayos = fx.get("rayos", z.astype(bool))           # final: brillo de luz (bloom)
        self.fundido = fx.get("fundido", set())                # cortes de cine con doble imagen
        self._pre, self._fade, self.posiciones = None, None, {}
        if len(self.cine) < n:
            self.cine = np.concatenate([self.cine, np.zeros(n - len(self.cine), bool)])
            self.rayos = np.concatenate([self.rayos, np.zeros(n - len(self.rayos), bool)])
        self.capa_actual = None      # PNG de Remotion de este cuadro (lo carga el hilo lector)
        self.premask = None          # máscara calculada por adelantado (futuro) para este cuadro
        self.pre_on = False          # True = las máscaras las calcula el hilo de fondo
        self._caja = None            # zoom/sacudida del cuadro (para mover la máscara igual)
        self.lineas = [self._lineas_manga(W, H, k) for k in range(3)]
        # sacudida con curva (resorte que se calma), en los golpes fuertes y en la caída
        t_ = np.arange(n) / FPS
        self.sx, self.sy = np.zeros(n, np.float32), np.zeros(n, np.float32)
        golpes = [(b, s) for b, s in zip(beats_rel, fuerza) if s > 0.75] + [(d, 1.6) for d in caidas_rel]
        for b, s in golpes:
            dt = t_ - b
            env = np.where(dt >= 0, np.exp(-np.clip(dt, 0, None) / 0.16), 0) * min(1.6, s)
            self.sx += env * np.sin(2 * np.pi * 9.0 * np.clip(dt, 0, None))
            self.sy += env * np.cos(2 * np.pi * 7.0 * np.clip(dt, 0, None) + 0.7)
        self.rec = recortador if (recortador is not None and recortador.ok) else None
        self.cortes_f = {int(round(b * FPS)) for b in bordes}
        self._mask, self._mask_f = None, -99
        self.detras = 0                                         # cuadros con la palabra detrás del personaje
        t = np.arange(n) / FPS
        self.pulso, self.golpe, self.destello = (np.zeros(n, np.float32) for _ in range(3))
        for b, s in zip(beats_rel, fuerza):
            self.pulso = np.maximum(self.pulso, np.where(t >= b, s * np.exp(-np.clip(t - b, 0, None) / 0.11), 0))
        for d in caidas_rel:
            self.golpe = np.maximum(self.golpe, np.where(t >= d, np.exp(-np.clip(t - d, 0, None) / 0.28), 0))
        for b in bordes:
            self.destello = np.maximum(self.destello, np.where(t >= b, np.exp(-np.clip(t - b, 0, None) / 0.045), 0))
        self.palabras = palabras
        self._cache = {}

    @staticmethod
    def _lineas_manga(W, H, semilla):
        """Líneas de velocidad estilo manga alrededor del centro (RGBA)."""
        rnd = np.random.default_rng(semilla)
        img = Image.new("L", (W, H), 0)
        d = ImageDraw.Draw(img)
        cx, cy, R = W / 2, H / 2, math.hypot(W, H)
        for _ in range(110):
            a = rnd.uniform(0, 2 * math.pi)
            ancho = rnd.uniform(0.004, 0.012)
            r0 = rnd.uniform(0.33, 0.48) * min(W, H) * 1.3
            p = [(cx + r0 * math.cos(a), cy + r0 * math.sin(a)),
                 (cx + R * math.cos(a - ancho), cy + R * math.sin(a - ancho)),
                 (cx + R * math.cos(a + ancho), cy + R * math.sin(a + ancho))]
            d.polygon(p, fill=int(rnd.uniform(150, 255)))
        capa = Image.new("RGBA", (W, H), (255, 255, 255, 0))
        capa.putalpha(img.filter(ImageFilter.GaussianBlur(1.2)))
        return capa

    def _mascara_libre(self, fr, f):
        """Máscara del personaje para los efectos (aunque no haya palabra)."""
        if self.rec is None:
            return None
        if self._mask_f != f:
            return self._mascara(fr, f)
        return self._mask

    def _palabra(self, w, estilo):
        k = (w, estilo)
        if k not in self._cache:
            img = _render_palabra(w, estilo, self.W, self.H, grande=self.rec is not None)
            esc = getattr(self, "escala_letras", 1.0)
            if abs(esc - 1.0) > 0.01:
                img = img.resize((max(2, int(img.width * esc)), max(2, int(img.height * esc))), Image.LANCZOS)
            self._cache[k] = img
        return self._cache[k]

    @staticmethod
    def _se_lee(m, a_ch, px, py, max_tapado=0.5):
        """¿Se sigue leyendo la palabra si el personaje va delante? (tapa menos de la mitad de las letras)"""
        caja = (max(0, px), max(0, py), min(m.width, px + a_ch.width), min(m.height, py + a_ch.height))
        if caja[2] <= caja[0] or caja[3] <= caja[1]:
            return True
        mm = np.asarray(m.crop(caja).resize((96, 48)), np.float32) / 255.0
        aa = np.asarray(a_ch.crop((caja[0] - px, caja[1] - py, caja[2] - px, caja[3] - py)).resize((96, 48)),
                        np.float32) / 255.0
        letras = aa > 0.5
        return not letras.any() or float(mm[letras].mean()) < max_tapado

    def _mascara(self, fr, f):
        """Máscara del personaje: se recalcula cada 2 cuadros y siempre justo después de un corte."""
        if self.pre_on:                     # la calculó el hilo de fondo sobre el cuadro sin efectos: se mueve igual
            if self._mask_f != f:
                fut = self.premask
                m = fut.result() if fut is not None else None
                if m is not None and self._caja is not None:
                    m = m.resize((self.W, self.H), Image.BILINEAR, box=self._caja)
                self._mask, self._mask_f = m, f
            return self._mask
        nuevo_plano = any(self._mask_f < c <= f for c in self.cortes_f)
        if self._mask_f < 0 or nuevo_plano or f - self._mask_f >= 2:
            self._mask, self._mask_f = self.rec.mascara(fr), f
        return self._mask

    def _brillo_luz(self, fr, f):
        """Final: las luces brillan y sueltan rayos suaves hacia abajo (como el campeón bajo los focos)."""
        W, H = self.W, self.H
        chico = fr.resize((W // 6, H // 6), Image.BILINEAR)
        a = np.asarray(chico, np.float32)
        lum = a.mean(axis=2)
        luz = np.clip((lum - 165) / 90, 0, 1)[..., None] * a
        bl = Image.fromarray(luz.astype(np.uint8)).filter(ImageFilter.GaussianBlur(6))
        rayo = Image.fromarray(luz.astype(np.uint8)).resize((W // 6, H // 60), Image.BILINEAR) \
            .resize((W // 6, H // 6), Image.BICUBIC)                       # se estira hacia abajo: rayos de luz
        luz2 = ImageChops.add(bl, rayo.filter(ImageFilter.GaussianBlur(3)), scale=1.4)
        luz2 = luz2.resize((W, H), Image.BILINEAR)
        tibio = ImageChops.multiply(luz2, Image.new("RGB", (W, H), (255, 236, 200)))
        return ImageChops.screen(fr, tibio)

    def _esquina(self, fr, w, estilo, pos, dt, resta):
        """Palabra chica y elegante en una esquina: aparece suave y se va suave."""
        k = ("esq", w, estilo)
        if k not in self._cache:
            img = _render_palabra(w, estilo, self.W, self.H, grande=False, partir=len(w) > 12 and " " in w)
            esc = min(1.0, (self.W * 0.44) / max(1, img.width), (self.H * 0.11) / max(1, img.height))
            self._cache[k] = img.resize((max(2, int(img.width * esc)), max(2, int(img.height * esc))), Image.LANCZOS)
        img = self._cache[k]
        alfa = min(_clamp(dt / 0.25), _clamp(resta / 0.2))
        a_ch = img.getchannel("A").point([int(v * alfa) for v in range(256)])
        px = int(self.W * pos["x"] - (0 if pos["ancla"] == "izq" else img.width))
        py = int(self.H * pos["y"] - img.height / 2 - (1 - alfa) * 12)
        fr = fr.copy()
        fr.paste(img.convert("RGB"), (px, py), a_ch)
        return fr

    def _leer_capa(self):
        if self.capa is None:
            return None
        buf = self.capa.stdout.read(self.W * self.H * 4)
        if len(buf) < self.W * self.H * 4:
            self.capa = None
            return None
        return buf

    def cuadro(self, arr, f):
        W, H = self.W, self.H
        t = f / FPS
        capa = self.capa_actual                                   # PNG de Remotion (None = cuadro sin letras)
        if self.negro[f]:                                         # negro + silencio antes de la caída
            self._prev = None
            return bytes(W * H * 3)
        fr = Image.fromarray(arr)
        # 1) igualar el color entre planos: cada plano se acerca al color medio del edit
        a = np.asarray(fr.resize((64, 112)), np.float32).reshape(-1, 3).mean(axis=0)
        self._media = a if self._media is None else self._media * 0.97 + a * 0.03
        gan = np.clip(1.0 + 0.5 * (self._media / np.maximum(a, 1.0) - 1.0), 0.85, 1.18)
        if np.abs(gan - 1).max() > 0.02:                          # con tabla de color: mucho más rápido
            fr = fr.point([min(255, int(v * g)) for g in gan for v in range(256)])
        # 2) zoom al ritmo + zoom de «repetir» + sacudida con curva
        cine = bool(self.cine[f])
        if cine:                                                  # cine: solo el acercamiento lento, sin golpes
            s, dx, dy = float(self.zoom_extra[f]), 0.0, 0.0
        else:
            s = (1.0 + 0.05 * float(self.pulso[f]) + 0.07 * float(self.golpe[f])) * float(self.zoom_extra[f])
            dx = W * 0.016 * float(self.sx[f])
            dy = H * 0.010 * float(self.sy[f])
        self._caja = None
        if s > 1.002 or abs(dx) > 0.5 or abs(dy) > 0.5:
            w, h = W / s, H / s
            x0 = min(max(0.0, (W - w) / 2 + dx), W - w)
            y0 = min(max(0.0, (H - h) / 2 + dy), H - h)
            self._caja = (x0, y0, x0 + w, y0 + h)
            fr = fr.resize((W, H), Image.BILINEAR, box=self._caja)
        # 3) desenfoque de movimiento: en los zooms rápidos y las sacudidas se mezcla con el cuadro anterior
        vel = abs(s - self._s_prev) * 60 + (abs(dx) + abs(dy)) / (W * 0.02)
        if self._prev is not None and vel > 0.25 and f not in self.cortes_f and not cine:
            fr = Image.blend(fr, self._prev, min(0.45, 0.15 + 0.2 * vel))
        self._s_prev = s
        if cine:
            fr = ImageEnhance.Color(fr).enhance(0.84)              # color más suave, de película
            if f in self.fundido and self._pre is not None:        # doble imagen: el plano anterior se desvanece
                self._fade = (self._pre, f)
            if self._fade is not None and f - self._fade[1] < 16:
                fr = Image.blend(fr, self._fade[0], 0.55 * (1 - (f - self._fade[1]) / 16))
            if self.rayos[f]:
                fr = self._brillo_luz(fr, f)
        base_mov = fr
        # 4) imagen congelada: fondo en blanco y negro con el personaje a color + líneas manga + brillo de bordes
        if self.congelado[f] or self.especial[f]:
            m = self._mascara_libre(fr, f)
            if self.congelado[f]:
                gris = fr.convert("L").convert("RGB")
                gris = ImageChops.multiply(gris, Image.new("RGB", fr.size, (235, 225, 225)))
                fr = Image.composite(fr, gris, m) if m is not None else gris
                lin = self.lineas[(f // 3) % 3]
                fr = fr.convert("RGBA")
                fr.alpha_composite(lin)
                fr = fr.convert("RGB")
                if m is not None:
                    fr = Image.composite(base_mov, fr, m)
            if m is not None:                                     # brillo en el borde del personaje
                chico = m.resize((W // 4, H // 4), Image.BILINEAR)
                borde = ImageChops.subtract(chico.filter(ImageFilter.MaxFilter(5)), chico)
                borde = borde.filter(ImageFilter.GaussianBlur(3)).resize((W, H), Image.BILINEAR)
                borde = borde.point(lambda v: min(170, int(v * 1.8)))
                fr = ImageChops.screen(fr, Image.composite(Image.new("RGB", fr.size, (255, 210, 120)),
                                                           Image.new("RGB", fr.size, (0, 0, 0)), borde))
        # 5) aberración de color en la caída y en los golpes fuertes
        g = 0.0 if cine else max(float(self.golpe[f]), 0.6 * max(0.0, float(self.pulso[f]) - 0.7))
        if g > 0.06:
            a = np.array(fr)
            k = int(W * 0.010 * g) + 1
            a[..., 0] = np.roll(a[..., 0], k, axis=1)
            a[..., 2] = np.roll(a[..., 2], -k, axis=1)
            fr = Image.fromarray(a)
        # 6) glitch fino: 2 cuadros, franjas desplazadas
        if f in self.glitch and not cine:
            a = np.array(fr)
            rnd = np.random.default_rng(f)
            for _ in range(6):
                y = int(rnd.integers(0, H - 40))
                hh = int(rnd.integers(8, 60))
                a[y:y + hh] = np.roll(a[y:y + hh], int(rnd.integers(-60, 60)), axis=1)
            a[..., 0] = np.roll(a[..., 0], 8, axis=1)
            fr = Image.fromarray(a)
        d = 0.20 * float(self.destello[f]) + 0.22 * float(self.golpe[f]) * float(self.pulso[f])
        if self.congelado[f] and (f == 0 or not self.congelado[f - 1]):
            d = 0.75                                              # destello fuerte al congelar
        if cine:
            d = 0.0
        if d > 0.01:
            fr = Image.blend(fr, Image.new("RGB", fr.size, (255, 255, 255)), min(0.75, d))
        self._pre = fr
        if cine and (f < 15 or (self.rayos[f] and f >= self.n - 14)):   # sale del negro al empezar y vuelve al final
            k = f / 15 if f < 15 else (self.n - 1 - f) / 14
            fr = Image.blend(Image.new("RGB", fr.size, (0, 0, 0)), fr, _clamp(k))
        self._prev = fr                       # (la viñeta la pone ffmpeg al leer y el grano al guardar: en paralelo)
        base = fr
        if capa is not None or self.capa is not None:             # letras animadas (Remotion)
            if capa is not None:
                img = capa
                a_ch = img.getchannel("A")
                if a_ch.getbbox():
                    fr = fr.copy()
                    fr.paste(img.convert("RGB"), (0, 0), a_ch)
                    if self.rec is not None:
                        m = self._mascara(base, f)
                        if m is not None and self._se_lee(m, a_ch, 0, 0):
                            fr = Image.composite(base, fr, m)
                            self.detras += 1
            palabras_pil = []
        else:
            palabras_pil = self.palabras
        for i_p, (t0, t1, w, estilo) in enumerate(palabras_pil):
            if t0 <= t < t1 and i_p in self.posiciones:             # palabra chica en una esquina (cine)
                fr = self._esquina(fr, w, estilo, self.posiciones[i_p], t - t0, t1 - t)
                break
            if t0 <= t < t1:
                img = self._palabra(w, estilo)
                u = (t - t0) / 0.11
                esc = (1.0 + 0.55 * (1 - _out_back(u, 1.4))) if u < 1 else 1.0
                alfa = min(_clamp(u * 3), _clamp((t1 - t) / 0.1))
                if esc != 1.0:
                    img = img.resize((max(2, int(img.width * esc)), max(2, int(img.height * esc))), Image.BILINEAR)
                a_ch = img.getchannel("A")
                if alfa < 0.999:
                    a_ch = a_ch.point([int(v * alfa) for v in range(256)])
                jx, jy = 3 * math.sin(f * 3.1), 3 * math.cos(f * 2.7)
                cy = H * (getattr(self, "texto_y", 0.5) + 0.07 * math.sin(t0 * 5.3))
                fr = fr.copy()
                px, py = int(W / 2 - img.width / 2 + jx), int(cy - img.height / 2 + jy)
                fr.paste(img.convert("RGB"), (px, py), a_ch)
                if self.rec is not None:                            # el personaje vuelve a ir DELANTE de la palabra
                    m = self._mascara(base, f)
                    if m is not None and self._se_lee(m, a_ch, px, py):
                        fr = Image.composite(base, fr, m)
                        self.detras += 1
                break
        # 7) grano de película (al final, encima de todo)
        return fr.tobytes()


# ----------------------------------------------------------------------------
# Montaje y audio
# ----------------------------------------------------------------------------

GRADOS = {   # «LUTs» hechos con filtros: el color cambia según el ambiente de la música
    "oscuro": "eq=contrast=1.16:saturation=0.82:brightness=-0.035,colorbalance=rs=0.05:bs=0.14:rm=0.04:bm=0.09",
    "epico": "eq=contrast=1.12:saturation=1.12,colorbalance=bs=0.05:rh=0.07:gh=0.02:bh=-0.07",
    "anime": "eq=contrast=1.08:saturation=1.35:brightness=0.01,unsharp=5:5:0.6",
    "cine": "eq=contrast=1.1:saturation=1.0,colorbalance=rs=-0.06:gs=0.01:bs=0.09:rh=0.08:bh=-0.08",
}
GRADO_GENERO = {"phonk": "oscuro", "trap": "oscuro", "electro": "anime", "dembow": "anime",
                "lofi": "cine", "bachata": "cine"}


def grado_para(ruta_musica, ambiente=None):
    nombre = Path(str(ruta_musica)).stem.lower()
    for g, gr in GRADO_GENERO.items():
        if nombre.startswith(g) or f" {g}" in nombre or f"_{g}" in nombre:
            return gr
    return {"calmado": "cine", "triste": "cine", "misterio": "oscuro"}.get(ambiente, "epico")


def _filtro_cuadro(sw, sh, W, H, modo):
    if modo == "auto":
        modo = "llenar" if sh >= sw else "blur"
    if modo == "llenar":
        return f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
    wb, hb = max(2, W // 8 // 2 * 2), max(2, H // 8 // 2 * 2)
    return (f"split[a][b];[a]scale={wb}:{hb}:force_original_aspect_ratio=increase,crop={wb}:{hb},"
            f"boxblur=3:2,eq=brightness=-0.10,scale={W}:{H}:flags=bilinear[bg];"
            f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")


INTERPOLAR = os.getenv("LUNA_INTERPOLAR", "1") != "0"
_ENC = {}


def codificador():
    """Usa la tarjeta gráfica para codificar si hay (NVIDIA, Intel o AMD); si no, el procesador."""
    if "c" in _ENC:
        return _ENC["c"]
    opciones = [] if os.getenv("LUNA_GPU", "1") == "0" else [
        ("h264_nvenc", ["-preset", "p4", "-rc", "vbr", "-cq", "21", "-b:v", "0", "-maxrate", "14M"]),
        ("h264_qsv", ["-global_quality", "21", "-maxrate", "14M"]),
        ("h264_amf", ["-quality", "balanced", "-rc", "cqp", "-qp_i", "21", "-qp_p", "21"])]
    _ENC["c"] = ("libx264", ["-preset", "veryfast", "-crf", "21", "-maxrate", "14M", "-bufsize", "28M"])
    for nombre, args in opciones:
        try:
            r = subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                                "-c:v", nombre] + args + ["-f", "null", "-"], capture_output=True, timeout=30)
            if r.returncode == 0:
                _ENC["c"] = (nombre, args)
                break
        except Exception:  # noqa: BLE001
            continue
    return _ENC["c"]     # cámara lenta suave (cuadros nuevos inventados)


def centros_personaje(ruta, segmentos, rec, ancho_src, alto_src):
    """Recorte inteligente: dónde está el personaje (0..1 en horizontal) al empezar cada plano."""
    out, cache = [], {}
    for a, _b, _v, _f in segmentos:
        k = round(a * 2) / 2
        if k not in cache:
            cx = 0.5
            try:
                r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{a + 0.05:.3f}", "-i", str(ruta), "-frames:v", "1",
                                    "-vf", "scale=400:-2", "-f", "image2pipe", "-vcodec", "png", "-"],
                                   capture_output=True, timeout=30)
                import io
                img = Image.open(io.BytesIO(r.stdout)).convert("RGB")
                m = rec.mascara(img) if rec is not None else None
                if m is not None:
                    col = np.asarray(m, np.float32).sum(axis=0)
                    if col.sum() > 0:
                        cx = float((col * np.arange(len(col))).sum() / col.sum() / len(col))
            except Exception:  # noqa: BLE001
                pass
            cache[k] = cx
        out.append(cache[k])
    for i in range(1, len(out)):                                    # suave: que la cámara no salte por nada
        if abs(out[i] - out[i - 1]) < 0.06:
            out[i] = out[i - 1]
    return out


def _grafo(segmentos, filtro, alto_fuente=720, centros=None, aspecto=None):
    partes, et = [], ""
    for i, (a, b, v, frames) in enumerate(segmentos):
        if v <= 0:                                                  # imagen congelada
            pts = "setpts=PTS-STARTPTS"
            b = a + 0.12
        elif abs(v - 1.0) < 1e-3:
            pts = "setpts=PTS-STARTPTS"
        else:
            pts = f"setpts=(PTS-STARTPTS)/{v:.4f}"
            if v <= 0.55 and INTERPOLAR:                            # interpolación: la cámara lenta no va a saltos
                modo = "mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1" if alto_fuente <= 1100 else "blend"
                pts += f",minterpolate=fps={FPS}:mi_mode={modo}"
        crop = ""
        if centros is not None and aspecto:                         # la cámara sigue al personaje
            cx = centros[i]
            crop = (f",crop=w=trunc(ih*{aspecto:.4f}/2)*2:h=ih:"
                    f"x='min(max(0,{cx:.3f}*iw-ih*{aspecto / 2:.4f}),iw-ih*{aspecto:.4f})':y=0")
        partes.append(f"[0:v]trim=start={a:.4f}:end={b:.4f},{pts},fps={FPS}{crop},"
                      f"tpad=stop_mode=clone:stop_duration=2,trim=end_frame={frames},setpts=PTS-STARTPTS[v{i}]")
        et += f"[v{i}]"
    partes.append(f"{et}concat=n={len(segmentos)}:v=1:a=0[vc]")
    partes.append(f"[vc]{filtro}[vf]")
    return ";".join(partes)


def _mezclar_audio(ruta_musica, inicio, largo, caidas_rel, ruta_video, vol_original, destino, silencios=(),
                   sonidos=(), voces=None):
    n = int(SR_OUT * largo)
    m = _leer_audio(ruta_musica, SR_OUT, inicio, largo + 0.5, 2)
    out = np.zeros((n, 2), np.float32)
    if len(m):
        out[: min(n, len(m))] += m[:n]
        pico = float(np.abs(out).max()) or 1.0
        out *= min(1.6, 0.9 / pico)
    f_in, f_out = int(SR_OUT * 0.12), int(SR_OUT * min(1.2, largo / 5))
    out[:f_in] *= np.linspace(0, 1, f_in)[:, None]
    out[-f_out:] *= np.linspace(1, 0, f_out)[:, None]
    try:                                                     # impacto en la caída y «whoosh» justo antes
        from tools import sfx as SFX
        for d in caidas_rel:
            for nombre, dt, g in (("impacto", 0.0, 0.8), ("whoosh", -0.35, 0.5)):
                fn, gg = SFX._SONIDOS[nombre]
                s = (fn() * gg * g).astype(np.float32)
                i0 = int(max(0.0, d + dt) * SR_OUT)
                i1 = min(n, i0 + len(s))
                if i1 > i0:
                    out[i0:i1] += s[: i1 - i0, None]
    except Exception:  # noqa: BLE001
        pass
    if voces and voces[0]:                                   # gritos del video encima del beat (y la música baja)
        ruta_v, trozos, limpio = voces
        for t_out, a_src, dur, vel in trozos:
            x = _leer_audio(ruta_v, SR_OUT, a_src, dur * vel + 0.05, 2)
            if not len(x):
                continue
            k = int(dur * SR_OUT)
            if abs(vel - 1.0) > 0.02:                        # misma velocidad que la imagen
                pos = np.linspace(0, len(x) - 1, k)
                x = np.stack([np.interp(pos, np.arange(len(x)), x[:, c]) for c in range(2)], axis=1)
            x = x[:k].astype(np.float32)
            pico = float(np.abs(x).max()) or 1.0
            x *= min(3.0, 0.75 / pico) * (1.0 if limpio else 0.8)
            fade = min(len(x) // 3, int(SR_OUT * 0.04))
            if fade > 1:
                x[:fade] *= np.linspace(0, 1, fade)[:, None]
                x[-fade:] *= np.linspace(1, 0, fade)[:, None]
            i0 = int(t_out * SR_OUT)
            i1 = min(n, i0 + len(x))
            if i1 > i0:
                out[i0:i1] *= 0.5                            # la música baja para que se oiga el grito
                out[i0:i1] += x[: i1 - i0]
    for t0, t1 in silencios:                                 # negro + silencio justo antes de la caída
        i0, i1 = int(t0 * SR_OUT), min(n, int(t1 * SR_OUT))
        if i1 > i0:
            k = min(int(SR_OUT * 0.03), i1 - i0)
            out[i0:i0 + k] *= np.linspace(1, 0, k)[:, None]
            out[i0 + k:i1] *= 0.0
    try:
        from tools import sfx as SFX
        for t_s, nombre, g in sonidos:                       # whoosh en las rampas, impacto al congelar…
            fn, gg = SFX._SONIDOS[nombre]
            snd = (fn() * gg * g).astype(np.float32)
            i0 = int(max(0.0, t_s) * SR_OUT)
            i1 = min(n, i0 + len(snd))
            if i1 > i0:
                out[i0:i1] += snd[: i1 - i0, None]
                eco = int(SR_OUT * 0.11)                     # un poco de eco (reverb sencillo)
                if nombre == "impacto" and i1 + eco < n:
                    out[i0 + eco:i1 + eco] += snd[: i1 - i0, None] * 0.35
    except Exception:  # noqa: BLE001
        pass
    if vol_original > 0 and ruta_video:
        v = _leer_audio(ruta_video, SR_OUT, 0.0, largo, 2)
        k = min(n, len(v))
        out[:k] += v[:k] * vol_original
    pico = float(np.abs(out).max())
    if pico > 0.98:
        out *= 0.98 / pico
    pcm = (np.clip(out, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(destino), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR_OUT)
        w.writeframes(pcm.tobytes())


def hacer_amv(ruta_video, ruta_musica, salida, frase=None, largo=30.0, ancho=1080, alto=1920,
              modo_cuadro="auto", audio_original=0.0, semilla=1, progreso=None, llm_json=None, analisis=None, sin_texto=False,
              detras=True, letra=None, momentos=None, grado=None, evitar=None, texto_y=None, estilo_ref=None,
              ritmo_cortes=None, escala_letras=1.0, borrador=False, palabras_fijas=None, plan_fijo=None,
              mezcla=False):
    """`mezcla`: AMV + CINEMÁTICO (las partes tranquilas de la canción con planos largos, fundidos y letras en las
    esquinas; las fuertes con cortes al beat, congelado y letras gigantes detrás del personaje)."""
    """`letra`: palabras cantadas de la canción [{"w","t0","t1"}] -> salen gigantes justo cuando se cantan."""
    """Arma el AMV. -> dict compatible con el asistente: archivos, duracion, avisos, plan (bpm, cortes...)."""
    def avisar(m):
        if progreso:
            try:
                progreso(m)
            except Exception:  # noqa: BLE001
                pass

    random.seed(semilla)
    avisos = []
    iv = info_video(ruta_video)
    if not iv["ancho"] or not iv["duracion"]:
        raise RuntimeError("No pude leer ese video.")
    avisar("Escuchando la música para encontrar el ritmo…")
    ritmo = analizar_ritmo(ruta_musica)
    largo = float(min(largo, ritmo["duracion"] - 1.0))
    if largo < 6:
        raise RuntimeError("La música es demasiado corta para armar el AMV.")
    inicio = elegir_inicio(ritmo, largo)
    if letra and not sin_texto:                                   # con letra: la parte donde más se canta (el coro)
        from tools import letras as LT
        v = LT.mejor_ventana(letra, largo, ritmo["duracion"], beats=ritmo["beats"])
        if v >= 0:
            inicio = v
    largo = float(min(largo, ritmo["duracion"] - inicio))
    if borrador:                                                  # versión rápida para probar
        ancho, alto = ancho // 2 // 2 * 2, alto // 2 // 2 * 2
    denso = bool(estilo_ref and estilo_ref.get("cortes_por_seg", 0) >= 2.0)   # el estilo copiado corta en cada beat
    if ritmo_cortes == "denso":
        denso = True
    cortes, beats_rel, fuerza, caidas_rel, bordes = planear_cortes(ritmo, inicio, largo, denso,
                                                                   lento=ritmo_cortes == "lento")
    secc = None
    if mezcla:
        secc = secciones_mezcla(ruta_musica, inicio, largo, caidas_rel)
        cortes = unir_cortes_cine(cortes, secc)
        bordes = [b for b in bordes if tipo_en(secc, b) == "amv"]      # sin destellos en las partes de cine
    avisar(f"Ritmo: {ritmo['bpm']:.0f} BPM · {len(cortes)} cortes · {len(caidas_rel)} caída(s). Buscando los mejores momentos…")

    # --- el DIRECTOR decide qué plano va en cada corte y con qué efecto (historia: tensión -> caída = golpe -> final)
    n_cortes = len(cortes)
    candidatos = momentos_video(ruta_video, iv["duracion"], max(8, n_cortes))
    if evitar:                                                # lo que el revisor dijo que estaba mal
        filtrados = [c for c in candidatos if all(abs(c[0] - e) > 1.5 for e in evitar)]
        candidatos = filtrados or candidatos
    i_caida = None
    if caidas_rel:
        i_caida = min(range(n_cortes), key=lambda i: abs(cortes[i][0] - caidas_rel[0]))
    from tools import director
    plan, quien = director.planear(cortes, i_caida, iv["duracion"], momentos or [], candidatos, llm_json)
    if plan_fijo and len(plan_fijo) == len(plan):                 # cambios hechos a mano en la línea de tiempo
        plan, quien = [dict(p) for p in plan_fijo], "tú (a mano)"
    if mezcla and not plan_fijo:                                  # los cortes de cine: lentos, largos, con fundido
        for i, (c, p_) in enumerate(zip(cortes, plan)):
            if tipo_en(secc, c[0]) == "cine" and p_["efecto"] not in ("negro", "congelar"):
                p_["efecto"] = "final" if i == n_cortes - 1 else "cine"
                p_["zoom"] = 1.0
        plan = director.separar(plan, cortes, iv["duracion"])
    if i_caida is None or not (2 <= i_caida < n_cortes - 2):
        i_caida = next((i for i, p in enumerate(plan) if p["efecto"] == "congelar"), None)
    n_frames = int(round(largo * FPS))
    frontera = [int(round(c[0] * FPS)) for c in cortes] + [n_frames]
    segmentos, fx_negro, fx_cong, fx_zoom, fx_esp = [], [], [], [], []
    fx_cine, fx_rayos, fundido = [], [], set()
    glitch, silencios, sonidos = set(), [], []
    dur_v = iv["duracion"]

    gritos = []                                             # (t_salida, segundo_fuente, duración, velocidad)

    def sub(a, v, frames, zoom=1.0, negro=0, cong=False, esp=False, zoom_fin=None, cine=False, rayos=False):
        frames = max(1, int(frames))
        src = frames / FPS * max(v, 0.0)
        a = max(0.0, min(a, dur_v - max(src, 0.12) - 0.05))
        if esp and v > 0:
            gritos.append((len(fx_negro) / FPS, a, frames / FPS, v))
        segmentos.append((a, a + src, v, frames))
        f_n = [False] * frames
        for k in range(max(0, frames - negro), frames):
            f_n[k] = True
        fx_negro.extend(f_n)
        fx_cong.extend([cong] * frames)
        if zoom_fin is None:
            fx_zoom.extend([zoom] * frames)
        else:                                               # acercamiento lento y suave (cine)
            fx_zoom.extend(np.linspace(zoom, zoom_fin, frames).tolist())
        fx_esp.extend([esp] * frames)
        fx_cine.extend([cine] * frames)
        fx_rayos.extend([rayos] * frames)
        return a + src

    for i, ((t0, t1, _v), p, f0, f1) in enumerate(zip(cortes, plan, frontera[:-1], frontera[1:])):
        frames = max(3, f1 - f0)
        ef, a = p["efecto"], p["src"]
        if ef == "rampa":                                   # rápido -> lento -> rápido
            k1, k2 = int(frames * 0.33), int(frames * 0.40)
            a = sub(a, 1.7, k1)
            a = sub(a, 0.35, k2)
            sub(a, 1.5, frames - k1 - k2)
            sonidos.append((t0, "whoosh", 0.35))
        elif ef == "negro":                                 # lento y al final negro + silencio (antes de la caída)
            negro = min(int(0.38 * FPS), frames // 2)
            sub(a, 0.5, frames, negro=negro)
            silencios.append(((f0 + frames - negro) / FPS, f1 / FPS))
            sonidos.append(((f0 + frames - negro) / FPS - 0.55, "whoosh", 0.5))
        elif ef == "congelar":                              # LA CAÍDA: imagen congelada con destello y luego sigue
            quieto = min(int(0.32 * FPS), frames // 2)
            sub(a, 0.0, quieto, cong=True, esp=True)
            sub(a, 1.0, frames - quieto, esp=True)
            sonidos.append((t0, "impacto", 0.9))
        elif ef == "repetir":                               # el mismo golpe otra vez, más cerca
            sub(max(0.0, a - 0.15), 0.8, frames, zoom=p.get("zoom", 1.3), esp=True)
            sonidos.append((t0, "impacto", 0.45))
        elif ef in ("cine", "final"):                       # CINE: plano largo, lento, con fundido de doble imagen
            if i > 0 and plan[i - 1]["efecto"] != "negro":
                fundido.add(len(fx_negro))
            if ef == "final":
                sub(a, 0.5, frames, zoom=1.0, zoom_fin=1.1, cine=True, rayos=True)
            else:
                sub(a, 0.8, frames, zoom=1.0, zoom_fin=1.07, cine=True)
        elif ef == "lento":
            sub(a, 0.45, frames)
        else:
            sub(a, 1.0, frames)
            if i % 5 == 3 and i not in (i_caida, (i_caida or 0) - 1):
                glitch.update({f0, f0 + 1})                 # glitch fino: solo 2 cuadros
    total_frames = sum(s[3] for s in segmentos)
    n_frames = total_frames
    fx = {"negro": np.array(fx_negro[:n_frames], bool), "congelado": np.array(fx_cong[:n_frames], bool),
          "zoom": np.array(fx_zoom[:n_frames], np.float32), "especial": np.array(fx_esp[:n_frames], bool),
          "glitch": glitch, "cine": np.array(fx_cine[:n_frames], bool), "rayos": np.array(fx_rayos[:n_frames], bool),
          "fundido": fundido}
    if mezcla:
        n_c = sum(1 for x in secc if x[2] == "cine")
        avisos.append(f"Mezcla AMV + cine: {n_c} parte(s) de cine (planos largos, fundidos, letras en las esquinas) y "
                      f"{len(secc) - n_c} de AMV (cortes al beat, golpe congelado, letras gigantes).")
    avisos.append(f"Guion del edit: lo armó {'la IA (director)' if quien == 'ia' else 'el director automático'} — "
                  f"{sum(p['efecto'] == 'rampa' for p in plan)} rampas de velocidad, golpe congelado en la caída, "
                  f"{sum(p['efecto'] == 'repetir' for p in plan)} repeticiones.")

    # --- palabras gigantes
    palabras = []
    if letra and not sin_texto:
        from tools import letras as LT
        palabras = LT.eventos(letra, inicio, largo, len(ESTILOS_PALABRA), semilla)
        texto = " ".join(w for _a, _b, w, _e in palabras)
        if len(palabras) < 4:
            avisos.append("En esa parte de la canción casi no se canta, así que usé una frase.")
            palabras = []
    if not palabras:
        texto = "" if sin_texto else frase_para(analisis, llm_json, frase)   # sin_texto: «sin letra»
        palabras = eventos_palabras(texto, bordes, largo)
    palabras = repartir_estilos(palabras, semilla)               # todas las fuentes, sin repetir seguidas
    if palabras_fijas is not None:                                # letras cambiadas a mano
        palabras = [(float(a), float(b), str(w), int(e) % len(ESTILOS_PALABRA)) for a, b, w, e in palabras_fijas
                    if str(w).strip()]
        texto = " ".join(w for _a, _b, w, _e in palabras)
    posiciones = {}
    if mezcla and palabras:
        if palabras_fijas is None:                                # en el cine pocas palabras: 1 de cada 3, elegantes
            nuevas, k = [], 0
            for ev_ in palabras:
                if tipo_en(secc, ev_[0]) == "cine":
                    if k % 3 == 0:
                        nuevas.append((ev_[0], max(ev_[1], ev_[0] + 0.9), ev_[2], ESTILOS_ESQUINA[k // 3 % 4]))
                    k += 1
                else:
                    nuevas.append(ev_)
            palabras = nuevas
            if not any(tipo_en(secc, ev_[0]) == "cine" for ev_ in palabras) and texto.strip():
                # con una frase (no la letra) el cine se quedaría vacío: una palabra elegante por plano, en la esquina
                pal_f = texto.split()
                k = 0
                for i, (c0, c1, _v) in enumerate(cortes):
                    if tipo_en(secc, c0) == "cine" and plan[i]["efecto"] == "cine" and c1 - c0 >= 1.2 and i > 0:
                        palabras.append((c0 + 0.3, min(c1 - 0.1, c0 + 1.9), pal_f[k % len(pal_f)],
                                         ESTILOS_ESQUINA[k % 4]))
                        k += 1
                palabras.sort(key=lambda e: e[0])
        posiciones = posiciones_mezcla(palabras, secc, semilla)

    # --- letras animadas con Remotion: arrancan YA, en paralelo, mientras se prepara el audio y el recortador
    hilo_capa, res_capa, carpeta_capa = None, {}, None
    if palabras and os.getenv("LUNA_REMOTION", "1") != "0":
        from tools import remotion_letras as RL
        lineas, grupo = {}, []
        for k, ev_ in enumerate(palabras):                      # frases (para el karaoke): pausas de más de 0.6 s
            if grupo and ev_[0] - palabras[grupo[-1]][1] > 0.6:
                for j, g_ in enumerate(grupo):
                    lineas[g_] = ([palabras[x][2].upper() for x in grupo], j)
                grupo = []
            grupo.append(k)
        for j, g_ in enumerate(grupo):
            lineas[g_] = ([palabras[x][2].upper() for x in grupo], j)
        lineas = {k: v for k, v in lineas.items() if 3 <= len(v[0]) <= 7} if letra else None
        RL.preparar(avisar)                                     # (instala Remotion si falta, una sola vez)
        avisar("Animando las letras con Remotion (en paralelo)…")
        carpeta_capa = RL.carpeta_nueva()

        def _render_capa():
            try:
                res_capa["r"] = RL.capa(palabras, ESTILOS_PALABRA, ancho, alto, n_frames, FPS, semilla, None, lineas,
                                        y_base=texto_y, escala=escala_letras, posiciones=posiciones,
                                        carpeta=carpeta_capa)
            except Exception as e:  # noqa: BLE001
                res_capa["r"] = (None, f"Remotion falló ({e})")
        hilo_capa = threading.Thread(target=_render_capa, daemon=True)
        hilo_capa.start()
        # en una PC de 8 GB, Remotion (Chrome) a la vez que el render la dejaba sin memoria: primero las letras,
        # después el render (los pasos de abajo ven el hilo ya terminado y usan la capa entera)
        hilo_capa.join()
        from tools import memoria
        memoria.liberar()

    # --- audio
    CACHE.mkdir(parents=True, exist_ok=True)
    wav = CACHE / f"amv_audio_{os.getpid()}.wav"
    avisar("Preparando la música…")
    voces = None
    if gritos and iv["audio"] and os.getenv("LUNA_VOCES", "1") != "0":
        from tools import voces_video as VV
        ruta_v, como = VV.voces(ruta_video, avisar)
        if ruta_v:
            voces = (ruta_v, gritos, como == "demucs")
            avisos.append("Voces del video encima del beat en los golpes" + (" (separadas con Demucs)." if como == "demucs"
                          else " (para separarlas mejor de su música: pip install demucs)."))
    _mezclar_audio(ruta_musica, inicio, n_frames / FPS, caidas_rel, ruta_video, audio_original, wav,
                   silencios=silencios, sonidos=sonidos, voces=voces)

    # --- palabras DETRÁS del personaje (recorte por IA en cada cuadro)
    rec = None
    if detras or fx["congelado"].any():
        avisar("Cargando el recortador para poner las palabras detrás del personaje…")
        from tools import recorte
        rec = recorte.recortador()
        if rec.ok and getattr(rec, "gpu", None):
            avisos.append(f"Recorte del personaje con la tarjeta gráfica ({rec.gpu}).")
        if not rec.ok:
            if palabras:
                avisos.append(rec.motivo + " (por ahora las palabras van delante).")
            rec = None

    # --- letras animadas con Remotion: NO se espera; el montaje va unos cuadros detrás de Remotion
    ruta_capa = None
    if hilo_capa is not None and not hilo_capa.is_alive() and not (res_capa.get("r") or (None,))[0]:
        avisos.append(f"Letras sin animar porque {(res_capa.get('r') or (None, 'Remotion falló'))[1]}.")
        hilo_capa = None                                          # falló enseguida: van las letras de siempre
    if hilo_capa is not None:
        fx["capa"] = "remotion"
        ruta_capa = str(carpeta_capa)

    # --- imagen
    ef = _Efectos(ancho, alto, n_frames, beats_rel, fuerza, caidas_rel, bordes, palabras, rec, fx)
    if texto_y:
        ef.texto_y = texto_y
    ef.escala_letras = escala_letras
    ef.posiciones = posiciones
    if not grado:
        try:
            from tools import gustos
            grado = gustos.favorito("grado", list(GRADOS))       # el color que más te ha gustado
        except Exception:  # noqa: BLE001
            grado = None
    grado = grado or grado_para(ruta_musica, (analisis or {}).get("ambiente"))
    if estilo_ref and estilo_ref.get("grado_eq"):                 # color copiado del video de referencia
        GRADOS["referencia"] = estilo_ref["grado_eq"]
        grado = "referencia"
    centros, aspecto, sw = None, None, iv["ancho"]
    if rec is not None and iv["ancho"] > iv["alto"] * 0.9 and os.getenv("LUNA_SEGUIR", "1") != "0":
        avisar("Siguiendo al personaje en cada plano (recorte inteligente a vertical)…")
        aspecto = 0.8                                             # 4:5: el personaje se ve más grande
        centros = centros_personaje(ruta_video, segmentos, rec, iv["ancho"], iv["alto"])
        sw = int(iv["alto"] * aspecto)
    filtro = (_filtro_cuadro(sw, iv["alto"], ancho, alto, modo_cuadro) + "," + GRADOS.get(grado, GRADOS["epico"])
              + ",vignette=angle=0.5")                       # viñeta (bordes oscuros): la hace ffmpeg, en paralelo
    global INTERPOLAR
    interp_antes = INTERPOLAR
    if borrador:
        INTERPOLAR = False
    grafo = _grafo(segmentos, filtro, iv["alto"], centros, aspecto)
    INTERPOLAR = interp_antes
    avisos.append(f"Color: {grado}.")
    Path(salida).parent.mkdir(parents=True, exist_ok=True)
    dec_err, enc_err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
    enc_nombre, enc_args = codificador()
    if enc_nombre != "libx264":
        avisos.append(f"Codificado con la tarjeta gráfica ({enc_nombre}).")
    dec = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(ruta_video), "-filter_complex", grafo, "-map", "[vf]",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, stderr=dec_err)
    enc = subprocess.Popen([FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{ancho}x{alto}",
                            "-r", str(FPS), "-i", "-", "-i", str(wav),
                            "-vf", "noise=alls=6:allf=t",            # grano de película (lo hace ffmpeg, en paralelo)
                            "-c:v", enc_nombre] + enc_args + [
                            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest",
                            "-movflags", "+faststart", str(salida)], stdin=subprocess.PIPE, stderr=enc_err)
    # --- montaje EN CADENA: un hilo lee cuadros, carga las letras y calcula las máscaras por adelantado (2 a la
    # vez); el principal pone los efectos; otro hilo se los pasa al codificador. Así nada se queda esperando.
    tam, f = ancho * alto * 3, 0
    necesita = np.zeros(n_frames, bool)                      # cuadros con palabra grande (detrás del personaje)
    if rec is not None:
        for i_p, (t0, t1, _w, _e) in enumerate(palabras):
            if i_p not in posiciones:
                necesita[int(t0 * FPS): int(math.ceil(t1 * FPS)) + 1] = True
        for extra in (fx["congelado"], ef.especial):            # imagen congelada y brillo de bordes también
            e_ = np.asarray(extra, bool)[:n_frames]
            necesita[: len(e_)] |= e_
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=2) if rec is not None else None
    ef.pre_on = pool is not None
    q_in, q_out = queue.Queue(maxsize=12), queue.Queue(maxsize=8)
    fallo = {}

    pad = len(str(max(0, n_frames - 1)))
    est_capa = {"sin": hilo_capa is None}

    def _cargar_capa(k):
        """El PNG de Remotion de este cuadro. Si Remotion aún no llega, se espera un poquito."""
        if est_capa["sin"]:
            return None
        ruta_k = carpeta_capa / f"element-{k:0{pad}d}.png"
        sig = carpeta_capa / f"element-{min(n_frames - 1, k + 8):0{pad}d}.png"   # cuando existe, el k ya está completo
        while hilo_capa.is_alive() and not sig.exists():
            time.sleep(0.03)
        if not hilo_capa.is_alive() and not (res_capa.get("r") or (None,))[0]:
            est_capa["sin"] = True
            return None
        for _ in range(100):                     # (un cuadro que justo se está escribiendo: se reintenta)
            try:
                im = Image.open(ruta_k)
                im.load()
                im = im.convert("RGBA")
                return im if im.getchannel("A").getbbox() else None
            except Exception:  # noqa: BLE001
                if not hilo_capa.is_alive() and not ruta_k.exists():
                    return None
                time.sleep(0.05)
        return None

    def _lector():
        ultimo, last_f, last_fut = None, -99, None
        try:
            for k in range(n_frames):
                buf = dec.stdout.read(tam)
                if len(buf) < tam:
                    if ultimo is None:
                        break
                    arr = ultimo
                else:
                    arr = np.frombuffer(buf, np.uint8).reshape(alto, ancho, 3)
                    ultimo = arr
                fut = None
                if pool is not None and necesita[k] and not ef.negro[k]:
                    corte = any(last_f < c <= k for c in ef.cortes_f)
                    if last_fut is None or corte or k - last_f >= 3:     # el anime se dibuja a 8-12 cuadros/s
                        last_fut, last_f = pool.submit(rec.mascara, Image.fromarray(arr)), k
                    fut = last_fut
                q_in.put((arr, _cargar_capa(k), fut))
        except Exception as e:  # noqa: BLE001
            fallo["lector"] = e
        finally:
            q_in.put(None)

    def _escritor():
        try:
            while True:
                b = q_out.get()
                if b is None:
                    break
                enc.stdin.write(b)
        except (BrokenPipeError, OSError) as e:
            fallo["escritor"] = e
            while q_out.get() is not None:                        # vacía la cola para no trabar al principal
                pass

    h_lector = threading.Thread(target=_lector, daemon=True)
    h_escritor = threading.Thread(target=_escritor, daemon=True)
    h_lector.start()
    h_escritor.start()
    try:
        while True:
            item = q_in.get()
            if item is None:
                break
            arr, ef.capa_actual, ef.premask = item
            q_out.put(ef.cuadro(arr, f))
            f += 1
            if f % 60 == 0:
                avisar(f"Montando el AMV… {min(99, int(100 * f / n_frames))}%")
    finally:
        q_out.put(None)
        h_escritor.join(timeout=900)
        try:
            enc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            dec.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        dec.terminate()
        dec.wait(timeout=60)
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        if hilo_capa is not None:
            hilo_capa.join(timeout=600)
            ok_capa, motivo_capa = res_capa.get("r") or (None, "Remotion no respondió")
            avisos.append("Letras animadas con Remotion (rebote, letra por letra, 3D, se rompen, karaoke…)." if ok_capa
                          else f"Letras incompletas porque {motivo_capa}.")
        if ruta_capa:
            shutil.rmtree(ruta_capa, ignore_errors=True)
        enc.wait(timeout=900)
    if fallo.get("lector") is not None:
        raise RuntimeError(f"no pude leer el video: {fallo['lector']}")
    if enc.returncode != 0 or f == 0:
        enc_err.seek(0)
        dec_err.seek(0)
        det = (enc_err.read().decode(errors="ignore") or dec_err.read().decode(errors="ignore"))[-300:]
        raise RuntimeError(f"ffmpeg falló al armar el AMV ({f}/{n_frames} cuadros): {det}")
    try:
        os.remove(wav)
    except OSError:
        pass
    if rec is not None:
        con_palabra = sum(1 for k in range(f) if any(a <= k / FPS < b for a, b, _w, _e in palabras))
        avisos.append(f"Palabras detrás del personaje en {ef.detras} de {con_palabra} cuadros con texto "
                      "(en los planos sin un personaje claro van delante para que se lean).")
    return {"archivos": {"vertical": str(salida)}, "duracion": f / FPS, "avisos": avisos, "palabras": len(palabras),
            "stickers": 0, "zooms": len(beats_rel), "bpm": ritmo["bpm"], "cortes": len(cortes),
            "caidas": caidas_rel, "inicio_musica": inicio, "frase": texto, "grado": grado,
            "plan": {"cortes": cortes, "beats": beats_rel.tolist(), "bordes": bordes},
            "guion": [(c[0], c[1], p["src"]) for c, p in zip(cortes, plan)],
            "plan_dir": plan, "palabras_ev": [list(p) for p in palabras],
            "segmentos": [(float(a), float(b), float(v), int(fr_)) for a, b, v, fr_ in segmentos],
            "fuente": str(ruta_video), "musica": str(ruta_musica), "fps": FPS, "secciones": secc}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="AMV al ritmo de la música")
    ap.add_argument("video")
    ap.add_argument("musica")
    ap.add_argument("--frase", default=None)
    ap.add_argument("--largo", type=float, default=30.0)
    ap.add_argument("--salida", default="amv.mp4")
    ap.add_argument("--ancho", type=int, default=1080)
    a = ap.parse_args()
    r = hacer_amv(a.video, a.musica, a.salida, a.frase, a.largo, a.ancho, a.ancho * 16 // 9, progreso=print)
    print(json.dumps({k: v for k, v in r.items() if k != "plan"}, ensure_ascii=False, indent=2))
