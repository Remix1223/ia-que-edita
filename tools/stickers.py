"""
Stickers y GIFs para los reels.

Dos fuentes:
  1) TUS archivos (GIF, PNG, WEBP, JPG) -> carpeta `gifs/` junto a main.py (también lee la vieja
     `stickers/`), o los que elijas. A los GIF sin transparencia les quita el fondo (si es liso).
  2) BÚSQUEDA EN INTERNET: Giphy o KLIPY (Tenor lo cerró Google en junio de 2026).
     Necesitas una clave gratis en tu .env (con una basta):
        GIPHY_API_KEY=...     (https://developers.giphy.com  -> Create an App -> API)
        KLIPY_API_KEY=...     (https://klipy.com -> developers / partner panel)
     Sin clave, la búsqueda avisa y el video sale con tus stickers locales (o sin stickers).
  3) MEMES DE REACCIÓN «tipo así» (buscar_reaccion / reaccion_para): caras de meme cuadradas como las de los reels
     de «audios cringe» (emoji coqueto, troll face, perro gritando, Bob Esponja riéndose…). Luna escoge la búsqueda
     según lo que se dice y los trae sola: no tienes que bajarlos tú. Se guardan en caché (stickers_cache/), no en gifs/.

Si un GIF no trae transparencia (fondo cuadrado), se muestra como "tarjeta" con
esquinas redondeadas y borde dorado, para que se vea bien.
"""
import hashlib
import os
import random
import re
from pathlib import Path

import numpy as np
import requests
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFilter, ImageSequence

load_dotenv()

from tools import biblioteca as BIB

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_STICKERS = BIB.CARPETA_GIFS
CARPETA_CACHE = RAIZ / "stickers_cache"
EXTENSIONES = (".gif", ".png", ".webp", ".jpg", ".jpeg", ".apng")
MAX_FRAMES = 48          # para que el render no se vuelva pesado
MAX_BYTES = 6 * 1024 * 1024

# Ideas de búsqueda por producto (se mezclan con lo que está en tendencia ahora mismo)
GENERALES = ["wow", "hype", "mind blown", "fire", "let's go", "money", "level up", "cool", "boom",
             "celebrate", "shocked", "thumbs up", "yes", "omg"]
CONSULTAS = {
    "diamantes_free_fire": ["gamer", "diamond", "fire", "money rain", "gaming hype", "gem"],
    "robux": ["gaming", "money rain", "rich", "wow", "roblox", "coins"],
    "gamepass_xbox": ["gamer", "controller", "gaming", "hype", "xbox", "console"],
    "gamepass_ps": ["gamer", "controller", "gaming", "hype", "playstation", "console"],
    "spotify": ["music", "headphones", "vibing", "dance", "dj", "guitar"],
    "nitro": ["gamer", "discord", "hype", "wow", "rocket"],
    "boost_nitro": ["rocket", "boost", "hype", "wow", "speed"],
}
MIN_FRAMES = 8           # GIFs de 2-3 cuadros se ven "congelados": se descartan


class SinClaveError(RuntimeError):
    """No hay clave de Giphy/KLIPY en el .env."""


def hay_clave() -> bool:
    return bool(os.getenv("GIPHY_API_KEY") or os.getenv("KLIPY_API_KEY"))


# ----------------------------------------------------------------------------
# Archivos locales
# ----------------------------------------------------------------------------

def listar_carpeta(carpeta=None):
    """Rutas de tus GIFs/stickers: la carpeta `gifs/` (y la vieja `stickers/`)."""
    if carpeta:
        carpeta = Path(carpeta)
        carpeta.mkdir(parents=True, exist_ok=True)
        return sorted(str(p) for p in carpeta.iterdir() if p.suffix.lower() in EXTENSIONES)
    return BIB.listar("gifs")


