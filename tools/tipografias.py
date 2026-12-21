"""
(Antes se llamaba tools/fuentes.py; se renombró para no confundirlo con el fuentes.py de Clipping.)
Fuentes y estilos de letra de los reels.

- Las fuentes viven en tools/fuentes/ (todas gratuitas, licencia abierta de Google Fonts).
- Si falta alguna, se descarga sola la primera vez (necesita internet una sola vez).
- Si no se puede descargar, usa una fuente del sistema para que NUNCA se rompa el video.

Estilos disponibles (ver ESTILOS):
  normal, elegante, neon, gamer, pelicula, manuscrita, variado
"El estilo "variado" usa una fuente distinta en cada texto.
"""
import os
import zlib
from pathlib import Path

from PIL import ImageFont

CARPETA = Path(__file__).resolve().parent / "fuentes"
BASE = "https://raw.githubusercontent.com/google/fonts/main/"

# clave: (carpeta en el repo, archivo remoto, archivo local, peso si es variable)
CATALOGO = {
    # --- gruesas / bloque ---
    "anton":      ("ofl/anton", "Anton-Regular.ttf", "Anton-Regular.ttf", None),
    "bebas":      ("ofl/bebasneue", "BebasNeue-Regular.ttf", "BebasNeue-Regular.ttf", None),
    "blackops":   ("ofl/blackopsone", "BlackOpsOne-Regular.ttf", "BlackOpsOne-Regular.ttf", None),
    "luckiest":   ("apache/luckiestguy", "LuckiestGuy-Regular.ttf", "LuckiestGuy-Regular.ttf", None),
    "pathway":    ("ofl/pathwaygothicone", "PathwayGothicOne-Regular.ttf", "PathwayGothicOne-Regular.ttf", None),
    "oswald":     ("ofl/oswald", "Oswald%5Bwght%5D.ttf", "Oswald-Variable.ttf", 300),
    # --- neón ---
    "tiltneon":   ("ofl/tiltneon", "TiltNeon%5BXROT,YROT%5D.ttf", "TiltNeon-Variable.ttf", None),
    "neonderthaw": ("ofl/neonderthaw", "Neonderthaw-Regular.ttf", "Neonderthaw-Regular.ttf", None),
    # --- serifa / elegantes ---
    "cormorant":  ("ofl/cormorantgaramond", "CormorantGaramond-Italic%5Bwght%5D.ttf",
                   "CormorantGaramond-Italic-Variable.ttf", 600),
    "playfair":   ("ofl/playfairdisplay", "PlayfairDisplay-Italic%5Bwght%5D.ttf",
                   "PlayfairDisplay-Italic-Variable.ttf", 700),
    "abril":      ("ofl/abrilfatface", "AbrilFatface-Regular.ttf", "AbrilFatface-Regular.ttf", None),
    "dmserif":    ("ofl/dmserifdisplay", "DMSerifDisplay-Regular.ttf",
                   "DMSerifDisplay-Regular.ttf", None),
    "marcellus":  ("ofl/marcellus", "Marcellus-Regular.ttf", "Marcellus-Regular.ttf", None),
    "cinzel":     ("ofl/cinzel", "Cinzel%5Bwght%5D.ttf", "Cinzel-Variable.ttf", 800),
    # --- cursivas ---
    "lobster":    ("ofl/lobster", "Lobster-Regular.ttf", "Lobster-Regular.ttf", None),
    "pacifico":   ("ofl/pacifico", "Pacifico-Regular.ttf", "Pacifico-Regular.ttf", None),
    # --- otras ---
    "courier":    ("ofl/courierprime", "CourierPrime-Bold.ttf", "CourierPrime-Bold.ttf", None),
    "nunito":     ("ofl/nunito", "Nunito%5Bwght%5D.ttf", "Nunito-Variable.ttf", 800),
    # estilo "motion" (reels de explicación) y textos de la app: tipografía geométrica limpia
    "archivoblack": ("ofl/archivoblack", "ArchivoBlack-Regular.ttf", "ArchivoBlack-Regular.ttf", None),
    "poppins_xb": ("ofl/poppins", "Poppins-ExtraBold.ttf", "Poppins-ExtraBold.ttf", None),
    "poppins_b":  ("ofl/poppins", "Poppins-Bold.ttf", "Poppins-Bold.ttf", None),
    "poppins_sb": ("ofl/poppins", "Poppins-SemiBold.ttf", "Poppins-SemiBold.ttf", None),
    "poppins_m":  ("ofl/poppins", "Poppins-Medium.ttf", "Poppins-Medium.ttf", None),
}

