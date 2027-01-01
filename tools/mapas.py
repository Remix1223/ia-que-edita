"""
MAPAS DE PUNTOS: cada país (y los continentes y el mundo) como una rejilla de puntos, sin internet.
tools/datos/mapas.json sale de Natural Earth 1:50m (dominio público). Para rehacerlo: python -m tools.mapas <geojson>
"""
import json
import math
import re
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

ARCHIVO = Path(__file__).resolve().parent / "datos" / "mapas.json"
LADO = 46                          # puntos del lado largo
ALIAS = {"eeuu": "USA", "ee uu": "USA", "estados unidos": "USA", "estados unidos de america": "USA", "usa": "USA", "eua": "USA", "norteamerica": "USA", "inglaterra": "GBR", "gran bretana": "GBR",
         "reino unido": "GBR", "holanda": "NLD", "corea": "KOR", "corea del sur": "KOR", "corea del norte": "PRK", "rusia": "RUS", "china": "CHN",
         "emiratos": "ARE", "emiratos arabes": "ARE", "chequia": "CZE", "turquia": "TUR", "planeta": "MUNDO", "tierra": "MUNDO", "todo el mundo": "MUNDO", "mundo": "MUNDO",
         "latinoamerica": "LATAM", "america latina": "LATAM", "sudamerica": "SURAMERICA", "suramerica": "SURAMERICA", "america del sur": "SURAMERICA",
         "europa": "EUROPA", "africa": "AFRICA", "asia": "ASIA"}


def _n(t):
    t = unicodedata.normalize("NFD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", t)).strip()


@lru_cache(1)
def _todos():
    return json.loads(ARCHIVO.read_text(encoding="utf-8"))


def buscar(pais):
    """-> {"nombre", "cols", "filas", "celdas": [[x, y]]} o None."""
    d, x = _todos(), re.sub(r"^(el|la|los|las) ", "", _n(pais))
    clave = ALIAS.get(x) or next((k for k, v in d.items() if x and x in (_n(v["nombre"]), _n(v.get("en")), k.lower())), None)
    m = d.get(clave)
    if not m:
        return None
    celdas = [[i, y] for y, f in enumerate(m["filas"]) for i, c in enumerate(bin(int(f, 16))[3:]) if c == "1"]      # (un 1 delante guarda los ceros)
    return {"nombre": m["nombre"], "cols": m["cols"], "filas": len(m["filas"]), "celdas": celdas}


def _rejilla(polis, lado):
    """Polígonos [[(lon, lat)]] -> rejilla de puntos (proyección equirrectangular, sin estirar en su latitud)."""
    from PIL import Image, ImageDraw
    xs, ys = [x for p in polis for x, _y in p], [y for p in polis for _x, y in p]
    x0, y1 = min(xs), max(ys)
    k = math.cos(math.radians(max(-62, min(62, (min(ys) + y1) / 2))))
    w, h = (max(xs) - x0) * k, y1 - min(ys)
    cols, filas = (lado, max(1, round(lado * h / w))) if w >= h else (max(1, round(lado * w / h)), lado)
    z = 8
    im = Image.new("L", (cols * z, filas * z), 0)
    d = ImageDraw.Draw(im)
    for p in polis:
        d.polygon([((x - x0) * k / w * cols * z, (y1 - y) / h * filas * z) for x, y in p], fill=255)
    im = im.resize((cols, filas), Image.BOX)
    return cols, [format(int("1" + "".join("1" if im.getpixel((x, y)) >= 110 else "0" for x in range(cols)), 2), "x") for y in range(filas)]


def _construir(geojson):
    def area(p):
        return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1]))) / 2

    def centro(p):
        return sum(x for x, _y in p) / len(p), sum(y for _x, y in p) / len(p)

    def hueco(p, q):
        (a, b, c, d), (e, f, g, h) = caja(p), caja(q)
        return math.hypot(max(0, e - c, a - g), max(0, f - d, b - h))

    def caja(p):
        xs, ys = [x for x, _y in p], [y for _x, y in p]
        return min(xs), min(ys), max(xs), max(ys)
    out, grupos = {}, {"MUNDO": [], "LATAM": [], "SURAMERICA": [], "EUROPA": [], "AFRICA": [], "ASIA": []}
    for f in json.loads(Path(geojson).read_text(encoding="utf-8"))["features"]:
        q, g = f["properties"], f["geometry"]
        ps = [[tuple(c[:2]) for c in pol[0]] for pol in (g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]])]
        iso = q["ADM0_A3"]
        mayor = max(ps, key=area)
        grandes = [p for p in ps if area(p) > 0.4]
        if iso != "ATA":
            grupos["MUNDO"] += grandes
        if q["CONTINENT"] == "South America":
            grupos["SURAMERICA"] += grandes
        if q["CONTINENT"] == "South America" or iso in ("MEX", "GTM", "HND", "SLV", "NIC", "CRI", "PAN", "CUB", "DOM", "PRI", "BLZ", "HTI"):
            grupos["LATAM"] += [p for p in ps if area(p) > 0.1]
        if q["CONTINENT"] == "Europe" and iso != "RUS":
            grupos["EUROPA"] += [p for p in ps if area(p) > 0.3 and -25 < centro(p)[0] < 45 and centro(p)[1] > 34]
        if q["CONTINENT"] in ("Africa", "Asia"):
            grupos["AFRICA" if q["CONTINENT"] == "Africa" else "ASIA"] += grandes
        if iso == "RUS":
            ps = [[(x + 360 if x < 0 else x, y) for x, y in p] for p in ps]
        # la parte principal y lo que tiene cerca (Baleares sí; Canarias, Alaska o la Guayana, no: achican el mapa)
        cerca, resto = [mayor], [p for p in ps if p is not mayor and area(p) >= 0.002 * area(mayor)]
        while True:
            pega = [p for p in resto if any(hueco(p, q_) < 3.5 for q_ in cerca)]
            if not pega:
                break
            cerca += pega
            resto = [p for p in resto if p not in pega]
        cols, filas = _rejilla(cerca, LADO)
        out[iso] = {"nombre": q.get("NAME_ES") or q["NAME"], "en": q["NAME"], "cols": cols, "filas": filas}
    nombres = {"MUNDO": "El mundo", "LATAM": "Latinoamérica", "SURAMERICA": "Sudamérica", "EUROPA": "Europa", "AFRICA": "África", "ASIA": "Asia"}
    for k, ps in grupos.items():
        cols, filas = _rejilla(ps, 76 if k == "MUNDO" else 52)
        out[k] = {"nombre": nombres[k], "cols": cols, "filas": filas}
    ARCHIVO.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    _construir(sys.argv[1])
