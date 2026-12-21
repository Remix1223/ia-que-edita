"""
Editor automático de TUS videos (de 30 segundos a unos 10 minutos), en horizontal 16:9, vertical 9:16 o los dos.

Qué hace, en orden:
  1. Transcribe tu voz con Groq Whisper (gratis, tu misma GROQ_API_KEY) -> tiempo de cada palabra.
  2. Corta silencios y tiempos muertos (ritmo: suave / normal / rapido).
  3. Subtítulos palabra por palabra: letra gruesa con borde, la palabra que hablas va en amarillo y las
     palabras clave en otro color.
  4. Zooms de énfasis al empezar las frases.
  5. Mini videos graciosos (carpeta minivideos/): clips cortos en un recuadro con su propio sonido; si el
     nombre trae «full» o «pantalla» ocupan toda la pantalla. Salen cuando dices la palabra del nombre.
  5b. Stickers, GIFs y memes: los de tu carpeta gifs/ e imagenes/ cuyo NOMBRE coincide con lo que dices
     (un «dinero.gif» sale cuando dices «dinero»), más algunos al azar para que no quede seco.
  6. Sonidos: pop al salir un sticker, whoosh en los zooms, y tus propios sonidos de la carpeta sonidos/.
  7. Música de fondo (carpeta musica/) que baja sola cuando hablas, y volumen parejo (-16 LUFS).

Modo MEMES (estilo="memes" o memes="media"/"alta"): la IA lee lo que dices y elige dónde meter reacciones
(GIFs a pantalla completa o en una esquina, emojis, leyendas como «ESQUIZOFRÉNICA», notas tipo «El man en el
directo:»); busca el GIF en tus carpetas y, si tienes GIPHY_API_KEY, en Giphy. Más un sonido por reacción.
ESTILOS listos (parámetro estilo=...): "tiktok" (subtítulos de colores, zooms fuertes, flashes, filtro cálido,
emojis), "shorts" (narrado: subtítulos de colores + emojis), "gameplay" (corta tiempos muertos y pone «mas
adelante…»), "creador" (stickers + mini videos + glitch), "explicativo" (subtítulos con brillo, escenas
ilustradas con IA, filtro vivo) o "auto". Todo se puede ajustar por separado.

Todo el video final se arma con ffmpeg (el que ya trae moviepy); cada cuadro se retoca con Pillow.
Sin GROQ_API_KEY edita igual (cortes, zooms, stickers, sonidos), pero sin subtítulos.

Uso rápido:
    python -m tools.editor_video mi_video.mp4 --formato ambos
"""
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zlib
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageSequence

from tools import biblioteca as BIB
from tools import tipografias as F
from tools import sfx as SFX
from tools import stickers as ST
from tools.utilidades_media import (_c, _escribir_wav, _ffmpeg, _leer_audio, _out_back, _out_cubic)

try:
    from tools import efectos_video as FX
except ImportError:
    class _FXFallback:
        EFECTOS_PROC = set()

        @staticmethod
        def cadena_atempo(vel):
            if abs(vel - 1.0) < 1e-3:
                return ""
            return f"atempo={max(0.5, min(2.0, vel)):.4f}"

        @staticmethod
        def detectar_golpes(voz, sr, total):
            return []

        @staticmethod
        def sacudida(t, t0, dur, w, amp):
            return 0.0, 0.0

        @staticmethod
        def color_de(nombre):
            colores = {
                "rojo": (255, 60, 60),
                "azul": (60, 160, 255),
                "dorado": (255, 210, 50),
                "verde": (80, 240, 120),
                "blanco": (255, 255, 255),
            }
            return colores.get(str(nombre or "").lower(), (255, 255, 255))

        @staticmethod
        def ver_video(ruta, dur, llm_vision, ffmpeg_bin, avisar, cache_dir):
            return []

        @staticmethod
        def planear_accion(vistas, lineas, dur, llm_json, nivel_accion):
            return []

        @staticmethod
        def aplicar_velocidades(segs, tramos, fps=30.0):
            return list(segs)

        class EfectoVisual:
            def __init__(self, t0, dur, nombre, color, w, h, frames_clip=None):
                self.t0 = t0
                self.t1 = t0 + dur
                self.frames_clip = frames_clip or []
                self.fps = 15

            def pintar(self, fr, t):
                if self.frames_clip and self.t0 <= t <= self.t1:
                    idx = min(len(self.frames_clip) - 1, int((t - self.t0) * self.fps))
                    img = self.frames_clip[idx].resize(fr.size, Image.BILINEAR).convert("RGB")
                    return Image.blend(fr, img, 0.45)
                return fr

        class Rastreador:
            def __init__(self, ojos=None, sable=None, carpeta_modelos=None):
                self.ok = False
                self.motivo = "Sin módulo efectos_video para rastreo."

            def pintar(self, fr, arr, t, on_o, on_s):
                return fr

    FX = _FXFallback()

FPS = 30
SR = 44100
CACHE = BIB.RAIZ / "edicion_cache"
SALIDA = BIB.RAIZ / "videos_generados"
MAX_SEGMENTOS = 100

RITMOS = {"suave": 0.85, "normal": 0.55, "rapido": 0.34}        # pausa mínima (s) que se recorta
AMARILLO = (255, 219, 15)
PALETA_COLOR = [(255, 235, 59), (255, 64, 200), (0, 229, 255), (255, 70, 70), (120, 255, 90), (255, 255, 255)]
COLORES_CLAVE = [(64, 232, 120), (255, 138, 28), (255, 82, 130), (92, 200, 255)]
NEON = [(255, 60, 60), (255, 225, 40), (80, 255, 120), (80, 170, 255), (255, 90, 220)]
FUENTES_VAR = ["anton", "bebas", "abril", "cinzel", "luckiest", "tiltneon", "cormorant", "playfair", "pathway", "poppins_xb"]
PALETA_VAR = [(255, 255, 255), (255, 235, 59), (255, 70, 70), (0, 229, 255), (255, 160, 30), (120, 255, 90), (255, 90, 190)]

# Estilos listos: lo que NO pides aparte, se toma de aquí.
ESTILOS = {
    "tiktok": dict(estilo_subs="color", zoom="fuerte", transiciones="flash", filtro="calido", emojis=True),
    "shorts": dict(estilo_subs="color", zoom="suave", transiciones="ninguna", emojis=True),
    "gameplay": dict(estilo_subs="clasico", ritmo="normal", zoom="suave", transiciones="glitch", etiquetas=True,
                     emojis=False),
    "creador": dict(estilo_subs="clasico", zoom="suave", transiciones="glitch", emojis=True),
    "explicativo": dict(estilo_subs="neon", zoom="suave", transiciones="ninguna", filtro="vivo", broll=True,
                        emojis=True),
    "memes": dict(estilo_subs="clasico", zoom="suave", transiciones="ninguna", memes="alta", emojis=True),
    "charla": dict(estilo_subs="ancho", posicion_subs="centro", zoom="suave", emojis=False),
    "pelicula": dict(estilo_subs="variado", posicion_subs="centro", zoom="suave", filtro="cine", emojis=False),
    "letras": dict(estilo_subs="letras", posicion_subs="centro", zoom="fuerte", transiciones="flash", filtro="cine",
                   golpes=True, emojis=False),
    "accion": dict(estilo_subs="clasico", zoom="suave", transiciones="ninguna", emojis=False, filtro="cine",
                   vision=True, golpes=True, slowmo=True, efectos=True),
}
FILTROS = {
    "calido": "eq=saturation=1.18:contrast=1.05:brightness=0.02,colorbalance=rs=0.06:gs=0.01:bs=-0.07",
    "frio": "eq=saturation=1.05:contrast=1.06,colorbalance=rs=-0.05:bs=0.08",
    "cine": "eq=contrast=1.14:saturation=0.9,colorbalance=rs=-0.03:bs=0.05,vignette=PI/6",
    "vivo": "eq=saturation=1.35:contrast=1.08",
    "bn": "hue=s=0,eq=contrast=1.1",
}
PALABRAS_EMOJI = {
    "risa": ("jaja", "jajaja", "jeje", "risa", "gracioso", "chiste", "reir", "morir", "muerto"),
    "fuego": ("fuego", "increible", "brutal", "heavy", "crack", "bestia", "duro"),
    "corazon": ("amor", "corazon", "encanta", "quiero", "lindo", "hermoso", "linda", "bella"),
    "dinero": ("dinero", "dolares", "dolar", "plata", "pesos", "precio", "caro", "barato", "gratis", "oferta",
               "ganar", "ganancia"),
    "pregunta": ("porque", "como", "quien", "cuando", "donde", "pregunta"),
    "exclamacion": ("wow", "cuidado", "ojo", "atencion", "alerta"),
    "flecha": ("mira", "miren", "fijate", "aqui", "ahi", "ese", "esa"),
    "estrella": ("mejor", "top", "premio", "ganador", "campeon", "exito"),
}
STOP = set("""a al algo algun alguna ante aqui asi aun bien cada como con cual cuando de del desde donde el ella
ellos en entre era eran es esa ese eso esta estaba estan este esto fue ha han hay la las le les lo los me mi mis
mas muy no nos nuestro o otra otro para pero por porque que quien se si sin sobre su sus tambien te tengo
tiene todo tu tus un una uno unos ya yo y""".split())


def _n(x):
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", " ", x)


# ----------------------------------------------------------------------------
# Información del video (solo con ffmpeg: no hace falta ffprobe)
# ----------------------------------------------------------------------------

