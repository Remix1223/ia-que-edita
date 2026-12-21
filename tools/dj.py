"""
DJ de Luna: elige la música que MEJOR pega con tu video.

    from tools import dj
    perfil = dj.perfil_video("mi_gameplay.mp4", analisis)          # energía, movimiento, BPM ideal, géneros
    top = dj.recomendar("mi_gameplay.mp4", analisis, voz=None)     # las 3 mejores, con la razón
    ruta = dj.preparar(top[0], duracion=40)                        # descarga / genera la elegida -> ruta de audio

De dónde saca canciones (en este orden de preferencia cuando pegan igual de bien):
    1. Tu carpeta musica/ : analiza cada canción (BPM, energía, brillo, si tiene voz) y lo guarda en caché.
    2. Jamendo (música libre, si tienes JAMENDO_CLIENT_ID): busca por género, velocidad y con/sin voz.
    3. Las que genera el programa (tools/ritmos.py): phonk, trap, electro, dembow, bachata, lofi.

Cómo decide:
    - Mira el video: tipo (gameplay, anime, charla…), juego, ambiente, cuánto se mueve la imagen y el audio.
    - De ahí saca la ENERGÍA objetivo (0 a 1), un rango de BPM y los géneros que mejor pegan
      (ej: PvP de Minecraft -> phonk; construir en Minecraft -> lofi; clutch de Fortnite -> trap / electro).
    - Si hay IA (Groq), le pide su opinión de géneros y la mezcla con las reglas.
    - Puntúa cada canción: género (45 %), energía (30 %), BPM (15 %), voz/instrumental (10 %).
    - Si el video tiene a alguien hablando, prefiere música SIN voz para que no tape lo que se dice.
"""
import hashlib
import json
import os
import random
import subprocess
from pathlib import Path

import numpy as np

from tools import ritmos

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

CACHE = ritmos.CACHE.parent / "luna_dj"
GENEROS = ("phonk", "trap", "electro", "dembow", "bachata", "lofi")
NOMBRE = {"phonk": "Phonk", "trap": "Trap", "electro": "Electrónica épica", "dembow": "Dembow",
          "bachata": "Bachata", "lofi": "Lofi chill"}
EMOJI = {"phonk": "🚗", "trap": "🔥", "electro": "⚡", "dembow": "🥁", "bachata": "💃", "lofi": "🌙"}
# Energía típica de cada género (0 = muy tranquilo, 1 = a tope)
ENERGIA_GENERO = {"phonk": 0.85, "trap": 0.75, "electro": 0.9, "dembow": 0.8, "bachata": 0.5, "lofi": 0.2}
# Etiquetas de Jamendo para buscar cada género
TAGS_JAMENDO = {"phonk": "phonk", "trap": "trap", "electro": "electronic+epic", "dembow": "reggaeton",
                "bachata": "latin", "lofi": "lofi"}
# Palabras en el nombre de tus archivos que delatan el género
PISTAS_NOMBRE = {"phonk": ("phonk", "drift", "cowbell"), "trap": ("trap", "808", "drill"),
                 "electro": ("edm", "electro", "dubstep", "house", "epic", "epico", "ncs"),
                 "dembow": ("dembow", "reggaeton", "regueton", "perreo", "urbano"),
                 "bachata": ("bachata", "salsa", "merengue", "romant"), "lofi": ("lofi", "lo-fi", "chill", "relax")}


# ----------------------------------------------------------------------------
# Mirar el video
# ----------------------------------------------------------------------------

def _duracion(ruta) -> float:
    r = subprocess.run([FFMPEG, "-i", str(ruta)], capture_output=True, text=True, errors="ignore")
    import re
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