def _tarjeta(img, radio=34, borde=(240, 188, 78), grosor=7):
    """Esquinas redondeadas + borde dorado + sombra (para GIFs sin transparencia)."""
    w, h = img.size
    m = 22
    lienzo = Image.new("RGBA", (w + 2 * m, h + 2 * m), (0, 0, 0, 0))
    sombra = Image.new("L", lienzo.size, 0)
    ImageDraw.Draw(sombra).rounded_rectangle((m, m + 8, m + w, m + h + 8), radio, fill=150)
    sombra = sombra.filter(ImageFilter.GaussianBlur(10))
    cap = Image.new("RGBA", lienzo.size, (0, 0, 0, 255))
    cap.putalpha(sombra)
    lienzo.alpha_composite(cap)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radio, fill=255)
    base = img.convert("RGBA")
    base.putalpha(mask)
    lienzo.alpha_composite(base, dest=(m, m))
    ImageDraw.Draw(lienzo).rounded_rectangle((m, m, m + w - 1, m + h - 1), radio,
                                             outline=borde + (255,), width=grosor)
    return lienzo


def _desplazar(m, dy, dx):
    """Mueve una máscara booleana sin que se enrolle por los bordes."""
    out = np.zeros_like(m)
    h, w = m.shape
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = m[ys, xs]
    return out


def _dilatar(m):
    return m | _desplazar(m, 1, 0) | _desplazar(m, -1, 0) | _desplazar(m, 0, 1) | _desplazar(m, 0, -1)