def info_video(ruta):
    r = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60)
    t = r.stderr.decode(errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", t)
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0
    w = h = 0
    fps = 30.0
    for linea in t.splitlines():
        if "Video:" in linea and not w:
            mm = re.search(r"(\d{2,5})x(\d{2,5})", linea.split("Video:")[1])
            if mm:
                w, h = int(mm[1]), int(mm[2])
            mf = re.search(r"(\d+(?:\.\d+)?)\s*fps", linea)
            if mf:
                fps = float(mf[1])
    rot = re.search(r"rotation of (-?\d+(?:\.\d+)?)", t)
    if rot and abs(float(rot[1])) in (90.0, 270.0):
        w, h = h, w                                            # video de celular grabado de lado
    return {"duracion": dur, "ancho": w, "alto": h, "fps": fps, "audio": "Audio:" in t}


def _audio_mono(ruta, sr=16000):
    cmd = [_ffmpeg(), "-v", "error", "-i", str(ruta), "-vn", "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=600)
    return np.frombuffer(r.stdout, dtype=np.float32)


def resumen_video(ruta, palabras=None):
    """Datos rápidos del video (para dar ideas): duración, orientación y cuánta voz hay."""
    info = info_video(ruta)
    actividad = 0.0
    if info["audio"]:
        a = _audio_mono(ruta)
        if len(a) >= 16000:
            n = len(a) // 320
            rms = np.sqrt((a[: n * 320].reshape(n, 320) ** 2).mean(axis=1) + 1e-12)
            db = 20 * np.log10(rms)
            actividad = float((db > max(np.percentile(db, 12) + 9.0, -50.0)).mean())
    pps = len(palabras or []) / max(1.0, info["duracion"])
    return {**info, "vertical": info["alto"] > info["ancho"], "actividad": actividad,
            "palabras_por_s": pps, "hablado": len(palabras or []) >= 6}


# ----------------------------------------------------------------------------
# 0) Detección automática del tipo de video (Minecraft, GTA V, anime, película, charla)
# ----------------------------------------------------------------------------

PISTAS_MINECRAFT = {
    "minecraft", "mc", "creeper", "enderman", "nether", "overworld", "diamante", "diamonds",
    "redstone", "bloque", "bloques", "pico", "survival", "hardcore", "bedrock", "java",
    "aldeano", "zombie", "esqueleto", "dragon", "ender", "craftear", "shader", "shaders"
}
PISTAS_GTA = {
    "gta", "gtav", "gta5", "five", "fivem", "roleplay", "rp", "los santos", "franklin",
    "trevor", "michael", "policia", "estrellas", "mision", "carro", "auto", "vehiculo"
}
PISTAS_GAMEPLAY = PISTAS_MINECRAFT | PISTAS_GTA | {
    "gameplay", "partida", "clip", "clutch", "kill", "kills", "nivel", "boss", "jefe",
    "fps", "hitbox", "bug", "glitch", "stream", "directo", "rank", "ranked", "esports"
}
PISTAS_ANIME = {
    "anime", "manga", "otaku", "shonen", "seinen", "opening", "ending", "cap", "capitulo",
    "episodio", "kaiju", "samurai", "ninja", "katana", "poder", "transformacion", "bankai",
    "garou", "one punch", "naruto", "goku", "dragon ball", "jujutsu", "demon slayer", "one piece"
}
PISTAS_PELICULA = {
    "pelicula", "movie", "film", "cine", "cinema", "escena", "trailer", "resumen", "explicado",
    "final", "protagonista", "director", "actor", "actriz", "drama", "thriller", "terror"
}


def detectar_tipo_video(ruta, palabras=None, vistas=None):
    """
    Detecta el tipo de video a partir del nombre del archivo, palabras transcritas y vistas de IA.
    Devuelve un dict con:
      - tipo: "minecraft" | "gta" | "gameplay" | "anime" | "pelicula" | "charla" | "general"
      - estilo_sugerido: clave de ESTILOS
      - ritmo_sugerido: "suave" | "normal" | "rapido"
      - confianza: float entre 0.0 y 1.0
      - senales: lista de coincidencias encontradas
    """
    nombre_limpio = _n(Path(ruta).stem)
    texto_palabras = _n(" ".join(p.get("w", "") for p in (palabras or [])))
    texto_vistas = _n(" ".join(
        v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        for v in (vistas or [])
    ))
    cuerpo = f" {nombre_limpio} | {texto_palabras} | {texto_vistas} "

    def _contar(pistas):
        hallados = []
        for tk in pistas:
            tk_n = _n(tk).strip()
            if tk_n and f" {tk_n} " in cuerpo:
                hallados.append(tk_n)
        return hallados

    mc = _contar(PISTAS_MINECRAFT)
    gta = _contar(PISTAS_GTA)
    gp = _contar(PISTAS_GAMEPLAY)
    ani = _contar(PISTAS_ANIME)
    pel = _contar(PISTAS_PELICULA)

    res = resumen_video(ruta, palabras)
    if len(mc) >= 2 or "minecraft" in mc:
        return {"tipo": "minecraft", "estilo_sugerido": "gameplay", "ritmo_sugerido": "rapido",
                "confianza": min(0.98, 0.65 + 0.08 * len(mc)), "senales": mc}
    if len(gta) >= 2 or any(x in gta for x in ("gta", "gtav", "gta5", "fivem")):
        return {"tipo": "gta", "estilo_sugerido": "gameplay", "ritmo_sugerido": "normal",
                "confianza": min(0.98, 0.65 + 0.08 * len(gta)), "senales": gta}
    if len(gp) >= 2 and (len(gp) >= len(ani) and len(gp) >= len(pel)):
        return {"tipo": "gameplay", "estilo_sugerido": "gameplay", "ritmo_sugerido": "normal",
                "confianza": min(0.92, 0.55 + 0.08 * len(gp)), "senales": gp}
    if len(ani) >= 2 or any(x in ani for x in ("anime", "manga")):
        return {"tipo": "anime", "estilo_sugerido": "accion", "ritmo_sugerido": "suave",
                "confianza": min(0.95, 0.60 + 0.08 * len(ani)), "senales": ani}
    if len(pel) >= 2 or any(x in pel for x in ("pelicula", "trailer")):
        return {"tipo": "pelicula", "estilo_sugerido": "pelicula", "ritmo_sugerido": "suave",
                "confianza": min(0.92, 0.58 + 0.08 * len(pel)), "senales": pel}
    if res["hablado"] and res["palabras_por_s"] >= 2.1:
        return {"tipo": "charla", "estilo_sugerido": "tiktok", "ritmo_sugerido": "normal",
                "confianza": 0.65, "senales": ["ritmo_de_voz_alto"]}
    if res["hablado"]:
        return {"tipo": "charla", "estilo_sugerido": "charla", "ritmo_sugerido": "suave",
                "confianza": 0.55, "senales": ["voz_continua"]}
    return {"tipo": "general", "estilo_sugerido": "creador", "ritmo_sugerido": "normal",
            "confianza": 0.45, "senales": ["sin_voz_clara"]}


# ----------------------------------------------------------------------------
# 1) Transcripción con tiempos por palabra (Groq Whisper)
# ----------------------------------------------------------------------------

def transcribir(ruta, progreso=None, idioma=None):
    """[{"w": "hola", "t0": 0.1, "t1": 0.4}, ...]; [] si no se pudo. Se guarda en caché."""
    ruta = str(ruta)
    st = os.stat(ruta)
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{idioma or ''}".encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / f"{clave}.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    api = os.getenv("GROQ_API_KEY")
    if not api:
        raise RuntimeError("Para los subtítulos necesito tu GROQ_API_KEY en el archivo .env.")
    from groq import Groq
    if progreso:
        progreso("Escuchando tu video para los subtítulos…")
    mp3 = os.path.join(tempfile.gettempdir(), f"edit_voz_{os.getpid()}.mp3")
    subprocess.run([_ffmpeg(), "-v", "error", "-y", "-i", ruta, "-vn", "-ac", "1", "-ar", "16000",
                    "-b:a", "40k", mp3], check=True, timeout=600)
    try:
        with open(mp3, "rb") as f_mp3:
            datos = f_mp3.read()
    finally:
        if os.path.exists(mp3):
            os.remove(mp3)
    if len(datos) > 24 * 1024 * 1024:
        raise RuntimeError("El audio es demasiado largo para transcribirlo de una vez (límite ~25 MB).")
    cliente = Groq(api_key=api)
    ultimo, r = None, None
    for modelo in ("whisper-large-v3-turbo", "whisper-large-v3"):
        try:
            r = cliente.audio.transcriptions.create(
                file=("voz.mp3", datos), model=modelo, language=idioma or os.getenv("EDITOR_IDIOMA", "es"),
                response_format="verbose_json", timestamp_granularities=["word"], temperature=0.0)
            break
        except Exception as e:  # noqa: BLE001
            ultimo = e
    if r is None:
        raise RuntimeError(f"Groq no me dejó transcribir el video: {ultimo}")
    d = r if isinstance(r, dict) else (r.model_dump() if hasattr(r, "model_dump") else {})
    crudas = d.get("words") or getattr(r, "words", None) or []
    palabras = []
    for p in crudas:
        p = p if isinstance(p, dict) else getattr(p, "__dict__", {})
        w = str(p.get("word", "")).strip()
        if w:
            palabras.append({"w": w, "t0": float(p.get("start", 0)), "t1": float(p.get("end", 0))})
    try:
        from tools.letras import quitar_alucinaciones   # «¡suscríbete al canal!» que Whisper inventa con música
        palabras = quitar_alucinaciones(palabras)
    except Exception:  # noqa: BLE001
        pass
    cache.write_text(json.dumps(palabras, ensure_ascii=False), encoding="utf-8")
    return palabras


# ----------------------------------------------------------------------------
# 2) Cortes: quitar silencios y tiempos muertos
# ----------------------------------------------------------------------------

def calcular_segmentos(ruta, dur, ritmo="normal", palabras=None, fps=30.0):
    """Tramos [(a, b)] que se CONSERVAN. Sin audio o con música continua casi no corta nada."""
    pausa = RITMOS.get(ritmo, RITMOS["normal"])
    a = _audio_mono(ruta)
    if len(a) < 16000:
        return [(0.0, dur)]
    paso = 320                                                   # 20 ms
    n = len(a) // paso
    rms = np.sqrt((a[: n * paso].reshape(n, paso) ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms)
    umbral = max(np.percentile(db, 12) + 9.0, -50.0)
    activo = db > umbral
    for p in palabras or []:                                      # donde hay palabras NO se corta
        i0 = max(0, min(len(activo), int(float(p.get("t0", 0.0)) / 0.02)))
        i1 = max(i0, min(len(activo), int(float(p.get("t1", 0.0)) / 0.02) + 1))
        if i1 > i0:
            activo[i0:i1] = True
    segs, ini = [], None
    for i, v in enumerate(activo):
        if v and ini is None:
            ini = i
        if not v and ini is not None:
            segs.append([ini * 0.02, i * 0.02])
            ini = None
    if ini is not None:
        segs.append([ini * 0.02, n * 0.02])
    if not segs:
        return [(0.0, dur)]
    pad = 0.16                                                    # respiro antes y después de hablar
    fus = [[max(0.0, segs[0][0] - pad), segs[0][1] + pad]]
    for s, e in segs[1:]:
        s, e = max(0.0, s - pad), e + pad
        if s - fus[-1][1] < pausa:
            fus[-1][1] = max(fus[-1][1], e)
        else:
            fus.append([s, e])
    while len(fus) > MAX_SEGMENTOS:
        gaps = [(fus[i + 1][0] - fus[i][1], i) for i in range(len(fus) - 1)]
        _, i = min(gaps)
        fus[i][1] = fus[i + 1][1]
        del fus[i + 1]
    out = []
    for s, e in fus:
        s, e = round(s * fps) / fps, round(min(e, dur) * fps) / fps
        if e - s >= 0.35:
            out.append((s, e))
    return out or [(0.0, dur)]


class Linea:
    """Convierte tiempos del video original a tiempos del video ya cortado."""

    def __init__(self, segs):
        self.segs = [(s[0], s[1], s[2] if len(s) > 2 else 1.0) for s in segs]
        self.acum, t = [], 0.0
        for a, b, v in self.segs:
            self.acum.append(t)
            t += (b - a) / v
        self.total = t

    def a_salida(self, t):
        for (a, b, v), base in zip(self.segs, self.acum):
            if t < a:
                return base
            if t <= b:
                return base + (t - a) / v
        return self.total


# ----------------------------------------------------------------------------
# 3) Plan de edición (qué pasa y cuándo)
# ----------------------------------------------------------------------------

def _limpio(w):
    return re.sub(r"^[\.,;:…]+|[\.,;:…]+$", "", w.strip())


def armar_grupos(palabras, max_pal=3):
    """Agrupa las palabras en frases cortas de 1 a `max_pal` palabras para los subtítulos."""
    grupos, act = [], []

    def cerrar():
        if act:
            grupos.append(list(act))
            act.clear()

    for i, p in enumerate(palabras):
        w = _limpio(p["w"])
        if not w:
            continue
        pausa = (p["t0"] - act[-1]["t1"]) > 0.55 if act else False
        largo = sum(len(x["w"]) for x in act) + len(w) > 20
        if act and (pausa or len(act) >= max_pal or largo):
            cerrar()
        act.append({"w": w, "t0": p["t0"], "t1": max(p["t1"], p["t0"] + 0.12)})
        if p["w"][-1] in ".?!…" or (p["w"][-1] == "," and len(act) >= 2):
            cerrar()
    cerrar()
    return grupos


def _clave(grupo):
    """Índice de la palabra clave del grupo (la más larga que no sea de relleno), o None."""
    mejor, mi = 0, None
    for i, p in enumerate(grupo):
        w = _n(p["w"]).strip()
        puntaje = len(w) + (6 if w.isdigit() else 0)
        if w and w not in STOP and (len(w) >= 6 or w.isdigit()) and puntaje > mejor:
            mejor, mi = puntaje, i
    return mi


def planear_zooms(palabras, total, nivel="suave"):
    """[(t0, dur, escala)]: un golpe de zoom al empezar frases, separados al menos 3 s."""
    if nivel == "ninguno" or not palabras:
        return []
    smax = 1.10 if nivel == "suave" else 1.18
    ev, ultimo = [], -9.0
    for i, p in enumerate(palabras):
        ini = i == 0 or (p["t0"] - palabras[i - 1]["t1"] > 0.35) or palabras[i - 1]["w"][-1] in ".?!"
        if ini and p["t0"] - ultimo >= 3.0 and p["t0"] < total - 1.0:
            ev.append((p["t0"], 1.7, smax if len(ev) % 2 == 0 else (smax + 1) / 2 + 0.01))
            ultimo = p["t0"]
    return ev


def planear_zooms_audio(voz, total, nivel="suave"):
    """Sin subtítulos: zooms en los picos de volumen."""
    if nivel == "ninguno" or voz is None or len(voz) < SR:
        return []
    mono = voz.mean(axis=1) if voz.ndim > 1 else voz
    paso = int(SR * 0.1)
    n = len(mono) // paso
    r = np.sqrt((mono[: n * paso].reshape(n, paso) ** 2).mean(axis=1) + 1e-12)
    umbral = r.mean() + 1.2 * r.std()
    smax = 1.10 if nivel == "suave" else 1.18
    ev, ultimo = [], -9.0
    for i in range(1, n):
        t = i * 0.1
        if r[i] > umbral and r[i - 1] <= umbral and t - ultimo >= 3.5 and t < total - 1.0:
            ev.append((max(0.0, t - 0.05), 1.7, smax))
            ultimo = t
    return ev


def _dibujar_emoji(nombre, S=360):
    """Emoji o flecha dibujados con código (sin fuentes de emojis): devuelve una imagen RGBA S x S."""
    ss = 2
    n = S * ss
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    def P(*pts):
        return [(x * n, y * n) for x, y in pts]

    if nombre == "risa":
        d.ellipse((.03 * n, .03 * n, .97 * n, .97 * n), fill=(255, 204, 40), outline=(214, 150, 0), width=int(.03 * n))
        for cx in (.32, .68):
            d.arc((cx * n - .09 * n, .30 * n, cx * n + .09 * n, .46 * n), 200, 340, fill=(80, 40, 0), width=int(.04 * n))
        d.chord((.24 * n, .46 * n, .76 * n, .86 * n), 0, 180, fill=(100, 30, 20))
        d.ellipse((.40 * n, .72 * n, .60 * n, .85 * n), fill=(255, 110, 130))
        for cx in (.10, .90):
            d.ellipse((cx * n - .05 * n, .44 * n, cx * n + .05 * n, .58 * n), fill=(90, 190, 255))
    elif nombre == "fuego":
        d.polygon(P((.5, .03), (.68, .30), (.82, .52), (.80, .78), (.66, .94), (.34, .94), (.20, .78), (.20, .55),
                    (.32, .40), (.38, .55)), fill=(255, 95, 20))
        d.polygon(P((.5, .45), (.62, .62), (.62, .82), (.5, .92), (.38, .82), (.38, .62)), fill=(255, 215, 60))
    elif nombre == "corazon":
        d.ellipse((.10 * n, .12 * n, .54 * n, .56 * n), fill=(235, 40, 70))
        d.ellipse((.46 * n, .12 * n, .90 * n, .56 * n), fill=(235, 40, 70))
        d.polygon(P((.11, .42), (.89, .42), (.5, .92)), fill=(235, 40, 70))
    elif nombre in ("dinero", "pregunta", "exclamacion"):
        col, txt = {"dinero": ((46, 200, 90), "$"), "pregunta": ((130, 90, 255), "?"),
                    "exclamacion": ((240, 60, 60), "!")}[nombre]
        d.ellipse((.03 * n, .03 * n, .97 * n, .97 * n), fill=col + (255,), outline=(255, 255, 255, 255), width=int(.035 * n))
        d.text((n / 2, n / 2), txt, font=F._cargar_clave("poppins_xb", int(.62 * n)), fill=(255, 255, 255, 255),
               anchor="mm")
    elif nombre == "estrella":
        pts = []
        for i in range(10):
            r = .47 * n if i % 2 == 0 else .20 * n
            a = -math.pi / 2 + i * math.pi / 5
            pts.append((n / 2 + r * math.cos(a), n / 2 + r * math.sin(a) + .02 * n))
        d.polygon(pts, fill=(255, 215, 40), outline=(255, 140, 0))
    elif nombre == "flecha":
        d.polygon(P((.36, .03), (.64, .03), (.64, .50), (.86, .50), (.5, .97), (.14, .50), (.36, .50)),
                  fill=(255, 255, 255))
        d.polygon(P((.40, .09), (.60, .09), (.60, .56), (.78, .56), (.5, .90), (.22, .56), (.40, .56)),
                  fill=(235, 30, 45))
    else:
        d.ellipse((.1 * n, .1 * n, .9 * n, .9 * n), fill=(255, 255, 255))
    return im.resize((S, S), Image.LANCZOS)


_EMOJIS = {}


def _datos_emoji(nombre):
    """Emoji como sticker animado (se mueve un poquito)."""
    if nombre not in _EMOJIS:
        base = _dibujar_emoji(nombre)
        frames = [base.rotate(7 * math.sin(2 * math.pi * i / 8), resample=Image.BICUBIC) for i in range(8)]
        _EMOJIS[nombre] = {"frames": frames, "durs": [0.07] * 8, "tarjeta": False}
    return _EMOJIS[nombre]


def planear_emojis(pal, total, max_n=None):
    """[(t0, dur, 'builtin:nombre')]: un emoji cuando dices la palabra (jaja -> 😂, dinero -> $...)."""
    ev, ultimo = [], -99.0
    max_n = max_n or max(1, int(total / 5))
    for p in pal:
        w = _n(p["w"]).strip()
        for nombre, toks in PALABRAS_EMOJI.items():
            if w in toks and p["t0"] - ultimo >= 4.0 and 1.0 < p["t0"] < total - 1.5:
                ev.append((p["t0"], 1.8, "builtin:" + nombre))
                ultimo = p["t0"]
                break
        if len(ev) >= max_n:
            break
    return ev


def _lineas_tiempo(pal):
    lineas, frase, t_ini = [], [], None
    for p in pal:
        if t_ini is None:
            t_ini = p["t0"]
        frase.append(p["w"])
        if len(frase) >= 10 or p["w"][-1] in ".?!":
            lineas.append(f"[{t_ini:.1f}s] " + " ".join(frase))
            frase, t_ini = [], None
    if frase:
        lineas.append(f"[{t_ini:.1f}s] " + " ".join(frase))
    return lineas


def planear_memes(pal, total, llm_json, densidad="media"):
    """La IA propone reacciones: [{t, dur, tipo, pantalla, query, local, texto, sfx, emoji}]."""
    if llm_json is None or len(pal) < 8 or total < 8:
        return []
    sep = {"baja": 5.0, "media": 3.2, "alta": 2.2}.get(densidad, 3.2)
    cada = {"baja": 9.0, "media": 6.0, "alta": 3.5}.get(densidad, 6.0)
    max_n = max(2, min(40, int(total / cada)))
    sistema = ("Eres editor de videos de memes y streams para TikTok y YouTube, con estilo MUY cargado de reacciones. "
               "Te paso lo que dice el video con el segundo en que lo dice. Propón hasta %d momentos para meter una "
               "reacción: un GIF de reacción, una imagen meme, un emoji, o una nota de texto como «El man en el "
               "directo:». Devuelve SOLO JSON: "
               '{"memes":[{"t":segundo,"dur":entre 1.2 y 2.8,"tipo":"gif|imagen|emoji|nota","pantalla":true o false,'
               '"query":"búsqueda en inglés de un meme de reacción, 2 a 4 palabras (ej: confused meme face, troll face, spongebob laughing, shocked dog meme, cursed emoji)",'
               '"local":["palabras en español que podrían estar en el nombre de un archivo"],'
               '"texto":"leyenda corta en español en mayúsculas, o vacío","sfx":"palabra del sonido (risa, bruh, '
               'boom, wow, aplausos) o vacío","emoji":"risa|fuego|corazon|dinero|pregunta|exclamacion|flecha|estrella|"}]} '
               "Reglas: separa las reacciones al menos %.1f segundos; usa humor y exageración sin inventar cosas que no "
               "se dijeron; pantalla=true solo para golpes fuertes (máximo 1 de cada 3); no pongas ninguna en los "
               "primeros 0.8 s." % (max_n, sep))
    r = llm_json(sistema, "\n".join(_lineas_tiempo(pal))[:6000], 1800)
    items, ultimo = [], -99.0
    for e in (r or {}).get("memes", []) if isinstance(r, dict) else []:
        try:
            t = float(e["t"])
            dur = max(1.0, min(3.0, float(e.get("dur", 1.8))))
        except (KeyError, TypeError, ValueError):
            continue
        tipo = str(e.get("tipo", "gif")).lower()
        if tipo not in ("gif", "imagen", "emoji", "nota") or not (0.8 <= t <= total - 1.5) or t - ultimo < sep:
            continue
        loc = e.get("local") or []
        items.append({"t": t, "dur": min(dur, total - t - 0.2), "tipo": tipo,
                      "pantalla": bool(e.get("pantalla")) and tipo in ("gif", "imagen"),
                      "query": str(e.get("query") or "").strip()[:40],
                      "local": [str(x) for x in (loc if isinstance(loc, list) else [loc])][:5],
                      "texto": str(e.get("texto") or "").strip()[:40], "sfx": str(e.get("sfx") or "").strip()[:20],
                      "emoji": str(e.get("emoji") or "").strip().lower()})
        ultimo = t
        if len(items) >= max_n:
            break
    return items


_GIPHY = {}


def _giphy_uno(consulta, pantalla):
    """Un GIF de Giphy para esa búsqueda (se queda en caché). None si no hay clave o falla."""
    if not ST.hay_clave() or not consulta:
        return None
    k = (consulta.lower(), pantalla)
    if k in _GIPHY and os.path.exists(_GIPHY[k]):
        return _GIPHY[k]
    try:
        rutas = ST.buscar(consulta, 1, tendencia=False, solo_stickers=False, grande=True) if pantalla else \
            ST.buscar_reaccion(consulta, 1)            # meme de reacción cuadrado «tipo así»
    except Exception:  # noqa: BLE001
        return None
    if rutas:
        _GIPHY[k] = rutas[0]
        return rutas[0]
    return None


def resolver_memes(items, pool, descargar=True):
    """Busca el archivo de cada reacción: tus carpetas -> Giphy -> emoji dibujado. [(t0, dur, ruta, pantalla, texto, sfx)]."""
    out = []
    for it in items:
        ruta = None
        if it["tipo"] in ("gif", "imagen"):
            kws = it["local"] + it["texto"].split()
            for r, toks, _ in pool:
                if any(_coincide(k, toks) for k in kws if len(k) >= 2):
                    ruta = r
                    break
            if not ruta and descargar:
                ruta = _giphy_uno(it["query"], it["pantalla"])
        if not ruta and it["tipo"] != "nota" and it["emoji"] in PALABRAS_EMOJI:
            ruta = "builtin:" + it["emoji"]
        if not ruta and it["tipo"] in ("gif", "imagen") and not descargar and it["query"]:
            ruta = "giphy:" + it["query"]
        if ruta or it["tipo"] == "nota" or it["texto"]:
            out.append((it["t"], it["dur"], ruta, it["pantalla"] and bool(ruta) and not ruta.startswith("builtin:"),
                        it["texto"], it["sfx"], it["tipo"]))
    return out


def planear_broll(pal, total, llm_json, max_n=5):
    """[(t0, dur, prompt)]: escenas ilustradas que la IA propone para cubrir al hablante en ciertos momentos."""
    if llm_json is None or len(pal) < 12 or total < 14:
        return []
    lineas, frase, t_ini = [], [], None
    for p in pal:
        if t_ini is None:
            t_ini = p["t0"]
        frase.append(p["w"])
        if len(frase) >= 10 or p["w"][-1] in ".?!":
            lineas.append(f"[{t_ini:.1f}s] " + " ".join(frase))
            frase, t_ini = [], None
    if frase:
        lineas.append(f"[{t_ini:.1f}s] " + " ".join(frase))
    sistema = ("Eres editor de videos para redes sociales. Te paso lo que dice el narrador con el segundo en que lo "
               "dice. Elige hasta %d momentos en que conviene tapar al narrador con una ilustración que muestre lo "
               "que cuenta (una escena, un objeto, un lugar). Devuelve SOLO JSON: "
               '{"escenas":[{"t":segundo,"dur":entre 2.5 y 4,"prompt":"descripción visual en INGLÉS, concreta, sin '
               'texto ni letras"}]}. Separa las escenas al menos 7 segundos entre sí y no pongas ninguna en los '
               "primeros 3 s ni en los últimos 3 s." % max_n)
    r = llm_json(sistema, "\n".join(lineas)[:3500], 700)
    out, ultimo = [], -99.0
    for e in (r or {}).get("escenas", []) if isinstance(r, dict) else []:
        try:
            t, d, pr = float(e["t"]), max(2.0, min(4.5, float(e.get("dur", 3)))), str(e["prompt"]).strip()
        except (KeyError, TypeError, ValueError):
            continue
        if pr and 3.0 <= t <= total - 3.0 - d and t - ultimo >= 7.0:
            out.append((t, d, pr[:300]))
            ultimo = t
        if len(out) >= max_n:
            break
    return out


def generar_broll(escenas, progreso=None, generar=None, semilla=0):
    """Dibuja las escenas (Pollinations, gratis) y las guarda en caché. Devuelve [(t0, dur, ruta)]."""
    if generar is None:
        from tools.imagenes_ia import generar_imagen as generar
    CACHE.mkdir(parents=True, exist_ok=True)
    out = []
    for i, (t0, dur, pr) in enumerate(escenas):
        ruta = CACHE / f"broll_{hashlib.sha1(pr.encode()).hexdigest()[:12]}.jpg"
        if not ruta.exists():
            if progreso:
                progreso(f"Dibujando la escena {i + 1} de {len(escenas)}…")
            try:
                _, ok = generar(pr, "llamativo", str(ruta), semilla + i)
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                ruta.unlink(missing_ok=True)
                continue
        out.append((t0, dur, str(ruta)))
    return out


def _coincide(w, toks):
    """¿La palabra dicha coincide con alguna palabra del nombre del archivo?"""
    w = _n(w).strip()
    if len(w) < 2:
        return False
    if w in toks:
        return True
    return len(w) >= 5 and w not in STOP and any(
        len(t) >= 4 and (t.startswith(w[:5]) or w.startswith(t[:5])) for t in toks)


def _pool_minivideos(usar):
    if not usar:
        return []
    return [(r, set(_n(Path(r).stem).split())) for r in BIB.listar("minivideos")]


def planear_minivideos(palabras, total, pool, semilla=0, intervalo=14.0):
    """[(t0, dur, ruta, modo)]: por palabra que coincide con el nombre del clip + alguno al azar."""
    if not pool or total < 5:
        return []
    rnd = random.Random(semilla + 7)
    largos = {}

    def dur_clip(r):
        if r not in largos:
            try:
                largos[r] = min(4.5, max(1.0, info_video(r)["duracion"] or 3.0))
            except Exception:  # noqa: BLE001
                largos[r] = 3.0
        return largos[r]

    def modo(r):
        n = _n(Path(r).stem)
        return "pantalla" if ("full" in n.split() or "pantalla" in n.split()) else "recuadro"

    ev, ultimo, usadas = [], -99.0, {}
    for p in palabras:
        for ruta, toks in pool:
            if _coincide(p["w"], toks) and p["t0"] - ultimo >= 6.0 and usadas.get(ruta, -99) < p["t0"] - 20 \
                    and p["t0"] < total - 1.0:
                d = min(dur_clip(ruta), total - p["t0"] - 0.2)
                ev.append((p["t0"], d, ruta, modo(ruta)))
                ultimo, usadas[ruta] = p["t0"] + d, p["t0"]
                break
    t = 5.0
    while t < total - 4.0:
        if all(abs(t - e[0]) > intervalo * 0.7 for e in ev):
            ruta = rnd.choice([x for x in pool if usadas.get(x[0], -99) < t - 25] or pool)[0]
            d = min(dur_clip(ruta), total - t - 0.2)
            ev.append((t, d, ruta, modo(ruta)))
            usadas[ruta] = t
        t += intervalo
    return sorted(ev)


def _pool_pegatinas(usar):
    """Archivos de stickers/memes disponibles: (ruta, tokens del nombre, tipo)."""
    if not usar:
        return []
    pool = []
    for tipo in ("gifs", "imagenes"):
        for r in BIB.listar(tipo):
            nombre = _n(Path(r).stem)
            if "banner" in nombre:
                continue
            pool.append((r, set(nombre.split()), tipo))
    return pool


def pegatinas_web(palabras, total, ocupados, semilla=0, cada=5.5, max_n=8, pocos_locales=True):
    """
    Memes de reacción «tipo así» buscados en internet (Giphy/KLIPY) según lo que se dice: «jaja» -> cara riéndose,
    «miedo» -> meme asustado, «rico» -> meme de comida… Si casi no tienes stickers propios, rellena con memes
    genéricos (troll face, cursed emoji, side eye). -> [(t0, dur, ruta)]
    """
    rnd = random.Random(semilla)
    libres = lambda t: all(abs(t - o) > 2.4 for o in ocupados)        # noqa: E731
    plan, ult = [], -99.0
    for p in palabras or []:
        t = float(p["t0"])
        if not (0.8 <= t <= total - 2.0) or t - ult < cada * 0.7 or not libres(t):
            continue
        q = ST.reaccion_para(p["w"])
        if q:
            plan.append((t, q))
            ult = t
    if pocos_locales:                                  # huecos largos sin nada: un meme genérico
        t = 2.0
        while t < total - 2.5:
            if libres(t) and all(abs(t - x[0]) > cada for x in plan):
                plan.append((t, None))
            t += cada + rnd.uniform(-0.8, 0.8)
    plan.sort()
    if len(plan) > max_n:                              # sin pasarse de descargas: repartidos en todo el video
        paso = len(plan) / float(max_n)
        plan = [plan[int(i * paso)] for i in range(max_n)]
    ev, usadas = [], set()
    for t, q in plan:
        try:
            rutas = ST.buscar_reaccion(q, 2)
        except ST.SinClaveError:
            break
        except Exception:  # noqa: BLE001
            continue
        ruta = next((r for r in rutas if r not in usadas), None)
        if ruta:
            usadas.add(ruta)
            ev.append((t, min(2.3, total - t - 0.2), ruta))
    return ev


def planear_pegatinas(palabras, total, pool, intervalo=7.0, semilla=0):
    """[(t0, dur, ruta)]: por palabra que coincide con el nombre del archivo + algunos al azar."""
    if not pool or total < 6:
        return []
    rnd = random.Random(semilla)
    ev, ultimo, usadas = [], -99.0, {}
    for p in palabras:
        for ruta, toks, _ in pool:
            if _coincide(p["w"], toks) and p["t0"] - ultimo >= 2.2 and usadas.get(ruta, -99) < p["t0"] - 12:
                ev.append((p["t0"], 2.2, ruta))
                ultimo, usadas[ruta] = p["t0"], p["t0"]
                break
    t = 2.5
    fijos = [e[0] for e in ev]
    while t < total - 2.5:
        if all(abs(t - f) > intervalo * 0.7 for f in fijos):
            candidatos = [x for x in pool if usadas.get(x[0], -99) < t - 20] or pool
            ruta = rnd.choice(candidatos)[0]
            ev.append((t, 2.2, ruta))
            usadas[ruta] = t
            fijos.append(t)
        t += intervalo
    return sorted(ev)


# ----------------------------------------------------------------------------
# 4) Dibujo: subtítulos, stickers, título y zoom (por cuadro)
# ----------------------------------------------------------------------------

def _texto_borde(txt, size, color, grosor, clave="poppins_xb", sombra=False):
    """Texto con borde negro (o, con sombra=True, con una sombra suave y sin borde)."""
    f = F._cargar_clave(clave, int(size))
    gr = 0 if sombra else grosor
    l, t, r, b = f.getbbox(txt, stroke_width=gr)
    pad = 4 + (int(size * 0.14) if sombra else 0)
    im = Image.new("RGBA", (r - l + 2 * pad, b - t + 2 * pad), (0, 0, 0, 0))
    if sombra:
        sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((pad - l + size * 0.03, pad - t + size * 0.05), txt, font=f, fill=(0, 0, 0, 210))
        im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(max(1.0, size * 0.035))))
        ImageDraw.Draw(im).text((pad - l, pad - t), txt, font=f, fill=tuple(color) + (255,))
        return im
    ImageDraw.Draw(im).text((pad - l, pad - t), txt, font=f, fill=tuple(color) + (255,),
                            stroke_width=gr, stroke_fill=(0, 0, 0, 255))
    return im


class _Subtitulos:
    def __init__(self, grupos, W, H, y_centro, estilo="color"):
        self.W, self.H, self.y, self.estilo = W, H, y_centro, estilo
        size = H * 0.078 if W > H else W * 0.082
        if estilo == "letras":
            size *= 1.6
        elif estilo == "ancho":
            size *= 0.92
        self.size, self.grosor = size, max(4, int(size * 0.10))
        self.cache, self.items = {}, []
        idx = 0
        for g in grupos:
            ki = _clave(g)
            col = COLORES_CLAVE[len(self.items) % len(COLORES_CLAVE)]
            self.items.append({"t0": g[0]["t0"], "t1": g[-1]["t1"] + 0.10, "g": g, "ki": ki, "col": col,
                               "var": {}, "idx0": idx})
            idx += len(g)
        self.items.sort(key=lambda x: x["t0"])
        for a, b in zip(self.items, self.items[1:]):
            a["t1"] = min(a["t1"], b["t0"] + 0.02) if b["t0"] > a["t0"] else a["t1"]

    def _pal(self, txt, color, clave="poppins_xb", sombra=False, escala=1.0):
        k = (txt, color, clave, sombra, escala)
        if k not in self.cache:
            self.cache[k] = _texto_borde(txt, self.size * escala, color, self.grosor, clave, sombra)
        return self.cache[k]

    def _brillo(self, txt, color):
        k = ("glow", txt, color)
        if k not in self.cache:
            base = _texto_borde(txt, self.size * 1.2, color, self.grosor)
            pad = int(self.size * 0.35)
            g = Image.new("RGBA", (base.width + 2 * pad, base.height + 2 * pad), (0, 0, 0, 0))
            mask = Image.new("L", g.size, 0)
            mask.paste(base.getchannel("A"), (pad, pad))
            mask = mask.filter(ImageFilter.GaussianBlur(self.size * 0.14)).point(lambda v: min(255, int(v * 1.5)))
            halo = Image.new("RGBA", g.size, tuple(color) + (0,))
            halo.putalpha(mask)
            g.alpha_composite(halo)
            g.alpha_composite(base, dest=(pad, pad))
            self.cache[k] = g
        return self.cache[k]

    def _imagen(self, it, activa):
        if activa in it["var"]:
            return it["var"][activa]
        ims = []
        for i, p in enumerate(it["g"]):
            esnum = _n(p["w"]).strip().isdigit() or p["w"][:1] == "$"
            es_clave = (i == it["ki"]) or esnum
            if self.estilo == "color":
                im = self._pal(p["w"].upper(), PALETA_COLOR[(it["idx0"] + i) % len(PALETA_COLOR)])
                if es_clave:
                    im = im.resize((int(im.width * 1.22), int(im.height * 1.22)), Image.LANCZOS)
                ims.append(im)
                continue
            if self.estilo == "neon":
                if es_clave:
                    ims.append(self._brillo(p["w"].upper(), NEON[(it["idx0"] + i) % len(NEON)]))
                else:
                    ims.append(self._pal(p["w"], (255, 255, 255)))
                continue
            if self.estilo == "ancho":
                ims.append(self._pal(p["w"].upper(), (255, 255, 255), "archivoblack", True))
                continue
            if self.estilo == "variado":
                k = it["idx0"] + i
                clave = FUENTES_VAR[zlib.crc32(f"{p['w']}|{k}".encode()) % len(FUENTES_VAR)]
                color = PALETA_VAR[(k * 2 + (1 if es_clave else 0)) % len(PALETA_VAR)]
                texto = p["w"].upper() if (k % 2 == 0 or es_clave) else p["w"]
                ims.append(self._pal(texto, color, clave, False, 1.3 if es_clave else 1.0))
                continue
            if self.estilo == "letras":
                ims.append(self._brillo(p["w"].upper(), NEON[(it["idx0"] + i) % len(NEON)]))
                continue
            color = it["col"] if es_clave else (AMARILLO if i == activa else (255, 255, 255))
            im = self._pal(p["w"].upper() if es_clave else p["w"], color)
            if es_clave:
                im = im.resize((int(im.width * 1.15), int(im.height * 1.15)), Image.LANCZOS)
            ims.append(im)
        sp = -int(self.size * 0.50) if self.estilo == "letras" else int(self.size * 0.26)
        total = sum(i.width for i in ims) + sp * (len(ims) - 1)
        if total > self.W * 0.9 and len(ims) > 1:
            mitad = (len(ims) + 1) // 2
            filas = [ims[:mitad], ims[mitad:]]
        else:
            filas = [ims]
        alto_f = max(i.height for i in ims)
        w = max(sum(i.width for i in f) + sp * (len(f) - 1) for f in filas)
        out = Image.new("RGBA", (int(w), int(alto_f * len(filas))), (0, 0, 0, 0))
        for r, f in enumerate(filas):
            x = (w - (sum(i.width for i in f) + sp * (len(f) - 1))) / 2
            for im in f:
                out.alpha_composite(im, dest=(int(x), int(r * alto_f + (alto_f - im.height) // 2)))
                x += im.width + sp
        it["var"][activa] = out
        return out

    def pintar(self, fr, t):
        for it in self.items:
            if it["t0"] - 0.02 <= t < it["t1"]:
                activa = 0
                for i, p in enumerate(it["g"]):
                    if t >= p["t0"] and self.estilo == "clasico":
                        activa = i
                im = self._imagen(it, activa)
                p = (t - it["t0"]) / (0.18 if self.estilo == "letras" else 0.13)
                if p < 1.0:
                    s = (0.55 + 0.45 * _out_back(p, 2.8)) if self.estilo == "letras" else 0.78 + 0.22 * _out_back(p, 2.2)
                    im = im.resize((max(2, int(im.width * s)), max(2, int(im.height * s))), Image.BILINEAR)
                fr.paste(im, (int(self.W / 2 - im.width / 2), int(self.y - im.height / 2)), im)
                return


class _Pegatina:
    def __init__(self, datos, cx, cy, lado, t0, t1):
        fr = datos["frames"]
        k = lado / max(fr[0].size)
        tam = (max(2, int(fr[0].width * k)), max(2, int(fr[0].height * k)))
        self.imgs = [f.resize(tam, Image.LANCZOS) for f in fr]
        self.rgb = [i.convert("RGB") for i in self.imgs]
        self.alfa = [i.getchannel("A") for i in self.imgs]
        d = datos.get("durs")
        self.durs = list(d) if d and len(d) == len(fr) else [0.08] * len(fr)
        self.ciclo = max(0.05, sum(self.durs))
        self.tam, self.cx, self.cy, self.t0, self.t1 = tam, cx, cy, t0, t1

    def pintar(self, fr, t):
        if not (self.t0 <= t <= self.t1):
            return
        u, acc, i = (t - self.t0) % self.ciclo, 0.0, 0
        for k, dd in enumerate(self.durs):
            acc += dd
            if u < acc:
                i = k
                break
        p = (t - self.t0) / 0.30
        s = 0.5 + 0.5 * _out_back(p, 2.0)
        a = _c(p * 3) * (1 - _c((t - (self.t1 - 0.25)) / 0.25))
        if a <= 0.01:
            return
        rgb, alfa = self.rgb[i], self.alfa[i]
        w, h = self.tam
        if s < 0.999 or s > 1.001:
            nw, nh = max(2, int(w * s)), max(2, int(h * s))
            rgb, alfa = rgb.resize((nw, nh), Image.BILINEAR), alfa.resize((nw, nh), Image.BILINEAR)
            w, h = nw, nh
        if a < 0.999:
            alfa = alfa.point([int(v * a) for v in range(256)])
        y = self.cy - h / 2 + 6 * math.sin((t - self.t0) * 3.0)
        fr.paste(rgb, (int(self.cx - w / 2), int(y)), alfa)


def _decodificar_clip(ruta, w, h, fps, seg, pad_negro=False):
    """Cuadros (RGB, numpy) de un clip, ya escalados a w x h."""
    if pad_negro:
        filtro = (f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease,"
                  f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black")
    else:
        filtro = f"fps={fps},scale={w}:{h}"
    r = subprocess.run([_ffmpeg(), "-v", "error", "-t", f"{seg:.2f}", "-i", str(ruta), "-an", "-vf", filtro,
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=120)
    n = len(r.stdout) // (w * h * 3)
    a = np.frombuffer(r.stdout[: n * w * h * 3], np.uint8).reshape(n, h, w, 3)
    return [a[i] for i in range(n)]


def _mini_recuadro(ruta, t0, dur, ancho, cx, cy, alto_max, fps=15):
    """Mini video en un recuadro con esquinas redondeadas y borde blanco."""
    info = info_video(ruta)
    cw, ch = max(1, info["ancho"]), max(1, info["alto"])
    w = max(2, int(ancho) // 2 * 2)
    h = max(2, int(round(w * ch / cw)) // 2 * 2)
    if h > alto_max:
        h = max(2, int(alto_max) // 2 * 2)
        w = max(2, int(round(h * cw / ch)) // 2 * 2)
    cuadros = _decodificar_clip(ruta, w, h, fps, dur)
    if not cuadros:
        return None
    b = 7
    marco = Image.new("RGBA", (w + 2 * b, h + 2 * b), (0, 0, 0, 0))
    ImageDraw.Draw(marco).rounded_rectangle((0, 0, w + 2 * b - 1, h + 2 * b - 1), 26, fill=(255, 255, 255, 255))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), 20, fill=255)
    frames = []
    for c in cuadros:
        f = marco.copy()
        f.paste(Image.fromarray(c), (b, b), mask)
        frames.append(f)
    datos = {"frames": frames, "durs": [1.0 / fps] * len(frames)}
    return _Pegatina(datos, cx, cy, max(frames[0].size), t0, t0 + min(dur, len(frames) / fps))


def _encajar(fr, w, h):
    """Un cuadro RGBA -> RGB de w x h: el cuadro entero al centro sobre su propio fondo difuminado."""
    rgb = Image.new("RGB", fr.size, (0, 0, 0))
    rgb.paste(fr, mask=fr.getchannel("A"))
    bg = ImageOps.fit(rgb, (max(2, w // 8), max(2, h // 8))).filter(ImageFilter.GaussianBlur(3))
    bg = bg.resize((w, h), Image.BILINEAR).point(lambda v: int(v * 0.6))
    fg = ImageOps.contain(rgb, (w, h), Image.LANCZOS)
    bg.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
    return bg


class _MemePantalla:
    """GIF o imagen meme a pantalla completa por un momento."""

    def __init__(self, ruta, t0, dur, W, H, max_cuadros=36):
        w, h = max(2, W // 2 // 2 * 2), max(2, H // 2 // 2 * 2)
        im = Image.open(ruta)
        cuadros, durs = [], []
        for fr in ImageSequence.Iterator(im):
            durs.append(max(0.02, (fr.info.get("duration", 80) or 80) / 1000.0))
            cuadros.append(fr.convert("RGBA"))
            if len(cuadros) >= 120:
                break
        paso = max(1, int(np.ceil(len(cuadros) / max_cuadros)))
        durs = [sum(durs[i:i + paso]) for i in range(0, len(cuadros), paso)]
        self.cuadros = [_encajar(c, w, h) for c in cuadros[::paso]]
        self.durs, self.ciclo = durs, max(0.05, sum(durs))
        self.W, self.H, self.t0, self.t1 = W, H, t0, t0 + dur

    def pintar(self, fr, t):
        if not (self.t0 <= t <= self.t1):
            return fr
        u, acc, i = (t - self.t0) % self.ciclo, 0.0, 0
        for k, dd in enumerate(self.durs):
            acc += dd
            if u < acc:
                i = k
                break
        img = self.cuadros[i].resize((self.W, self.H), Image.BILINEAR)
        a = min(_c((t - self.t0) / 0.08), _c((self.t1 - t) / 0.10))
        return img if a >= 0.99 else Image.blend(fr, img, a)


class _BRoll:
    """Escena ilustrada a pantalla completa con un acercamiento lento (efecto Ken Burns)."""

    def __init__(self, ruta, t0, dur, W, H):
        im = Image.open(ruta).convert("RGB")
        k = max(W / im.width, H / im.height)
        if k > 1.0 or k < 1.0:
            im = im.resize((max(W, int(im.width * k)), max(H, int(im.height * k))), Image.LANCZOS)
        self.im, self.W, self.H, self.t0, self.t1 = im, W, H, t0, t0 + dur

    def pintar(self, fr, t):
        if not (self.t0 <= t <= self.t1):
            return fr
        u = (t - self.t0) / max(0.1, self.t1 - self.t0)
        s = 1.0 + 0.14 * u
        cw, ch = self.W / s, self.H / s
        x0 = (self.im.width - cw) / 2
        y0 = (self.im.height - ch) / 2
        img = self.im.resize((self.W, self.H), Image.BILINEAR, box=(x0, y0, x0 + cw, y0 + ch))
        a = min(_c((t - self.t0) / 0.18), _c((self.t1 - t) / 0.18))
        return img if a >= 0.99 else Image.blend(fr, img, a)


class _MiniPantalla:
    """Mini video a pantalla completa (con barras negras si hace falta)."""

    def __init__(self, ruta, t0, dur, W, H, fps=12):
        self.W, self.H, self.t0, self.fps = W, H, t0, fps
        w, h = max(2, W // 2 // 2 * 2), max(2, H // 2 // 2 * 2)
        self.cuadros = [Image.fromarray(c) for c in _decodificar_clip(ruta, w, h, fps, dur, pad_negro=True)]
        self.t1 = t0 + min(dur, len(self.cuadros) / fps)

    def pintar(self, fr, t):
        if not self.cuadros or not (self.t0 <= t <= self.t1):
            return fr
        i = min(len(self.cuadros) - 1, int((t - self.t0) * self.fps))
        img = self.cuadros[i].resize((self.W, self.H), Image.BILINEAR)
        a = min(_c((t - self.t0) / 0.10), _c((self.t1 - t) / 0.10))
        return img if a >= 0.99 else Image.blend(fr, img, a)


class Capas:
    """Todo lo que se dibuja encima del video: zoom, subtítulos, mini videos, stickers y título."""

    def __init__(self, W, H, grupos, zooms, pegatinas, titulo, y_sub, slots, minis=(), slots_mini=(),
                 estilo_subs="color", etiquetas=(), trans=(), marca="", brolls=(), memes_full=(), notas=(),
                 mascota=None, env=None, shakes=(), efectos_vis=(), rastreo=None, vent_ojos=(), vent_sable=()):
        self.W, self.H, self.zooms = W, H, zooms
        self.shakes, self.efectos_vis = list(shakes), list(efectos_vis)
        self.rastreo, self.vent_ojos, self.vent_sable = rastreo, list(vent_ojos), list(vent_sable)
        self.memes_full = []
        for t0, dur, ruta, _tx in memes_full:
            try:
                self.memes_full.append(_MemePantalla(ruta, t0, dur, W, H))
            except Exception:  # noqa: BLE001
                continue
        self.leyendas = []
        self.notas = []
        for t0, dur, txt in notas:
            im = _texto_borde(txt, H * 0.040 if W > H else W * 0.050, (255, 255, 255), max(2, int(H * 0.003)))
            caja = Image.new("RGBA", (im.width + 50, im.height + 26), (0, 0, 0, 0))
            ImageDraw.Draw(caja).rounded_rectangle((0, 0, caja.width - 1, caja.height - 1), 22, fill=(0, 0, 0, 170))
            caja.alpha_composite(im, dest=(25, 13))
            self.notas.append((t0, t0 + dur, caja))
        for t0, dur, ruta, tx in memes_full:
            if tx:
                self.leyendas.append((t0, t0 + dur, tx, W / 2, H * 0.16))
        self._ley_cache = {}
        self.mascota, self.env = None, env
        if mascota is not None:
            k = (H * (0.28 if W > H else 0.19)) / mascota.height
            self.mascota = mascota.resize((max(2, int(mascota.width * k)), max(2, int(mascota.height * k))), Image.LANCZOS)
        self.trans = list(trans)
        self.etiquetas = []
        for t0, dur, txt in etiquetas:
            im = _texto_borde(txt, H * 0.045 if W > H else W * 0.056, (255, 255, 255), max(3, int(H * 0.004)))
            self.etiquetas.append((t0, t0 + dur, im))
        self.marca = None
        if marca:
            self.marca = _texto_borde(marca, H * 0.024 if W > H else W * 0.034, (255, 255, 255), max(2, int(H * 0.002)))
            self.marca.putalpha(self.marca.getchannel("A").point(lambda v: int(v * 0.72)))
        self.brolls = []
        for t0, dur, ruta in brolls:
            try:
                self.brolls.append(_BRoll(ruta, t0, dur, W, H))
            except Exception:  # noqa: BLE001
                continue
        self.subs = _Subtitulos(grupos, W, H, y_sub, estilo_subs) if grupos else None
        self.minis_rec, self.minis_full = [], []
        for i, (t0, dur, ruta, modo) in enumerate(minis):
            try:
                if modo == "pantalla":
                    self.minis_full.append(_MiniPantalla(ruta, t0, dur, W, H))
                else:
                    cx, cy, ancho, alto = slots_mini[i % len(slots_mini)]
                    m = _mini_recuadro(ruta, t0, dur, ancho, cx, cy, alto)
                    if m:
                        self.minis_rec.append(m)
            except Exception:  # noqa: BLE001
                continue
        self.pegs = []
        for i, ev in enumerate(pegatinas):
            t0, dur, ruta = ev[:3]
            texto_ley = ev[3] if len(ev) > 3 else ""
            try:
                datos = _datos_emoji(ruta[8:]) if ruta.startswith("builtin:") else ST.cargar_sticker(ruta, lado_max=420)
            except Exception:  # noqa: BLE001
                continue
            cx, cy, lado = slots[i % len(slots)]
            self.pegs.append(_Pegatina(datos, cx, cy, lado, t0, t0 + dur))
            if texto_ley:
                self.leyendas.append((t0, t0 + dur, texto_ley, cx, cy + lado * 0.55))
        self.titulo = None
        if titulo:
            im = _texto_borde(titulo.strip(), (H * 0.075 if W > H else W * 0.08), (255, 255, 255),
                              max(4, int(H * 0.007)))
            if im.width > W * 0.92:
                k = W * 0.92 / im.width
                im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
            self.titulo = im

    def zoom(self, t):
        for t0, dur, smax in self.zooms:
            if t0 <= t <= t0 + dur:
                u = t - t0
                a = _out_cubic(u / 0.16)
                b = 1 - _out_cubic((u - (dur - 0.30)) / 0.30)
                return 1 + (smax - 1) * a * b
        return 1.0

    def frame(self, arr, t):
        fr = Image.fromarray(arr)
        if self.rastreo is not None:
            on_o = any(a <= t <= b for a, b in self.vent_ojos)
            on_s = any(a <= t <= b for a, b in self.vent_sable)
            if on_o or on_s:
                fr = self.rastreo.pintar(fr, arr, t, on_o, on_s)
        s = self.zoom(t)
        dx = dy = 0.0
        for t0, dur, amp in self.shakes:
            ddx, ddy = FX.sacudida(t, t0, dur, self.W, amp)
            dx, dy = dx + ddx, dy + ddy
        if dx or dy:
            s = max(s, 1.05)
        if s > 1.001:
            w, h = self.W / s, self.H / s
            x0 = min(max(0.0, (self.W - w) / 2 + dx), self.W - w)
            y0 = min(max(0.0, (self.H - h) / 2 + dy), self.H - h)
            fr = fr.resize((self.W, self.H), Image.BILINEAR, box=(x0, y0, x0 + w, y0 + h))
        for ef in self.efectos_vis:
            fr = ef.pintar(fr, t)
        for b in self.brolls:
            fr = b.pintar(fr, t)
        for m in self.memes_full:
            fr = m.pintar(fr, t)
        for m in self.minis_full:
            fr = m.pintar(fr, t)
        for p in self.pegs:
            p.pintar(fr, t)
        for m in self.minis_rec:
            m.pintar(fr, t)
        if self.mascota is not None:
            e = 0.0
            if self.env is not None and len(self.env):
                e = float(self.env[min(len(self.env) - 1, int(t * 20))])
            m = self.mascota
            k = 1.0 + 0.07 * e
            m2 = m.resize((int(m.width * k), int(m.height * k)), Image.BILINEAR) if e > 0.02 else m
            x = int(self.W - m2.width - self.W * 0.025)
            y = int(self.H * 0.985 - m2.height - 8 * e)
            fr.paste(m2.convert("RGB"), (x, y), m2.getchannel("A"))
        if self.subs:
            self.subs.pintar(fr, t)
        for t0, t1, tx, cx, cy in self.leyendas:
            if t0 <= t <= t1:
                if tx not in self._ley_cache:
                    im = _texto_borde(tx, self.H * 0.066 if self.W > self.H else self.W * 0.085, (255, 214, 10),
                                      max(4, int(self.H * 0.006)))
                    if im.width > self.W * 0.92:
                        k = self.W * 0.92 / im.width
                        im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                    self._ley_cache[tx] = im
                im = self._ley_cache[tx]
                p = (t - t0) / 0.12
                if p < 1.0:
                    s_ = 0.7 + 0.3 * _out_back(p, 2.0)
                    im = im.resize((max(2, int(im.width * s_)), max(2, int(im.height * s_))), Image.BILINEAR)
                fr.paste(im.convert("RGB"), (int(cx - im.width / 2), int(cy - im.height / 2)), im.getchannel("A"))
        for t0, t1, caja in self.notas:
            if t0 <= t <= t1:
                a = min(_c((t - t0) / 0.15), _c((t1 - t) / 0.2))
                al = caja.getchannel("A").point([int(v * a) for v in range(256)])
                fr.paste(caja.convert("RGB"), (int((self.W - caja.width) / 2), int(self.H * 0.115)), al)
        for t0, t1, im in self.etiquetas:
            if t0 <= t <= t1:
                a = min(_c((t - t0) / 0.15), _c((t1 - t) / 0.2))
                al = im.getchannel("A").point([int(v * a) for v in range(256)])
                fr.paste(im.convert("RGB"), (int(self.W * 0.04), int(self.H * 0.055)), al)
        if self.marca is not None:
            fr.paste(self.marca.convert("RGB"), (int((self.W - self.marca.width) / 2),
                                                 int(self.H * 0.955 - self.marca.height)),
                     self.marca.getchannel("A"))
        if self.titulo is not None and 0.3 <= t <= 3.4:
            p = (t - 0.3) / 0.4
            a = _c(p * 2) * (1 - _c((t - 3.0) / 0.4))
            if a > 0.01:
                al = self.titulo.getchannel("A").point([int(v * a) for v in range(256)])
                y = int(self.H * 0.09 + (1 - _out_cubic(p)) * 40)
                fr.paste(self.titulo.convert("RGB"), (int((self.W - self.titulo.width) / 2), y), al)
        for t0, tipo in self.trans:
            if t0 <= t <= t0 + 0.24:
                a = 1 - (t - t0) / 0.24
                if tipo.startswith("flash"):
                    col = FX.color_de(tipo.split(":", 1)[1]) if ":" in tipo else (255, 255, 255)
                    fr = Image.blend(fr, Image.new("RGB", fr.size, col), (0.75 if col == (255, 255, 255) else 0.55) * a)
                else:
                    arr = np.array(fr)
                    dx = int(self.W * 0.025 * a) + 1
                    arr[..., 0] = np.roll(arr[..., 0], dx, axis=1)
                    arr[..., 2] = np.roll(arr[..., 2], -dx, axis=1)
                    fr = Image.fromarray(arr)
                break
        for _ex in getattr(self, "extras", ()):
            fr = _ex.pintar(fr, t) or fr
        return np.asarray(fr)


# ----------------------------------------------------------------------------
# 5) ffmpeg: video cortado en el formato pedido + audio
# ----------------------------------------------------------------------------

def _filtro_formato(sw, sh, W, H, modo):
    """Cadena de filtros que lleva el video a W x H (blur = original centrado sobre fondo difuminado)."""
    if abs(sw / sh - W / H) < 0.02:
        return f"scale={W}:{H},setsar=1"
    if modo == "recorte":
        return f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
    wb, hb = max(2, (W // 8) // 2 * 2), max(2, (H // 8) // 2 * 2)
    return (f"split[a][b];[a]scale={wb}:{hb}:force_original_aspect_ratio=increase,crop={wb}:{hb},"
            f"boxblur=3:2,eq=brightness=-0.10,scale={W}:{H}:flags=bilinear[bg];"
            f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")


def _pre_filtro(rotar, espejo):
    """Giro (90 = a la derecha, 270 = a la izquierda, 180) y espejo, antes de acomodar el formato."""
    f = {90: ["transpose=1"], 270: ["transpose=2"], 180: ["hflip", "vflip"]}.get(int(rotar or 0), [])
    if espejo:
        f.append("hflip")
    return ",".join(f)


def _grafo(segs, con_video, con_audio, filtro_v="", pre=""):
    partes, etiquetas = [], ""
    for i, sg in enumerate(segs):
        a, b = sg[0], sg[1]
        v = sg[2] if len(sg) > 2 else 1.0
        if con_video:
            pts = "setpts=PTS-STARTPTS" if abs(v - 1.0) < 1e-3 else f"setpts=(PTS-STARTPTS)/{v:.4f}"
            partes.append(f"[0:v]trim=start={a:.4f}:end={b:.4f},{pts},fps={FPS}[v{i}]")
            etiquetas += f"[v{i}]"
        if con_audio:
            d = (b - a) / v
            at = FX.cadena_atempo(v)
            partes.append(f"[0:a]atrim=start={a:.4f}:end={b:.4f},asetpts=PTS-STARTPTS,"
                          + (at + "," if at else "") +
                          f"aformat=sample_rates={SR}:channel_layouts=stereo,"
                          f"afade=t=in:d=0.012,afade=t=out:st={max(0.0, d - 0.012):.4f}:d=0.012[a{i}]")
            etiquetas += f"[a{i}]"
    n = len(segs)
    salidas = ("[vc]" if con_video else "") + ("[ac]" if con_audio else "")
    partes.append(f"{etiquetas}concat=n={n}:v={int(con_video)}:a={int(con_audio)}{salidas}")
    if con_video:
        if pre:
            partes.append(f"[vc]{pre}[vp]")
            partes.append(f"[vp]{filtro_v}[vf]")
        else:
            partes.append(f"[vc]{filtro_v}[vf]")
    return ";".join(partes)


def _audio_cortado(ruta, segs, tiene_audio, total):
    """Audio original ya cortado, como array estéreo a 44.1 kHz (ceros si el video no tiene audio)."""
    if not tiene_audio:
        return np.zeros((int(total * SR), 2), np.float32)
    cmd = [_ffmpeg(), "-v", "error", "-i", str(ruta), "-filter_complex", _grafo(segs, False, True),
           "-map", "[ac]", "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=900)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg no pudo preparar el audio: " + r.stderr.decode(errors="ignore")[-300:])
    arr = np.frombuffer(r.stdout, dtype=np.float32)
    if len(arr) < 2:
        return np.zeros((int(total * SR), 2), np.float32)
    return arr[: (len(arr) // 2) * 2].reshape(-1, 2).copy()


def _leer_exacto(f, n):
    buf = bytearray(n)
    mv, got = memoryview(buf), 0
    while got < n:
        k = f.readinto(mv[got:])
        if not k:
            return None
        got += k
    return buf


# ----------------------------------------------------------------------------
# 6) Sonido: música que baja cuando hablas + efectos
# ----------------------------------------------------------------------------

def _cargar_corto(ruta, seg=3.0):
    try:
        cmd = [_ffmpeg(), "-v", "error", "-t", str(seg), "-i", str(ruta), "-f", "f32le", "-ac", "2",
               "-ar", str(SR), "-"]
        r = subprocess.run(cmd, capture_output=True, timeout=60)
        a = np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, 2).copy()
        pico = float(np.abs(a).max()) if len(a) else 0
        return a / pico * 0.8 if pico > 0 else None
    except Exception:  # noqa: BLE001
        return None


def mezclar_audio(voz, total, grupos, efectos, sonidos_usuario, musica, avisos, clips=()):
    """voz: audio original ya cortado. efectos: [(t, nombre)]. clips: [(t0, dur, ruta)] mini videos con sonido
    (mientras suenan, tu voz baja). Devuelve el audio final (estéreo)."""
    n = int(SR * total)
    out = np.zeros((n, 2), np.float32)
    voz = voz[:n].copy()
    for t0, d, ruta in clips:
        s = _cargar_corto(ruta, d)
        if s is None:
            continue
        i0 = max(0, int(t0 * SR))
        i1 = min(n, i0 + len(s))
        if i1 > i0:
            voz[i0:i1] *= 0.35
            out[i0:i1] += s[: i1 - i0] * 0.9
    out[: min(n, len(voz))] += voz
    if musica:
        try:
            m = _leer_audio(musica)
            if len(m):
                m = np.tile(m, (int(np.ceil(n / len(m))), 1))[:n]
                env = np.full(n, float(os.getenv("LUNA_VOL_MUSICA", "0.34")), np.float32)
                for g in grupos:
                    i0, i1 = int(max(0, g[0]["t0"] - 0.15) * SR), int(min(total, g[-1]["t1"] + 0.25) * SR)
                    if i1 > i0:
                        env[i0:i1] = float(os.getenv("LUNA_VOL_MUSICA_VOZ", "0.12"))
                k = max(1, int(SR * 0.25))
                env = np.convolve(env, np.ones(k, np.float32) / k, mode="same")
                f = min(n // 2, int(SR * 1.5))
                if f > 0:
                    env[-f:] *= np.linspace(1, 0, f)
                    env[:f] *= np.linspace(0, 1, f)
                out += m * env[:, None]
                del m, env
        except Exception as e:  # noqa: BLE001
            avisos.append(f"No pude poner la música ({e.__class__.__name__}).")
    cache = {}
    for t, nombre in efectos:
        if nombre.startswith("user:"):
            ruta = nombre[5:]
            if ruta not in cache:
                cache[ruta] = _cargar_corto(ruta)
            s = cache[ruta]
            g = 0.9
        elif nombre in SFX._SONIDOS:
            if nombre not in cache:
                fn, gg = SFX._SONIDOS[nombre]
                mono = fn() * gg
                cache[nombre] = np.stack([mono, mono], axis=1).astype(np.float32)
            s, g = cache[nombre], 0.5
        else:
            continue
        if s is None:
            continue
        i0 = max(0, int(t * SR))
        i1 = min(n, i0 + len(s))
        if i1 > i0:
            out[i0:i1] += s[: i1 - i0] * g
    pico = float(np.abs(out).max())
    if pico > 0.98:
        out *= 0.98 / pico
    return out


# ----------------------------------------------------------------------------
# 7) Principal
# ----------------------------------------------------------------------------

def _dims(formato, sw, sh):
    if formato == "vertical":
        return 1080, 1920
    return (1920, 1080) if sh >= 1000 or sw >= 1900 else (1280, 720)


def _layout(formato, W, H, sw, sh, modo):
    """(posición y de los subtítulos, lugares para stickers [(cx, cy, lado)], lugares para mini videos)."""
    if formato == "vertical":
        if sw >= sh and modo != "recorte":
            alto_fg = W * sh / sw
            fg_fin = (H + alto_fg) / 2
            y = min(H * 0.88, fg_fin + (H - fg_fin) * 0.42)
            top = (H - alto_fg) / 2
            slots = [(W * 0.76, top * 0.52, W * 0.30), (W * 0.24, top * 0.52, W * 0.30)]
            minis = [(W * 0.5, top * 0.55, min(W * 0.62, top * 0.9 * 16 / 9), top * 0.9)]
        else:
            y = H * 0.70
            slots = [(W * 0.78, H * 0.20, W * 0.30), (W * 0.22, H * 0.20, W * 0.30)]
            minis = [(W * 0.5, H * 0.27, W * 0.50, H * 0.30), (W * 0.5, H * 0.27, W * 0.50, H * 0.30)]
        return y, slots, minis
    return H * 0.80, [(W * 0.86, H * 0.25, H * 0.26), (W * 0.14, H * 0.25, H * 0.26)], \
        [(W * 0.76, H * 0.29, W * 0.30, H * 0.42), (W * 0.24, H * 0.29, W * 0.30, H * 0.42)]


def editar(ruta, formatos=("horizontal", "vertical"), subtitulos=True, ritmo=None, zoom=None,
           stickers=True, stickers_web=True, sonidos=True, musica=None, titulo="", vertical_modo="blur", palabras=None,
           salida=None, progreso=None, semilla=None, minivideos=True, estilo_subs=None, solo_plan=False,
           rotar=0, espejo=False, estilo="auto", transiciones=None, filtro=None, emojis=None, etiquetas=None,
           broll=None, marca="", llm_json=None, generar_imagen=None, memes=None, mascota=None, vision=None, llm_vision=None,
           golpes=None, slowmo=None, efectos=None, ojos=None, sable=None, rastreador=None, nivel_accion="media",
           posicion_subs=None, idioma=None, max_duracion=None, interactivo=False, stickers_extra=None, capas_extra=None):
    """
    Edita un video tuyo. Si `interactivo=True` y `estilo` está en "auto" (sin `solo_plan` ni `max_duracion`),
    genera previews de ~30s y devuelve preguntas en vez de renderizar el video completo de golpe.
    """
    def avisar(m):
        if progreso:
            try:
                progreso(m)
            except Exception:  # noqa: BLE001
                pass

    ruta = str(ruta)
    if not os.path.exists(ruta):
        raise FileNotFoundError(f"No encuentro el video: {ruta}")
    info = info_video(ruta)
    sw, sh, dur = info["ancho"], info["alto"], info["duracion"]
    if not sw or not dur:
        raise RuntimeError("No pude leer ese video (¿está dañado o es un formato raro?).")

    if interactivo and (not estilo or estilo == "auto") and not solo_plan and max_duracion is None:
        return flujo_interactivo_ia(
            ruta,
            modo="preguntar",
            formatos=formatos,
            salida=salida,
            progreso=progreso,
        )

    avisos = []
    if max_duracion is not None and dur > float(max_duracion):
        dur = float(max_duracion)
        avisos.append(f"Video limitado a {dur:.0f} s para evitar fallos por longitud.")
    semilla = random.randrange(10 ** 6) if semilla is None else semilla

    if palabras is None and subtitulos and info["audio"]:
        try:
            palabras = transcribir(ruta, avisar, idioma)
        except Exception as e:  # noqa: BLE001
            avisos.append(f"Sin subtítulos: {e}")
            palabras = []
    palabras = [p for p in (palabras or []) if float(p.get("t0", 0.0)) < dur]
    if subtitulos and not palabras and not any("Sin subtítulos" in a for a in avisos):
        avisos.append("Sin subtítulos: no se escuchó voz en el video.")

    deteccion = detectar_tipo_video(ruta, palabras=palabras)
    estilo_efectivo = deteccion["estilo_sugerido"] if (not estilo or estilo == "auto") else estilo
    cfg = ESTILOS.get(estilo_efectivo, {})

    def _v(nombre, valor, defecto):
        return valor if valor is not None else cfg.get(nombre, defecto)

    ritmo_def = deteccion["ritmo_sugerido"] if (not estilo or estilo == "auto") else "ninguno"
    ritmo, zoom = _v("ritmo", ritmo, ritmo_def), _v("zoom", zoom, "suave")
    estilo_subs, transiciones = _v("estilo_subs", estilo_subs, "color"), _v("transiciones", transiciones, "ninguna")
    filtro, emojis = _v("filtro", filtro, None), _v("emojis", emojis, True)
    etiquetas, broll = _v("etiquetas", etiquetas, False), _v("broll", broll, False)
    memes = _v("memes", memes, "ninguna")
    posicion_subs = _v("posicion_subs", posicion_subs, "abajo")
    vision, golpes = _v("vision", vision, False), _v("golpes", golpes, False)
    slowmo, efectos = _v("slowmo", slowmo, False), _v("efectos", efectos, False)
    if int(rotar or 0) in (90, 270):
        sw, sh = sh, sw
    pre = ",".join(x for x in (_pre_filtro(rotar, espejo), FILTROS.get(filtro or "", "")) if x)

    quiere_accion = bool(vision or golpes or slowmo or efectos or ojos or sable)
    vistas, acciones = [], []
    if vision:
        if llm_vision is None:
            avisos.append("Sin «vista» de IA: necesito tu GROQ_API_KEY para que la IA mire el video.")
        else:
            try:
                vistas = FX.ver_video(ruta, dur, llm_vision, _ffmpeg(), avisar, CACHE)
            except Exception as e:  # noqa: BLE001
                avisos.append(f"No pude mirar el video con la IA ({e.__class__.__name__}).")
            if not vistas and not any("No pude mirar" in a for a in avisos):
                avisos.append("La IA no pudo describir el video (revisa los límites del plan gratis de Groq).")
    if quiere_accion and llm_json is not None and (vistas or len(palabras) >= 6):
        cache_a = CACHE / ("accion_plan_" + hashlib.sha1(
            f"{os.path.abspath(ruta)}|{os.stat(ruta).st_mtime_ns}|{semilla}|{nivel_accion}|{len(vistas)}".encode())
            .hexdigest()[:14] + ".json")
        if cache_a.exists():
            acciones = json.loads(cache_a.read_text(encoding="utf-8"))
        else:
            avisar("La IA está decidiendo los efectos…")
            acciones = FX.planear_accion(vistas, _lineas_tiempo(palabras), dur, llm_json, nivel_accion)
            CACHE.mkdir(parents=True, exist_ok=True)
            cache_a.write_text(json.dumps(acciones, ensure_ascii=False), encoding="utf-8")
        permitido = {"golpe": golpes, "slowmo": slowmo, "efecto": efectos, "ojos": bool(ojos), "sable": bool(sable),
                     "nota": True}
        acciones = [e for e in acciones if permitido.get(e["tipo"])]

    avisar("Buscando silencios para cortar…")
    if ritmo == "ninguno" or not info["audio"]:
        segs = [(0.0, dur)]
    else:
        segs = calcular_segmentos(ruta, dur, ritmo, palabras, info["fps"] or 30.0)
    tramos = [(e["t"], e["t"] + e["dur"], e["vel"]) for e in acciones if e["tipo"] == "slowmo"]
    if tramos:
        con_vel = FX.aplicar_velocidades(segs, tramos, info["fps"] or 30.0)
        if len(con_vel) <= 110:
            segs = con_vel
        else:
            avisos.append("Hay demasiados cortes para meter cámara lenta; la dejé sin ella.")
    linea = Linea(segs)
    total = linea.total
    pal = [{"w": p["w"], "t0": linea.a_salida(p["t0"]), "t1": linea.a_salida(p["t1"])} for p in palabras]
    grupos = armar_grupos(pal, 2 if estilo_subs == "letras" else 3) if subtitulos else []

    avisar("Preparando el audio…")
    voz = _audio_cortado(ruta, segs, info["audio"], total)
    zooms = planear_zooms(pal, total, zoom) if len(pal) >= 6 else planear_zooms_audio(voz, total, zoom)
    if subtitulos and 0 < len(palabras) < 6:
        avisos.append("Casi no se escucha voz, así que no hay mucho que subtitular; los zooms los pongo en los "
                      "golpes de sonido.")
        grupos = []
    acc_out = []
    for e in acciones:
        t0 = linea.a_salida(e["t"])
        d = e["dur"] / e["vel"] if e["tipo"] == "slowmo" else e["dur"]
        acc_out.append(dict(e, t0=t0, dur=max(0.3, min(d, total - t0 - 0.1))))
    if golpes and not any(e["tipo"] == "golpe" for e in acc_out):
        cols, efs = ["rojo", "azul", "dorado"], ["impacto", "rayos", "destello"]
        for i, (tg, _fuerza) in enumerate(FX.detectar_golpes(voz, SR, total)[: max(1, int(total / 2.5))]):
            acc_out.append({"tipo": "golpe", "t0": tg, "dur": 0.7, "color": cols[i % 3], "efecto": efs[i % 3],
                            "sfx": "", "texto": "", "vel": 1.0})
    acc_out.sort(key=lambda e: e["t0"])
    shakes, trans_acc, efectos_plan, vent_ojos, vent_sable, notas_acc = [], [], [], [], [], []
    for e in acc_out:
        col = e["color"]
        if e["tipo"] == "golpe":
            shakes.append((e["t0"], 0.45, 1.0))
            trans_acc.append((e["t0"], "flash:" + col))
            zooms = list(zooms) + [(e["t0"], 0.6, 1.14)]
            efectos_plan.append((e["t0"], 0.7, e["efecto"], col))
        elif e["tipo"] == "efecto":
            efectos_plan.append((e["t0"], max(0.8, e["dur"]), e["efecto"], col))
        elif e["tipo"] == "ojos":
            vent_ojos.append((e["t0"], e["t0"] + e["dur"]))
        elif e["tipo"] == "sable":
            vent_sable.append((e["t0"], e["t0"] + e["dur"]))
        elif e["tipo"] == "nota" and e["texto"]:
            notas_acc.append((e["t0"], e["dur"], e["texto"]))
    if ojos and not vent_ojos:
        vent_ojos = [(0.0, total)]
    if sable and not vent_sable:
        vent_sable = [(0.0, total)]
    zooms = sorted(zooms)
    pool = _pool_pegatinas(bool(stickers))
    pool += [(r, set(_n(Path(r).stem).split()), "gifs") for r in (stickers_extra or []) if os.path.exists(str(r))]
    if stickers == "tendencia":
        try:
            nuevos = ST.buscar("", 5, tendencia=True, solo_stickers=True)
            pool += [(r, set(_n(Path(r).stem).split()), "gifs") for r in nuevos]
        except Exception as e:  # noqa: BLE001
            avisos.append(f"No pude traer stickers en tendencia ({e.__class__.__name__}).")
    pegatinas = planear_pegatinas(pal, total, pool, semilla=semilla)
    if stickers and stickers_web and ST.hay_clave() and not solo_plan:      # memes de reacción «tipo así»
        try:
            avisar("Buscando memes de reacción para lo que se dice…")
            web = pegatinas_web(pal, total, [p[0] for p in pegatinas], semilla, pocos_locales=len(pool) < 6)
            pegatinas = sorted(pegatinas + web)
        except Exception as e:  # noqa: BLE001
            avisos.append(f"No pude buscar memes de reacción en internet ({e.__class__.__name__}).")
    minis = planear_minivideos(pal, total, _pool_minivideos(bool(minivideos)), semilla=semilla)
    emo = planear_emojis(pal, total) if emojis and pal else []
    emo = [e for e in emo if not any(abs(e[0] - p[0]) < 1.6 for p in pegatinas)]
    pegatinas = sorted(pegatinas + emo)
    plan_broll = []
    if broll:
        if llm_json is None:
            avisos.append("Sin escenas ilustradas: necesito tu GROQ_API_KEY para que la IA elija los momentos.")
        elif len(pal) < 12:
            avisos.append("Sin escenas ilustradas: hay muy poca voz para saber qué ilustrar.")
        else:
            cache_plan = CACHE / ("broll_plan_" + hashlib.sha1(
                f"{os.path.abspath(ruta)}|{os.stat(ruta).st_mtime_ns}|{total:.1f}|{semilla}".encode()).hexdigest()[:14]
                + ".json")
            if cache_plan.exists():
                plan_broll = [tuple(x) for x in json.loads(cache_plan.read_text(encoding="utf-8"))]
            else:
                avisar("Pensando qué escenas ilustrar…")
                plan_broll = planear_broll(pal, total, llm_json)
                CACHE.mkdir(parents=True, exist_ok=True)
                cache_plan.write_text(json.dumps(plan_broll, ensure_ascii=False), encoding="utf-8")
    ventanas = [(b[0] - 0.3, b[0] + b[1] + 0.3) for b in plan_broll]
    pegatinas = [p for p in pegatinas if not any(a <= p[0] <= b for a, b in ventanas)]
    minis = [m for m in minis if not any(a <= m[0] <= b for a, b in ventanas)]
    memes_res, memes_full, notas, sfx_por_t = [], [], [], {}
    if memes and memes != "ninguna":
        if llm_json is None:
            avisos.append("Sin memes con IA: necesito tu GROQ_API_KEY para que la IA elija dónde poner reacciones.")
        elif len(pal) < 8:
            avisos.append("Sin memes con IA: hay muy poca voz para saber dónde poner reacciones.")
        else:
            cache_m = CACHE / ("memes_plan_" + hashlib.sha1(
                f"{os.path.abspath(ruta)}|{os.stat(ruta).st_mtime_ns}|{total:.1f}|{semilla}|{memes}".encode())
                .hexdigest()[:14] + ".json")
            if cache_m.exists():
                items = json.loads(cache_m.read_text(encoding="utf-8"))
            else:
                avisar("La IA está eligiendo dónde poner las reacciones…")
                items = planear_memes(pal, total, llm_json, memes)
                CACHE.mkdir(parents=True, exist_ok=True)
                cache_m.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            if not solo_plan:
                avisar("Buscando los GIFs y memes…")
            memes_res = resolver_memes(items, _pool_pegatinas(True), descargar=not solo_plan)
            memes_res = [m for m in memes_res if not any(mm[0] - 0.5 <= m[0] <= mm[0] + mm[1] + 0.5 for mm in minis)
                         and not any(a <= m[0] <= b for a, b in ventanas)]
            if memes_res:
                pegatinas, emo = [], []
            for t0, dur_m, rr, pant, texto, sfx_m, tipo in memes_res:
                if sfx_m:
                    sfx_por_t[t0] = sfx_m
                if tipo == "nota" or not rr:
                    if texto:
                        notas.append((t0, dur_m, texto))
                elif pant and not rr.startswith(("builtin:", "giphy:")):
                    memes_full.append((t0, dur_m, rr, texto))
                else:
                    pegatinas.append((t0, dur_m, rr, texto))
            pegatinas.sort(key=lambda e: e[0])
            if len(memes_res) == 0 and items:
                avisos.append("La IA propuso reacciones pero no encontré GIFs (pon algunos en tu carpeta gifs o agrega "
                              "GIPHY_API_KEY en el .env).")
    etiq = []
    if etiquetas:
        for i in range(1, len(segs)):
            if segs[i][0] - segs[i - 1][1] >= 2.0:
                etiq.append((linea.acum[i] + 0.05, 1.8, "mas adelante…"))
        etiq = etiq[:12]
    trans, ultimo_t = [], -9.0
    if transiciones in ("flash", "glitch"):
        tiempos = [linea.acum[i] for i in range(1, len(segs))] + [z[0] for z in zooms[1::2]]
        for tt in sorted(tiempos):
            if tt - ultimo_t >= 1.2 and 0.5 < tt < total - 0.5:
                trans.append((tt, transiciones))
                ultimo_t = tt
        trans = trans[:40]
    trans = sorted(trans + trans_acc)
    notas = notas + notas_acc
    pegatinas = [p for p in pegatinas if not any(m[0] - 0.4 <= p[0] <= m[0] + m[1] + 0.4 for m in minis)]
    if minivideos and not minis and not BIB.listar("minivideos"):
        avisos.append(f"Sin mini videos: tu carpeta minivideos/ está vacía ({BIB.CARPETA_MINIVIDEOS}).")
    if stickers and not pool:
        avisos.append(f"Sin stickers: tu carpeta gifs/ está vacía ({BIB.CARPETA_GIFS}).")
    if solo_plan:
        def mm(t):
            return f"{int(t // 60)}:{int(t % 60):02d}"
        plan = [f"{mm(0)}  Video de {mm(total)}" + (f" (quito {dur - total:.0f} s de silencios)" if dur - total >= 1 else
                                                    " (sin cortes: respeto tu video tal cual)")]
        plan.append(f"{mm(0)}  Tipo detectado: {deteccion['tipo']} -> estilo base {estilo_efectivo}")
        if grupos:
            plan.append(f"{mm(grupos[0][0]['t0'])}  Subtítulos {({'color': 'de colores', 'neon': 'con brillo'}).get(estilo_subs, 'clásicos')} "
                        f"({len(palabras)} palabras)")
        if pre:
            plan.append(f"{mm(0)}  Giro/espejo/filtro de color del video" + (f" ({filtro})" if filtro else ""))
        if trans:
            plan.append(f"{mm(trans[0][0])}  {len(trans)} transiciones tipo {transiciones} (en los cortes y zooms)")
        if marca:
            plan.append(f"{mm(0)}  Marca de agua {marca}")
        eventos = [(z[0], "Zoom de énfasis") for z in zooms]
        def _nom(r):
            return ("Emoji: " + r[8:]) if r.startswith("builtin:") else (
                "Reacción (busco en Giphy: " + r[6:] + ")") if r.startswith("giphy:") else f"Sticker: {Path(r).name}"
        eventos += [(p[0], _nom(p[2]) + (f" con la leyenda «{p[3]}»" if len(p) > 3 and p[3] else "")) for p in pegatinas]
        eventos += [(m[0], f"Meme a pantalla completa: {Path(m[2]).name}" + (f" con la leyenda «{m[3]}»" if m[3] else ""))
                    for m in memes_full]
        eventos += [(n[0], f"Nota arriba: «{n[2]}»") for n in notas]
        eventos += [(b[0], "Escena ilustrada: " + b[2][:70]) for b in plan_broll]
        for e in acc_out:
            if e["tipo"] == "golpe":
                eventos.append((e["t0"], f"Golpe: zoom + sacudida + destello {e['color']} + sonido"))
            elif e["tipo"] == "slowmo":
                eventos.append((e["t0"], f"Cámara lenta (x{e['vel']:.1f}) por {e['dur']:.1f} s"))
            elif e["tipo"] == "efecto":
                eventos.append((e["t0"], f"Efecto de luz: {e['efecto']} {e['color']}"))
            elif e["tipo"] == "ojos":
                eventos.append((e["t0"], f"Ojos brillantes {e['color']} (siguen la cara)"))
            elif e["tipo"] == "sable":
                eventos.append((e["t0"], f"Sable láser {e['color']} (sigue la mano)"))
        if ojos and not any(e["tipo"] == "ojos" for e in acc_out):
            eventos.append((0.0, "Ojos brillantes en todo el video (siguen la cara)"))
        if sable and not any(e["tipo"] == "sable" for e in acc_out):
            eventos.append((0.0, "Sable láser en todo el video (sigue la mano)"))
        if vistas:
            eventos.append((0.0, f"La IA miró el video ({len(vistas)} momentos) para decidir los efectos"))
        eventos += [(e[0], f"Etiqueta «{e[2]}»") for e in etiq]
        eventos += [(m[0], f"Mini video{' a pantalla completa' if m[3] == 'pantalla' else ''}: {Path(m[1 + 1]).name}")
                    for m in minis]
        plan += [f"{mm(t)}  {txt}" for t, txt in sorted(eventos)]
        if titulo:
            plan.append(f"{mm(0.3)}  Título: {titulo}")
        return {"plan": plan, "archivos": {}, "avisos": avisos, "duracion": total, "recortado": max(0.0, dur - total),
                "palabras": len(palabras), "stickers": len(pegatinas), "zooms": len(zooms), "minivideos": len(minis),
                "semilla": semilla, "brolls": len(plan_broll), "transiciones": len(trans), "memes": len(memes_res),
                "acciones": len(acc_out), "vistas": len(vistas), "tipo_video": deteccion["tipo"],
                "estilo": estilo_efectivo}

    brolls_ok = []
    if plan_broll:
        brolls_ok = generar_broll(plan_broll, avisar, generar_imagen, semilla)
        if len(brolls_ok) < len(plan_broll):
            avisos.append("No pude dibujar algunas escenas ilustradas (internet o el límite gratis); salieron sin ellas.")
    rnd = random.Random(semilla)
    mis_sonidos = BIB.listar("sonidos") if sonidos else []
    efectos = []
    if sonidos:
        for ev in pegatinas:
            t0, dur_p, rp = ev[:3]
            efectos.append((t0, "pop"))
            nombre = _n(Path(rp).stem).split()
            if sfx_por_t.get(t0):
                nombre += _n(sfx_por_t[t0]).split()
            elegido = next((s for s in mis_sonidos if set(_n(Path(s).stem).split()) & set(nombre)), None)
            if not elegido and mis_sonidos and rnd.random() < 0.5:
                elegido = rnd.choice(mis_sonidos)
            if elegido:
                efectos.append((t0 + 0.02, "user:" + elegido))
        for t0, _, esc in zooms:
            if esc >= 1.12:
                efectos.append((max(0.0, t0 - 0.05), "whoosh"))
        for tt, _ in trans:
            efectos.append((max(0.0, tt - 0.03), "whoosh"))
        for e in acc_out:
            kw = _n(e.get("sfx", "")).split()
            elegido = next((x for x in mis_sonidos if set(_n(Path(x).stem).split()) & set(kw)), None) if kw else None
            if e["tipo"] == "golpe":
                efectos.append((e["t0"], ("user:" + elegido) if elegido else "impacto"))
            elif e["tipo"] == "slowmo":
                efectos.append((max(0.0, e["t0"] - 0.05), "whoosh"))
            elif e["tipo"] == "efecto":
                efectos.append((e["t0"], ("user:" + elegido) if elegido else "brillo"))
        for t0, _d, rm, _tx in memes_full:
            kw = _n(sfx_por_t.get(t0, "")).split() + _n(Path(rm).stem).split()
            elegido = next((x for x in mis_sonidos if set(_n(Path(x).stem).split()) & set(kw)), None)
            efectos.append((t0, ("user:" + elegido) if elegido else "impacto"))
        for t0, _, _r in brolls_ok:
            efectos.append((max(0.0, t0 - 0.05), "whoosh"))
        if titulo:
            efectos.append((0.3, "impacto"))
    ruta_musica = None
    if musica:
        if musica == "auto":
            try:
                from tools import musica as MU
                locales = MU.listar_local()
                ruta_musica = rnd.choice(locales)["ruta"] if locales else None
            except Exception:  # noqa: BLE001
                ruta_musica = None
            if not ruta_musica:
                avisos.append("Sin música: tu carpeta musica/ está vacía.")
        elif os.path.exists(str(musica)):
            ruta_musica = str(musica)
    masc_img, env = None, None
    if mascota:
        ruta_m = str(BIB.RAIZ / "mascota.png") if mascota is True or str(mascota).lower() in ("auto", "true") else str(mascota)
        if os.path.exists(ruta_m):
            masc_img = Image.open(ruta_m).convert("RGBA")
            mono = voz.mean(axis=1) if voz.ndim > 1 else voz
            paso = SR // 20
            nn = len(mono) // paso
            if nn > 4:
                rr_ = np.sqrt((mono[: nn * paso].reshape(nn, paso) ** 2).mean(axis=1) + 1e-12)
                e_ = np.clip(rr_ / (np.percentile(rr_, 90) + 1e-6), 0, 1)
                env = np.convolve(e_, np.ones(3) / 3, mode="same")
        else:
            avisos.append(f"Sin mascota: no encuentro {ruta_m} (un PNG con fondo transparente).")
    audio = mezclar_audio(voz, total, grupos, efectos, mis_sonidos, ruta_musica, avisos,
                          clips=[(m[0], m[1], m[2]) for m in minis] if sonidos else ())
    del voz
    tmp_wav = os.path.join(tempfile.gettempdir(), f"edit_audio_{os.getpid()}.wav")
    _escribir_wav(tmp_wav, audio)
    del audio

    rastreo = None
    if ojos or sable:
        rastreo = rastreador or FX.Rastreador(
            ojos=FX.color_de("azul" if ojos is True else ojos) if ojos else None,
            sable=FX.color_de("rojo" if sable is True else sable) if sable else None,
            carpeta_modelos=str(BIB.RAIZ / "modelos"))
        if not rastreo.ok:
            avisos.append(rastreo.motivo)
            rastreo = None

    os.makedirs(salida or SALIDA, exist_ok=True)
    base = re.sub(r"[^A-Za-z0-9_\-]+", "_", Path(ruta).stem)[:40]
    archivos = {}
    for fmt in formatos:
        W, H = _dims(fmt, sw, sh)
        y_sub, slots, slots_mini = _layout(fmt, W, H, sw, sh, vertical_modo)
        if posicion_subs == "centro":
            y_sub = H * 0.5
        elif posicion_subs == "arriba":
            y_sub = H * 0.22
        avisar(f"Preparando los mini videos y stickers ({fmt})…")
        evs = []
        for t0_, d_, nombre_, col_ in efectos_plan:
            frames_clip = None
            if nombre_ not in FX.EFECTOS_PROC:
                clip = next((r for r in BIB.listar("efectos")
                             if _coincide(nombre_, set(_n(Path(r).stem).split()))), None)
                if clip:
                    try:
                        frames_clip = [Image.fromarray(c) for c in _decodificar_clip(
                            clip, max(2, W // 2 // 2 * 2), max(2, H // 2 // 2 * 2), 15, d_)] or None
                    except Exception:  # noqa: BLE001
                        frames_clip = None
            evs.append(FX.EfectoVisual(t0_, d_, nombre_ if nombre_ in FX.EFECTOS_PROC else "brillo",
                                       FX.color_de(col_), W, H, frames_clip))
        capas = Capas(W, H, grupos, zooms, pegatinas, titulo, y_sub, slots, minis, slots_mini, estilo_subs,
                      etiquetas=etiq, trans=trans, marca=marca, brolls=brolls_ok, memes_full=memes_full,
                      notas=notas, mascota=masc_img, env=env, shakes=shakes, efectos_vis=evs, rastreo=rastreo,
                      vent_ojos=vent_ojos, vent_sable=vent_sable)
        capas.extras = []
        for _x in (capas_extra or []):
            _r = _x(linea, total) if callable(_x) else _x
            capas.extras += list(_r) if isinstance(_r, (list, tuple)) else [_r]
        destino = os.path.join(salida or SALIDA, f"edit_{base}_{'v' if fmt == 'vertical' else 'h'}.mp4")
        grafo = _grafo(segs, True, False, _filtro_formato(sw, sh, W, H, vertical_modo), pre)
        dec_err = tempfile.TemporaryFile()
        enc_err = tempfile.TemporaryFile()
        dec = subprocess.Popen([_ffmpeg(), "-v", "error", "-i", ruta, "-filter_complex", grafo, "-map", "[vf]",
                                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                               stdout=subprocess.PIPE, stderr=dec_err)
        enc = subprocess.Popen([_ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", tmp_wav,
                                "-c:v", "libx264", "-preset", "veryfast" if total <= 120 else "superfast", "-crf", "20",
                                "-pix_fmt", "yuv420p", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k",
                                "-shortest", "-movflags", "+faststart", destino],
                               stdin=subprocess.PIPE, stderr=enc_err)
        n, esperados, tam = 0, max(1, int(round(total * FPS))), W * H * 3
        etiqueta = "horizontal" if fmt == "horizontal" else "vertical"
        pipe_rota = False
        try:
            while True:
                buf = _leer_exacto(dec.stdout, tam)
                if buf is None:
                    break
                arr = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
                out_bytes = capas.frame(arr, n / FPS).tobytes()
                if enc.stdin is not None:
                    enc.stdin.write(out_bytes)
                n += 1
                if n % 60 == 0:
                    avisar(f"Editando ({etiqueta})… {min(99, int(100 * n / esperados))}%")
        except BrokenPipeError:
            pipe_rota = True
        finally:
            if enc.stdin is not None:
                try:
                    enc.stdin.close()
                except Exception:  # noqa: BLE001
                    pass
            if dec.stdout is not None:
                try:
                    dec.stdout.close()
                except Exception:  # noqa: BLE001
                    pass
            dec.wait(timeout=120)
            enc.wait(timeout=900)
            del capas

        if enc.returncode != 0 or n == 0:
            enc_err.seek(0)
            dec_err.seek(0)
            det_enc = enc_err.read().decode(errors="ignore")[-300:]
            det_dec = dec_err.read().decode(errors="ignore")[-300:]
            detalle = det_enc or det_dec or ("tubería cerrada al escribir" if pipe_rota else "sin cuadros procesados")
            dec_err.close()
            enc_err.close()
            raise RuntimeError(f"ffmpeg falló al armar el video ({etiqueta}, {n}/{esperados} cuadros): {detalle}")
        dec_err.close()
        enc_err.close()
        archivos[fmt] = destino
    try:
        os.remove(tmp_wav)
    except OSError:
        pass
    return {"archivos": archivos, "avisos": avisos, "duracion": total, "recortado": max(0.0, dur - total),
            "palabras": len(palabras), "stickers": len(pegatinas), "zooms": len(zooms), "minivideos": len(minis),
            "semilla": semilla, "brolls": len(brolls_ok), "transiciones": len(trans), "estilo": estilo_efectivo,
            "tipo_video": deteccion["tipo"], "memes": len(memes_res), "acciones": len(acc_out), "vistas": len(vistas)}


# ----------------------------------------------------------------------------
# 7b) Preview de ~30s con distintos estilos + flujo asistido o directo con IA
# ----------------------------------------------------------------------------

def mejor_ventana_preview(ruta, duracion_preview=30.0, palabras=None):
    """
    Elige el tramo inicial (en segundos) de `duracion_preview` segundos con mayor actividad de voz
    o energía de audio para que el preview muestre acción/habla real y no un silencio inicial.
    Si el video es corto o no tiene audio útil, devuelve 0.0.
    """
    info = info_video(ruta)
    dur_total = float(info.get("duracion") or 0.0)
    ventana = float(duracion_preview)
    if dur_total <= ventana + 1.0 or not info.get("audio"):
        return 0.0

    a = _audio_mono(ruta, sr=16000)
    if len(a) < 16000:
        return 0.0

    paso_s = 1.0
    muestras_paso = int(16000 * paso_s)
    n_pasos = len(a) // muestras_paso
    if n_pasos < int(ventana):
        return 0.0

    rms = np.sqrt((a[: n_pasos * muestras_paso].reshape(n_pasos, muestras_paso) ** 2).mean(axis=1) + 1e-12)
    tam_win = max(1, int(round(ventana / paso_s)))
    puntaje = np.convolve(rms, np.ones(tam_win, dtype=np.float64) / tam_win, mode="valid")

    if palabras:
        bono = np.zeros_like(puntaje)
        for i in range(len(puntaje)):
            t_ini = i * paso_s
            t_fin = t_ini + ventana
            c = sum(1 for p in palabras if t_ini <= float(p.get("t0", 0.0)) <= t_fin)
            bono[i] = c * 0.002
        puntaje = puntaje + bono

    mejor_idx = int(np.argmax(puntaje))
    inicio = float(mejor_idx * paso_s)
    return max(0.0, min(inicio, dur_total - ventana))


def _extraer_tramo_preview(ruta, inicio, duracion, destino_tmp):
    """Recorta un tramo sin reencodificar (con respaldo de re-encode rápido) para generar previews."""
    cmd = [
        _ffmpeg(), "-v", "error", "-y",
        "-ss", f"{max(0.0, inicio):.3f}",
        "-t", f"{max(1.0, duracion):.3f}",
        "-i", str(ruta),
        "-c", "copy",
        "-avoid_negative_ts", "make_zero",
        str(destino_tmp),
    ]
    r = subprocess.run(cmd, capture_output=True, timeout=120)
    if r.returncode != 0 or not os.path.exists(destino_tmp) or os.path.getsize(destino_tmp) == 0:
        cmd_re = [
            _ffmpeg(), "-v", "error", "-y",
            "-ss", f"{max(0.0, inicio):.3f}",
            "-t", f"{max(1.0, duracion):.3f}",
            "-i", str(ruta),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
            "-c:a", "aac", "-b:a", "128k",
            str(destino_tmp),
        ]
        subprocess.run(cmd_re, check=True, timeout=180)
    return str(destino_tmp)


def generar_preview_estilos(ruta, estilos=("tiktok", "gameplay", "accion", "memes"), formato="vertical",
                            duracion_preview=30.0, salida=None, progreso=None):
    """
    Genera un clip de muestra (por defecto ~30s) por cada estilo solicitado para comparar visualmente.
    Selecciona automáticamente la ventana de 30s con más actividad en lugar de empezar siempre en 0s.
    Devuelve {"previews": {estilo: ruta_mp4}, "deteccion": {...}, "ventana_preview": {"inicio": s, "duracion": s}}.
    """
    ruta = str(ruta)
    info = info_video(ruta)
    dur_total = float(info.get("duracion") or duracion_preview)
    dur_base = min(float(duracion_preview), dur_total)
    palabras = None
    if info.get("audio") and os.getenv("GROQ_API_KEY"):
        try:
            palabras = transcribir(ruta, progreso)
        except Exception:  # noqa: BLE001
            palabras = None

    deteccion = detectar_tipo_video(ruta, palabras=palabras)
    inicio_win = mejor_ventana_preview(ruta, duracion_preview=dur_base, palabras=palabras)

    carpeta = Path(salida or SALIDA) / "previews"
    carpeta.mkdir(parents=True, exist_ok=True)

    ruta_fuente_preview = ruta
    clip_muestra_tmp = None
    if inicio_win > 0.25 or dur_total > dur_base + 1.0:
        clip_muestra_tmp = carpeta / f"_muestra_{os.getpid()}_{int(inicio_win)}s.mp4"
        try:
            ruta_fuente_preview = _extraer_tramo_preview(ruta, inicio_win, dur_base, clip_muestra_tmp)
            palabras = None
        except Exception:  # noqa: BLE001
            ruta_fuente_preview = ruta
            clip_muestra_tmp = None

    previews = {}
    try:
        for st_nombre in estilos:
            if st_nombre not in ESTILOS:
                continue
            if progreso:
                progreso(f"Generando preview de {dur_base:.0f}s (desde {inicio_win:.0f}s) con estilo '{st_nombre}'…")
            res = editar(
                ruta_fuente_preview,
                formatos=(formato,),
                estilo=st_nombre,
                palabras=palabras,
                salida=str(carpeta),
                progreso=progreso,
                max_duracion=dur_base,
                interactivo=False,
            )
            archivo = res.get("archivos", {}).get(formato)
            if archivo and os.path.exists(archivo):
                destino_prev = carpeta / f"preview_{st_nombre}_{Path(ruta).stem[:25]}_{formato[:1]}.mp4"
                if str(destino_prev) != archivo:
                    shutil.move(archivo, str(destino_prev))
                previews[st_nombre] = str(destino_prev)
    finally:
        if clip_muestra_tmp and os.path.exists(clip_muestra_tmp):
            try:
                os.remove(clip_muestra_tmp)
            except OSError:
                pass

    return {
        "previews": previews,
        "deteccion": deteccion,
        "ventana_preview": {"inicio": inicio_win, "duracion": dur_base},
    }


def flujo_interactivo_ia(ruta, modo="preguntar", estilo_elegido=None, formatos=("vertical",),
                         duracion_preview=30.0, salida=None, progreso=None):
    """
    Analiza el video y decide entre:
      - modo="preguntar" (por defecto): genera previews de ~30s y devuelve preguntas antes del render final.
      - modo="directo": aplica el diseño automáticamente (o `estilo_elegido`) y edita el video completo.
    """
    info = info_video(ruta)
    palabras = []
    if info.get("audio") and os.getenv("GROQ_API_KEY"):
        try:
            palabras = transcribir(ruta, progreso)
        except Exception:  # noqa: BLE001
            palabras = []
    deteccion = detectar_tipo_video(ruta, palabras=palabras)
    estilo_final = estilo_elegido or deteccion["estilo_sugerido"]

    if modo == "directo":
        resultado = editar(
            ruta,
            formatos=formatos,
            estilo=estilo_final,
            palabras=palabras,
            salida=salida,
            progreso=progreso,
            interactivo=False,
        )
        return {"modo": "directo", "deteccion": deteccion, "estilo_aplicado": estilo_final, "resultado": resultado}

    estilos_candidatos = []
    for cand in (estilo_final, "tiktok", "gameplay", "memes"):
        if cand in ESTILOS and cand not in estilos_candidatos:
            estilos_candidatos.append(cand)

    prev = generar_preview_estilos(
        ruta,
        estilos=estilos_candidatos,
        formato=formatos[0] if formatos else "vertical",
        duracion_preview=duracion_preview,
        salida=salida,
        progreso=progreso,
    )
    preguntas = [
        f"Detecté el video como '{deteccion['tipo']}' (estilo sugerido: '{deteccion['estilo_sugerido']}'). ¿Confirmas ese estilo o prefieres otro de los previews?",
        "¿Quieres formato vertical (9:16), horizontal (16:9) o ambos?",
        "¿Con qué ritmo de cortes prefieres el video final: suave, normal, rapido o ninguno?",
        "¿Quieres música de fondo, subtítulos de algún estilo en especial o algún título?",
    ]
    return {
        "modo": "preguntar",
        "deteccion": deteccion,
        "preguntas": preguntas,
        "previews": prev.get("previews", {}),
        "ventana_preview": prev.get("ventana_preview", {}),
    }


# ----------------------------------------------------------------------------
# 8) Pantalla dividida: dos videos, uno arriba y otro abajo, con etiquetas
# ----------------------------------------------------------------------------

def _capa_comparacion(W, H, paneles, etiquetas, texto, marca, tema):
    claro = tema != "oscuro"
    fondo = (244, 244, 246) if claro else (14, 14, 18)
    tinta = (20, 20, 26) if claro else (245, 245, 250)
    capa = Image.new("RGBA", (W, H), fondo + (255,))
    alfa = capa.getchannel("A")
    d = ImageDraw.Draw(alfa)
    for (x, y, w, h) in paneles:
        d.rounded_rectangle((x, y, x + w - 1, y + h - 1), 30, fill=0)
    capa.putalpha(alfa)
    dc = ImageDraw.Draw(capa)
    for (x, y, w, h) in paneles:
        dc.rounded_rectangle((x - 3, y - 3, x + w + 2, y + h + 2), 33, outline=(200, 200, 208, 255) if claro else
                             (60, 60, 70, 255), width=3)
    for (x, y, w, h), et in zip(paneles, etiquetas):
        if not et:
            continue
        im = _texto(et, 50, tinta)
        pill = Image.new("RGBA", (im.width + 60, im.height + 26), (0, 0, 0, 0))
        ImageDraw.Draw(pill).rounded_rectangle((0, 0, pill.width - 1, pill.height - 1), 26,
                                               fill=(255, 255, 255, 255) if claro else (36, 36, 44, 255),
                                               outline=(205, 205, 212, 255) if claro else (70, 70, 82, 255), width=2)
        pill.alpha_composite(im, dest=(30, 13))
        capa.alpha_composite(pill, dest=(x, y - pill.height - 14))
    if texto:
        im = _texto(texto, 46, tinta, ancho_max=W - 140, centrar=True)
        capa.alpha_composite(im, dest=((W - im.width) // 2, int(H * 0.915 - im.height / 2)))
    if marca:
        im = _texto(marca, 30, (120, 120, 130))
        capa.alpha_composite(im, dest=(W - im.width - 40, 52))
    return capa


def _texto(txt, size, color, ancho_max=None, centrar=False):
    f = F._cargar_clave("poppins_b", int(size))
    lineas, act = [], ""
    for pal in txt.split():
        prueba = (act + " " + pal).strip()
        if ancho_max and f.getlength(prueba) > ancho_max and act:
            lineas.append(act)
            act = pal
        else:
            act = prueba
    lineas.append(act)
    lh = int(size * 1.3)
    w = int(max(f.getlength(l) for l in lineas)) + 8
    im = Image.new("RGBA", (w, lh * len(lineas) + 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for i, l in enumerate(lineas):
        x = (w - f.getlength(l)) / 2 if centrar else 0
        d.text((x, i * lh), l, font=f, fill=tuple(color) + (255,))
    return im


def comparar(ruta_a, ruta_b, etiquetas=("", ""), texto="", marca="", audio="arriba", musica=None, tema="claro",
             salida=None, progreso=None, duracion="corto"):
    """
    Pantalla dividida 9:16: `ruta_a` arriba y `ruta_b` abajo, cada uno con su etiqueta, y un texto abajo.
    """
    def avisar(m):
        if progreso:
            try:
                progreso(m)
            except Exception:  # noqa: BLE001
                pass

    infos = [info_video(r) for r in (ruta_a, ruta_b)]
    if not all(i["ancho"] and i["duracion"] for i in infos):
        raise RuntimeError("No pude leer uno de los dos videos.")
    T = min(i["duracion"] for i in infos) if duracion == "corto" else max(i["duracion"] for i in infos)
    T = min(T, 180.0)
    W, H, M, PW, PH = 1080, 1920, 40, 1000, 620
    paneles = [(M, 250, PW, PH), (M, 1030, PW, PH)]
    avisos = []

    def panel(k, i):
        wb, hb = max(2, PW // 8 // 2 * 2), max(2, PH // 8 // 2 * 2)
        return (f"[{k}:v]fps={FPS},split[s{k}a][s{k}b];[s{k}a]scale={wb}:{hb}:force_original_aspect_ratio=increase,"
                f"crop={wb}:{hb},boxblur=3:2,eq=brightness=-0.08,scale={PW}:{PH}:flags=bilinear[bg{k}];"
                f"[s{k}b]scale={PW}:{PH}:force_original_aspect_ratio=decrease[fg{k}];"
                f"[bg{k}][fg{k}]overlay=(W-w)/2:(H-h)/2,setsar=1[p{k}]")

    grafo = (panel(0, 0) + ";" + panel(1, 1) +
             f";color=c=black:s={W}x{H}:r={FPS}:d={T:.3f}[base];[base][p0]overlay={M}:{paneles[0][1]}[t1];"
             f"[t1][p1]overlay={M}:{paneles[1][1]}[vf]")
    entradas = []
    for r, inf in zip((ruta_a, ruta_b), infos):
        if duracion == "largo" and inf["duracion"] < T - 0.1:
            entradas += ["-stream_loop", "-1"]
        entradas += ["-i", str(r)]
    capa = _capa_comparacion(W, H, paneles, etiquetas, texto, marca, tema)
    capa_rgb, capa_a = capa.convert("RGB"), capa.getchannel("A")

    avisar("Preparando el audio…")
    n = int(SR * T)
    voz = np.zeros((n, 2), np.float32)
    fuentes = {"arriba": [0], "abajo": [1], "ambos": [0, 1], "ninguno": []}.get(audio, [0])
    for k in fuentes:
        if infos[k]["audio"]:
            a = _leer_audio(ruta_a if k == 0 else ruta_b)[:n]
            voz[: len(a)] += a * (0.7 if len(fuentes) > 1 else 1.0)
    ruta_musica = None
    if musica:
        if musica == "auto":
            try:
                from tools import musica as MU
                loc = MU.listar_local()
                ruta_musica = random.choice(loc)["ruta"] if loc else None
            except Exception:  # noqa: BLE001
                ruta_musica = None
            if not ruta_musica:
                avisos.append("Sin música: tu carpeta musica/ está vacía.")
        elif os.path.exists(str(musica)):
            ruta_musica = str(musica)
    mezcla = mezclar_audio(voz, T, [], [], [], ruta_musica, avisos)
    del voz
    tmp_wav = os.path.join(tempfile.gettempdir(), f"cmp_audio_{os.getpid()}.wav")
    _escribir_wav(tmp_wav, mezcla)
    del mezcla

    os.makedirs(salida or SALIDA, exist_ok=True)
    base = re.sub(r"[^A-Za-z0-9_\-]+", "_", Path(ruta_a).stem + "_vs_" + Path(ruta_b).stem)[:60]
    destino = os.path.join(salida or SALIDA, f"comparacion_{base}.mp4")
    dec_err = tempfile.TemporaryFile()
    enc_err = tempfile.TemporaryFile()
    dec = subprocess.Popen([_ffmpeg(), "-v", "error", *entradas, "-filter_complex", grafo, "-map", "[vf]",
                            "-t", f"{T:.3f}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           stdout=subprocess.PIPE, stderr=dec_err)
    enc = subprocess.Popen([_ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-i", tmp_wav, "-c:v", "libx264", "-preset", "veryfast",
                            "-crf", "20", "-pix_fmt", "yuv420p", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "aac",
                            "-b:a", "192k", "-shortest", "-movflags", "+faststart", destino],
                           stdin=subprocess.PIPE, stderr=enc_err)
    tam, cuenta, esperados = W * H * 3, 0, max(1, int(T * FPS))
    try:
        while True:
            buf = _leer_exacto(dec.stdout, tam)
            if buf is None:
                break
            fr = Image.fromarray(np.frombuffer(buf, np.uint8).reshape(H, W, 3))
            fr.paste(capa_rgb, (0, 0), capa_a)
            if enc.stdin is not None:
                enc.stdin.write(fr.tobytes())
            cuenta += 1
            if cuenta % 60 == 0:
                avisar(f"Armando la pantalla dividida… {min(99, int(100 * cuenta / esperados))}%")
    except BrokenPipeError:
        pass
    finally:
        if enc.stdin is not None:
            try:
                enc.stdin.close()
            except Exception:  # noqa: BLE001
                pass
        if dec.stdout is not None:
            try:
                dec.stdout.close()
            except Exception:  # noqa: BLE001
                pass
        dec.wait(timeout=120)
        enc.wait(timeout=900)
    try:
        os.remove(tmp_wav)
    except OSError:
        pass
    if enc.returncode != 0 or cuenta == 0:
        enc_err.seek(0)
        dec_err.seek(0)
        detalle = enc_err.read().decode(errors="ignore")[-300:] or dec_err.read().decode(errors="ignore")[-300:]
        dec_err.close()
        enc_err.close()
        raise RuntimeError(f"ffmpeg falló al armar la comparación: {detalle}")
    dec_err.close()
    enc_err.close()
    return {"archivos": {"vertical": destino}, "duracion": T, "avisos": avisos}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Edita un video automáticamente.")
    ap.add_argument("video")
    ap.add_argument("--formato", default="ambos", choices=["horizontal", "vertical", "ambos"])
    ap.add_argument("--ritmo", default=None, choices=["ninguno", "suave", "normal", "rapido"])
    ap.add_argument("--subs", default=None, choices=["color", "clasico", "neon"])
    ap.add_argument("--estilo", default="auto", choices=["auto"] + list(ESTILOS))
    ap.add_argument("--zoom", default=None, choices=["ninguno", "suave", "fuerte"])
    ap.add_argument("--musica", default=None)
    ap.add_argument("--titulo", default="")
    ap.add_argument("--max-duracion", type=float, default=None)
    ap.add_argument("--preview", action="store_true", help="Genera muestras de ~30s en varios estilos antes de decidir")
    ap.add_argument("--dur-preview", type=float, default=30.0, help="Duración en segundos de cada preview")
    ap.add_argument("--interactivo", action="store_true", help="Pregunta y arma previews antes del render completo")
    a = ap.parse_args()
    fm = ("horizontal", "vertical") if a.formato == "ambos" else (a.formato,)
    if a.preview:
        r = generar_preview_estilos(
            a.video,
            formato=fm[0],
            duracion_preview=a.dur_preview,
            progreso=print,
        )
    else:
        r = editar(a.video, fm, ritmo=a.ritmo, zoom=a.zoom, estilo_subs=a.subs, estilo=a.estilo, musica=a.musica,
                   titulo=a.titulo, max_duracion=a.max_duracion, interactivo=a.interactivo, progreso=print)
    print(json.dumps(r, ensure_ascii=False, indent=2))