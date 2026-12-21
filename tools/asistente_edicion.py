"""
Asistente de edición de Luna: la IA MIRA tu video, te va preguntando lo justo y te enseña PREVIEWS de ~30 s
con distintos diseños antes de hacer el video final (corto, con música dembow o bachata y stickers del tema).

Conversación (todo con botones, dentro del chat de Luna):
    1) Mira el video (juego, tipo, ambiente) y te lo cuenta.
    2) ¿Lo hago YA con el diseño recomendado, quieres ver 3 PREVIEWS de 30 s, o lo personalizas?
    3) Si hay previews: eliges uno -> música -> (texto, si es AMV) -> duración -> video final.
    4) Música: escribes una canción/artista (la busco en tu carpeta musica/ o en Jamendo), mandas tu audio con 📎,
       o eliges dembow / bachata (generados por el programa) / sin música.

Qué hace por debajo:
    - Si el video es largo, se queda con el TRAMO más movido (no el inicio) para que el resultado sea corto.
    - Música generada por código (tools/ritmos.py): dembow para acción, juegos y humor; bachata para historias.
    - Stickers/GIFs virales del tema buscados en Giphy (necesita GIPHY_API_KEY gratis en el .env). Sin clave
      sigue funcionando con emojis y reacciones dibujadas por código.
    - Si algún efecto avanzado falla, reintenta sin él en vez de dejarte sin video.

Uso desde el chat: lo conecta aplicar_parches.py (no hace falta tocar nada a mano).
Prueba suelta:   python -m tools.asistente_edicion mi_video.mp4
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path

import numpy as np

from tools import ritmos

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

TRABAJO = Path(tempfile.gettempdir()) / "luna_asistente"
LARGO_PREVIEW = 30.0
LARGO_DEFECTO = 40.0
EXT_AUDIO = (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".wma")

JUEGOS = ("minecraft", "fortnite", "roblox", "free fire", "gta", "call of duty", "valorant",
          "league of legends", "fifa", "among us", "otro", "ninguno")
CLAVES_JUEGO = {
    "minecraft": ("minecraft", "creeper", "enderman", "nether"),
    "fortnite": ("fortnite", "victory royale", "battle royale"),
    "roblox": ("roblox", "robux", "obby"),
    "free fire": ("free fire", "freefire", "diamantes ff"),
    "gta": ("gta", "gtav", "los santos"),
    "call of duty": ("call of duty", "warzone", "cod"),
    "valorant": ("valorant",),
}
AMBIENTES = ("accion", "epico", "gracioso", "calmado", "triste", "misterio")
TIPOS = ("gameplay", "anime", "pelicula", "charla", "meme", "deporte", "otro",
         "podcast", "tutorial", "vlog", "receta", "producto", "viaje", "concierto", "evento", "educativo")

# Parámetros que acepta editor_video.editar (para no mandarle nada que no entienda)
PARAMS_EDITAR = {
    "formatos", "subtitulos", "ritmo", "zoom", "stickers", "sonidos", "musica", "titulo", "vertical_modo",
    "palabras", "salida", "progreso", "semilla", "minivideos", "estilo_subs", "solo_plan", "rotar", "espejo",
    "estilo", "transiciones", "filtro", "emojis", "etiquetas", "broll", "marca", "llm_json", "generar_imagen",
    "memes", "mascota", "vision", "llm_vision", "golpes", "slowmo", "efectos", "ojos", "sable", "rastreador",
    "nivel_accion", "posicion_subs", "idioma", "max_duracion", "interactivo", "stickers_extra", "capas_extra",
}
CLAVES_ACCION = ("golpes", "efectos", "slowmo", "vision", "ojos", "sable")


def _mmss(t) -> str:
    try:
        t = int(float(t))
    except (TypeError, ValueError):
        return ""
    return f"{t // 60}:{t % 60:02d}"


def _n(x) -> str:
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", " ", x).strip()


def _opc(texto, valor=None, accion=None):
    return {"texto": texto, "valor": valor if valor is not None else texto, "accion": accion}


# ----------------------------------------------------------------------------
# Leer el video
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
    return {"duracion": dur, "ancho": w, "alto": h, "audio": "Audio:" in t}


def cuadros_b64(ruta, n=5, ancho=480) -> list:
    """n fotos repartidas por el video (Groq acepta como máximo 5 imágenes por pedido)."""
    dur = info_video(ruta)["duracion"]
    out = []
    for i in range(min(5, max(1, n))):
        t = dur * (i + 0.5) / min(5, max(1, n))
        r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", str(ruta), "-frames:v", "1",
                            "-vf", f"scale={ancho}:-2", "-q:v", "5", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                           capture_output=True, timeout=60)
        if r.stdout:
            out.append(base64.b64encode(r.stdout).decode("ascii"))
    return out


def _audio_mono(ruta, sr=8000, max_seg=7200):
    r = subprocess.run([FFMPEG, "-v", "error", "-t", str(max_seg), "-i", str(ruta), "-vn", "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, timeout=600)
    return np.frombuffer(r.stdout, np.float32), sr


def senales_audio(ruta) -> dict:
    """Qué tan movido es el audio: sirve para adivinar acción vs calma cuando no hay IA de visión."""
    a, sr = _audio_mono(ruta)
    if len(a) < sr * 2:
        return {"dinamica": 0.0, "picos_min": 0.0}
    paso = sr // 2
    n = len(a) // paso
    db = 20 * np.log10(np.sqrt((a[: n * paso].reshape(n, paso) ** 2).mean(axis=1)) + 1e-6)
    picos = int((db > np.median(db) + 8).sum())
    return {"dinamica": float(np.std(db)), "picos_min": picos / max(1.0, n * 0.5 / 60.0)}


PROMPT_VISION = (
    "Eres editor de videos virales para TikTok y Reels. Mira estas capturas de un mismo video y responde SOLO "
    "un JSON válido con este formato: "
    '{"tipo": "gameplay|anime|pelicula|charla|meme|deporte|podcast|tutorial|vlog|receta|producto|viaje|'
    'concierto|evento|educativo|otro", '
    '"juego": "minecraft|fortnite|roblox|free fire|gta|call of duty|valorant|league of legends|fifa|among us|otro|ninguno", '
    '"ambiente": "accion|epico|gracioso|calmado|triste|misterio", '
    '"resumen": "una frase corta en español de lo que pasa", '
    '"stickers": ["3 a 5 búsquedas en INGLÉS de 1 a 3 palabras para GIFs/stickers virales que encajen con el '
    'tema (ej: minecraft creeper, mind blown, lets go)"]}. '
    "Si no es un videojuego, pon juego=ninguno."
)


def _normalizar(d: dict) -> dict:
    juego = _n(d.get("juego"))
    juego = next((j for j in JUEGOS if _n(j) == juego), "ninguno" if juego in ("", "ninguno", "none") else "otro")
    tipo = _n(d.get("tipo"))
    tipo = tipo if tipo in TIPOS else ("gameplay" if juego not in ("ninguno",) else "otro")
    amb = _n(d.get("ambiente"))
    amb = amb if amb in AMBIENTES else "accion"
    st = [str(s).strip()[:40] for s in (d.get("stickers") or []) if str(s).strip()][:5]
    return {"tipo": tipo, "juego": juego, "ambiente": amb, "resumen": str(d.get("resumen") or "")[:160],
            "stickers": st}


def _por_reglas(ruta) -> dict:
    """Sin IA de visión: se adivina por el nombre del archivo y por lo movido que está el audio."""
    nombre = _n(Path(ruta).stem)
    juego = next((j for j, claves in CLAVES_JUEGO.items() if any(_n(c) in nombre for c in claves)), "ninguno")
    s = senales_audio(ruta)
    movido = s["dinamica"] > 7.0 or s["picos_min"] > 6
    return {"tipo": "gameplay" if juego != "ninguno" else "otro", "juego": juego,
            "ambiente": "accion" if movido else "calmado", "resumen": "", "stickers": []}


def mirar_video(ruta, llm_vision=None, progreso=None) -> dict:
    """La IA mira el video. -> {tipo, juego, ambiente, resumen, stickers, fuente, error_vision} (+ momentos con Gemini)."""
    from tools import gemini
    error = ""
    if not gemini.disponible():
        error = ("no encontré GEMINI_API_KEY. Revisa que el archivo se llame exactamente «.env» (no «.env.txt»), "
                 "que esté en la misma carpeta que main.py y que la línea sea GEMINI_API_KEY=tu_clave")
    else:                                                 # Gemini ve el video COMPLETO, con audio
        try:
            d = gemini.analizar_video(ruta, progreso)
            r = _normalizar(d)
            r.update(fuente="gemini", momentos=d.get("momentos") or [], aburrido=d.get("aburrido") or [],
                     mejor_gancho=d.get("mejor_gancho"), hay_voz=d.get("hay_voz"), idioma=d.get("idioma"),
                     musica_sugerida=d.get("musica_sugerida") or {}, titulo=d.get("titulo") or "", error_vision="")
            return r
        except Exception as e:  # noqa: BLE001
            error = f"Gemini falló ({e.__class__.__name__}: {str(e)[:160]})"
    if llm_vision is not None:
        try:
            cuadros = cuadros_b64(ruta, 5)
            d = llm_vision(cuadros, PROMPT_VISION, max_tokens=500) if cuadros else None
            if isinstance(d, dict):
                r = _normalizar(d)
                r.update(fuente="ia", error_vision=error)
                return r
        except Exception:  # noqa: BLE001
            pass
    r = _por_reglas(ruta)
    r.update(fuente="reglas", error_vision=error)
    return r


def afinar_tipo(ruta, an: dict, palabras=None) -> dict:
    """
    Afina el tipo con los nuevos (podcast, tutorial, receta, vlog…) cuando la IA dijo «charla»/«otro» o no hubo
    IA: mira si es grabación de pantalla, cuántas personas salen y qué palabras se dicen.
    """
    try:
        from tools import tipos_video as TV
    except Exception:  # noqa: BLE001
        return an
    tipo = an.get("tipo")
    if tipo in TV.TIPOS_NUEVOS or tipo in ("gameplay", "anime", "pelicula", "deporte", "meme"):
        return an
    inf = info_video(ruta)
    pal = palabras or [{"w": w} for w in f"{an.get('resumen') or ''} {an.get('titulo') or ''}".split()]
    pantalla = TV.es_pantalla(ruta)
    n_personas = 0
    if not pantalla and inf["ancho"] > inf["alto"] and inf["duracion"] <= 180:
        try:
            from tools import reencuadre as RE
            n_personas = len(RE.analizar(ruta, fps=1.0)["personas"])
        except Exception:  # noqa: BLE001
            n_personas = 0
    nuevo = TV.clasificar(pal, n_personas, pantalla, an.get("hay_voz"), tipo, inf["duracion"])
    if nuevo and nuevo != tipo:
        an = dict(an, tipo=nuevo, tipo_ia=tipo, personas=n_personas, pantalla=pantalla)
    return an


def nombre_tipo(tipo) -> str:
    try:
        from tools import tipos_video as TV
        return TV.NOMBRES.get(tipo, tipo)
    except Exception:  # noqa: BLE001
        return tipo


# ----------------------------------------------------------------------------
# Acortar: quedarse con el tramo más movido
# ----------------------------------------------------------------------------

def mejor_tramo(ruta, largo) -> float:
    """Segundo en que empieza la ventana de `largo` s con más energía y cambios de audio (0 si el video es corto)."""
    dur = info_video(ruta)["duracion"]
    if dur <= largo * 1.15:
        return 0.0
    a, sr = _audio_mono(ruta, 8000)
    n = len(a) // sr
    if n < largo:
        return 0.0
    rms = np.sqrt((a[: n * sr].reshape(n, sr) ** 2).mean(axis=1) + 1e-12)
    flujo = np.maximum(0, np.diff(rms, prepend=rms[0]))
    k = max(1, int(round(largo)))
    ker = np.ones(k) / k
    puntaje = np.convolve(rms, ker, "valid") / (rms.mean() + 1e-9) + 2.0 * np.convolve(flujo, ker, "valid") / (flujo.mean() + 1e-9)
    puntaje = puntaje.copy()
    puntaje[: min(2, len(puntaje))] *= 0.9                      # el arranque suele ser menos interesante
    return float(min(int(np.argmax(puntaje)), max(0.0, dur - largo)))


def recortar(ruta, inicio, largo, destino) -> str:
    Path(destino).parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{inicio:.2f}", "-t", f"{largo:.2f}", "-i", str(ruta),
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-c:a", "aac", "-b:a", "160k",
                    "-movflags", "+faststart", str(destino)], check=True, capture_output=True, timeout=600)
    return str(destino)


def limpiar_temporales(dias=2):
    """Borra los archivos de trabajo viejos (tramos, previews, copias para Gemini, música generada) para no llenar
    el disco. Tus videos terminados NO se borran. -> GB libres en el disco de los temporales."""
    import shutil
    import time
    tmp = Path(tempfile.gettempdir())
    limite = time.time() - dias * 86400
    patrones = [(TRABAJO, "tramo_*.mp4"), (TRABAJO, "gameplay_*.mp4"), (TRABAJO / "previews", "**/*.mp4"),
                (tmp / "luna_gemini", "ligero_*.mp4"), (tmp / "luna_ritmos", "*"), (tmp / "luna_amv", "*")]
    for carpeta, patron in patrones:
        if not carpeta.exists():
            continue
        for f in carpeta.glob(patron):
            try:
                if f.is_file() and f.stat().st_mtime < limite:
                    f.unlink()
            except OSError:
                pass
    try:
        return shutil.disk_usage(tmp).free / 1e9
    except OSError:
        return 99.0


def inicio_por_momentos(dur, largo, an) -> float:
    """
    Con lo que vio la IA: el segundo donde empieza la ventana SEGUIDA de `largo` s con los mejores momentos
    (suma la intensidad de cada momento que cae dentro, resta lo aburrido y exige que entre el mejor de todos).
    -1 si no hay momentos. Ventana seguida = no corta a nadie a mitad de frase (bueno para charlas y películas).
    """
    momentos = []
    for m in (an or {}).get("momentos") or []:
        try:
            momentos.append((float(m["inicio"]), float(m["fin"]), float(m.get("intensidad") or 5)))
        except (KeyError, TypeError, ValueError):
            continue
    if not momentos or dur <= largo:
        return -1.0
    mejor = max(momentos, key=lambda m: m[2])
    aburrido = []
    for par in (an or {}).get("aburrido") or []:
        try:
            aburrido.append((float(par[0]), float(par[1])))
        except (TypeError, ValueError, IndexError):
            continue

    def solape(a0, a1, b0, b1):
        return max(0.0, min(a1, b1) - max(a0, b0))
    candidatos = []
    for s0 in np.arange(0.0, max(0.0, dur - largo) + 0.01, 1.0):
        s1 = s0 + largo
        p = sum(solape(s0, s1, a, b) / max(1.0, b - a) * i for a, b, i in momentos)
        p -= sum(solape(s0, s1, a, b) for a, b in aburrido) * 0.3
        if solape(s0, s1, mejor[0], mejor[1]) <= 0:
            p *= 0.5                                         # que no se quede fuera el mejor momento
        candidatos.append((p, -abs(s0 - (mejor[0] - largo * 0.35)), s0))
    return float(max(candidatos)[2])


def preparar_tramo(ruta, largo, an=None) -> tuple:
    """(ruta_del_tramo, inicio). Usa los momentos de la IA si los hay; si no, el audio. Video corto: el mismo."""
    dur = info_video(ruta)["duracion"]
    inicio = inicio_por_momentos(dur, largo, an)
    if inicio < 0:
        inicio = mejor_tramo(ruta, largo)
    if inicio <= 0 and info_video(ruta)["duracion"] <= largo * 1.15:
        return str(ruta), 0.0
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{os.stat(ruta).st_mtime_ns}|{inicio:.1f}|{largo:.1f}".encode()).hexdigest()[:12]
    destino = TRABAJO / f"tramo_{clave}.mp4"
    if not destino.exists():
        recortar(ruta, inicio, largo, destino)
    return str(destino), inicio


def tramo_gameplay(ruta, largo, trozo=4.0, an=None) -> tuple:
    """
    Gameplay sin editar -> se queda con los MEJORES momentos y quita lo aburrido (AFK, menús, caminar sin más).
    Puntúa cada trozo de 4 s por movimiento de la imagen + golpes del audio, elige los mejores hasta llenar
    `largo` y los une en orden. -> (ruta, inicio_del_primero)
    """
    from tools import dj
    tramo_gameplay.ultimos_tramos = None
    dur = info_video(ruta)["duracion"]
    if dur <= largo * 1.15:
        return str(ruta), 0.0
    mov = dj.movimiento_video(ruta, fps=2, max_seg=min(dur, 7200) + 1)
    a, sr = _audio_mono(ruta, 8000, max_seg=min(dur, 7200) + 1)
    n = int(dur // trozo)
    if n < 3:
        return preparar_tramo(ruta, largo)
    pm, pa = np.zeros(n), np.zeros(n)
    for i in range(n):
        m = mov[int(i * trozo * 2): int((i + 1) * trozo * 2)]
        pm[i] = float(np.percentile(m, 80)) if len(m) else 0.0
        seg = a[int(i * trozo * sr): int((i + 1) * trozo * sr)]
        if len(seg) > sr:
            rms = np.sqrt((seg[: (len(seg) // 400) * 400].reshape(-1, 400) ** 2).mean(axis=1) + 1e-12)
            pa[i] = float(np.maximum(0, np.diff(rms)).sum() / (rms.mean() + 1e-9))
    pm /= pm.max() + 1e-9
    pa /= pa.max() + 1e-9
    puntaje = 0.6 * pm + 0.4 * pa
    for m in (an or {}).get("momentos") or []:                # lo que Gemini vio pesa más que las señales
        try:
            i0, i1, inten = int(float(m["inicio"]) // trozo), int(float(m["fin"]) // trozo), float(m.get("intensidad", 5))
        except (KeyError, TypeError, ValueError):
            continue
        puntaje[max(0, i0): min(n, i1 + 1)] += inten / 10 * (0.2 if m.get("tipo") == "aburrido" else 1.2)
    for par in (an or {}).get("aburrido") or []:
        try:
            puntaje[max(0, int(float(par[0]) // trozo)): min(n, int(float(par[1]) // trozo) + 1)] *= 0.2
        except (TypeError, ValueError, IndexError):
            continue
    puntaje[0] *= 0.8                                          # el arranque (cargando, menú) suele ser flojo
    cuantos = max(1, int(round(largo / trozo)))
    elegidos = sorted(np.argsort(-puntaje)[:cuantos])
    # trozos seguidos se unen en un solo tramo para que no se vea cortado de más
    tramos = []
    for i in elegidos:
        t0, t1 = i * trozo, (i + 1) * trozo
        if tramos and abs(tramos[-1][1] - t0) < 0.01:
            tramos[-1][1] = t1
        else:
            tramos.append([t0, t1])
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{os.stat(ruta).st_mtime_ns}|{tramos}".encode()).hexdigest()[:12]
    destino = TRABAJO / f"gameplay_{clave}.mp4"
    if not destino.exists():
        TRABAJO.mkdir(parents=True, exist_ok=True)
        partes = "".join(f"[0:v]trim={a0:.2f}:{b0:.2f},setpts=PTS-STARTPTS[v{k}];"
                         f"[0:a]atrim={a0:.2f}:{b0:.2f},asetpts=PTS-STARTPTS[a{k}];" for k, (a0, b0) in enumerate(tramos))
        une = "".join(f"[v{k}][a{k}]" for k in range(len(tramos))) + f"concat=n={len(tramos)}:v=1:a=1[v][a]"
        tiene_audio = len(a) > sr
        if not tiene_audio:
            partes = "".join(f"[0:v]trim={a0:.2f}:{b0:.2f},setpts=PTS-STARTPTS[v{k}];" for k, (a0, b0) in enumerate(tramos))
            une = "".join(f"[v{k}]" for k in range(len(tramos))) + f"concat=n={len(tramos)}:v=1:a=0[v]"
        cmd = [FFMPEG, "-v", "error", "-y", "-i", str(ruta), "-filter_complex", partes + une, "-map", "[v]"]
        if tiene_audio:
            cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(destino)]
        subprocess.run(cmd, check=True, capture_output=True, timeout=1800)
    tramo_gameplay.ultimos_tramos = [tuple(t) for t in tramos]
    return str(destino), tramos[0][0]


# ----------------------------------------------------------------------------
# Videos largos (10, 30, 60 min): resumen, partes, varios edits
# ----------------------------------------------------------------------------

VIDEO_LARGO = 300.0          # desde 5 min se pregunta qué hacer con el video


def partes_iguales(dur, n=3) -> list:
    return [(dur * k / n, dur * (k + 1) / n) for k in range(n)]


def cortar_parte(ruta, a, b) -> str:
    """Copia rápida (sin recomprimir) de un trozo del video."""
    TRABAJO.mkdir(parents=True, exist_ok=True)
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{os.stat(ruta).st_mtime_ns}|{a:.1f}|{b:.1f}".encode()).hexdigest()[:12]
    destino = TRABAJO / f"parte_{clave}.mp4"
    if not destino.exists():
        r = subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{a:.2f}", "-t", f"{b - a:.2f}", "-i", str(ruta),
                            "-c", "copy", "-avoid_negative_ts", "make_zero", str(destino)], capture_output=True, timeout=900)
        if r.returncode != 0 or not destino.exists():          # formato raro: se recomprime
            recortar(ruta, a, b - a, destino)
    return str(destino)


def an_de_parte(an, a, b) -> dict:
    """Lo que vio Gemini, pero solo de esa parte y con los segundos contados desde el inicio de la parte."""
    an = dict(an or {})
    mom = []
    for m in an.get("momentos") or []:
        try:
            i0, i1 = float(m["inicio"]), float(m["fin"])
        except (KeyError, TypeError, ValueError):
            continue
        if i1 > a and i0 < b:
            mom.append(dict(m, inicio=max(0.0, i0 - a), fin=min(b, i1) - a))
    an["momentos"] = mom
    abur = []
    for par in an.get("aburrido") or []:
        try:
            if float(par[1]) > a and float(par[0]) < b:
                abur.append([max(0.0, float(par[0]) - a), min(b, float(par[1])) - a])
        except (TypeError, ValueError, IndexError):
            continue
    an["aburrido"] = abur
    return an


def mejores_trozos(ruta, largo, an=None) -> tuple:
    """
    Para el AMV de un video LARGO: junta los mejores trozos de 4 s de TODO el video (lo que vio Gemini + movimiento +
    sonido) en una fuente corta. -> (ruta, 0.0, [(inicio_original, fin_original, posición_en_la_fuente)])
    """
    ruta_f, _ini = tramo_gameplay(ruta, largo, 4.0, an)
    tramos = getattr(tramo_gameplay, "ultimos_tramos", None) or []
    pos, mapa = 0.0, []
    for a, b in tramos:
        mapa.append((a, b, pos))
        pos += b - a
    if not mapa:
        raise RuntimeError("no pude juntar los trozos")
    return ruta_f, 0.0, mapa


def resumen_mejores(ruta, an=None, largo=150.0, progreso=None) -> tuple:
    """
    Resumen de un video largo: junta sus MEJORES momentos (los que vio Gemini; si no hay IA, los de más acción)
    en orden, con el sonido original y fundidos cortos entre trozos. -> (ruta, [(inicio, fin, que_pasa)])
    """
    dur = info_video(ruta)["duracion"]
    cand = []
    for m in (an or {}).get("momentos") or []:
        try:
            a, b, i = float(m["inicio"]), float(m["fin"]), float(m.get("intensidad") or 5)
        except (KeyError, TypeError, ValueError):
            continue
        if m.get("tipo") == "aburrido":
            continue
        if b - a < 4:
            a, b = a - (4 - (b - a)) / 2, b + (4 - (b - a)) / 2
        a, b = max(0.0, a - 1.0), min(dur, b + 1.0)              # un segundo de aire antes y después
        cand.append((i, a, min(b, a + 15.0), str(m.get("que_pasa") or "")))
    if len(cand) < 4:                                          # sin Gemini: por movimiento y sonido
        if progreso:
            progreso("Buscando los momentos con más acción en todo el video (en videos largos tarda un poco)…")
        from tools import modo_amv as MV
        for t, sc in MV.momentos_video(ruta, dur, max(8, int(largo / 7))):
            cand.append((sc * 10, max(0.0, t - 1.5), min(dur, t + 6.5), ""))
    abur = []
    for par in (an or {}).get("aburrido") or []:
        try:
            abur.append((float(par[0]), float(par[1])))
        except (TypeError, ValueError, IndexError):
            continue
    cand = [c for c in cand if not any(min(c[2], y) - max(c[1], x) > (c[2] - c[1]) * 0.5 for x, y in abur)]
    cand.sort(key=lambda c: -c[0])
    elegidos, total = [], 0.0
    for _i, a, b, que in cand:
        if any(min(b, y) - max(a, x) > -1.0 for x, y, _q in elegidos):   # que no se pisen
            continue
        elegidos.append((a, b, que))
        total += b - a
        if total >= largo:
            break
    if not elegidos:
        raise RuntimeError("no encontré momentos buenos en el video")
    elegidos.sort()
    clave = hashlib.sha1(f"{os.path.abspath(ruta)}|{os.stat(ruta).st_mtime_ns}|{elegidos}".encode()).hexdigest()[:12]
    destino = TRABAJO / f"resumen_{clave}.mp4"
    if not destino.exists():
        TRABAJO.mkdir(parents=True, exist_ok=True)
        if progreso:
            progreso(f"Armando el resumen con {len(elegidos)} momentos…")
        audio = info_video(ruta)["audio"]
        args, filtro, une = [FFMPEG, "-v", "error", "-y"], "", ""
        for k, (a, b, _q) in enumerate(elegidos):              # cada trozo se busca directo (rápido en videos largos)
            d = b - a
            args += ["-ss", f"{a:.2f}", "-t", f"{d:.2f}", "-i", str(ruta)]
            filtro += (f"[{k}:v]setpts=PTS-STARTPTS,fade=t=in:st=0:d=0.15,fade=t=out:st={max(0.0, d - 0.15):.2f}:d=0.15,"
                       f"format=yuv420p[v{k}];")
            if audio:
                filtro += (f"[{k}:a]asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.15,afade=t=out:st={max(0.0, d - 0.15):.2f}:"
                           f"d=0.15,aresample=44100[a{k}];")
            une += f"[v{k}]" + (f"[a{k}]" if audio else "")
        filtro += une + f"concat=n={len(elegidos)}:v=1:a={1 if audio else 0}[v]" + ("[a]" if audio else "")
        args += ["-filter_complex", filtro, "-map", "[v]"] + (["-map", "[a]", "-c:a", "aac", "-b:a", "160k"] if audio else [])
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(destino)]
        r = subprocess.run(args, capture_output=True, timeout=3600)
        if r.returncode != 0:
            raise RuntimeError("no pude armar el resumen: " + r.stderr.decode(errors="ignore")[-200:])
    return str(destino), elegidos


# ----------------------------------------------------------------------------
# Diseños
# ----------------------------------------------------------------------------


def es_amv(d) -> bool:
    """¿Es un diseño del motor AMV? (AMV al ritmo, AMV + Cinemático, AMV oscuro…)"""
    return bool(d and (d.get("opciones") or {}).get("amv"))

def disenos(an: dict, giphy: bool = False) -> list:
    """Tres diseños listos. Cada uno: id, nombre, texto, genero (musical) y opciones para editor_video.editar."""
    lista = [
        dict(id="gameplay", nombre="Gameplay épico", emoji="🎮", genero="dj",
             texto="Para tu gameplay SIN editar: me quedo con los mejores momentos (quito lo aburrido), zooms y "
                   "golpes de cámara en la acción, destellos, filtro vivo y la música que mejor le pega.",
             opciones=dict(gameplay=True, estilo_subs="color", zoom="fuerte", transiciones="flash", ritmo="rapido",
                           filtro="vivo", emojis=True, golpes=True, efectos=True)),
        dict(id="hype", nombre="Hype gamer", emoji="🔥", genero="dj",
             texto="Cortes rápidos, zooms fuertes, subtítulos de colores, glitch, golpes de cámara y emojis.",
             opciones=dict(estilo_subs="color", zoom="fuerte", transiciones="glitch", ritmo="rapido",
                           filtro="vivo", emojis=True, golpes=True, efectos=True, memes="media")),
        dict(id="cine", nombre="Cinemático", emoji="🎬", genero="dj",
             texto="Subtítulos con brillo, look de cine, destellos en los golpes y ritmo más pausado.",
             opciones=dict(estilo_subs="neon", zoom="suave", transiciones="flash", ritmo="normal",
                           filtro="cine", emojis=False, golpes=True)),
        dict(id="meme", nombre="Meme / streamer", emoji="😂", genero="dj",
             texto="Muchas reacciones, stickers y emojis, glitch en los cortes y zooms fuertes.",
             opciones=dict(estilo_subs="clasico", zoom="fuerte", transiciones="glitch", ritmo="rapido",
                           emojis=True, memes="alta")),
        dict(id="frases", nombre="Frases clave", emoji="🎞️", genero="ninguna",
             texto="Película con fondo desenfocado: texto grande solo en las frases fuertes (rojo, una letra "
                   "distinta cada vez) y cierre en negro. Sin música encima.",
             opciones=dict(frases_clave=True, filtro="cine", zoom="suave", transiciones="ninguna", ritmo="ninguno",
                           emojis=False, stickers=False, minivideos=False)),
        dict(id="amv", nombre="AMV al ritmo", emoji="⚡", genero="dj",
             texto="Cortes sobre el beat de la música que mejor le pega, letras gigantes detrás de los personajes, "
                   "zoom y sacudida en la caída.", opciones=dict(amv=True)),
        dict(id="mezcla", nombre="AMV + Cinemático", emoji="🎬", genero="dj",
             texto="Lo mejor de los dos: las partes tranquilas de la canción en modo película (planos largos, "
                   "fundidos, palabras elegantes en las esquinas y final lento con luz) y las fuertes en modo AMV "
                   "(cortes al beat, golpe congelado y letras gigantes detrás de los personajes).",
             opciones=dict(amv=True, mezcla=True)),
        dict(id="amv2", nombre="AMV oscuro (phonk)", emoji="🌑", genero="phonk",
             texto="El mismo estilo AMV pero con phonk pesado: más oscuro y agresivo.", opciones=dict(amv=True)),
        dict(id="limpio", nombre="Cinemático limpio", emoji="🎥", genero="dj",
             texto="Solo la mejor escena con look de cine y música épica de fondo. Sin textos, sin stickers, "
                   "sin efectos raros.",
             opciones=dict(subtitulos=False, zoom="ninguno", transiciones="ninguna", ritmo="ninguno", filtro="cine",
                           emojis=False, stickers=False, memes="ninguna", golpes=False, minivideos=False,
                           sonidos=False)),
    ]
    # Solo los diseños que tienen sentido para ESTE video (nada de efectos gamer en un anime, ni subtítulos
    # de un audio en japonés)
    tipo = an.get("tipo")
    recetas = []
    try:
        from tools import tipos_video as TV
        if tipo in TV.RECETAS:                        # podcast, tutorial, receta, vlog…: su receta primero
            recetas = TV.disenos_de(tipo)
    except Exception:  # noqa: BLE001
        TV = None
    if recetas:
        ids = tuple(d["id"] for d in recetas) + tuple(TV.EXTRA.get(tipo, ()))
        lista = recetas + [d for d in lista if d["id"] in ids]
    elif tipo == "gameplay":
        ids = ("gameplay", "hype", "amv", "mezcla", "meme", "limpio")
    elif tipo in ("charla", "meme"):
        ids = ("hype", "cine", "meme", "frases")
    else:                                               # anime, película, deporte, otro: estilo AMV / cine
        ids = ("mezcla", "amv", "amv2", "limpio") + (("frases",) if tipo == "pelicula" and an.get("idioma") == "es" else ())
    lista = [d for d in lista if d["id"] in ids]
    lista.sort(key=lambda d: ids.index(d["id"]))
    rec = lista[0]["id"]
    if recetas:
        rec = recetas[0]["id"]
        if tipo == "podcast" and an.get("ambiente") == "gracioso" and len(recetas) > 1:
            rec = recetas[1]["id"]
    elif an.get("tipo") == "gameplay" and an.get("ambiente") not in ("gracioso",):
        rec = "gameplay"
    elif an.get("tipo") == "pelicula":
        rec = "frases"
    elif an.get("tipo") == "anime":
        rec = "mezcla"
    elif an.get("tipo") == "gameplay" and an.get("ambiente") == "epico":
        rec = "amv"
    elif an.get("ambiente") in ("calmado", "triste", "misterio"):
        rec = "cine"
    elif an.get("ambiente") == "gracioso" or an.get("tipo") == "meme":
        rec = "meme"
    if rec not in [d["id"] for d in lista]:
        rec = lista[0]["id"]
    for d in lista:
        d["recomendado"] = d["id"] == rec
        d["opciones"].setdefault("stickers", True)
        if (recetas or tipo == "charla") and d["id"] in ("hype", "cine", "meme"):
            d["opciones"].setdefault("reencuadre", "persona" if tipo != "tutorial" else "accion")
    return lista


def buscar_stickers_tema(an: dict, cantidad: int = 6) -> tuple:
    """(rutas, aviso). Stickers/GIFs virales del tema desde Giphy; sin clave devuelve [] y el aviso de cómo sacarla."""
    if not (os.getenv("GIPHY_API_KEY") or os.getenv("KLIPY_API_KEY")):
        return [], ("Para usar stickers virales del tema necesito una clave GRATIS de Giphy en tu .env "
                    "(developers.giphy.com → Create an App → API):  GIPHY_API_KEY=tu_clave. "
                    "Mientras tanto uso emojis y reacciones dibujadas.")
    from tools import stickers as ST
    consultas = list(an.get("stickers") or [])
    juego = an.get("juego")
    if juego and juego not in ("ninguno", "otro"):
        consultas.insert(0, f"{juego} meme")
    consultas += {"accion": ["lets go", "mind blown"], "gracioso": ["laughing", "crying laughing"],
                  "epico": ["epic", "goosebumps"], "calmado": ["vibing", "chill"],
                  "triste": ["sad", "crying"], "misterio": ["suspense", "shocked"]}.get(an.get("ambiente"), ["wow"])
    rutas, vistos = [], set()
    for q in consultas:
        if len(rutas) >= cantidad:
            break
        try:
            for r in ST.buscar(q, 2, tendencia=False, solo_stickers=True):
                if r not in vistos:
                    vistos.add(r)
                    rutas.append(r)
        except Exception:  # noqa: BLE001
            continue
    return rutas[:cantidad], ("" if rutas else "No encontré stickers en Giphy ahora mismo; sigo con emojis y reacciones.")


# ----------------------------------------------------------------------------
# Render (con reintentos para que un efecto roto no deje sin video)
# ----------------------------------------------------------------------------

def editar_seguro(ED, ruta, formatos, opciones, progreso=None, llm_json=None, llm_vision=None):
    """-> (resultado, avisos). Prueba completo; si falla, quita lo experimental y vuelve a intentar."""
    opts = {k: v for k, v in opciones.items() if k in PARAMS_EDITAR and v is not None}
    avisos, ultimo = [], None
    for intento in range(3):
        try:
            r = ED.editar(ruta, formatos, progreso=progreso, llm_json=llm_json, llm_vision=llm_vision, **opts)
            return r, avisos
        except TypeError as e:
            ultimo = e
            for nuevo in ("stickers_extra", "capas_extra"):
                if nuevo in str(e) and nuevo in opts:
                    opts.pop(nuevo)
                    avisos.append(f"Tu editor_video.py no trae «{nuevo}» (corre aplicar_parches.py).")
                    break
            else:
                break
            continue
        except Exception as e:  # noqa: BLE001
            ultimo = e
            quitados = [k for k in CLAVES_ACCION if opts.pop(k, None) is not None]
            if not quitados:
                break
            avisos.append(f"Un efecto avanzado falló ({e.__class__.__name__}: {str(e)[:80]}); lo quité y reintenté.")
    raise ultimo if ultimo else RuntimeError("No pude editar el video.")


RECETA_CLAVES = ("reencuadre", "limpiar", "pasos", "audio_original", "cta")


def preparar_receta(ED, tramo, receta, opciones, formatos, an, llm_json=None, progreso=None, traducir_a=None,
                    inicio=0.0) -> tuple:
    """
    Lo que hace cada tipo de video ANTES del editor (tools/tipos_video.py):
      limpiar      quita «eh», repeticiones y silencios, y deja el audio parejo
      reencuadre   vertical que sigue a la persona / a quien habla / la acción
      pasos / cta  pasos numerados (recetas, tutoriales), lugares (viajes) y «¡SÍGUEME PARA MÁS!» al final
      traducir_a   subtítulos traducidos (el video habla en otro idioma)
    -> (tramo, avisos)
    """
    avisos = []
    an = an or {}
    idioma_src = an.get("idioma") if an.get("idioma") in ("es", "en", "pt", "fr", "it", "de", "ja", "ko") else None
    carpeta = TRABAJO / "receta"
    carpeta.mkdir(parents=True, exist_ok=True)
    base = hashlib.sha1(f"{os.path.abspath(tramo)}|{os.stat(tramo).st_mtime_ns}".encode()).hexdigest()[:10]
    cortado = False
    if receta.get("limpiar"):
        try:
            from tools import limpieza as LZ
            nuevo, inf = LZ.limpiar(tramo, carpeta / f"limpio_{base}.mp4", idioma=idioma_src, progreso=progreso)
            if nuevo and os.path.exists(nuevo):
                tramo, cortado = str(nuevo), inf.get("segundos", 0) > 0
                if inf.get("muletillas") or inf.get("silencios"):
                    avisos.append(f"Limpieza: quité {inf['muletillas']} muletillas/repeticiones y {inf['silencios']} "
                                  f"silencios ({inf['segundos']:.1f} s menos) y dejé el audio parejo.")
                if inf.get("aviso"):
                    avisos.append(f"Limpieza: {inf['aviso']}.")
        except Exception as e:  # noqa: BLE001
            avisos.append(f"No pude limpiar el audio ({e.__class__.__name__}: {str(e)[:80]}).")
    modo = receta.get("reencuadre")
    if modo and "vertical" in formatos:
        if "horizontal" in formatos:
            avisos.append("El vertical que sigue a la persona solo se usa cuando pides SOLO vertical.")
        else:
            try:
                from tools import reencuadre as RE
                if progreso:
                    progreso("Pasando a vertical siguiendo a la persona…" if modo == "persona"
                             else "Pasando a vertical siguiendo la acción…")
                nuevo, desc = RE.reencuadrar(tramo, carpeta / f"vert_{base}_{modo}.mp4", modo=modo, progreso=progreso)
                if nuevo != tramo:
                    tramo = str(nuevo)
                    avisos.append(f"Vertical inteligente: {desc}.")
            except Exception as e:  # noqa: BLE001
                avisos.append(f"No pude hacer el vertical que sigue a la persona ({e.__class__.__name__}); "
                              "uso el de fondo desenfocado.")
    palabras = None
    if receta.get("pasos") or traducir_a:
        try:
            palabras = ED.transcribir(tramo, progreso, idioma_src) if ED is not None else None
        except Exception as e:  # noqa: BLE001
            palabras = None
            if traducir_a:
                avisos.append(f"No pude escuchar el video para traducirlo ({str(e)[:80]}).")
    textos = []
    dur = info_video(tramo)["duracion"]
    if receta.get("pasos"):
        try:
            from tools import tipos_video as TV
            momentos = None
            if not cortado:                                # los momentos de la IA, en segundos del tramo
                momentos = [dict(m, inicio=float(m["inicio"]) - inicio) for m in an.get("momentos") or []
                            if isinstance(m, dict) and "inicio" in m and float(m["inicio"]) >= inicio]
            textos += TV.planear_pasos(palabras, dur, llm_json, momentos, an.get("tipo") or "receta")
            if textos:
                avisos.append(f"Puse {len(textos)} " + ("lugares" if an.get("tipo") == "viaje" else "pasos")
                              + " en pantalla.")
        except Exception as e:  # noqa: BLE001
            avisos.append(f"No pude poner los pasos ({e.__class__.__name__}).")
    if receta.get("cta") and dur > 6:
        textos.append((max(0.0, dur - 2.8), dur, "¡SÍGUEME PARA MÁS!"))
    if textos:
        try:
            from tools import tipos_video as TV
            tramo = str(TV.poner_textos(tramo, str(carpeta / f"textos_{base}.mp4"), textos))
        except Exception as e:  # noqa: BLE001
            avisos.append(f"No pude poner los textos en pantalla ({e.__class__.__name__}).")
    if traducir_a and palabras:
        try:
            from tools import limpieza as LZ
            if progreso:
                progreso(f"Traduciendo los subtítulos al {LZ.IDIOMAS.get(traducir_a, traducir_a)}…")
            trad = LZ.traducir(palabras, traducir_a, llm_json)
            if trad is not palabras:
                opciones.update(palabras=trad, subtitulos=True)
                avisos.append(f"Subtítulos traducidos al {LZ.IDIOMAS.get(traducir_a, traducir_a)}.")
            else:
                avisos.append("No pude traducir los subtítulos (falta la IA: revisa GEMINI_API_KEY o GROQ_API_KEY).")
        except Exception as e:  # noqa: BLE001
            avisos.append(f"No pude traducir los subtítulos ({e.__class__.__name__}).")
    elif palabras and not cortado and receta.get("pasos"):
        opciones.setdefault("palabras", palabras)               # ya escuchado: el editor no lo vuelve a mandar
    return tramo, avisos


def render(ED, ruta, diseno, genero, largo, stickers=None, formatos=("vertical",), progreso=None,
           llm_json=None, llm_vision=None, salida=None, semilla=1, musica_ruta=None, frase=None, analisis=None,
           con_letra=True, estilo_ref=None, ajustes=None, borrador=False, uso_musica=None):
    """Aplica el diseño. -> (resultado, avisos, ruta_del_video_base, opciones)."""
    opciones = dict(diseno["opciones"])
    avisos_previos = []
    es_gameplay = opciones.pop("gameplay", False)
    receta = {k: opciones.pop(k, None) for k in RECETA_CLAVES}       # lo propio de cada tipo de video
    desc_dj = ""
    an_ = analisis or {}
    aj_ = ajustes or {}
    if receta.get("audio_original") and genero not in ("archivo",) and not musica_ruta:
        genero = "ninguna"                                          # concierto: el sonido ES el video
    habla_es = an_.get("tipo") in ("charla", "podcast", "tutorial", "vlog", "educativo", "receta", "producto") \
        and an_.get("idioma") in ("es", None) or (an_.get("hay_voz") and an_.get("idioma") in ("es", None)
                                                  and an_.get("tipo") not in ("anime", "pelicula", "deporte"))
    traducir_a = aj_.get("traducir_a")                              # «subtítulos en inglés»
    if not traducir_a and an_.get("hay_voz") and an_.get("idioma") not in ("es", None, "ninguno") \
            and opciones.get("subtitulos") is not False and not opciones.get("amv"):
        traducir_a = "es"                                           # habla en otro idioma: subtítulos en español
    if traducir_a and not con_letra:
        traducir_a = None
    if not habla_es and not traducir_a:    # nadie habla en español: Whisper se inventaría «¡suscríbete al canal!»
        opciones.update(subtitulos=False)
        if an_.get("tipo") != "gameplay":
            opciones.update(memes="ninguna", emojis=False)
    if not con_letra:                                                   # «sin letra»: nada de texto en pantalla
        opciones.update(subtitulos=False, frases_clave=False, emojis=False, titulo="")
    letra_cancion = bool(opciones.get("amv")) and con_letra and not frase   # la letra de la canción, estilo AMV
    if genero == "dj" and not musica_ruta:                              # la que elija el DJ
        try:
            from tools import dj
            top = (dj.recomendar(ruta, analisis, voz=True, llm_json=llm_json, n=1) if letra_cancion else []) \
                or dj.recomendar(ruta, analisis, llm_json=llm_json, n=1)
            if top:
                musica_ruta, genero = dj.preparar(top[0], largo), "archivo"
                desc_dj = top[0]["desc"]
                avisos_previos.append(f"Música elegida por el DJ: {top[0]['desc']} ({top[0]['razon']}).")
        except Exception as e:  # noqa: BLE001
            avisos_previos.append(f"El DJ no pudo elegir ({e.__class__.__name__}); uso una generada.")
        if genero == "dj":
            genero = "auto"
    if opciones.pop("amv", False):                                       # ---- AMV al ritmo de la música
        from tools import modo_amv as MV
        mezcla = bool(opciones.pop("mezcla", False))                     # AMV + cinemático
        ruta_m, desc = musica_ruta, (desc_dj or (f"«{Path(musica_ruta).stem}»" if musica_ruta else ""))
        if not ruta_m and genero in ritmos.GENERADORES and genero not in ("dembow", "bachata"):
            ruta_m = ritmos.generar(genero, largo + 8, semilla=semilla)
            desc = f"{genero} hecho por Luna"
        if not ruta_m:
            g = genero if genero in ("dembow", "bachata") else None
            ruta_m, desc, av = MV.resolver_musica("", g, largo, semilla=semilla)
            avisos_previos += av
            if genero == "ninguna":
                avisos_previos.append("El AMV necesita música para marcar el ritmo, así que le puse " + (desc or "una"))
        if not ruta_m:
            raise RuntimeError("Para el AMV necesito música: ponla en tu carpeta musica/ o mándala con 📎.")
        fuente_amv, ini_tramo = ruta, 0.0
        dur_total = info_video(ruta)["duracion"]
        trozos_largo = None
        if dur_total > VIDEO_LARGO:                       # video largo: los MEJORES trozos de TODO el video
            if progreso:
                progreso(f"Juntando los mejores momentos de los {dur_total / 60:.0f} min…")
            try:
                fuente_amv, ini_tramo, trozos_largo = mejores_trozos(ruta, largo * 2.2, analisis)
            except Exception:  # noqa: BLE001
                trozos_largo = None
        if trozos_largo is None and dur_total > largo * 1.6:   # video corto: SOLO la mejor parte (seguida)
            if progreso:
                progreso("Quedándome solo con la mejor parte del video…")
            try:
                fuente_amv, ini_tramo = preparar_tramo(ruta, largo * 1.4, an=analisis)
            except Exception:  # noqa: BLE001
                fuente_amv, ini_tramo = ruta, 0.0
        dur_fuente = info_video(fuente_amv)["duracion"]
        momentos_rel = []                                # los momentos que vio la IA, en segundos del tramo
        for m in (analisis or {}).get("momentos") or []:
            try:
                a0, a1 = float(m["inicio"]) - ini_tramo, float(m["fin"]) - ini_tramo
                if trozos_largo:                         # en la fuente armada con trozos: se busca su trozo
                    a0 = a1 = -1.0
                    for ta, tb, pos in trozos_largo:
                        if ta <= float(m["inicio"]) < tb:
                            a0 = pos + float(m["inicio"]) - ta
                            a1 = pos + min(float(m["fin"]), tb) - ta
                            break
            except (KeyError, TypeError, ValueError):
                continue
            if a1 > 0 and a0 < dur_fuente:
                momentos_rel.append(dict(m, inicio=max(0.0, a0), fin=min(dur_fuente, a1)))
        letra = None
        if letra_cancion:
            from tools import letras as LT
            letra, motivo = LT.de_cancion(ruta_m, progreso)
            if not letra:
                avisos_previos.append(f"No puse la letra de la canción porque {motivo}. Puse una frase en su lugar; "
                                      "para la letra elige una canción con voz (mándala con 📎 o ponla en tu carpeta musica/).")
        aj = ajustes or {}
        extra_amv = {k: aj[k] for k in ("ritmo_cortes", "escala_letras", "grado", "palabras_fijas", "plan_fijo")
                     if aj.get(k) is not None}
        carpeta = Path(salida) if salida else TRABAJO / "amv"
        carpeta.mkdir(parents=True, exist_ok=True)
        destino = carpeta / f"amv_{Path(ruta).stem[:30]}_{semilla}.mp4"
        r = MV.hacer_amv(fuente_amv, ruta_m, destino, frase=frase, largo=largo, progreso=progreso,
                         llm_json=llm_json, analisis=analisis, semilla=semilla, sin_texto=not con_letra, letra=letra,
                         momentos=momentos_rel, estilo_ref=estilo_ref, borrador=borrador, mezcla=mezcla, **extra_amv)
        r["letra_cancion"] = bool(letra)
        # Gemini revisa el video terminado y, si encuentra fallos, Luna lo rehace una vez corrigiéndolos
        if os.getenv("LUNA_REVISAR", "1") != "0" and salida is None:
            try:
                from tools import revisor
                if revisor.disponible():
                    rev = revisor.revisar(r["archivos"]["vertical"], progreso)
                    if rev:
                        r["revision"] = rev
                        evitar, arriba = revisor.ajustes(rev, r.get("guion", []))
                        if rev["nota"] < 7 and (evitar or arriba):
                            if progreso:
                                progreso(f"Gemini le puso {rev['nota']:.0f}/10: corrigiendo lo que encontró…")
                            r2 = MV.hacer_amv(fuente_amv, ruta_m, destino, frase=frase, largo=largo, progreso=progreso,
                                              llm_json=llm_json, analisis=analisis, semilla=semilla + 50,
                                              sin_texto=not con_letra, letra=letra, momentos=momentos_rel,
                                              evitar=evitar, texto_y=0.3 if arriba else None,
                                              estilo_ref=estilo_ref, mezcla=mezcla, **extra_amv)
                            r2["letra_cancion"], r2["revision"], r2["corregido"] = bool(letra), rev, True
                            r = r2
            except Exception as e:  # noqa: BLE001
                avisos_previos.append(f"No pude hacer la revisión con Gemini ({e.__class__.__name__}).")
        r["musica_desc"] = desc
        return r, avisos_previos, str(ruta), {}
    if ED is None:
        raise RuntimeError("Este diseño necesita tools/editor_video.py (cópialo a la carpeta tools). "
                           "El diseño «AMV al ritmo» funciona sin él.")
    if es_gameplay:
        if progreso:
            progreso("Buscando los mejores momentos de tu gameplay (quito lo aburrido)…")
        tramo, _inicio = tramo_gameplay(ruta, largo, an=analisis)
    else:
        tramo, _inicio = preparar_tramo(ruta, largo, an=analisis)
    if any(receta.values()) or traducir_a:
        tramo, av = preparar_receta(ED, tramo, receta, opciones, formatos, an_, llm_json, progreso, traducir_a,
                                    inicio=_inicio)
        avisos_previos += av
    dur = min(largo, info_video(tramo)["duracion"] or largo)
    if opciones.pop("frases_clave", False):
        try:
            from tools import estilo_frases as EF
            extra, av = EF.preparar(ED, tramo, llm_json, progreso=progreso)
            opciones.update(extra)
            avisos_previos += av
        except Exception as e:  # noqa: BLE001
            avisos_previos.append(f"No pude preparar las frases clave ({e.__class__.__name__}: {str(e)[:80]}).")
    if musica_ruta and uso_musica == "momento" and genero == "archivo":      # tu canción: solo su mejor parte
        try:
            from tools import letras as LT
            musica_ruta, _ini, _mot = LT.recortar_mejor_momento(musica_ruta, dur + 2, progreso)
            avisos_previos.append(f"Usé el mejor momento de tu canción: {_mot}" +
                                  (f" (desde el segundo {_ini:.0f})." if _ini else "."))
        except Exception as e:  # noqa: BLE001
            avisos_previos.append(f"No pude buscar el mejor momento de la canción ({e.__class__.__name__}).")
    if musica_ruta and genero == "archivo":
        opciones["musica"] = musica_ruta
    elif musica_ruta and genero != "ninguna":
        opciones["musica"] = musica_ruta
    elif genero in ritmos.GENERADORES:
        opciones["musica"] = ritmos.generar(genero, dur + 2, semilla=semilla)
    elif genero == "auto":
        try:
            from tools import modo_amv as MV
            ruta_m, _d, av = MV.resolver_musica("", None, dur, semilla=semilla)
            if ruta_m:
                opciones["musica"] = ruta_m
        except Exception:  # noqa: BLE001
            pass
    if stickers:
        opciones["stickers_extra"] = list(stickers)
    if salida:
        opciones["salida"] = str(salida)
    opciones["semilla"] = semilla
    r, avisos = editar_seguro(ED, tramo, formatos, opciones, progreso, llm_json, llm_vision)
    return r, avisos_previos + avisos, tramo, opciones


# ----------------------------------------------------------------------------
# Conversación (se conecta al chat de Luna)
# ----------------------------------------------------------------------------

class AsistenteEdicion:
    """Pregunta paso a paso. `handler` = LLMHandler (aporta _llm_vision, _llm_json, _estado, _r)."""

    def __init__(self, handler):
        self.h = handler
        self.reset()

    def reset(self):
        self.activo = False
        self.ruta = None
        self.an = {}
        self.lista = []
        self.diseno = None
        self.genero = None          # dembow | bachata | ninguna | auto | archivo | None (= el del diseño)
        self.musica_ruta = None
        self.musica_desc = ""
        self.musica_propia = False  # la canción es tuya (adjunta o de tu carpeta musica/)
        self.uso_musica = None      # None = preguntar | "momento" (mejor parte + letras) | "fondo" (solo de fondo)
        self.frase = None
        self.largo = LARGO_DEFECTO
        self.semilla = 7
        self.cola = []
        self.etapa = None
        self.previews = {}
        self.stickers = None
        self.aviso_stickers = ""
        self.con_letra = True       # «con letra» (subtítulos y textos) o «sin letra»
        self.letra_dicha = False    # ya lo dijiste en tu mensaje: no se pregunta
        self.voz = None             # música: None = decide el DJ, True = con voz, False = instrumental
        self.musica_top = []        # las 3 que recomendó el DJ
        self.perfil = None
        self.musica_auto = False    # la canción que pediste no estaba: el DJ eligió solo (no se pregunta)
        self.musica_paso = None     # None = preguntar | "ia" (canciones conocidas) | "dj" (libre) | "tengo"
        self.sugeridas = []
        self.estilo_ref = None      # plantilla copiada de un video de referencia
        self.ultimo_info = {}       # lo del último video (para 👍/👎)
        self.ajustes = {}           # botones rápidos y cambios a mano (línea de tiempo)
        self.ultimo_r = None
        self.letra_cancion = False  # «con letra» en un video sin charla = la letra de la canción de fondo, estilo AMV
        self.varios = 0             # video largo: cuántos edits (uno por cada parte)
        self.sesion = None          # editor por palabras (tools/editor_libre.py): versiones + deshacer
        self.ultimo_video = None    # el último video que te entregué (sobre ese se edita «con mis palabras»)
        self.clips_n = 0            # video largo -> N clips cortos verticales (tools/clips.py)
        self.portada = None         # None = preguntar | "titulo" | "sin" (sin texto) | "no" | "pedir_titulo"
        self.titulo_portada = ""    # el título que escribiste tú (si no, lo elige Luna)
        self.portada_inicio = False # además la pongo 0.5 s al inicio del video (TikTok/Reels la toman de portada)

    # -- utilidades
    @property
    def _ED(self):
        """El editor normal (None si falta tools/editor_video.py: el AMV funciona igual sin él)."""
        try:
            from tools import editor_video
            return editor_video
        except ImportError:
            return None

    def _r(self, texto, opciones=None, video=None, voz=None):
        return self.h._r(texto, opciones or [], video=video, voz=voz)

    def _estado(self, m):
        self.h._estado(m)

    def _llm(self):
        hay = getattr(self.h, "ia", bool(self.h.client))
        return (self.h._llm_json if hay else None), (self.h._llm_vision if hay else None)

    def _recomendado(self):
        return next((d for d in self.lista if d.get("recomendado")), self.lista[0])

    def _stickers(self):
        if self.stickers is None:
            self._estado("Buscando stickers virales del tema…")
            self.stickers, self.aviso_stickers = buscar_stickers_tema(self.an)
        return self.stickers

    def _genero_de(self, d):
        return self.genero or d["genero"]

    def acepta(self, archivos) -> bool:
        """¿Es para el asistente? Audio = la música que quieres; un video cuando te pedí el de referencia."""
        if not archivos:
            return False
        if self.etapa in ("referencia", "libre"):
            return True
        if self.etapa == "despues" and all(str(a).lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4",
                                                                       ".mov", ".mkv", ".webm", ".m4v"))
                                           for a in archivos):
            return True               # una imagen o un clip para meterle al video que acabo de hacer
        return all(str(a).lower().endswith(EXT_AUDIO) for a in archivos)

    def _leer_pedido(self, texto) -> list:
        """Lo que pediste junto al video (diseño, duración, letra, música). -> frases de lo entendido"""
        x = _n(texto)
        entendido = []
        claves = [("mezcla", "mezcla"), ("amv y cine", "mezcla"), ("amv cinemat", "mezcla"),
                  ("cinematico y amv", "mezcla"), ("combina", "mezcla"), ("amv", "amv"), ("cinemat", "cine"), ("pelicula", "cine"), ("gameplay", "gameplay"),
                  ("meme", "meme"), ("streamer", "meme"), ("frases", "frases"), ("hype", "hype")]
        pedido = next((d for k, d in claves if k in x), None)
        if "amv" in x and ("cine" in x or "pelicula" in x):            # «mezcla el AMV con lo cinemático»
            pedido = "mezcla"
        ids = [d["id"] for d in self.lista]
        if pedido and pedido not in ids:
            pedido = {"cine": "limpio", "hype": "amv", "frases": "limpio"}.get(pedido) if "limpio" in ids else None
            pedido = pedido if pedido in ids else None
        if pedido:
            for d in self.lista:
                d["recomendado"] = d["id"] == pedido
            entendido.append(f"diseño «{self._recomendado()['nombre']}»")
        m = re.search(r"(\d{1,3})\s*(s\b|seg|segundo)", x) or re.search(r"(\d)\s*min", x)
        n = None
        if m:
            n = int(m.group(1)) * (60 if "min" in m.group(0) else 1)
        elif "medio minuto" in x:
            n = 30
        elif re.search(r"\b(un|1) minuto\b", x):
            n = 60
        elif re.search(r"\bdos minutos\b", x):
            n = 120
        if n:
            self.largo = float(min(120, max(10, n)))
            entendido.append(f"que dure {int(self.largo)} s")
        if re.search(r"\bsin (letra|texto|subtitulo)", x):
            self.con_letra, self.letra_dicha = False, True
            entendido.append("sin letra")
        elif re.search(r"\bcon (letra|texto|subtitulo)", x):
            self.con_letra, self.letra_dicha = True, True
            entendido.append("con letra")
        if re.search(r"\bmejor momento\b|\bcoro\b", x) and self.musica_propia:
            self.uso_musica, self.con_letra, self.letra_dicha = "momento", True, True
            entendido.append("mejor momento de la canción con letras")
        elif re.search(r"\b(solo|nada mas) (la )?musica( de fondo)?\b|\bmusica de fondo\b|\bsolo de fondo\b", x):
            self.uso_musica = "fondo"
            if not self._es_charla():
                self.con_letra, self.letra_dicha = False, True
            entendido.append("solo música de fondo")
        g = next((g for g in ritmos.GENERADORES if g in x.split()), None)
        if g:
            self.genero = g
            entendido.append(f"música {g}")
        return entendido

    PROMPT_LIBRE = """Eres Luna, una IA que edita videos. El usuario te escribe en lenguaje normal mientras le haces
