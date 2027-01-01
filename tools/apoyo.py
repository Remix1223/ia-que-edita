"""
INSERTOS DE APOYO: si en lo que dices hay algo que se puede ver («explosión», «dinero»), un clip o una foto corta de eso.
Primero tus archivos (videos/, imagenes/, gifs/ o lo que mandaste, si su nombre lo dice) y, si no hay, una foto de dominio
público o CC0 (sin atribución obligatoria): de una lista ya revisada (tools/datos/apoyo.json) o buscada en Wikimedia Commons
y Openverse, sin clave. A internet solo sale la palabra que se busca: nada tuyo.
"""
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CACHE = RAIZ / "edicion_cache" / "apoyo"
CARPETAS = ("videos", "imagenes", "gifs")
EXT_FOTO = (".jpg", ".jpeg", ".png", ".webp")
EXT_CLIP = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".gif")
LISTA = Path(__file__).resolve().parent / "datos" / "apoyo.json"
API = "https://api.openverse.org/v1/images/"

# raíz de la palabra (sin tildes) -> lo que se busca
VISUALES = {
    "explosion": "explosion fireball", "explot": "explosion fireball", "bomba": "explosion fireball", "dinero": "cash money bills",
    "billete": "cash money bills", "millonari": "cash money bills", "fuego": "fire flames", "incendi": "fire flames", "volcan": "volcano eruption lava",
    "playa": "tropical beach", "oceano": "ocean waves", "ciudad": "city skyline night", "avion": "airplane flying sky", "carro": "sports car", "coche": "sports car",
    "moto": "motorcycle", "perro": "dog portrait", "gato": "cat portrait", "pizza": "pizza", "hamburgues": "hamburger", "comida": "delicious food plate",
    "gimnasio": "gym weights", "lluvia": "rain window", "tormenta": "lightning storm", "rayo": "lightning storm", "espacio": "galaxy nebula",
    "galaxia": "galaxy nebula", "planeta": "planet earth space", "cohete": "rocket launch", "bosque": "forest path", "montana": "mountain peak snow",
    "oro": "gold bars", "diamante": "diamond gem", "cerebro": "human brain", "hospital": "hospital corridor", "escuela": "classroom", "libro": "old books",
    "celular": "smartphone hand", "telefono": "smartphone hand", "camara": "camera lens", "guitarra": "guitar", "futbol": "soccer ball stadium",
    "boxeo": "boxing ring", "corona": "gold crown", "trofeo": "trophy cup", "robot": "robot", "hielo": "ice cave", "cafe": "coffee cup", "desierto": "desert dunes",
    "castillo": "castle", "tiburon": "shark", "leon": "lion", "dinosauri": "dinosaur skeleton", "calavera": "skull", "fiesta": "concert crowd lights",
}


def _n(t):
    from tools.motion import _n as n
    return n(t)


def visual(palabra):
    """La raíz y lo que se busca si la palabra es algo que se puede ver; None si no."""
    w = _n(palabra)
    for raiz in sorted(VISUALES, key=len, reverse=True):
        # las raíces cortas, palabra entera (o su plural): «oro» no es «oración», ni «gato» es «gatorade»
        if w == raiz or w in (raiz + "s", raiz + "es") or len(raiz) >= 7 and w.startswith(raiz):
            return raiz, VISUALES[raiz]
    return None


def tuyo(raiz, extra=()):
    """Un archivo tuyo cuyo nombre diga eso, o None."""
    cands = [Path(x) for x in extra]
    for c in CARPETAS:
        if (RAIZ / c).is_dir():
            cands += sorted(x for x in (RAIZ / c).iterdir() if x.is_file())
    for p in cands:
        if p.suffix.lower() in EXT_FOTO + EXT_CLIP and p.is_file():
            if any(w == raiz or w == raiz + "s" or len(raiz) >= 5 and w.startswith(raiz) for w in map(_n, re.split(r"[\W_]+", p.stem)) if w):
                return p
    return None