# rol -> clave de fuente.  titulo = textos grandes, cuerpo = textos chicos, acento = palabra destacada
ESTILOS = {
    "normal":     dict(titulo="anton", cuerpo="oswald", acento="anton"),
    "elegante":   dict(titulo="cormorant", cuerpo="playfair", acento="cinzel"),
    "neon":       dict(titulo="tiltneon", cuerpo="oswald", acento="neonderthaw"),
    "gamer":      dict(titulo="blackops", cuerpo="pathway", acento="anton"),
    "pelicula":   dict(titulo="luckiest", cuerpo="cormorant", acento="dmserif"),
    "manuscrita": dict(titulo="lobster", cuerpo="cormorant", acento="pacifico"),
}
# los estilos que se quitaron se cambian por el más parecido (para que nada se rompa)
_ANTIGUOS = {"futurista": "neon", "comic": "pelicula"}
POOL_TITULOS = ["anton", "bebas", "cinzel", "blackops", "abril", "dmserif", "tiltneon", "neonderthaw",
                "cormorant", "playfair", "lobster", "luckiest", "pathway", "courier"]
POOL_CUERPO = ["oswald", "nunito", "marcellus", "cormorant"]

DESCRIPCION_ESTILOS = {
    "normal": "Letra gruesa y limpia (estilo clásico de reels).",
    "elegante": "Serif elegante, tipo lujo.",
    "neon": "Letreros de neón que brillan.",
    "gamer": "Estilo gamer / militar.",
    "pelicula": "Bloque grueso + serifa cursiva, como los edits de películas.",
    "manuscrita": "Cursiva elegante, como escrita a mano.",
    "variado": "Una letra distinta en cada texto (mucha variedad).",
}

_SISTEMA = [
    "C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf",
    "/System/Library/Fonts/Supplemental/Impact.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]

_estado = {"estilo": "normal", "semilla": 0}
_cache_rutas = {}
_cache_fuentes = {}


def usar_estilo(nombre: str, semilla: int = 0):
    """Fija el estilo de letra para los próximos textos."""
    nombre = _ANTIGUOS.get(nombre, nombre)
    nombre = nombre if (nombre in ESTILOS or nombre == "variado") else "normal"
    _estado["estilo"], _estado["semilla"] = nombre, semilla
    return nombre


def clave_fuente(rol: str = "titulo", texto: str = "") -> str:
    est = _estado["estilo"]
    if est != "variado":
        return ESTILOS[est].get(rol, ESTILOS[est]["titulo"])
    h = zlib.crc32(f"{texto}|{_estado['semilla']}".encode("utf-8"))
    if rol == "cuerpo":
        return POOL_CUERPO[h % len(POOL_CUERPO)]
    return POOL_TITULOS[h % len(POOL_TITULOS)]


def _ruta(clave: str):
    if clave in _cache_rutas:
        return _cache_rutas[clave]
    repo, remoto, local, _ = CATALOGO[clave]
    p = CARPETA / local
    if not p.exists():
        try:
            import requests
            r = requests.get(f"{BASE}{repo}/{remoto}", timeout=40)
            if r.status_code == 200 and len(r.content) > 5000:
                CARPETA.mkdir(parents=True, exist_ok=True)
                p.write_bytes(r.content)
        except Exception:  # noqa: BLE001
            pass
    _cache_rutas[clave] = p if p.exists() else None
    return _cache_rutas[clave]


def _cargar_clave(clave: str, size: int):
    k = (clave, size)
    if k in _cache_fuentes:
        return _cache_fuentes[k]
    f = None
    ruta = _ruta(clave)
    if ruta:
        try:
            f = ImageFont.truetype(str(ruta), size)
            peso = CATALOGO[clave][3]
            if peso:
                try:
                    f.set_variation_by_axes([peso])
                except Exception:  # noqa: BLE001
                    pass
        except OSError:
            f = None
    if f is None:
        ruta_env = os.getenv("FUENTE_TITULOS")
        for r in ([ruta_env] if ruta_env else []) + _SISTEMA:
            if r and os.path.exists(r):
                try:
                    f = ImageFont.truetype(r, size)
                    break
                except OSError:
                    continue
    if f is None:
        try:
            f = ImageFont.load_default(size=size)
        except TypeError:
            f = ImageFont.load_default()
    _cache_fuentes[k] = f
    return f


def cargar(size: int, rol: str = "titulo", texto: str = ""):
    return _cargar_clave(clave_fuente(rol, texto), size)


def limpiar_viejas():
    """Borra de tools/fuentes las fuentes que ya no se usan (las infantiles que se quitaron)."""
    usadas = {v[2] for v in CATALOGO.values()}
    remotion = CARPETA.parent.parent / "remotion" / "public" / "fuentes"
    for f in [x for c in (CARPETA, remotion) for x in list(c.glob("*.ttf")) + list(c.glob("*.otf"))]:
        if f.name not in usadas:
            try:
                f.unlink()
                print("borrada:", f.name)
            except OSError:
                pass


def descargar_todas():
    """Descarga todas las fuentes de una vez y borra las viejas: python -m tools.tipografias"""
    limpiar_viejas()
    for clave in CATALOGO:
        print(f"{clave:12}", "OK" if _ruta(clave) else "NO SE PUDO DESCARGAR")


if __name__ == "__main__":
    descargar_todas()