def movimiento_video(ruta, fps=2, max_seg=600) -> np.ndarray:
    """Cuánto cambia la imagen en cada cuadro (2 por segundo, en miniatura). Sirve para medir la acción."""
    w, h = 64, 36
    r = subprocess.run([FFMPEG, "-v", "error", "-t", str(max_seg), "-i", str(ruta), "-vf",
                        f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                       capture_output=True, timeout=900)
    datos = np.frombuffer(r.stdout, np.uint8)
    n = len(datos) // (w * h)
    if n < 2:
        return np.zeros(1, np.float32)
    cuadros = datos[: n * w * h].reshape(n, h, w).astype(np.float32)
    dif = np.abs(np.diff(cuadros, axis=0)).mean(axis=(1, 2)) / 255.0
    return np.concatenate([[dif[0]], dif]).astype(np.float32)


def _audio(ruta, sr=8000, max_seg=600):
    r = subprocess.run([FFMPEG, "-v", "error", "-t", str(max_seg), "-i", str(ruta), "-vn", "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, timeout=900)
    return np.frombuffer(r.stdout, np.float32), sr


def _hay_voz(a, sr) -> float:
    """0..1: qué tanto del audio parece voz hablada (energía concentrada en 300-3400 Hz que sube y baja)."""
    if len(a) < sr * 2:
        return 0.0
    paso = sr // 4
    n = len(a) // paso
    trozos = a[: n * paso].reshape(n, paso)
    esp = np.abs(np.fft.rfft(trozos * np.hanning(paso), axis=1))
    f = np.fft.rfftfreq(paso, 1 / sr)
    banda = esp[:, (f > 300) & (f < 3400)].sum(axis=1)
    total = esp.sum(axis=1) + 1e-9
    proporcion = banda / total
    db = 20 * np.log10(np.sqrt((trozos ** 2).mean(axis=1)) + 1e-6)
    sube_baja = np.std(np.diff(db))                     # la voz tiene sílabas: el volumen salta mucho
    return float(np.clip((np.mean(proporcion) - 0.45) * 2.5, 0, 1) * np.clip(sube_baja / 6.0, 0, 1))


_PERFILES = {}


def perfil_video(ruta, an=None, llm_json=None) -> dict:
    """-> {energia, bpm: (min, max), generos: [...], voz, movimiento, razon} (se recuerda por video)"""
    an = an or {}
    clave = (os.path.abspath(ruta), os.stat(ruta).st_mtime_ns, json.dumps(an, sort_keys=True, default=str))
    if clave not in _PERFILES:
        _PERFILES[clave] = _perfil(ruta, an, llm_json)
    return _PERFILES[clave]


def _perfil(ruta, an, llm_json) -> dict:
    mov = movimiento_video(ruta)
    a, sr = _audio(ruta)
    paso = sr // 2
    n = max(1, len(a) // paso)
    db = 20 * np.log10(np.sqrt((a[: n * paso].reshape(n, paso) ** 2).mean(axis=1)) + 1e-6) if len(a) >= paso else np.zeros(1)
    dinamica = float(np.std(db))
    movimiento = float(np.clip(np.percentile(mov, 75) / 0.12, 0, 1))
    cortes = float((mov > max(0.18, np.percentile(mov, 97))).sum()) / max(1.0, len(mov) / 2 / 60)   # cortes por minuto
    voz = _hay_voz(a, sr) if an.get("tipo") != "gameplay" or dinamica > 6 else _hay_voz(a, sr) * 0.7
    if an.get("tipo") == "charla":
        voz = max(voz, 0.7)

    amb = an.get("ambiente", "")
    energia = 0.35 + 0.35 * movimiento + 0.15 * np.clip(dinamica / 10, 0, 1) + 0.15 * np.clip(cortes / 20, 0, 1)
    energia += {"accion": 0.12, "epico": 0.15, "gracioso": 0.05, "calmado": -0.3, "triste": -0.35,
                "misterio": -0.15}.get(amb, 0.0)
    energia = float(np.clip(energia, 0.05, 1.0))

    generos = _generos_por_reglas(an, energia)
    razon = _razon(an, energia, movimiento)
    sug = an.get("musica_sugerida") or {}                     # lo que Gemini escuchó y sugirió
    g_gem = [g for g in sug.get("generos") or [] if g in GENEROS]
    if g_gem:
        generos = list(dict.fromkeys(g_gem + generos))
        if sug.get("por_que"):
            razon = f"{razon} {sug['por_que']}"
    if an.get("hay_voz") is not None:
        voz = max(voz, 0.75) if an["hay_voz"] else min(voz, 0.2)
    if llm_json is not None:
        try:
            r = llm_json(
                "Eres un DJ y editor de videos virales (TikTok, Reels, Shorts). Según el análisis del video, "
                "elige los 3 géneros musicales que MEJOR le pegan para que quede viral, en orden. Géneros posibles: "
                + ", ".join(GENEROS) + ". Responde SOLO JSON: "
                '{"generos": ["...", "...", "..."], "energia": 0.0-1.0, "razon": "una frase corta en español"}',
                json.dumps({"tipo": an.get("tipo"), "juego": an.get("juego"), "ambiente": amb,
                            "resumen": an.get("resumen"), "movimiento_0a1": round(movimiento, 2),
                            "cortes_por_minuto": round(cortes, 1), "hay_voz_0a1": round(voz, 2)},
                           ensure_ascii=False), 300)
            g_ia = [g for g in (r or {}).get("generos", []) if g in GENEROS]
            if g_ia and not g_gem:
                generos = list(dict.fromkeys(g_ia + generos))
            if isinstance((r or {}).get("energia"), (int, float)):
                energia = float(np.clip(0.5 * energia + 0.5 * float(r["energia"]), 0.05, 1.0))
            if (r or {}).get("razon"):
                razon = str(r["razon"])[:160]
        except Exception:  # noqa: BLE001
            pass
    bpm_c = 75 + 75 * energia
    return {"energia": round(energia, 2), "bpm": (int(bpm_c - 18), int(bpm_c + 18)), "generos": generos[:4],
            "voz": round(voz, 2), "movimiento": round(movimiento, 2), "cortes_min": round(cortes, 1),
            "razon": razon}


def _generos_por_reglas(an, energia) -> list:
    tipo, juego, amb = an.get("tipo", ""), an.get("juego", ""), an.get("ambiente", "")
    resumen = (an.get("resumen") or "").lower()
    calmado = amb in ("calmado", "triste") or energia < 0.35
    if tipo == "gameplay":
        if calmado or any(k in resumen for k in ("constru", "build", "casa", "granja", "explor", "paisaje")):
            return ["lofi", "electro", "bachata"]
        if juego in ("minecraft", "roblox") and amb == "gracioso":
            return ["dembow", "phonk", "trap"]
        if juego in ("gta", "call of duty", "valorant", "fortnite", "free fire") or amb in ("accion", "epico"):
            return ["phonk", "trap", "electro"] if juego != "fortnite" else ["trap", "electro", "phonk"]
        return ["phonk", "electro", "trap"]
    if tipo == "anime":
        return ["phonk", "electro", "trap"] if not calmado else ["lofi", "bachata", "electro"]
    if tipo == "pelicula":
        return ["electro", "trap", "lofi"] if not calmado else ["lofi", "bachata", "electro"]
    if tipo == "charla":
        return ["lofi", "trap", "electro"]
    if tipo in ("meme",) or amb == "gracioso":
        return ["dembow", "phonk", "trap"]
    if tipo == "deporte":
        return ["trap", "electro", "phonk"]
    return ["lofi", "bachata", "trap"] if calmado else ["trap", "dembow", "electro"]


def _razon(an, energia, movimiento) -> str:
    juego = an.get("juego") if an.get("juego") not in (None, "", "ninguno", "otro") else ""
    que = f"gameplay de {juego.title()}" if juego else {"gameplay": "gameplay", "anime": "edit de anime",
                                                        "pelicula": "escena de película", "charla": "video hablado",
                                                        "meme": "meme"}.get(an.get("tipo"), "video")
    nivel = "mucha acción" if energia > 0.7 else "ritmo medio" if energia > 0.4 else "ambiente tranquilo"
    return f"Es un {que} con {nivel} (movimiento {int(movimiento * 100)} %)."


# ----------------------------------------------------------------------------
# Analizar canciones
# ----------------------------------------------------------------------------

def analizar_cancion(ruta) -> dict:
    """-> {bpm, energia 0..1, brillo 0..1, voz 0..1, duracion}. Se guarda en caché por archivo."""
    st = os.stat(ruta)
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"cancion_{clave}.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    a, sr = _audio(ruta, 22050, 120)
    d = {"bpm": 0.0, "energia": 0.5, "brillo": 0.5, "voz": 0.0, "duracion": len(a) / sr}
    if len(a) > sr * 4:
        try:
            from tools import modo_amv as MV
            d["bpm"] = round(float(MV.analizar_ritmo(ruta, 90)["bpm"]), 1)
        except Exception:  # noqa: BLE001
            pass
        rms_db = 20 * np.log10(np.sqrt((a ** 2).mean()) + 1e-9)
        n = sr // 2
        trozos = a[: (len(a) // n) * n].reshape(-1, n)
        golpes = np.abs(np.diff(np.sqrt((trozos ** 2).mean(axis=1)))).mean() / (np.sqrt((a ** 2).mean()) + 1e-9)
        d["energia"] = round(float(np.clip((rms_db + 30) / 22 * 0.6 + np.clip(golpes * 3, 0, 1) * 0.4, 0, 1)), 2)
        esp = np.abs(np.fft.rfft(trozos[::4] * np.hanning(n), axis=1)).mean(axis=0)
        fr = np.fft.rfftfreq(n, 1 / sr)
        centro = float((esp * fr).sum() / (esp.sum() + 1e-9))
        d["brillo"] = round(float(np.clip((centro - 800) / 3000, 0, 1)), 2)
        d["voz"] = round(_hay_voz(a[::2].copy(), sr // 2) * 1.3, 2)
    f.write_text(json.dumps(d), encoding="utf-8")
    return d


def _genero_de_cancion(nombre, d) -> str:
    n = nombre.lower()
    for g, claves in PISTAS_NOMBRE.items():
        if any(k in n for k in claves):
            return g
    bpm, e = d.get("bpm") or 110, d.get("energia", 0.5)
    if e < 0.35:
        return "lofi"
    if 125 <= bpm <= 160 and e > 0.65:
        return "phonk"
    if 120 <= bpm <= 132:
        return "electro"
    if 90 <= bpm < 120:
        return "dembow" if e > 0.55 else "bachata"
    return "trap"


# ----------------------------------------------------------------------------
# Recomendar
# ----------------------------------------------------------------------------

def _puntaje(perfil, genero, energia, bpm, voz_cancion, voz_pedida) -> float:
    gs = perfil["generos"]
    p_gen = 1.0 - 0.25 * gs.index(genero) if genero in gs else 0.15
    p_en = 1.0 - min(1.0, abs(energia - perfil["energia"]) * 1.6)
    lo, hi = perfil["bpm"]
    if not bpm:
        p_bpm = 0.6
    else:
        cand = [bpm, bpm * 2, bpm / 2]                       # medio o doble tiempo también encaja
        dist = min(0 if lo <= b <= hi else min(abs(b - lo), abs(b - hi)) for b in cand)
        p_bpm = max(0.0, 1.0 - dist / 30)
    if voz_pedida is None:                                    # nadie dijo nada: si hablan en el video, mejor sin voz
        p_voz = 1.0 - voz_cancion * perfil["voz"]
    else:
        p_voz = 1.0 - abs((1.0 if voz_pedida else 0.0) - voz_cancion)
    return round(0.45 * p_gen + 0.30 * p_en + 0.15 * p_bpm + 0.10 * p_voz, 3)


def _locales():
    try:
        from tools import musica as MU
        return MU.listar_local()[:60]
    except Exception:  # noqa: BLE001
        return []


def _jamendo(genero, perfil, voz_pedida, n=3):
    cid = os.getenv("JAMENDO_CLIENT_ID")
    if not cid:
        return []
    import requests
    e = perfil["energia"]
    vel = "veryhigh" if e > 0.85 else "high" if e > 0.6 else "medium" if e > 0.35 else "low"
    params = {"client_id": cid, "format": "json", "limit": 10, "audioformat": "mp32", "tags": TAGS_JAMENDO[genero],
              "speed": vel, "order": "popularity_total", "include": "musicinfo"}
    if voz_pedida is not None or perfil["voz"] > 0.4:
        params["vocalinstrumental"] = "vocal" if voz_pedida else "instrumental"
    try:
        r = requests.get("https://api.jamendo.com/v3.0/tracks/", params=params, timeout=15)
        res = r.json().get("results") or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for d in res[:n]:
        if not d.get("audio"):
            continue
        vocal = ((d.get("musicinfo") or {}).get("vocalinstrumental") == "vocal")
        out.append({"fuente": "jamendo", "genero": genero, "url": d["audio"], "titulo": d.get("name", ""),
                    "artista": d.get("artist_name", ""), "voz": 1.0 if vocal else 0.0,
                    "energia": ENERGIA_GENERO[genero], "bpm": 0,
                    "licencia": d.get("license_ccurl", "")})
    return out


def recomendar(ruta, an=None, voz=None, llm_json=None, perfil=None, n=3, analizar_locales=True) -> list:
    """
    Las `n` canciones que mejor pegan. `voz`: None (decido yo), True (con voz/letra), False (instrumental).
    Cada una: {fuente: local|jamendo|generada, genero, titulo, desc, razon, puntaje, ruta|url|semilla, ...}
    """
    perfil = perfil or perfil_video(ruta, an, llm_json)
    cands = []
    if analizar_locales:
        for p in _locales():
            try:
                d = analizar_cancion(p["ruta"])
            except Exception:  # noqa: BLE001
                continue
            g = _genero_de_cancion(Path(p["ruta"]).stem, d)
            cands.append({"fuente": "local", "genero": g, "ruta": p["ruta"], "titulo": p.get("titulo") or Path(p["ruta"]).stem,
                          "voz": d["voz"], "energia": d["energia"], "bpm": d["bpm"]})
    for g in perfil["generos"][:2]:
        cands += _jamendo(g, perfil, voz)
    for i, g in enumerate(GENEROS):                            # las generadas siempre están (instrumentales)
        if voz is True:
            continue
        lo, hi = perfil["bpm"]
        bpm = ritmos.bpm_para_video((lo + hi) / 2, g) if g in ritmos.BPM_DEFECTO else None
        cands.append({"fuente": "generada", "genero": g, "titulo": f"{NOMBRE[g]} hecho por Luna", "voz": 0.0,
                      "energia": ENERGIA_GENERO[g], "bpm": bpm, "semilla": random.randint(1, 9999)})
    for c in cands:
        c["puntaje"] = _puntaje(perfil, c["genero"], c["energia"], c["bpm"], c["voz"], voz)
        if c["fuente"] == "local":
            c["puntaje"] += 0.04                               # tu música va primero si pega igual de bien
        c["desc"] = _desc(c)
        c["razon"] = _razon_cancion(c, perfil)
    cands.sort(key=lambda c: -c["puntaje"])
    elegidas, generos_vistos = [], []
    for c in cands:                                            # variedad: no 3 del mismo género
        if generos_vistos.count(c["genero"]) >= (2 if c["fuente"] != "generada" else 1):
            continue
        elegidas.append(c)
        generos_vistos.append(c["genero"])
        if len(elegidas) >= n:
            break
    return elegidas


def _desc(c) -> str:
    if c["fuente"] == "local":
        return f"«{c['titulo']}» (tu carpeta musica/)"
    if c["fuente"] == "jamendo":
        return f"«{c['titulo']}» de {c['artista']} (Jamendo, libre)"
    return f"{NOMBRE[c['genero']]} hecho por Luna (sin derechos de autor)"


def _razon_cancion(c, perfil) -> str:
    partes = [f"{NOMBRE[c['genero']]}"]
    if c.get("bpm"):
        partes.append(f"{int(c['bpm'])} BPM")
    e = c["energia"]
    partes.append("energía alta" if e > 0.7 else "energía media" if e > 0.4 else "tranquila")
    partes.append("con voz" if c["voz"] > 0.5 else "instrumental")
    return " · ".join(partes)


def preparar(c, duracion=40.0) -> str:
    """Deja la canción elegida lista como archivo de audio y devuelve su ruta."""
    if c["fuente"] == "local":
        return c["ruta"]
    if c["fuente"] == "jamendo":
        import requests
        CACHE.mkdir(parents=True, exist_ok=True)
        destino = CACHE / (hashlib.sha1(c["url"].encode()).hexdigest()[:12] + ".mp3")
        if not destino.exists():
            r = requests.get(c["url"], timeout=60)
            r.raise_for_status()
            destino.write_bytes(r.content)
        return str(destino)
    return ritmos.generar(c["genero"], duracion + 2, bpm=c.get("bpm"), semilla=c.get("semilla", 0))


if __name__ == "__main__":
    import sys
    p = perfil_video(sys.argv[1], {"tipo": sys.argv[2] if len(sys.argv) > 2 else "otro"})
    print(json.dumps(p, ensure_ascii=False, indent=2))
    for c in recomendar(sys.argv[1], perfil=p):
        print(f"{c['puntaje']:.2f}  {c['desc']}  ->  {c['razon']}")