def _pedir(url, tope=12_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": "VideoEditorApp/1.0 (personal video editor)"})
    with urllib.request.urlopen(req, timeout=12) as r:
        d = r.read(tope + 1)
    if len(d) > tope:
        raise ValueError("demasiado grande")
    return d


_turno, _espera = threading.Lock(), {}


def _segundos(e):
    """Cuánto pide esperar un 429."""
    v = str(e.headers.get("Retry-After") or "")
    return int(v) if v.isdigit() else 600


def _api(sitio, url):
    """Una búsqueda: de una en una y espaciadas; si el sitio pide esperar, no se insiste hasta entonces. -> dict o {}"""
    with _turno:
        falta = _espera.get(sitio, 0) - time.time()
        if falta > 3:
            return {}
        time.sleep(max(0.0, falta))
        _espera[sitio] = time.time() + 1.2
        try:
            return json.loads(_pedir(url))
        except urllib.error.HTTPError as e:
            if e.code == 429:
                _espera[sitio] = time.time() + _segundos(e)
        except Exception:  # noqa: BLE001  (sin internet: no hay imagen y el edit sigue)
            pass
        return {}


@lru_cache(1)
def _elegidas():
    """Las fotos ya revisadas a mano: [{"pide": [formas de pedirla], "url", "original", "titulo", "licencia"}]."""
    try:
        return json.loads(LISTA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


_NEUTRAS = set("big giant huge close up closeup night day photo beautiful delicious plate flames space sky flying path trees snow peak window drops "
               "portrait tropical palm blue launch corridor bills dollars money weights skyline nebula gem human".split())


def _de_la_lista(consulta):
    """La revisada si es justo lo pedido («gold crown» no son lingotes ni «car crash» un coche): [{"url", …}] o []."""
    ws = {w if w.endswith("ss") else w.rstrip("s") for w in consulta.lower().split()}
    neutras = {w.rstrip("s") for w in _NEUTRAS}
    for r in _elegidas():
        for forma in r["pide"]:
            f = {w.rstrip("s") for w in forma.split()}
            if f <= ws and ws - f <= neutras | {w.rstrip("s") for o in r["pide"] for w in o.split()}:
                return [r, dict(r, url=r["original"])]
    return []


def _commons(consulta):
    """Fotos de dominio público o CC0 de Wikimedia Commons."""
    q = urllib.parse.urlencode({"action": "query", "generator": "search", "gsrnamespace": 6, "gsrlimit": 10, "prop": "imageinfo", "iiprop": "url|size|extmetadata",
                                "gsrsearch": f"{consulta} haslicense:unrestricted filetype:bitmap", "iiurlwidth": 1600, "iiextmetadatafilter": "LicenseShortName", "format": "json"})
    for _ in range(3):
        d = _api("commons", f"https://commons.wikimedia.org/w/api.php?{q}")
        if "error" not in d:
            break
        time.sleep(1.5)                                    # «search is too busy»: suele pasar enseguida
    out = []
    for p in sorted((d.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99)):
        i = (p.get("imageinfo") or [{}])[0]
        lic = ((i.get("extmetadata") or {}).get("LicenseShortName") or {}).get("value", "")
        if min(i.get("width") or 0, i.get("height") or 0) >= 700 and (lic.startswith("CC0") or "ublic domain" in lic):
            out.append({"url": i.get("thumburl") or i["url"], "titulo": p["title"], "licencia": lic})
    return out


def _openverse(consulta):
    q = urllib.parse.urlencode({"q": consulta, "license": "cc0,pdm", "page_size": 8, "source": "stocksnap,rawpixel,nasa", "mature": "false"})
    return [{"url": r["url"], "titulo": r.get("title"), "licencia": r["license"]} for r in _api("openverse", f"{API}?{q}").get("results") or []
            if r.get("license") in ("cc0", "pdm")]


def _bajar(url):
    """La foto, también de una en una; si el sitio pide una pausa, se respeta y se sigue sin foto."""
    sitio = urllib.parse.urlparse(url).netloc
    with _turno:
        falta = _espera.get(sitio, 0) - time.time()
        if falta > 3:
            raise OSError("el sitio pidió esperar")
        time.sleep(max(0.0, falta))
        _espera[sitio] = time.time() + 1.5
        try:
            return _pedir(url)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                _espera[sitio] = time.time() + _segundos(e)
            raise


def libre(consulta):
    """Una foto de dominio público de eso (en caché) o None. Guarda de dónde salió al lado, en .json."""
    CACHE.mkdir(parents=True, exist_ok=True)
    base = CACHE / hashlib.md5(consulta.encode()).hexdigest()[:12]
    foto, ficha = base.with_suffix(".jpg"), base.with_suffix(".json")
    if foto.is_file():
        return foto
    import io
    from PIL import Image
    for fuente in ((lambda: _de_la_lista(consulta)), (lambda: _commons(consulta)), (lambda: _openverse(consulta))):
        for r in fuente()[:4]:
            try:
                im = Image.open(io.BytesIO(_bajar(r["url"]))).convert("RGB")
                if min(im.size) < 500:
                    continue
                im.thumbnail((1800, 1800))
                im.save(foto, quality=88)
                ficha.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
                return foto
            except Exception:  # noqa: BLE001  (enlace roto: la siguiente)
                continue
    return None


def buscar(palabra, extra=()):
    """-> {"ruta", "de": "tuyo" | "libre", "raiz"} o None."""
    v = visual(palabra)
    if not v:
        return None
    p = tuyo(v[0], extra)
    if p:
        return {"ruta": str(p), "de": "tuyo", "raiz": v[0]}
    p = libre(v[1])
    return {"ruta": str(p), "de": "libre", "raiz": v[0]} if p else None