def _fondo_del_borde(frames):
    """Color del fondo si el borde del GIF es liso (blanco, negro, pantalla verde...). Si no, None."""
    muestras = []
    for f in frames[:: max(1, len(frames) // 4)]:
        a = np.asarray(f.convert("RGB"), dtype=np.int16)
        borde = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
        muestras.append(borde)
    borde = np.concatenate(muestras)
    color = np.median(borde, axis=0)
    cerca = (np.abs(borde - color).sum(axis=1) < 60).mean()
    return (color, float(cerca)) if cerca >= 0.80 else (None, float(cerca))


def _quitar_fondo_frame(img, color, tol=60):
    """Vuelve transparente el fondo liso que toca los bordes (bordes suavizados)."""
    rgba = np.array(img.convert("RGBA"))
    rgb = rgba[..., :3].astype(np.int16)
    dist = np.abs(rgb - color).sum(axis=2)
    cand = dist < tol
    alcance = np.zeros_like(cand)
    alcance[0, :], alcance[-1, :], alcance[:, 0], alcance[:, -1] = cand[0, :], cand[-1, :], cand[:, 0], cand[:, -1]
    for _ in range(max(cand.shape)):            # el fondo se "riega" desde los bordes hacia adentro
        nuevo = _dilatar(alcance) & cand
        if (nuevo == alcance).all():
            break
        alcance = nuevo
    # borde suave: alrededor del fondo, la transparencia depende de qué tan parecido al fondo es el pixel
    banda = _dilatar(_dilatar(alcance)) & ~alcance
    suave = np.clip((dist - tol * 0.5) / (tol * 1.5), 0, 1)
    alfa = np.ones(cand.shape, np.float32)
    alfa[alcance] = 0.0
    alfa[banda] = suave[banda]
    alfa_img = Image.fromarray((alfa * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.7))
    previo = Image.fromarray(rgba[..., 3])
    out = Image.fromarray(rgba[..., :3].astype(np.uint8)).convert("RGBA")
    out.putalpha(Image.fromarray(np.minimum(np.asarray(alfa_img), np.asarray(previo))))
    return out, float(alcance.mean())


def rembg_disponible() -> bool:
    try:
        import rembg  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _con_rembg(frames, progreso=None):
    """Quita fondos NO lisos con IA local (pip install rembg onnxruntime). None si no está o falla."""
    try:
        from rembg import new_session, remove
    except Exception:  # noqa: BLE001
        return None
    try:
        sesion = new_session(os.getenv("REMBG_MODELO", "u2net"))
        out = []
        for i, f in enumerate(frames):
            out.append(remove(f, session=sesion).convert("RGBA"))
            if progreso and i % 8 == 0:
                progreso(f"Quitando el fondo… {int(100 * i / len(frames))}%")
        return out
    except Exception:  # noqa: BLE001
        return None


def _fondo_liso(frames):
    color, _ = _fondo_del_borde(frames)
    if color is None:
        return None
    nuevos, fracs = [], []
    for f in frames:
        nf, fr = _quitar_fondo_frame(f, color)
        nuevos.append(nf)
        fracs.append(fr)
    return nuevos if 0.04 <= float(np.mean(fracs)) <= 0.93 else None   # ni nada, ni todo el cuadro


def quitar_fondo(frames, progreso=None, preferir_ia=False):
    """
    (frames_nuevos, se_logro). Fondo liso (blanco, negro, verde...) -> se borra por código; fondo
    complicado -> rembg (IA local) si lo tienes instalado. preferir_ia=True prueba primero la IA
    (mejor para personajes). Si nada funciona devuelve los frames igual y False.
    """
    orden = ("ia", "liso") if preferir_ia else ("liso", "ia")
    for metodo in orden:
        nuevos = _fondo_liso(frames) if metodo == "liso" else _con_rembg(frames, progreso)
        if nuevos:
            return nuevos, True
    return frames, False


def quitar_fondo_imagen(img):
    """Una sola imagen (PIL) -> (imagen, se_logro). Si ya trae transparencia, la deja como está."""
    img = img.convert("RGBA")
    if np.asarray(img.getchannel("A")).min() <= 250:
        return img, True
    nuevos, ok = quitar_fondo([img])
    return nuevos[0], ok


_cache = {}


def cargar_sticker(ruta, lado_max=380, sin_fondo=None):
    """
    Devuelve {"frames": [RGBA...], "durs": [seg...], "tarjeta": bool}.
    Los frames ya vienen escalados a `lado_max` como máximo.
    sin_fondo: True = quitar el fondo (si no tiene transparencia); None = solo en GIFs animados.
    """
    ruta = str(ruta)
    clave = (ruta, os.path.getmtime(ruta), lado_max, sin_fondo)
    if clave in _cache:
        return _cache[clave]
    im = Image.open(ruta)
    frames, durs = [], []
    for fr in ImageSequence.Iterator(im):
        durs.append(max(0.02, (fr.info.get("duration", 80) or 80) / 1000.0))
        frames.append(fr.convert("RGBA"))
        if len(frames) >= 200:
            break
    # si tiene demasiados frames, quédate con uno de cada n
    if len(frames) > MAX_FRAMES:
        paso = int(np.ceil(len(frames) / MAX_FRAMES))
        durs = [sum(durs[i:i + paso]) for i in range(0, len(frames), paso)]
        frames = frames[::paso]
    w, h = frames[0].size
    k = min(1.0, lado_max / max(w, h))
    if k < 1.0:
        frames = [f.resize((max(2, int(w * k)), max(2, int(h * k))), Image.LANCZOS) for f in frames]
    alfa_min = min(np.asarray(f.getchannel("A")).min() for f in frames[:3])
    tarjeta = alfa_min > 250      # sin transparencia -> tarjeta con borde
    quitar = (len(frames) > 1) if sin_fondo is None else bool(sin_fondo)
    if tarjeta and quitar:
        frames, logrado = quitar_fondo(frames)
        tarjeta = not logrado
    if tarjeta:
        frames = [_tarjeta(f) for f in frames]
    res = {"frames": frames, "durs": durs, "tarjeta": tarjeta}
    _cache[clave] = res
    return res


# ----------------------------------------------------------------------------
# Búsqueda en tendencia (Giphy / Tenor)
# ----------------------------------------------------------------------------

def _descargar(url, destino):
    destino = Path(destino)
    if destino.exists() and destino.stat().st_size > 1000:
        return str(destino)
    r = requests.get(url, timeout=40, stream=True)
    r.raise_for_status()
    n = 0
    CARPETA_CACHE.mkdir(parents=True, exist_ok=True)
    with open(destino, "wb") as f:
        for trozo in r.iter_content(65536):
            n += len(trozo)
            if n > MAX_BYTES:
                f.close()
                destino.unlink(missing_ok=True)
                return None
            f.write(trozo)
    return str(destino)


def _forma_ok(w, h, cuadrado):
    try:
        w, h = float(w), float(h)
    except (TypeError, ValueError):
        return True
    if not cuadrado or w <= 0 or h <= 0:
        return True
    return 0.7 <= w / h <= 1.45                      # los memes de reacción «tipo así» son casi cuadrados


def _giphy(consulta, tendencia, cantidad, solo_stickers, clave, grande=False, cuadrado=False, quietos=False):
    tipo = "stickers" if solo_stickers else "gifs"
    if tendencia or not consulta:
        url = f"https://api.giphy.com/v1/{tipo}/trending"
        params = {"api_key": clave, "limit": max(10, cantidad * 3), "rating": "pg-13"}
    else:
        url = f"https://api.giphy.com/v1/{tipo}/search"
        params = {"api_key": clave, "q": consulta, "limit": max(15, cantidad * 5),
                  "rating": "pg-13", "lang": "es"}
    r = requests.get(url, params=params, timeout=25)
    r.raise_for_status()
    urls = []
    for d in r.json().get("data", []):
        imgs = d.get("images", {})
        orig = imgs.get("original") or {}
        if not _forma_ok(orig.get("width"), orig.get("height"), cuadrado):
            continue
        try:                                    # descarta los de 2-3 cuadros (se ven congelados)
            if not quietos and int(orig.get("frames") or 99) < MIN_FRAMES:
                continue
        except (TypeError, ValueError):
            pass
        u = ((imgs.get("downsized_medium") if grande else None) or imgs.get("fixed_height")
             or orig or {}).get("url")
        if u:
            urls.append(u)
    return urls


def _urls_klipy(item):
    """Saca de un resultado de KLIPY la mejor URL (gif o webp, tamaño medio) y su ancho/alto."""
    f = item.get("file") or item.get("files") or {}
    for tam in ("md", "sm", "hd", "xs"):
        t = f.get(tam) if isinstance(f, dict) else None
        if not isinstance(t, dict):
            continue
        for fmt in ("gif", "webp", "png", "jpg"):
            x = t.get(fmt)
            if isinstance(x, dict) and x.get("url"):
                return x["url"], x.get("width"), x.get("height")
    for k in ("gif", "webp", "url"):                 # formatos más simples
        x = item.get(k)
        if isinstance(x, str) and x.startswith("http"):
            return x, item.get("width"), item.get("height")
    return None, None, None


def _klipy(consulta, tendencia, cantidad, solo_stickers, clave, cuadrado=False):
    tipo = "stickers" if solo_stickers else "gifs"
    base = f"https://api.klipy.com/api/v1/{clave}/{tipo}/"
    params = {"per_page": max(15, cantidad * 5), "customer_id": "luna-editor", "locale": "es",
              "content_filter": "medium"}
    if tendencia or not consulta:
        r = requests.get(base + "trending", params=params, timeout=25)
    else:
        params["q"] = consulta
        r = requests.get(base + "search", params=params, timeout=25)
    r.raise_for_status()
    js = r.json()
    datos = js.get("data", js)
    lista = datos.get("data", []) if isinstance(datos, dict) else (datos if isinstance(datos, list) else [])
    urls = []
    for d in lista:
        if not isinstance(d, dict):
            continue
        u, w, h = _urls_klipy(d)
        if u and _forma_ok(w, h, cuadrado):
            urls.append(u)
    return urls


def _buscar_urls(consulta, tendencia, cantidad, solo_stickers, grande=False, cuadrado=False, quietos=False):
    giphy, klipy = os.getenv("GIPHY_API_KEY"), os.getenv("KLIPY_API_KEY")
    if not giphy and not klipy:
        raise SinClaveError(
            "Para buscar stickers y memes en internet necesito una clave gratis en tu archivo .env:\n"
            "GIPHY_API_KEY=tu_clave   (developers.giphy.com → Create an App → API)\n"
            "o KLIPY_API_KEY=tu_clave (klipy.com → developers)")
    urls, error = [], None
    for nombre in ("giphy", "klipy"):
        try:
            if nombre == "giphy" and giphy:
                urls = _giphy(consulta, tendencia, cantidad, solo_stickers, giphy, grande, cuadrado, quietos)
            elif nombre == "klipy" and klipy:
                urls = _klipy(consulta, tendencia, cantidad, solo_stickers, klipy, cuadrado)
        except Exception as e:  # noqa: BLE001   si una falla, prueba la otra
            error = e
            urls = []
        if urls:
            break
    if not urls and error is not None:
        raise error
    return urls


def _bajar_urls(urls, cantidad):
    rutas = []
    for u in urls:
        ul = u.lower().split("?")[0]
        ext = next((e for e in (".gif", ".webp", ".png", ".jpg") if ul.endswith(e)), ".gif")
        nombre = hashlib.md5(u.encode()).hexdigest()[:12] + ext
        try:
            ruta = _descargar(u, CARPETA_CACHE / nombre)
        except Exception:  # noqa: BLE001
            ruta = None
        if ruta:
            rutas.append(ruta)
        if len(rutas) >= cantidad:
            break
    return rutas


def buscar(consulta="", cantidad=4, tendencia=True, solo_stickers=True, grande=False):
    """
    Descarga `cantidad` stickers/GIFs y devuelve sus rutas locales.
    tendencia=True  -> lo que está en tendencia ahora mismo (ignora la consulta).
    tendencia=False -> resultados de búsqueda para `consulta`.
    """
    urls = _buscar_urls(consulta, tendencia, cantidad, solo_stickers, grande)
    random.shuffle(urls)
    return _bajar_urls(urls, cantidad)


# ----------------------------------------------------------------------------
# Memes de reacción «tipo así» (caras de meme cuadradas, como los reels de audios cringe)
# ----------------------------------------------------------------------------

# palabra que se dice (raíz, sin tildes) -> búsquedas en inglés que traen memes de ese estilo
REACCIONES = [
    (("jaja", "jeje", "risa", "rei", "gracioso", "chiste", "comico"), ["laughing meme face", "spongebob laughing", "crying laughing meme"]),
    (("cringe", "verguenza", "pena", "incomodo", "raro"), ["cringe face meme", "awkward meme face", "cursed emoji"]),
    (("wtf", "enserio", "neta", "perdon", "confund"), ["confused meme face", "what meme", "huh cat meme"]),
    (("wow", "increible", "brutal", "impresion", "asombr"), ["shocked face meme", "surprised pikachu", "shocked dog meme"]),
    (("miedo", "susto", "terror", "asust", "horror"), ["scared meme face", "cursed image meme", "horror meme face"]),
    (("enoj", "rabia", "molest", "odio", "furia", "ira"), ["angry meme face", "rage face meme", "screaming dog meme"]),
    (("triste", "llor", "dolor", "sad"), ["crying meme face", "sad cat meme", "sad hamster meme"]),
    (("amor", "coquet", "linda", "lindo", "bell", "guap", "hermos", "beso", "rosa"), ["flirty emoji meme", "smirk meme face", "rizz meme"]),
    (("rico", "rica", "ricas", "ricos", "delicios", "comida", "hambre", "galleta", "postre", "sabor", "dulce", "pastel"), ["yummy meme face", "hungry meme", "licking lips meme"]),
    (("dinero", "plata", "pesos", "caro", "barato", "pagar"), ["money meme face", "rich meme", "stonks meme"]),
    (("loco", "locura", "demente"), ["crazy face meme", "insane meme face", "troll face"]),
    (("asco", "feo", "guacala", "puaj"), ["disgusted meme face", "eww meme", "gagging meme"]),
    (("pensando", "pensar", "idea", "quizas"), ["thinking meme face", "hmm meme", "galaxy brain meme"]),
    (("fuerte", "epico", "poder", "duro", "facil"), ["chad meme face", "sigma meme", "gigachad"]),
    (("jamas", "nel", "nop", "nope"), ["nope meme", "no no meme face", "disappointed meme face"]),
    (("claro", "obvio", "exacto", "obviamente"), ["yes meme face", "nodding meme", "thumbs up meme"]),
    (("dorm", "cansad", "sueno", "flojera"), ["tired meme face", "sleepy meme", "exhausted meme"]),
    (("baila", "fiesta", "musica", "cancion", "perreo"), ["dancing meme", "vibing cat", "party meme"]),
    (("perro", "perrit", "firulais"), ["funny dog meme", "dog side eye meme"]),
    (("gato", "michi", "gatit"), ["cat meme face", "smirking cat meme"]),
    (("mama", "papa", "familia", "abuela"), ["mom meme face", "family meme reaction"]),
    (("trabajo", "jefe", "escuela", "tarea", "examen"), ["stressed meme face", "this is fine meme"]),
]
GENERICAS = ["reaction meme face", "troll face meme", "cursed emoji", "side eye meme", "smirk meme",
             "anime reaction meme", "spongebob meme face", "cartoon reaction meme", "cursed cat meme",
             "dog reaction meme", "blank stare meme", "manga face reaction"]


def _sin_tilde(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(t).lower()) if unicodedata.category(c) != "Mn")


def reaccion_para(palabra):
    """La búsqueda de meme de reacción que pega con esa palabra (o None si no pega con ninguna)."""
    w = re.sub(r"[^a-zñ]", "", _sin_tilde(palabra))
    if len(w) < 2:
        return None
    for raices, consultas in REACCIONES:
        for r in raices:
            if (len(r) <= 3 and w == r) or (len(r) > 3 and w.startswith(r)):
                return random.choice(consultas)
    return None


_CACHE_REACCION = {}


def buscar_reaccion(consulta=None, cantidad=1, animados=True):
    """
    Memes de reacción «tipo así» (cuadrados, cara de meme). Los busca y los baja solo. -> [rutas en caché]
    consulta=None -> uno al azar de los genéricos (troll face, cursed emoji, side eye…).
    """
    q = (consulta or random.choice(GENERICAS)).strip()
    if "meme" not in q and "face" not in q:
        q += " meme"
    clave = (q, cantidad)
    if clave in _CACHE_REACCION and all(os.path.exists(r) for r in _CACHE_REACCION[clave]):
        return list(_CACHE_REACCION[clave])
    urls = _buscar_urls(q, False, cantidad, solo_stickers=False, cuadrado=True, quietos=not animados)
    if not urls:                                      # sin cuadrados: acepta cualquiera
        urls = _buscar_urls(q, False, cantidad, solo_stickers=False, quietos=True)
    urls = urls[: max(6, cantidad * 3)]
    random.shuffle(urls)
    rutas = _bajar_urls(urls, cantidad)
    _CACHE_REACCION[clave] = rutas
    return rutas


def buscar_para_producto(producto, cantidad=4):
    """Mezcla: lo que está en tendencia ahora + temas del producto + reacciones que funcionan siempre."""
    n_tend = max(1, cantidad // 3)
    rutas = buscar("", n_tend, tendencia=True, solo_stickers=True)
    propias = list(CONSULTAS.get(producto, []))
    generales = list(GENERALES)
    random.shuffle(propias)
    random.shuffle(generales)
    consultas = propias[:3] + generales[:2]      # cada video prueba temas distintos
    for q in consultas:
        if len(rutas) >= cantidad:
            break
        try:
            rutas += buscar(q, cantidad - len(rutas), tendencia=False, solo_stickers=True)
        except SinClaveError:
            raise
        except Exception:  # noqa: BLE001
            continue
    # quita repetidos
    vistos, unicos = set(), []
    for r in rutas:
        if r not in vistos:
            vistos.add(r)
            unicos.append(r)
    return unicos[:cantidad]