preguntas antes de editar su video. Entiende lo que pide y responde SOLO JSON:
{"largo": segundos o null, "diseno": "mezcla|amv|amv2|limpio|gameplay|hype|meme|cine|frases" o null,
 "letra": "con|sin" o null, "cancion": "título y artista si nombra una canción" o null,
 "musica": "buscar|sin|libre" o null, "grado": "oscuro|epico|anime|cine" o null, "ritmo": "rapido|lento" o null,
 "letras": "grandes|chicas" o null, "accion": "empezar|previews|personalizar|nada",
 "parecida": true si quiere música PARECIDA a esa canción (no la canción misma) o false,
 "modo_musica": "slowed|spedup|reverb" si pide la música lenta/slowed, acelerada/nightcore o con reverb, o null,
 "respuesta": "1-2 frases cortas y naturales en español respondiendo lo que dijo o preguntó"}
Reglas: "accion"="empezar" si pide que lo hagas/edites/armes; "previews" si quiere ver opciones o pruebas.
Nunca digas que ya editaste algo. No inventes canciones ni archivos: si nombra una canción, ponla en "cancion"."""

    def _interpretar(self, texto):
        """Lo que escribiste con tus palabras -> (entendido, acción, respuesta). Aplica los cambios."""
        x = _n(texto)
        entendido = self._leer_pedido(texto)
        entendido += self._leer_portada(texto)
        if re.search(r"subtitulos? (en|al) ingles|traducelo al ingles|en ingles", x):
            self.ajustes["traducir_a"] = "en"
            entendido.append("subtítulos en inglés")
        elif re.search(r"subtitulos? (en|al) espanol|traducelo al espanol|traduce(lo)?\b", x):
            self.ajustes["traducir_a"] = "es"
            entendido.append("subtítulos traducidos al español")
        accion, respuesta = None, ""
        if "preview" in x or "ver opciones" in x or "pruebas" in x:
            accion = "previews"
        elif "personaliz" in x:
            accion = "personalizar"
        elif re.search(r"\b(hazlo|haz|hacer|hace|hagas|edita|editalo|editar|empieza|empezar|comienza|dale|arma|"
                       r"armalo|crea|crealo|quiero que|ponte)\b", x):
            accion = "empezar"
        if re.search(r"\bmas oscur|\boscuro\b", x):
            self.ajustes["grado"] = "oscuro"
            entendido.append("color más oscuro")
        if re.search(r"\bmas rapid|cortes rapidos|mas cortes|mas movid", x):
            self.ajustes["ritmo_cortes"] = "denso"
            entendido.append("cortes más rápidos")
        elif re.search(r"\bmas lent|menos cortes|mas calmad|mas tranquil", x):
            self.ajustes["ritmo_cortes"] = "lento"
            entendido.append("cortes más lentos")
        if re.search(r"letras? mas grande|texto mas grande", x):
            self.ajustes["escala_letras"] = min(1.6, self.ajustes.get("escala_letras", 1.0) + 0.2)
            entendido.append("letras más grandes")
        elif re.search(r"letras? mas (chic|pequen)|texto mas (chic|pequen)", x):
            self.ajustes["escala_letras"] = max(0.6, self.ajustes.get("escala_letras", 1.0) - 0.2)
            entendido.append("letras más chicas")
        cancion = None
        mc = re.search(r"\b(?:con|ponle|pon|usa|usar)\s+(?:la\s+|el\s+)?(?:cancion|musica|tema|rola|song)\s+"
                       r"(?:de\s+)?(.{3,80})", texto, re.I)
        mc = mc or re.search(r"\b(?:cancion|musica|tema|rola|song)\s+(?:se\s+llama|que\s+se\s+llama|es|sera|seria)\s+"
                             r"(?:la\s+de\s+|de\s+)?(.{3,80})", texto, re.I)
        parecida = False
        mp = re.search(r"\b(?:parecid[ao]s?|similar(?:es)?|al estilo de|estilo de|del estilo de|"
                       r"(?:tipo|como)(?=\s+(?:la\s+de|la\s+cancion|el\s+tema)\b))\s+(?:a\s+)?"
                       r"(?:la\s+de\s+|la\s+cancion\s+|el\s+tema\s+|la\s+musica\s+|esta\s+:?\s*)?(.{3,80})",
                       texto, re.I)
        if mp and re.search(r"\b(musica|cancion|tema|rola|song|beat|ritmo)\b", x):
            cancion, parecida = mp.group(1).strip(" .?!¿¡\"'«»"), True
        elif mc:
            cancion = mc.group(1).strip(" .?!¿¡\"'«»")
        from tools import musica as MU
        modo_m = MU.modo_de_texto(texto) if re.search(r"\b(musica|cancion|tema|rola|song|version)\b|slowed|"
                                                      r"sped ?up|nightcore|reverb", x) else None
        jl, _ = self._llm()
        if jl is not None and (not entendido and not accion or len(x.split()) >= 7 or "?" in texto):
            try:
                d = jl(self.PROMPT_LIBRE, json.dumps({"etapa": self.etapa, "mensaje": texto,
                                                      "disenos": [x_["id"] for x_ in self.lista]},
                                                     ensure_ascii=False), 600) or {}
            except Exception:  # noqa: BLE001
                d = {}
            if isinstance(d, dict):
                respuesta = str(d.get("respuesta") or "")[:300]
                if d.get("largo") and not any(e.startswith("que dure") for e in entendido):
                    try:
                        self.largo = float(min(120, max(10, int(float(d["largo"])))))
                        entendido.append(f"que dure {int(self.largo)} s")
                    except (TypeError, ValueError):
                        pass
                ids = [x_["id"] for x_ in self.lista]
                dis = {"cine": "limpio", "frases": "limpio"}.get(d.get("diseno"), d.get("diseno"))
                if dis in ids and not any(e.startswith("diseño") for e in entendido):
                    for x_ in self.lista:
                        x_["recomendado"] = x_["id"] == dis
                    entendido.append(f"diseño «{self._recomendado()['nombre']}»")
                if d.get("letra") in ("con", "sin") and not self.letra_dicha:
                    self.con_letra, self.letra_dicha = d["letra"] == "con", True
                    entendido.append(f"{d['letra']} letra")
                if d.get("grado") in ("oscuro", "epico", "anime", "cine") and "grado" not in self.ajustes:
                    self.ajustes["grado"] = d["grado"]
                    entendido.append(f"color {d['grado']}")
                if d.get("ritmo") in ("rapido", "lento") and "ritmo_cortes" not in self.ajustes:
                    self.ajustes["ritmo_cortes"] = "denso" if d["ritmo"] == "rapido" else "lento"
                    entendido.append(f"cortes más {'rápidos' if d['ritmo'] == 'rapido' else 'lentos'}")
                if d.get("musica") == "sin":
                    self.genero, self.musica_ruta = "ninguna", None
                    entendido.append("sin música")
                elif d.get("musica") == "libre":
                    self.musica_paso = "dj"
                elif d.get("musica") == "buscar":
                    self.musica_paso = "ia"
                cancion = cancion or (str(d["cancion"]).strip() if d.get("cancion") else None)
                parecida = parecida or d.get("parecida") is True
                modo_m = modo_m or (d.get("modo_musica") if d.get("modo_musica") in MU.MODOS_AUDIO else None)
                if not accion and d.get("accion") in ("empezar", "previews", "personalizar"):
                    accion = d["accion"]
        if cancion:                                             # quita «en slowed», «sped up»… del nombre
            cancion = re.sub(r"\s*\b(?:en (?:version )?)?(?:slowed(?:\s*\+?\s*(?:and\s+)?reverb)?|sped ?up|speed ?up|"
                             r"nightcore|con reverb|con eco|reverb|(?:mas )?lenta|acelerada|ralentizada)\b\s*", " ",
                             cancion, flags=re.I).strip(" ,.")
        if cancion and re.fullmatch(r"(?:como|la que|lo que|que|cualquier(?:a)?|una|algo)?\s*(?:tu )?(?:quieras|sea|"
                                    r"elijas|prefieras|cualquiera|buena|que pegue|que quede bien)?\s*", _n(cancion)):
            desc_otra = self._musica_sola()                     # «pon la música que quieras»
            entendido.append(f"música: {desc_otra}")
            cancion = None
        if cancion:                                             # la canción que nombraste
            ruta, desc, avisos = None, "", []
            if not parecida:                                    # 1) ¿la tienes en tu PC?
                self._estado(f"Buscando «{cancion}»…")
                try:
                    from tools import modo_amv as MV
                    ruta, desc, avisos = MV.resolver_musica(cancion, None, self.largo, semilla=self.semilla)
                except Exception as e:  # noqa: BLE001
                    avisos = [f"(falló la búsqueda: {e})"]
                    try:
                        loc = MU.buscar_local(cancion)
                        if loc:
                            ruta, desc = loc[0]["ruta"], f"«{loc[0]['titulo']}» de tu PC"
                    except Exception:  # noqa: BLE001
                        pass
                if ruta and modo_m:
                    ruta = MU.modificar(ruta, modo_m)
                    desc += {"slowed": " (slowed + reverb)", "spedup": " (sped up)", "reverb": " (con reverb)"}[modo_m]
            if ruta:
                self.musica_ruta, self.genero, self.musica_desc = ruta, "archivo", desc
                self.musica_auto = False
                entendido.append(f"música {desc}")
            else:                                               # 2) música PARECIDA (libre o hecha por Luna)
                self._estado(f"Buscando música parecida a «{cancion}»…")
                try:
                    ruta, desc = MU.parecida(cancion, max(self.largo, 60.0), llm_json=jl, semilla=self.semilla,
                                             modo=modo_m)
                except Exception:  # noqa: BLE001
                    ruta, desc = None, ""
                intro = "" if parecida else f"«{cancion}» no está en tu PC (no bajo canciones de YouTube), así que "
                if ruta:
                    self.musica_ruta, self.genero, self.musica_desc = ruta, "archivo", desc
                    self.musica_auto = True
                    entendido.append(f"{intro}uso música parecida a «{cancion}»: {desc}")
                else:                                           # 3) el DJ elige según el video
                    desc_otra = self._musica_sola()
                    entendido.append(f"{intro}no supe su estilo, así que uso {desc_otra}")
        elif modo_m and self.musica_ruta:                       # «ponla en slowed» con la música que ya tenías
            self.musica_ruta = MU.modificar(self.musica_ruta, modo_m)
            entendido.append({"slowed": "música en slowed + reverb", "spedup": "música sped up",
                              "reverb": "música con reverb"}[modo_m])
        return entendido, accion, respuesta

    def _libre(self, texto, etapa):
        """Responde a lo que escribiste con tus palabras en cualquier pregunta. None = no entendí nada."""
        entendido, accion, respuesta = self._interpretar(texto)
        if not entendido and not accion and not respuesta:
            return None
        partes = []
        if entendido:
            partes.append("Perfecto 👌 Entendí: " + ", ".join(entendido) + ".")
        if respuesta and (not entendido or "?" in texto):
            partes.append(respuesta)
        pref = "\n".join(partes)
        if etapa == "despues":
            if not entendido:
                return None
            return self._con_prefijo(self._final(), pref + " Lo rehago con eso.")
        if any(e.startswith("diseño") for e in entendido) and etapa != "modo":
            self.diseno = self._recomendado()
        if accion == "previews":
            return self._con_prefijo(self._hacer_previews(), pref)
        if accion == "personalizar":
            self.cola = [c for c in ["largo", "diseno", "letra", "musica"]
                         if not (c == "largo" and any(e.startswith("que dure") for e in entendido))
                         and not (c == "diseno" and any(e.startswith("diseño") for e in entendido))]
            return self._con_prefijo(self._siguiente(), pref)
        if accion == "empezar" and etapa == "modo":
            self.diseno = self._recomendado()
            self.cola = ["letra", "musica", "texto"]            # antes de editar SIEMPRE se pregunta
            return self._con_prefijo(self._siguiente(), pref + "\nAntes de editar te hago unas preguntas rápidas.")
        if etapa in ("letra", "largo", "diseno") and (accion == "empezar" or
                                                       (etapa == "letra" and self.letra_dicha) or
                                                       (etapa == "largo" and any(e.startswith("que dure") for e in entendido))):
            if etapa == "diseno" and not self.diseno:
                self.diseno = self._recomendado()
            return self._con_prefijo(self._siguiente(), pref)
        if etapa == "modo":
            return self._r(pref + "\n\n¿Cómo lo hacemos?", self._chips_modo())
        return self._con_prefijo(self._preguntar(etapa), pref)

    # -- paso 1: mirar y proponer
    def _musica_sola(self) -> str:
        """Sin preguntarte: el DJ de Luna elige la música que mejor pega con el video. -> lo que va a usar."""
        self.musica_ruta, self.genero, self.musica_desc, self.musica_paso = None, "dj", "", None
        self.musica_auto = True
        return ("la que elija el DJ de Luna según el video (de tu carpeta musica/, música libre de Jamendo "
                "o un ritmo que hago yo)")

    def iniciar(self, ruta, texto=""):
        self.reset()
        self.activo, self.ruta = True, str(ruta)
        libres = limpiar_temporales()
        self._estado("Mirando tu video…")
        _, vision = self._llm()
        self.an = mirar_video(self.ruta, vision, self._estado)
        try:
            self.an = afinar_tipo(self.ruta, self.an)            # podcast, tutorial, receta, vlog…
        except Exception:  # noqa: BLE001
            pass
        self.lista = disenos(self.an, giphy=bool(os.getenv("GIPHY_API_KEY") or os.getenv("KLIPY_API_KEY")))
        try:
            from tools import gustos
            fav = gustos.favorito("diseno", [d["id"] for d in self.lista])
            if fav:
                for d in self.lista:
                    d["recomendado"] = d["id"] == fav
        except Exception:  # noqa: BLE001
            pass
        entendido = self._interpretar(texto)[0] if texto and texto.strip() else []
        rec = self._recomendado()
        info = info_video(self.ruta)
        an = self.an
        juego = "" if an["juego"] in ("ninguno", "") else f" de {an['juego'].title()}"
        partes = [f"Ya miré «{os.path.basename(self.ruta)}» 👀 ({info['duracion']:.0f} s)."]
        if an.get("resumen"):
            partes.append(f"Lo que veo: {an['resumen']}")
        partes.append(f"Me parece un video{juego} de {nombre_tipo(an['tipo'])} con ambiente de {an['ambiente']}."
                      + ("" if an["fuente"] in ("ia", "gemini") else " (No pude usar la visión de la IA, lo deduje por el audio y el nombre.)"))
        if an.get("error_vision") and an["fuente"] != "gemini":
            partes.append(f"⚠️ Por qué no usé Gemini: {an['error_vision']}.")
        if an.get("momentos"):
            top = sorted(an["momentos"], key=lambda m: -float(m.get("intensidad") or 0))[:3]
            partes.append("Lo mejor: " + "; ".join(f"{_mmss(m.get('inicio'))} {m.get('que_pasa', '')}" for m in top) + ".")
        if libres < 3:
            partes.append(f"⚠️ Tu disco tiene solo {libres:.1f} GB libres: así los videos fallan a la mitad "
                          "(«No space left on device»). Libera espacio (vacía la papelera, borra descargas o videos "
                          "viejos) antes de que edite.")
        if entendido:
            partes.append("Entendido lo que me pediste: " + ", ".join(entendido) + " ✔")
        else:
            partes.append(f"Te recomiendo el diseño «{rec['nombre']}» y un video final corto de unos "
                          f"{int(self.largo)} s (me quedo con lo mejor).")
        if info["duracion"] > VIDEO_LARGO:
            m = info["duracion"] / 60
            if an.get("partes_analizadas"):
                partes.append(f"Como es largo, Gemini lo vio por partes de 20 min ({an['partes_analizadas']} partes).")
            partes[-1:] = [] if not entendido else partes[-1:]
            partes.append(f"Tu video dura {m:.0f} min 🎞️. ¿Qué hago con él?\n"
                          f"⚡ Un edit corto: reviso los {m:.0f} min completos y me quedo con lo mejor.\n"
                          "🎬 Varios edits: lo parto en 3 y hago un edit de cada parte (tarda 3 veces más).\n"
                          "📺 Un resumen de 2–3 min con los mejores momentos, en orden y con su sonido.\n"
                          "✂️ Solo una parte: me dices de qué minuto a qué minuto.")
            self.etapa = "video_largo"
            return self._r("\n\n".join(partes), self._chips_largo(),
                           voz=f"Tu video dura {m:.0f} minutos. ¿Hago un edit corto con lo mejor, varios edits, un "
                               "resumen o solo una parte?")
        partes.append("¿Cómo lo hacemos?")
        self.etapa = "modo"
        return self._r("\n\n".join(partes), self._chips_modo(),
                       voz=f"Ya miré tu video. Te recomiendo el diseño {rec['nombre']}. ¿Lo hago ya o quieres ver unos previews?")

    def _chips_largo(self):
        return [_opc("⚡ 1 edit corto con lo mejor de todo", "largo uno"),
                _opc("🎬 3 edits, uno por cada parte", "largo varios"),
                _opc("📱 Clips cortos para TikTok/Reels", "largo clips"),
                _opc("📺 Resumen de 2–3 min", "largo resumen"), _opc("✂️ Solo una parte", "largo parte"),
                _opc("🛠️ Editar con mis palabras", "editar palabras"), _opc("❌ Cancelar", "cancelar")]

    def _video_largo(self, x, texto):
        dur = info_video(self.ruta)["duracion"]
        from tools import editor_libre as EL
        a, b = EL._rango(EL._n(texto))
        if a is not None and b is not None:                   # «del 12:30 al 14:00»
            b = min(b, dur)
            if b - a < 3:
                return self._r("Ese trozo es muy corto. Dime otro, por ejemplo «del 12:30 al 14:00».", self._chips_largo())
            self._estado(f"Cortando del {_mmss(a)} al {_mmss(b)}…")
            parte = cortar_parte(self.ruta, a, b)
            r = self.iniciar(parte)
            return self._con_prefijo(r, f"✂️ Me quedo solo con {_mmss(a)}–{_mmss(b)} ({(b - a) / 60:.1f} min).")
        if x == "largo clips" or re.search(r"\bclips?\b|\bshorts\b", x):     # «sácale 5 clips»
            m = re.search(r"\b([2-9]|10)\b", x)
            self.clips_n = int(m.group(1)) if m else 5
            self.cola = []
            return self._con_prefijo(self._siguiente(),
                                     f"📱 Perfecto: busco los {self.clips_n} mejores momentos (20–60 s cada uno, "
                                     "empiezan y terminan en frase completa), los paso a vertical siguiendo a la "
                                     "persona, les quito los «eh» y les pongo subtítulos.")
        if x == "largo uno" or (re.search(r"\b(uno|un edit|corto|lo mejor)\b", x) and "varios" not in x
                                 and not re.search(r"\b([2-5]|dos|tres|cuatro|cinco) edits\b|cada parte", x)):
            self.varios = 0
            self.etapa = "modo"
            return self._r(f"Perfecto ⚡ Reviso los {dur / 60:.0f} min completos y me quedo con los mejores momentos "
                           f"para un edit de unos {int(self.largo)} s.\n\n¿Cómo lo hacemos?", self._chips_modo())
        x = re.sub(r"\bdos\b", "2", re.sub(r"\btres\b", "3", re.sub(r"\bcuatro\b", "4", re.sub(r"\bcinco\b", "5", x))))
        if x == "largo varios" or "varios" in x or re.search(r"\b[2-5] edits\b|cada parte", x):
            m = re.search(r"\b([2-5])\b", x)
            self.varios = int(m.group(1)) if m and x != "largo varios" else 3
            ps = partes_iguales(dur, self.varios)
            self.etapa = "modo"
            return self._r(f"Perfecto 🎬 Haré {self.varios} edits, cada uno con lo mejor de su parte:\n" +
                           "\n".join(f"  {k + 1}) {_mmss(a)}–{_mmss(b)}" for k, (a, b) in enumerate(ps)) +
                           "\n\n¿Cómo lo hacemos? (el diseño y la música que elijas valen para los "
                           f"{self.varios})", self._chips_modo())
        if x == "largo resumen" or "resumen" in x:
            return self._resumen()
        if x == "largo parte" or "parte" in x:
            return self._r("✂️ Escríbeme de qué minuto a qué minuto, por ejemplo «del 12:30 al 14:00».",
                           [_opc("↩️ Volver", "largo volver")])
        if self._es_pedido_musica(x):                          # «música parecida a Gold», «en slowed»…
            pass
        elif self._es_orden_libre(texto, "modo"):
            return self._entrar_libre(self.ruta, texto)
        if self._es_texto_libre(x, "video_largo"):                # «la música se llama Spandau Ballet - Gold»
            entendido, _accion, respuesta = self._interpretar(texto)
            if not entendido and self.musica_ruta and re.search(r"\b(musica|cancion|tema|rola)\b", x):
                entendido = [f"ya tengo la música {self.musica_desc or Path(self.musica_ruta).stem} y la uso"]
            if entendido or respuesta:
                return self._r((respuesta + "\n\n" if respuesta else "") +
                               ("Entendido: " + ", ".join(entendido) + " ✔\n\n" if entendido else "") +
                               "Ahora dime: ¿qué hago con tu video largo?", self._chips_largo())
        return self._r("¿Qué hago con tu video largo?", self._chips_largo())

    def _clips(self):
        """Video largo -> varios clips cortos verticales listos para subir."""
        from tools import clips as CL
        n, self.clips_n = self.clips_n, 0
        jl, jv = self._llm()
        try:
            res = CL.hacer_clips(self.ruta, n=n, llm_json=jl, llm_vision=jv, progreso=self._estado,
                                 portada=self.portada in ("titulo", "sin"))
        except Exception as e:  # noqa: BLE001
            self.etapa = "video_largo"
            return self._r(f"No pude sacar los clips: {e}", self._chips_largo())
        if not res["clips"]:
            self.etapa = "video_largo"
            return self._r("No pude sacar clips de este video 😕\n" + "\n".join(res["avisos"][:4]), self._chips_largo())
        lineas = [f"Listo ✨ {len(res['clips'])} clips verticales (" +
                  ("momentos elegidos por la IA" if res.get("metodo") == "ia" else "momentos elegidos por el audio")
                  + f"), en la carpeta:\n{res['carpeta']}", ""]
        for k, c in enumerate(res["clips"], 1):
            lineas.append(f"{k}) {_mmss(c['inicio'])}–{_mmss(c['fin'])} · «{c.get('titulo') or 'momento'}»\n   {c['archivo']}"
                          + (f"\n   🖼️ {c['portada']}" if c.get("portada") else ""))
        lineas += [f"Aviso: {a}" for a in res["avisos"][:6]]
        self.ultimo_video = res["clips"][0]["archivo"]
        self.etapa, self.activo = "despues", True
        return self._r("\n".join(lineas), [_opc("🛠️ Editar con mis palabras", "editar palabras"),
                                           _opc("✂️ Editar otro video", "editar_video")],
                       video=res["clips"][0]["archivo"])

    def _resumen(self):
        try:
            ruta, trozos = resumen_mejores(self.ruta, self.an, 150.0, self._estado)
        except Exception as e:  # noqa: BLE001
            return self._r(f"No pude armar el resumen: {e}", self._chips_largo())
        total = sum(b - a for a, b, _q in trozos)
        lista = "\n".join(f"  • {_mmss(a)} {q}".rstrip() for a, b, q in trozos[:12])
        r = self._entrar_libre(ruta)
        r["texto"] = (f"📺 Resumen listo: {_mmss(total)} con {len(trozos)} momentos, en orden y con su sonido:\n{lista}"
                      f"\n\nAhora puedo seguir sobre el resumen: «hazlo vertical», «ponle música», «ponle subtítulos», "
                      f"«quita del 0:40 al 0:55»… o tocar 🎬 para hacerle un edit con diseño.")
        r["video"] = ruta
        return r

    def _chips_modo(self):
        chips = [_opc("⚡ Hazlo ya así", "ya"), _opc("👀 Ver 3 previews de 30 s", "previews"),
                 _opc("✏️ Personalizar", "personalizar"), _opc("🛠️ Editar con mis palabras", "editar palabras"),
                 _opc("🎨 Copiar el estilo de un video", "copiar estilo")]
        try:
            from tools import estilo_referencia as ER
            for i, e in enumerate(ER.listar()[:3], 1):
                if not self.estilo_ref or e["nombre"] != self.estilo_ref["nombre"]:
                    chips.append(_opc(f"🎨 Como «{e['nombre'][:18]}»", f"estilo guardado {i}"))
        except Exception:  # noqa: BLE001
            pass
        return chips + [_opc("❌ Cancelar", "cancelar")]

    # -- respuestas
    def responder(self, texto, archivos=None):
        """Devuelve la respuesta, o None si lo que dijiste no es para el asistente (sigue el chat normal)."""
        x = _n(texto)
        if self.etapa == "referencia" and archivos:             # el video cuyo estilo quieres copiar
            from tools import estilo_referencia as ER
            try:
                self.estilo_ref = ER.analizar(archivos[0], self._estado)
            except Exception as e:  # noqa: BLE001
                return self._r(f"No pude estudiar ese video ({e}). Mándame otro o sigue sin copiar estilo.",
                               self._chips_modo())
            self.etapa = "modo"
            return self._r(f"🎨 Estilo copiado y guardado como «{self.estilo_ref['nombre']}»: "
                           f"{ER.describir(self.estilo_ref)}.\n\nLo uso en este edit (ritmo de cortes y colores). "
                           "¿Cómo lo hacemos?", self._chips_modo())
        audio = [a for a in (archivos or []) if str(a).lower().endswith(EXT_AUDIO)]
        if audio and self.etapa == "libre" and not texto.strip():
            texto, x = "ponle esta musica", "ponle esta musica"
        if audio and self.etapa != "libre":
            self.musica_ruta, self.genero = audio[0], "archivo"
            self.musica_propia, self.uso_musica = True, None
            self.musica_desc = "tu archivo " + Path(audio[0]).name
            if self.etapa == "musica":
                return self._con_prefijo(self._siguiente(), f"Listo, uso {self.musica_desc}.")
            if self.etapa == "despues":
                return self._final()
            return self._con_prefijo(self._preguntar(self.etapa), f"Guardé {self.musica_desc} para el video.")
        if any(k in x for k in ("cancelar", "cancela", "olvidalo", "salir")) and self.etapa != "despues":
            self.reset()
            return self._r("Listo, lo dejamos así. Cuando quieras, mándame otro video.",
                           [_opc("✂️ Editar un video", "editar_video")])
        etapa = self.etapa
        if etapa == "referencia":
            self.etapa = "modo"
            return self._r("¿Cómo lo hacemos?", self._chips_modo())
        if etapa == "libre":
            return self._en_libre(texto, x, archivos or [])
        if x == "editar palabras" and etapa == "video_largo":
            return self._entrar_libre(self.ruta)
        if etapa == "video_largo":
            return self._video_largo(x, texto)
        if etapa == "despues" and (x == "hacer portada" or re.search(r"\b(portada|miniatura)\b", x)):
            return self._despues(x)
        if x == "editar palabras" and etapa in ("modo", "despues"):
            return self._entrar_libre(self._base_libre(etapa))
        if etapa in ("modo", "diseno", "letra", "largo") and self._es_pedido_musica(x):   # aún no hay video hecho
            entendido, _accion, respuesta = self._interpretar(texto)
            if entendido:
                return self._con_prefijo(self._preguntar(etapa) if etapa != "modo" else
                                         self._r("¿Cómo lo hacemos?", self._chips_modo()),
                                         "Perfecto 👌 " + ", ".join(entendido) + ".")
        if etapa in ("modo", "despues") and self._es_orden_libre(texto, etapa):
            return self._entrar_libre(self._base_libre(etapa), texto, archivos or [])
        if etapa in ("modo", "diseno", "letra", "largo", "despues") and self._es_texto_libre(x, etapa):
            r = self._libre(texto, etapa)
            if r is not None:
                return r
        if etapa == "modo":
            return self._modo(x)
        if etapa == "diseno":
            return self._elegir_diseno(x)
        if etapa == "musica":
            return self._elegir_musica(x, texto)
        if etapa == "letra":
            return self._elegir_letra(x)
        if etapa == "uso_musica":
            return self._elegir_uso_musica(x)
        if etapa == "portada":
            return self._elegir_portada(x, texto)
        if etapa == "portada_despues":
            return self._portada_despues(x, texto)
        if etapa == "texto":
            return self._elegir_texto(x, texto)
        if etapa == "largo":
            return self._elegir_largo(x)
        if etapa == "despues":
            return self._despues(x)
        self.reset()
        return self._r("Se me perdió el hilo. Mándame el video otra vez y empezamos de nuevo.")

    @staticmethod
    def _es_pedido_musica(x) -> bool:
        """¿Hablas de QUÉ música usar (una canción, una parecida, slowed…) y no de editar el video?"""
        if not re.search(r"\b(musica|cancion|tema|rola|song)\b", x):
            return False
        return bool(re.search(r"parecid|similar|estilo de|tipo la de|como la de|se llama|\bes\b|slowed|sped ?up|"
                              r"nightcore|reverb|(?<!camara )\b(lenta|acelerada)\b|\bde\s+\w+\s+\w+|"
                              r"\b(ponle|pon|usa|quiero|busca|buscame|dame)\b", x))

    def _es_texto_libre(self, x, etapa):
        """¿Lo escribiste con tus palabras (y no es un botón)?"""
        botones = {"ya", "previews", "personalizar", "copiar estilo", "editar palabras", "largo uno", "largo varios",
                   "largo resumen", "largo parte", "largo volver", "volver", "con letra", "sin letra", "me gusto",
                   "no me gusto", "otra version", "cambiar musica", "exportar", "intro 3d", "rehacer con cambios",
                   "editar video", "musica ia", "musica tengo", "musica dj", "musica volver", "uso momento", "uso fondo",
                   "portada titulo", "portada sin texto", "portada mi titulo", "portada inicio", "portada no",
                   "hacer portada"}
        if not x or x in botones or x.startswith(("ajuste ", "estilo guardado ")) or x.isdigit():
            return False
        if etapa == "diseno" and any(x == d["id"] for d in self.lista):
            return False
        return len(x.split()) >= 3 or bool(re.search(r"\d", x))

    @staticmethod
    def _con_prefijo(r, texto):
        r["texto"] = texto + "\n\n" + r["texto"]
        return r

    def _modo(self, x):
        if x == "copiar estilo":
            self.etapa = "referencia"
            return self._r("🎨 Mándame con el clip 📎 un edit que te guste (por ejemplo uno de tus videos de ejemplo). "
                           "Estudio su ritmo de cortes, sus colores y, con Gemini, sus letras y transiciones, y edito "
                           "tu video con ese estilo. Queda guardado para la próxima.", [_opc("↩️ Volver", "volver")])
        m = re.fullmatch(r"estilo guardado (\d)", x)
        if m:
            from tools import estilo_referencia as ER
            lista = ER.listar()
            if 0 < int(m.group(1)) <= len(lista):
                self.estilo_ref = lista[int(m.group(1)) - 1]
                return self._r(f"🎨 Uso el estilo «{self.estilo_ref['nombre']}»: {ER.describir(self.estilo_ref)}.\n\n"
                               "¿Cómo lo hacemos?", self._chips_modo())
        if "ya" in x.split() or "hazlo" in x or "asi" in x:
            self.diseno = self._recomendado()
            self.cola = ["letra", "musica", "texto"]           # la música SIEMPRE se pregunta
            return self._siguiente()
        if "preview" in x or "ver" in x.split():
            return self._hacer_previews()
        if "personal" in x:
            self.cola = ["largo", "diseno", "letra", "musica"]
            return self._siguiente()
        return self._r("No te entendí 😅 Elige una opción:", self._chips_modo()[:3])

    def _es_charla(self):
        """Alguien hablando a cámara: ahí «con letra» son subtítulos de lo que dice."""
        return self.an.get("tipo") in ("charla", "podcast", "tutorial", "vlog", "receta", "producto", "educativo")

    def _aplicar_letra(self):
        """Con letra (y no es una charla) -> AMV con la letra de la canción de fondo, detrás de los personajes."""
        self.letra_cancion = False
        if not self.letra_dicha or not self.con_letra or self._es_charla():
            return
        if es_amv(self.diseno):                                # ya eligió un diseño AMV (AMV + cine, oscuro…)
            amv = self.diseno
        else:
            amv = next((d for d in self.lista if d["id"] == "mezcla"), None) or \
                next((d for d in self.lista if d["id"] == "amv"), None)
        if amv is None:
            return
        self.diseno, self.letra_cancion, self.frase = amv, True, None
        if self.voz is None:
            self.voz = True                                    # la canción tiene que tener voz para tener letra
        if not self.musica_ruta and self.genero not in (None, "dj", "archivo"):
            self.genero = None                                 # la generada no tiene letra: que elija el DJ con voz
        self.cola = [c for c in self.cola if c != "texto"]

    def _siguiente(self):
        self._aplicar_letra()
        while self.cola and ((self.cola[0] == "texto" and (not es_amv(self.diseno) or not self.con_letra
                                                           or self.letra_cancion))
                             or (self.cola[0] == "letra" and self.letra_dicha)
                             or (self.cola[0] == "musica" and (((self.diseno or {}).get("opciones") or {}).get("audio_original")
                                                               or (self.diseno or {}).get("id") in ("podcast", "podcast_memes")))
                             or (self.cola[0] == "musica" and (self.musica_ruta or self.musica_auto or (self.genero and self.genero != "dj")))):
            self.cola.pop(0)
        if self.musica_ruta and self.musica_propia and self.genero == "archivo" and self.uso_musica is None:
            if self._es_charla():                                  # hablan en el video: la música solo va de fondo
                self.uso_musica = "fondo"
            elif self.letra_dicha:                                 # ya dijiste con/sin letra: eso decide
                self.uso_musica = "momento" if self.con_letra else "fondo"
            else:
                self.cola = [c for c in self.cola if c != "letra"]
                return self._preguntar("uso_musica")
        if not self.cola and self.portada in (None, "pedir_titulo"):
            return self._preguntar("portada")                      # opcional: ¿le hago portada?
        if not self.cola:
            return self._final()
        return self._preguntar(self.cola.pop(0))

    # -- portada (opcional)
    CHIPS_PORTADA = (("🖼️ Sí, con título", "portada titulo"), ("✍️ Con mi título", "portada mi titulo"),
                     ("🖼️ Sí, sin texto", "portada sin texto"), ("▶️ Sí, y ponla al inicio", "portada inicio"),
                     ("🚫 Sin portada", "portada no"))

    def _elegir_portada(self, x, texto):
        if self.portada == "pedir_titulo" and not x.startswith("portada "):
            titulo = texto.strip().strip("\"'«»“”")[:60]
            if not titulo:
                return self._r("✍️ Escríbeme el título de la portada.", [_opc("🤖 Mejor elígelo tú", "portada titulo")])
            self.titulo_portada, self.portada = titulo, "titulo"
            return self._siguiente()
        if x == "portada no" or re.search(r"\b(sin portada|no quiero|no gracias|nada)\b", x) or x in ("no", "nop"):
            self.portada = "no"
        elif x == "portada sin texto" or "sin texto" in x or "sin titulo" in x:
            self.portada = "sin"
        elif x == "portada mi titulo" or "mi titulo" in x or "yo escribo" in x:
            self.portada = "pedir_titulo"
            return self._r("✍️ Escríbeme el título que quieres en la portada (corto, por ejemplo «EL MEJOR TRUCO»).",
                           [_opc("🤖 Mejor elígelo tú", "portada titulo"), _opc("🚫 Sin portada", "portada no")])
        elif x == "portada inicio" or "inicio" in x or "principio" in x:
            self.portada, self.portada_inicio = "titulo", True
        elif x == "portada titulo" or re.search(r"\b(si|dale|con titulo|claro|ok|va)\b", x):
            self.portada = "titulo"
        else:
            return self._preguntar("portada")
        return self._siguiente()

    def _portada_despues(self, x, texto):
        """Portada para el video que ya te entregué (sin volver a editarlo)."""
        if self.portada == "pedir_titulo" and not x.startswith("portada "):
            self.titulo_portada, self.portada = texto.strip().strip("\"'«»“”")[:60], "titulo"
        elif x == "portada mi titulo":
            self.portada = "pedir_titulo"
            return self._r("✍️ Escríbeme el título de la portada.", [_opc("🤖 Mejor elígelo tú", "portada titulo")])
        elif x == "portada sin texto":
            self.portada = "sin"
        elif x == "portada inicio":
            self.portada, self.portada_inicio = "titulo", True
        elif x == "portada no":
            self.portada, self.etapa = "no", "despues"
            return self._r("Ok, sin portada 👍", [_opc("✂️ Editar otro video", "editar_video")])
        else:
            self.portada = "titulo"
        lineas, video = self._hacer_portada(self.ultimo_video)
        self.etapa = "despues"
        self.ultimo_video = video
        return self._r("Listo 🖼️\n" + "\n".join(lineas or ["No pude hacer la portada."]),
                       [_opc("🔁 Otra versión", "otra version"), _opc("🛠️ Editar con mis palabras", "editar palabras"),
                        _opc("✂️ Editar otro video", "editar_video")], video=video)

    def _leer_portada(self, texto) -> list:
        """«con portada», «sin portada», «portada que diga EL MEJOR GOL», «portada al inicio»."""
        x = _n(texto)
        if re.search(r"\bsin portada\b|\bno (le )?(pongas|hagas) (la )?portada", x):
            self.portada = "no"
            return ["sin portada"]
        if not re.search(r"\b(portada|miniatura|thumbnail)\b", x):
            return []
        m = re.search(r"(?:portada|miniatura|thumbnail)[^\n]*?(?:que diga|con el titulo|titulo)\s*[:«\"']?\s*"
                      r"([^\"»\n]{2,60})", texto, re.I)
        if m:
            self.titulo_portada = m.group(1).strip(" .\"'«»")
        self.portada = "sin" if re.search(r"portada sin (texto|titulo)", x) else "titulo"
        if re.search(r"portada al (inicio|principio)|al (inicio|principio) la portada", x):
            self.portada_inicio = True
        return ["con portada" + (f" «{self.titulo_portada}»" if self.titulo_portada else "")
                + (" al inicio" if self.portada_inicio else "")]

    def _hacer_portada(self, destino, palabras=None) -> tuple:
        """-> (lineas, video). Crea la portada vertical y la horizontal; si pediste, la pone al inicio del video."""
        if self.portada not in ("titulo", "sin") or not destino or not os.path.exists(destino):
            return [], destino
        try:
            from tools import portada as PO
            jl, _ = self._llm()
            titulo = ""
            if self.portada == "titulo":
                titulo = self.titulo_portada or PO.titulo_sugerido(self.an, palabras, jl, self.ruta)
            self._estado("Haciendo la portada…")
            res = PO.crear(destino, titulo, Path(destino).parent, formatos=("vertical", "horizontal"),
                           con_texto=bool(titulo), progreso=self._estado)
            lineas = [f"🖼️ Portada vertical (TikTok/Reels): {res['vertical']}"]
            if res.get("horizontal"):
                lineas.append(f"🖼️ Portada horizontal (YouTube): {res['horizontal']}")
            if titulo:
                lineas.append(f"Título de la portada: «{res.get('titulo') or titulo}»")
            if self.portada_inicio and res.get("vertical"):
                nuevo = str(Path(destino).with_name(Path(destino).stem + "_con_portada.mp4"))
                nuevo = PO.agregar_al_inicio(destino, res["vertical"], nuevo)
                if nuevo and os.path.exists(nuevo):
                    destino = nuevo
                    lineas.append("▶️ Puse la portada 0.5 s al inicio del video (así TikTok/Reels la usan de portada).")
            return lineas, destino
        except Exception as e:  # noqa: BLE001
            return [f"Aviso: no pude hacer la portada ({e.__class__.__name__}: {str(e)[:80]})."], destino

    def _elegir_uso_musica(self, x):
        if re.search(r"\b(fondo|sin letra|solo musica|nada mas)\b", x) or x == "uso fondo":
            self.uso_musica = "fondo"
            self.con_letra, self.letra_dicha = False, True
        elif re.search(r"\b(momento|letra|coro|con letra)\b", x) or x == "uso momento":
            self.uso_musica = "momento"
            self.con_letra, self.letra_dicha = True, True
        else:
            return self._preguntar("uso_musica")
        return self._siguiente()

    def _preguntar(self, paso):
        """La pregunta de cada etapa (también se usa para repetirla)."""
        self.etapa = paso
        if paso == "portada":
            return self._r("🖼️ ¿Le hago portada (miniatura) a tu video? Es opcional.\n\n"
                           "🖼️ Con título: elijo el cuadro más llamativo, lo mejoro y le pongo un título grande.\n"
                           "✍️ Con mi título: igual, pero con el título que tú me escribas.\n"
                           "🖼️ Sin texto: solo el mejor cuadro, mejorado.\n"
                           "▶️ Y al inicio: además la pongo medio segundo al principio del video para que "
                           "TikTok/Reels la muestren de portada.\n"
                           "🚫 Sin portada: solo el video.",
                           [_opc(a, b) for a, b in self.CHIPS_PORTADA])
        if paso == "modo":
            return self._r("¿Cómo lo hacemos?", self._chips_modo())
        if paso == "largo":
            return self._r("¿Cuánto quieres que dure el video final? (me quedo con la parte más movida)",
                           [_opc("⚡ 20 s", "20"), _opc("30 s", "30"), _opc("⭐ 45 s", "45"), _opc("60 s", "60")])
        if paso == "diseno":
            return self._r("¿Qué diseño quieres?\n\n" + "\n".join(
                f"{d['emoji']} {d['nombre']}: {d['texto']}" for d in self.lista),
                [_opc(("⭐ " if d.get("recomendado") else "") + f"{d['emoji']} {d['nombre']}", d["id"]) for d in self.lista])
        if paso == "letra":
            con = ("subtítulos grandes de lo que se dice." if self._es_charla() else
                   "le pongo una canción con voz y su LETRA sale en letras gigantes justo cuando se canta, "
                   "estilo AMV, detrás de los personajes.")
            return self._r("¿Lo quieres con letra o sin letra?\n\n🔤 Con letra: " + con +
                           "\n🚫 Sin letra: solo el video, los efectos y la música.",
                           [_opc("🔤 Con letra", "con letra"), _opc("🚫 Sin letra", "sin letra")])
        if paso == "uso_musica":
            return self._r(f"🎵 Voy a usar {self.musica_desc or 'tu canción'}. ¿Qué hago con ella?\n\n"
                           "🎤 Mejor momento + letras: busco la parte que más se canta (el coro), edito el video a ese "
                           "momento y la LETRA sale en letras gigantes justo cuando se canta.\n"
                           "🎵 Solo de fondo: suena la música de fondo y ya, sin letras.",
                           [_opc("🎤 Mejor momento + letras", "uso momento"), _opc("🎵 Solo de fondo", "uso fondo")])
        if paso == "musica" and self.musica_paso in (None, "ia", "tengo"):
            return self._pregunta_musica()
        if paso == "musica":
            ref = self.diseno or self._recomendado()
            amv = es_amv(ref)
            from tools import dj
            jl, _ = self._llm()
            if self.perfil is None:
                self._estado("Analizando qué música le pega mejor a tu video…")
                self.perfil = dj.perfil_video(self.ruta, self.an, jl)
            self.musica_top = dj.recomendar(self.ruta, self.an, voz=self.voz, perfil=self.perfil)
            if not self.musica_top and self.voz:
                return self._r("🎤 Para poner la LETRA necesito una canción con voz, y no encontré ninguna: tu carpeta "
                               "musica/ está vacía" + ("" if os.getenv("JAMENDO_CLIENT_ID") else
                                                       " y no tienes JAMENDO_CLIENT_ID en el .env") + ".\n\n"
                               "Mándame la canción con el clip 📎 (mp3), ponla en tu carpeta musica/ y dime su nombre, "
                               "o hazlo sin letra.",
                               [_opc("📂 Abrir mi carpeta de música", "", "abrir_carpeta_musica"),
                                _opc("🚫 Mejor sin letra", "sin letra cambiar")])
            lineas = [f"🎧 {self.perfil['razon']} Energía {int(self.perfil['energia'] * 100)} %, "
                      f"lo ideal es {self.perfil['bpm'][0]}-{self.perfil['bpm'][1]} BPM."]
            lineas += [f"{'⭐ ' if i == 0 else ''}{i + 1}. {c['desc']}: {c['razon']}" for i, c in enumerate(self.musica_top)]
            lineas.append("\nTambién puedes escribirme una canción o artista, o mandarme tu audio con el clip 📎.")
            if amv:
                lineas.append("Para el AMV la música es lo más importante: de ella salen los cortes.")
            chips = [_opc(f"{'⭐ ' if i == 0 else ''}{dj.EMOJI.get(c['genero'], '🎵')} {i + 1}. {dj.NOMBRE[c['genero']]}"
                          + (f": {c['titulo'][:22]}" if c["fuente"] != "generada" else ""), f"dj{i + 1}")
                     for i, c in enumerate(self.musica_top)]
            chips += [_opc("🎤 Que tenga voz" if self.voz is not True else "🎵 Solo instrumental",
                           "con voz" if self.voz is not True else "instrumental"),
                      _opc("🔇 Sin música", "ninguna"), _opc("📂 Abrir mi carpeta de música", "", "abrir_carpeta_musica")]
            return self._r("¿Qué música le pongo? Esto es lo que mejor le pega:\n\n" + "\n".join(lineas), chips)
        if paso == "texto":
            return self._r("¿Qué texto quieres en letras gigantes? Escríbelo (ej: NO HAY VUELTA ATRÁS) y sale una "
                           "palabra por golpe. O deja que lo invente yo según tu video.",
                           [_opc("🎲 Invéntalo tú", "auto")])
        return self._final()

    def _pregunta_musica(self):
        """Primero se pregunta: ¿música? ¿la busco yo? ¿tienes una? Y si la busco, canciones que PEGAN con el video."""
        if self.musica_paso is None:
            return self._r("🎵 ¿Qué hacemos con la música?\n\n🔎 Búscala tú: te digo canciones conocidas que pegan "
                           "con este video y sus momentos.\n📁 Tengo una: me dices el nombre y el artista (o me la "
                           "mandas con 📎).\n🎧 Música libre: la elige el DJ (sin derechos de autor).\n🔇 Sin música.",
                           [_opc("🔎 Búscala tú", "musica ia"), _opc("📁 Tengo una", "musica tengo"),
                            _opc("🎧 Música libre", "musica dj"), _opc("🔇 Sin música", "ninguna")])
        if self.musica_paso == "tengo":
            return self._r("Dime el nombre y el artista (ej: «Hora Cero de Myke Towers») y la busco en tu carpeta "
                           "musica/. O mándame el archivo de audio con el clip 📎.",
                           [_opc("📂 Abrir mi carpeta de música", "", "abrir_carpeta_musica"),
                            _opc("↩️ Volver", "musica volver")])
        from tools import canciones
        jl, _ = self._llm()
        self._estado("Buscando canciones que peguen con tu video…")
        self.sugeridas = canciones.sugerir(self.an, jl, con_letra=self.con_letra and self.letra_cancion)
        lineas, chips = [], []
        for i, c in enumerate(self.sugeridas, 1):
            ya = " ✅ (la tienes)" if c["local"] else ""
            lineas.append(f"{i}. «{c['titulo']}» — {c['artista']}{ya}: {c['por_que']}")
            if c["local"]:
                chips.append(_opc(f"✅ Usar «{c['titulo'][:24]}»", f"usar cancion {i}"))
            else:
                chips.append(_opc(f"▶ Escuchar «{c['titulo'][:22]}»", c["youtube"], "abrir_url"))
        faltan = [c for c in self.sugeridas if not c["local"]]
        extra = ("\n\nLas que no tienes no las puedo descargar (tienen derechos de autor): escúchalas, y si te gusta "
                 "una, ponla en tu carpeta musica/ o mándamela con 📎 y escríbeme su nombre." if faltan else "")
        chips += [_opc("📁 Ya la tengo, te digo cuál", "musica tengo"), _opc("🎧 Música libre", "musica dj"),
                  _opc("🔇 Sin música", "ninguna")]
        return self._r("🎧 Canciones que pegan con tu video:\n\n" + "\n".join(lineas) + extra, chips)

    def _elegir_diseno(self, x):
        for i, d in enumerate(self.lista, 1):
            if x == str(i) or d["id"] in x.split() or _n(d["nombre"]) in x or _n(d["nombre"].split()[0]) in x:
                self.diseno = d
                self.genero = None if not self.musica_ruta else "archivo"
                if es_amv(d) and "texto" not in self.cola:
                    self.cola.append("texto")
                return self._siguiente()
        return self._r("No te entendí 😅 Elige uno de los diseños:",
                       [_opc(f"{d['emoji']} {d['nombre']}", d["id"]) for d in self.lista])

    def _elegir_letra(self, x):
        if "sin" in x.split() or x in ("no", "sin letra", "sin texto", "sin subtitulos"):
            self.con_letra, self.letra_dicha = False, True
        elif "con" in x.split() or x in ("si", "con letra", "con texto", "con subtitulos"):
            self.con_letra, self.letra_dicha = True, True
        else:
            return self._r("¿Con letra o sin letra?", [_opc("🔤 Con letra", "con letra"), _opc("🚫 Sin letra", "sin letra")])
        return self._siguiente()

    def _elegir_musica(self, x, texto):
        m = re.fullmatch(r"dj\s*([123])", x)
        palabras = x.split()
        if m and len(self.musica_top) >= int(m.group(1)):
            from tools import dj
            c = self.musica_top[int(m.group(1)) - 1]
            self._estado("Preparando la música…")
            try:
                self.musica_ruta = dj.preparar(c, self.largo)
            except Exception as e:  # noqa: BLE001
                return self._r(f"No pude bajar esa canción ({e.__class__.__name__}). Elige otra:",
                               self._preguntar("musica")["opciones"])
            self.genero, self.musica_desc = "archivo", c["desc"]
            self.musica_propia, self.uso_musica = False, None
            return self._con_prefijo(self._siguiente(), f"Perfecto, uso {c['desc']}.")
        if x in ("musica ia", "musica tengo", "musica dj", "musica volver"):
            self.musica_paso = {"musica ia": "ia", "musica tengo": "tengo", "musica dj": "dj"}.get(x)
            return self._preguntar("musica")
        mu = re.fullmatch(r"usar cancion (\d+)", x)
        if mu and 0 < int(mu.group(1)) <= len(self.sugeridas) and self.sugeridas[int(mu.group(1)) - 1]["local"]:
            c = self.sugeridas[int(mu.group(1)) - 1]
            self.musica_ruta, self.genero = c["local"], "archivo"
            self.musica_propia, self.uso_musica = True, None
            self.musica_desc = f"«{c['titulo']}» de {c['artista']}"
            return self._con_prefijo(self._siguiente(), f"Perfecto, uso {self.musica_desc}.")
        if x == "sin letra cambiar":
            self.con_letra, self.letra_dicha, self.voz = False, True, None
            return self._preguntar("musica")
        if x in ("con voz", "que tenga voz", "con letra") or x == "instrumental" or "solo instrumental" in x:
            self.voz = x != "instrumental" and "instrumental" not in x
            return self._preguntar("musica")
        g = next((g for g in ritmos.GENERADORES if g in palabras), None)
        if g:
            self.genero, self.musica_ruta = g, None
        elif x in ("sin musica", "ninguna", "no", "sin") or x.startswith("sin musica"):
            self.genero, self.musica_ruta = "ninguna", None
        elif x in ("auto", "tu decide", "elige tu", "elige", "tu eliges", "lo que sea", "cualquiera") or "elige tu" in x:
            self.genero, self.musica_ruta = "dj", None
        elif re.search(r"\b(buscala|busca|buscame|recomiend|sugier|que pegue|cual le pega)", x) and \
                not re.search(r"\b(cancion|tema)\s+\w+\s+de\b", x):
            self.musica_paso = "ia"
            return self._preguntar("musica")
        elif re.search(r"\b(tengo una|yo tengo|ya tengo|te digo cual)\b", x) and len(palabras) <= 6:
            self.musica_paso = "tengo"
            return self._preguntar("musica")
        elif re.search(r"\b(libre|sin derechos|la que quieras|cualquiera|tu decide|elige tu)\b", x):
            self.genero, self.musica_ruta = "dj", None
        else:                                                   # una canción o artista concreto
            consulta = re.sub(r"^(?:quiero\s+|ponle\s+|pon\s+|usa\s+|con\s+)?(?:la\s+|el\s+)?"
                              r"(?:canci[oó]n|m[uú]sica|tema|rola)?\s*(?:de\s+|que\s+se\s+llama\s+)?", "",
                              texto.strip(), flags=re.I).strip(" .?!¿¡\"'«»") or texto
            self._estado("Buscando esa canción…")
            from tools import modo_amv as MV
            ruta, desc, avisos = MV.resolver_musica(consulta, None, self.largo, semilla=self.semilla)
            if not ruta:
                return self._r("\n".join(avisos) + "\n\nSi la tienes, mándamela con el clip 📎 o ponla en tu carpeta "
                               "musica/ y vuelve a escribirme el nombre. ¿O qué hago?",
                               [_opc("🔎 Búscame otras", "musica ia"), _opc("🎧 Música libre", "musica dj"),
                                _opc("📂 Abrir mi carpeta de música", "", "abrir_carpeta_musica")])
            self.musica_ruta, self.genero, self.musica_desc = ruta, "archivo", desc
            self.musica_propia, self.uso_musica = "Jamendo" not in desc, None
            return self._con_prefijo(self._siguiente(), f"Perfecto, uso {desc}." + (" " + " ".join(avisos) if avisos else ""))
        return self._siguiente()

    def _elegir_texto(self, x, texto):
        self.frase = None if (not x or x in ("auto", "tu decide", "inventalo tu", "invéntalo tú") or "inventalo" in x) else texto.strip()
        return self._siguiente()

    def _elegir_largo(self, x):
        m = re.search(r"\d{2,3}", x)
        if not m:
            return self._r("Dime los segundos, por ejemplo 30 o 45.",
                           [_opc("30 s", "30"), _opc("45 s", "45"), _opc("60 s", "60")])
        self.largo = float(min(120, max(10, int(m.group(0)))))
        return self._siguiente()

    def _despues(self, x):
        if x == "hacer portada":
            self.etapa = "portada_despues"
            return self._r("🖼️ ¿Cómo la quieres?", [_opc(a, b) for a, b in self.CHIPS_PORTADA])
        if x in {b for _a, b in self.CHIPS_PORTADA}:
            return self._portada_despues(x, x)
        if re.search(r"\b(portada|miniatura)\b", x):
            self._leer_portada(x)
            if self.portada == "no":
                return self._r("Ok, sin portada 👍", [_opc("✂️ Editar otro video", "editar_video")])
            if self.portada_inicio:
                return self._portada_despues("portada inicio", x)
            return self._portada_despues("portada titulo" if self.portada != "sin" else "portada sin texto", x)
        if x in ("me gusto", "no me gusto"):
            from tools import gustos
            bueno = x == "me gusto"
            gustos.registrar(self.ultimo_info, 1 if bueno else -1)
            if bueno:
                return self._r("¡Genial! 💜 Me lo apunto: la próxima vez te recomiendo este estilo, color y tipo de música.",
                               [_opc("✂️ Editar otro video", "editar_video")])
            return self._r("Entendido, me lo apunto para no repetirlo. ¿Qué cambio?",
                           [_opc("🔁 Otra versión", "otra version"), _opc("🎵 Cambiar la música", "cambiar musica"),
                            _opc("🎨 Copiar el estilo de un video", "copiar estilo")])
        if x == "copiar estilo":
            self.etapa = "referencia"
            return self._modo(x)
        if x == "edit con diseno":
            return self.iniciar(self.ultimo_video or self.ruta)
        if x.startswith("ajuste "):                              # botones de ajuste rápido
            que = x.split(" ", 1)[1]
            if que == "rapido":
                self.ajustes["ritmo_cortes"] = "denso"
            elif que == "lento":
                self.ajustes["ritmo_cortes"] = "lento"
            elif que == "oscuro":
                self.ajustes["grado"] = "oscuro"
            elif que == "letras":
                self.ajustes["escala_letras"] = min(1.6, self.ajustes.get("escala_letras", 1.0) + 0.2)
            return self._con_prefijo(self._final(), "Hecho, lo rehice con ese cambio.")
        if x == "rehacer con cambios" and self.ajustes.get("palabras_fijas") is not None:
            return self._con_prefijo(self._final(), "Rehecho con tus cambios de la línea de tiempo.")
        if x == "exportar" and self.ultimo_r:
            from tools import exportar
            self._estado("Exportando el proyecto…")
            try:
                carpeta = exportar.todo(self.ultimo_r, Path(self.ruta).stem, self._estado)
            except Exception as e:  # noqa: BLE001
                return self._r(f"No pude exportar: {e}")
            return self._r("📤 Listo. En esa carpeta tienes:\n• para_DaVinci_y_Premiere.xml: la línea de tiempo con "
                           "todos los cortes y la música (Resolve: Archivo → Importar → Línea de tiempo).\n"
                           "• para_CapCut: cada plano como clip, en orden, con la música y la letra (.srt).\n"
                           "• el video terminado y un LEEME con los pasos.\n\n" + carpeta,
                           [_opc("📁 Abrir la carpeta", Path(carpeta).resolve().as_uri(), "abrir_url")])
        if x == "intro 3d" and self.ultimo_r:
            from tools import blender_intro as BI
            titulo = self.an.get("titulo") or (self.ultimo_r.get("frase") or "EPIC").split()[0]
            mp4, motivo = BI.intro(titulo, progreso=self._estado)
            if not mp4:
                return self._r(f"No pude hacer la intro 3D: {motivo}.")
            dest = Path(self.ultimo_r["archivos"]["vertical"]).with_name(
                Path(self.ultimo_r["archivos"]["vertical"]).stem + "_intro3d.mp4")
            final = BI.poner_intro(mp4, self.ultimo_r["archivos"]["vertical"], dest)
            if not final:
                return self._r("Blender hizo la intro pero no pude pegarla al video.")
            return self._r(f"🧊 Listo, con intro 3D «{titulo.upper()}»:\n{final}", video=final)
        if "otra" in x and "version" in x or x.startswith("otra"):
            self.semilla += 1
            return self._final()
        if "musica" in x:
            self.cola, self.musica_paso, self.musica_auto = ["musica"], None, False
            self.musica_ruta, self.genero = None, None
            return self._siguiente()
        if "letra" in x:
            self.con_letra, self.letra_dicha = not self.con_letra, True
            self._aplicar_letra()
            return self._con_prefijo(self._final(), "Ahora " + ("con letra." if self.con_letra else "sin letra."))
        self.activo = False                                       # lo demás lo atiende el chat normal
        return None

    # -- previews
    def _hacer_previews(self):
        ED = self._ED
        jl, jv = self._llm()
        rec0 = self._recomendado()
        orden0 = ([rec0] + [d for d in self.lista if d is not rec0])[:3]
        usa_stickers = any(d["opciones"].get("stickers") and not d["opciones"].get("amv") for d in orden0)
        stickers = self._stickers() if usa_stickers else []
        if not usa_stickers:
            self.aviso_stickers = ""
        base = Path(tempfile.gettempdir()) / "luna_asistente" / "previews"
        for viejo in base.glob("**/*.mp4") if base.exists() else []:
            try:
                viejo.unlink()
            except OSError:
                pass
        rec = self._recomendado()
        orden = ([rec] + [d for d in self.lista if d is not rec])[:3]
        chips, errores = [], []
        self.previews = {}
        for k, d in enumerate(orden, 1):
            self._estado(f"Armando el preview {k} de {len(orden)}: {d['nombre']}… (1-2 minutos cada uno)")
            try:
                r, avisos, _t, _o = render(ED, self.ruta, d, d["genero"], LARGO_PREVIEW, stickers,
                                           progreso=self._estado, llm_json=jl, llm_vision=jv,
                                           salida=base / d["id"], semilla=k, musica_ruta=self.musica_ruta,
                                           frase=self.frase, analisis=self.an, estilo_ref=self.estilo_ref,
                                           borrador=True, uso_musica=self.uso_musica)
                ruta = r["archivos"].get("vertical") or next(iter(r["archivos"].values()))
                self.previews[d["id"]] = ruta
                chips.append(_opc(f"▶ Ver: {d['emoji']} {d['nombre']}", Path(ruta).resolve().as_uri(), "abrir_url"))
            except Exception as e:  # noqa: BLE001
                errores.append(f"{d['nombre']}: {str(e)[:120]}")
        if not self.previews:
            self.reset()
            return self._r("No pude armar los previews: " + " | ".join(errores),
                           [_opc("✂️ Editar un video", "editar_video")])
        self.etapa = "diseno"
        self.cola = ["letra", "musica", "largo"]
        texto = ("Listos los previews de 30 s ✨ Toca «Ver» para abrir cada uno y luego dime cuál te gusta."
                 + (f"\n\n⚠️ {self.aviso_stickers}" if self.aviso_stickers else "")
                 + ("\n\nNo salieron: " + " | ".join(errores) if errores else ""))
        elegir = [_opc(("⭐ " if d.get("recomendado") else "") + f"✅ Me quedo con {d['nombre']}", d["id"])
                  for d in orden if d["id"] in self.previews]
        return self._r(texto, chips + elegir)

    # -- video final
    def _final(self):
        """Un edit; o, con un video largo partido en partes, un edit de cada parte."""
        if self.clips_n:
            return self._clips()
        if not self.varios:
            return self._final_uno()
        ruta0, an0, semilla0 = self.ruta, self.an, self.semilla
        dur = info_video(ruta0)["duracion"]
        hechos, ultimo = [], None
        try:
            for k, (a, b) in enumerate(partes_iguales(dur, self.varios)):
                self._estado(f"Edit {k + 1} de {self.varios} (parte {_mmss(a)}–{_mmss(b)})…")
                self.ruta, self.an, self.semilla = cortar_parte(ruta0, a, b), an_de_parte(an0, a, b), semilla0 + 11 * k
                r = self._final_uno()
                if r.get("video"):
                    hechos.append(f"{k + 1}) {_mmss(a)}–{_mmss(b)}: {r['video']}")
                    ultimo = r
                elif self.etapa == "musica":                      # antes falta saber la música: se pregunta
                    return r
                else:
                    hechos.append(f"{k + 1}) {_mmss(a)}–{_mmss(b)}: ⚠️ {r['texto'][:120]}")
        finally:
            self.ruta, self.an, self.semilla = ruta0, an0, semilla0
        if not ultimo:
            self.etapa, self.activo = None, False
            return self._r("No pude armar los edits:\n" + "\n".join(hechos), [_opc("✂️ Editar un video", "editar_video")])
        self.etapa, self.activo = "despues", True
        self.varios = 0                                          # «otra versión» después = un solo edit
        return self._r(f"Listo ✨ {len(hechos)} edits de tu video largo:\n" + "\n".join(hechos) +
                       "\n\nTe muestro el último. " + ultimo["texto"].split("\n")[0], ultimo["opciones"],
                       video=ultimo["video"])

    def _final_uno(self):
        self._aplicar_letra()
        if self.letra_cancion and not self.musica_ruta and self.etapa != "musica":
            from tools import dj                                 # ¿hay alguna canción con voz? si no, se pregunta
            if not dj.recomendar(self.ruta, self.an, voz=True, n=1):
                return self._preguntar("musica")
        ED = self._ED
        d = self.diseno or self._recomendado()
        genero = self._genero_de(d)
        jl, jv = self._llm()
        stickers = None if es_amv(d) or d["opciones"].get("stickers") is False else self._stickers()
        self._estado("Armando tu video final…")
        try:
            r, avisos, tramo, opciones = render(ED, self.ruta, d, genero, self.largo, stickers,
                                                formatos=("vertical",), progreso=self._estado,
                                                llm_json=jl, llm_vision=jv, semilla=self.semilla,
                                                musica_ruta=self.musica_ruta, frase=self.frase, analisis=self.an,
                                                con_letra=self.con_letra, estilo_ref=self.estilo_ref,
                                                ajustes=self.ajustes, uso_musica=self.uso_musica)
        except Exception as e:  # noqa: BLE001
            self.etapa = None
            self.activo = False
            return self._r(f"No pude armar el video: {e}", [_opc("✂️ Editar un video", "editar_video")])
        arch = r["archivos"]
        destino = arch.get("vertical") or next(iter(arch.values()))
        self.ultimo_video = destino
        es_amv_ = es_amv(d)
        if not es_amv_:
            self.h._ultima_edicion = {"ruta": tramo, "opciones": {k: v for k, v in opciones.items() if k != "semilla"},
                                      "formatos": ("vertical",)}
        if es_amv_:
            lineas = [f"Listo ✨ AMV de {r['duracion']:.0f} s · {r.get('bpm', 0):.0f} BPM · {r.get('cortes', 0)} cortes "
                      f"sobre el beat.",
                      f"Música: {r.get('musica_desc') or self.musica_desc or 'la elegida'}.",
                      (f"Letra de la canción: «{r.get('frase', '')[:120]}…»" if r.get("letra_cancion")
                       else f"Texto gigante: «{r.get('frase', '')}»")]
        else:
            m = {"ninguna": "sin música", "archivo": self.musica_desc or "tu música", "auto": "la que elegí",
                 "dj": "la que eligió el DJ"}.get(genero, genero)
            lineas = [f"Listo ✨ Diseño «{d['nombre']}» · {r['duracion']:.0f} s · música: {m}.",
                      f"Stickers: {r.get('stickers', 0)} · zooms: {r.get('zooms', 0)} · "
                      f"palabras subtituladas: {r.get('palabras', 0)}."]
        rev = r.get("revision")
        if rev:
            lineas.append(f"🧐 Revisión de Gemini: {rev['nota']:.0f}/10 — {rev['resumen']}"
                          + (" Ya corregí lo que encontró." if r.get("corregido") else ""))
            for p in rev["problemas"][:4]:
                lineas.append(f"   • {_mmss(p['segundo'])} {p['detalle']}")
        lin_portada, destino = self._hacer_portada(destino, (opciones or {}).get("palabras"))
        self.ultimo_video = destino
        lineas.append(f"Vertical 9:16: {destino}")
        lineas += lin_portada
        lineas += [f"Aviso: {a}" for a in (avisos + list(r.get("avisos", [])))]
        if self.aviso_stickers and stickers is not None:
            lineas.append(f"Aviso: {self.aviso_stickers}")
        self.etapa, self.activo = "despues", True
        self.ultimo_r = r if es_amv_ else None
        self.ajustes.pop("palabras_fijas", None)
        self.ajustes.pop("plan_fijo", None)
        self.ultimo_info = {"diseno": d["id"], "grado": r.get("grado"),
                            "musica": Path(str(self.musica_ruta or genero)).stem.split("_")[0][:30],
                            "estilo": (self.estilo_ref or {}).get("nombre")}
        chips = [_opc("👍 Me gustó", "me gusto"), _opc("👎 No me gustó", "no me gusto"),
                 _opc("🔁 Otra versión", "otra version"), _opc("🎵 Cambiar la música", "cambiar musica"),
                 _opc("🚫 Quitar la letra" if self.con_letra else "🔤 Ponerle letra", "cambiar letra")]
        if self.portada in (None, "no"):
            chips.append(_opc("🖼️ Hacerle portada", "hacer portada"))
        if not es_amv_:
            chips.append(_opc("✏️ Ajustar este video", "ajustar_video"))
        else:
            chips += [_opc("⚡ Más rápido", "ajuste rapido"), _opc("🐢 Más lento", "ajuste lento"),
                      _opc("🌑 Más oscuro", "ajuste oscuro"), _opc("🔠 Letras más grandes", "ajuste letras"),
                      _opc("🎚️ Editar cortes y letras", "", "editar_linea"),
                      _opc("📤 Exportar a DaVinci / Premiere / CapCut", "exportar"),
                      _opc("🧊 Intro 3D (Blender)", "intro 3d")]
        chips += [_opc("🛠️ Editar con mis palabras", "editar palabras"), _opc("✂️ Editar otro video", "editar_video")]
        return self._r("\n".join(lineas), chips, video=destino)

    # -- editor por palabras («quita los primeros 5 s», «ponlo en blanco y negro», «ponle subtítulos»…)
    DISENO_PALABRAS = re.compile(r"\b(amv|edit|edicion|editame|cinematic\w*|cinematografico pro|mezcla|diseno|"
                                 r"previews?|hazlo ya|personaliza\w*|letras? de la cancion)\b")

    def _base_libre(self, etapa):
        if etapa == "despues" and self.ultimo_video and os.path.exists(self.ultimo_video):
            return self.ultimo_video
        return self.ruta

    def _es_orden_libre(self, texto, etapa, ruta=None):
        """¿Es una orden concreta para el editor por palabras (y no algo que resuelve el diseño)?"""
        try:
            from tools import editor_libre as EL
        except ImportError:
            return False
        x = _n(texto)
        if self.DISENO_PALABRAS.search(x):
            return False
        try:
            dur = info_video(ruta or self._base_libre(etapa)).get("duracion") or 60.0
        except Exception:  # noqa: BLE001
            dur = 60.0
        pasos = EL.entender_sin_ia(texto, dur)
        if not pasos:
            return False

        def de_diseno(p):        # esto ya lo entiende el asistente de diseño (duración, más oscuro, ritmo)
            if p["op"] == "recortar" and not p.get("inicio") and p.get("fin") and re.search(r"dure|minuto", x):
                return True
            if p["op"] == "filtro" and p.get("nombre") == "oscuro":
                return True
            if (p["op"] == "velocidad" and p.get("inicio") is None and etapa == "despues"
                    and re.search(r"mas (rapido|lento)", x) and not re.search(r"\bx\s?\d|\d\s?x\b|camara lenta", x)):
                return True
            return False
        return not all(de_diseno(p) for p in pasos)

    def _chips_libre(self):
        s = self.sesion
        chips = []
        if s and s.i > 0:
            chips.append(_opc("↩️ Deshacer", "deshacer"))
        if s and s.i < len(s.versiones) - 1:
            chips.append(_opc("↪️ Rehacer", "rehacer"))
        if s and s.i > 0:
            chips.append(_opc("🔁 Volver al original", "vuelve al original"))
        return chips + [_opc("✅ Terminar", "terminar libre"), _opc("🎬 Hacer un edit con diseño", "edit con diseno"),
                        _opc("❓ Qué puedo pedir", "ayuda libre")]

    def _entrar_libre(self, base, texto=None, archivos=()):
        from tools import editor_libre as EL
        if not self.sesion or str(base) not in (self.sesion.original, self.sesion.actual,
                                                getattr(self, "_copia_final", None)):
            self.sesion = EL.Sesion(base)
        self.etapa, self.activo = "libre", True
        if texto:
            return self._orden_libre(texto, archivos)
        return self._r(EL.AYUDA, self._chips_libre())

    def libre_directo(self, ruta, texto, archivos=()):
        """Llegó un video CON una orden concreta («quítale los primeros 5 segundos»): se hace sin más preguntas."""
        self.reset()
        self.activo, self.ruta = True, str(ruta)
        return self._entrar_libre(self.ruta, texto, archivos)

    def _orden_libre(self, texto, archivos=()):
        from tools import editor_libre as EL
        jl, _ = self._llm()
        pasos, dijo = self.sesion.entender(texto, jl, archivos)
        ops = {p.get("op") for p in pasos}
        ext = [str(a).lower() for a in archivos]
        if not ops - {"deshacer", "rehacer", "original"}:              # mandó un archivo sin decir qué hacer
            if any(e.endswith(EXT_AUDIO) for e in ext):
                pasos = [{"op": "musica"}]
            elif any(e.endswith((".png", ".jpg", ".jpeg", ".webp")) for e in ext) and re.search(r"logo|marca|esta|este", _n(texto)):
                pasos = [{"op": "logo", "posicion": "arriba derecha"}]
            elif any(e.endswith((".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")) for e in ext):
                pasos = [{"op": "unir"}]
        if not pasos:
            return self._r((dijo + "\n\n" if dijo else "No entendí qué le cambio al video 😅\n\n") + EL.AYUDA,
                           self._chips_libre())
        hechos, errores, extra = self.sesion.aplicar(pasos, archivos, self._estado)
        lineas = []
        if hechos:
            lineas.append("Listo ✔ " + " · ".join(hechos) + ".")
        lineas += [f"⚠️ No pude: {e}" for e in errores]
        if extra:
            lineas.append("Archivos aparte:\n" + "\n".join(extra))
        d = EL.info(self.sesion.actual)
        lineas.append(f"Video ({d['dur']:.1f} s · {d['w']}×{d['h']}): {self.sesion.actual}")
        lineas.append("¿Qué más le cambio? Dímelo con tus palabras.")
        self.ultimo_video = self.sesion.actual
        cambio = any(not h.startswith(("GIF", "captura", "el audio en MP3")) and "partes" not in h for h in hechos)
        return self._r("\n".join(lineas), self._chips_libre(), video=self.sesion.actual if cambio else None,
                       voz="Listo. ¿Qué más le cambio?" if hechos else "No pude hacerlo, mira el mensaje.")

    def _en_libre(self, texto, x, archivos):
        from tools import editor_libre as EL
        if x == "ayuda libre":
            return self._r(EL.AYUDA, self._chips_libre())
        if x in ("terminar libre", "terminar", "listo", "ya esta", "asi esta bien", "eso es todo"):
            final = self.sesion.actual if self.sesion else self.ultimo_video
            try:                                   # se guarda junto a tus demás videos (no en la carpeta temporal)
                from tools import editor_video as ED_
                ED_.SALIDA.mkdir(parents=True, exist_ok=True)
                if final and Path(final).parent != ED_.SALIDA and final != self.ruta:
                    nombre = re.sub(r"[^\w-]", "_", Path(self.ruta or final).stem)[:40] + "_editado"
                    destino = ED_.SALIDA / f"{nombre}.mp4"
                    k = 2
                    while destino.exists():
                        destino = ED_.SALIDA / f"{nombre}_{k}.mp4"
                        k += 1
                    import shutil
                    shutil.copy2(final, destino)
                    final = str(destino)
                    self.ultimo_video = self._copia_final = final
            except Exception:  # noqa: BLE001
                pass
            self.etapa, self.activo = "despues", True
            return self._r(f"¡Listo! 🎉 Tu video quedó aquí:\n{final}\n\n(Las versiones anteriores siguen en "
                           f"{self.sesion.carpeta if self.sesion else ''} por si las necesitas.)",
                           [_opc("🛠️ Seguir editando con mis palabras", "editar palabras"),
                            _opc("🎬 Hacer un edit con diseño", "edit con diseno"),
                            _opc("✂️ Editar otro video", "editar_video")], video=final)
        if x == "edit con diseno":
            base = self.sesion.actual if self.sesion else self.ruta
            return self.iniciar(base)
        if not texto.strip() and archivos:
            return self._r("Recibí el archivo 📎. ¿Qué hago con él? (por ejemplo «únelo al final», «ponle este logo», "
                           "«usa esta música»)", self._chips_libre())
        return self._orden_libre(texto, archivos)



if __name__ == "__main__":
    import sys
    ruta = sys.argv[1]
    an = mirar_video(ruta)
    print(json.dumps(an, ensure_ascii=False, indent=2))
    for d in disenos(an):
        print(("⭐ " if d["recomendado"] else "   ") + f"{d['nombre']:<16} {d['genero']:<8} {d['texto']}")
    print("mejor tramo de 30 s empieza en", round(mejor_tramo(ruta, 30), 1), "s")
