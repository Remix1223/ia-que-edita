"""
LO QUE ELIGES, GUARDADO: punto de partida para el próximo edit (por estilo).

    from tools import preferencias as PF
    PF.ajustar("amv", "ritmo", 1.15)            # «muy rápido» -> planos ~15 % más largos la próxima vez
    PF.poner("amv", "texto", "serif_fundido")    # el estilo de texto que elegiste
    PF.de("amv")                                 # {"ritmo": 1.15, "sat": 1.0, "calido": 0.0, "texto": ..., ...}

Archivo: luna_preferencias.json junto a main.py (en .gitignore: es tuyo, no se sube).
- ritmo: multiplica el largo de los planos (1 = como tu referencia; >1 más lento, <1 más rápido).
- sat / calido: corrimiento del color sobre la LUT del estilo (lo que elegiste en «🎨 Colores»).
- texto: el estilo de texto que elegiste en «🔤 Texto feo».
- _musica: canciones usadas (con género y si te gustaron), géneros que eliges, las que ya te enseñó y referencias
  (videos o canciones que dijiste que te gustan, para afinar las recomendaciones).
- ab: cuántas veces elegiste la versión más rápida o la más calmada.
"""
import json
import re
import unicodedata
from pathlib import Path

ARCHIVO = Path(__file__).resolve().parent.parent / "luna_preferencias.json"
BASE = {"ritmo": 1.0, "sat": 1.0, "calido": 0.0, "texto": None, "ab": {"rapida": 0, "calmada": 0}, "me_gusta": 0}
LIMITES = {"ritmo": (0.6, 1.8), "sat": (0.5, 1.6), "calido": (-40.0, 40.0)}


def _leer():
    try:
        return json.loads(ARCHIVO.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _escribir(d):
    tmp = ARCHIVO.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ARCHIVO)


def de(estilo):
    """Las preferencias de ese estilo (con los valores de base para lo que nunca elegiste)."""
    d = _leer().get(str(estilo)) or {}
    out = json.loads(json.dumps(BASE))
    out.update({k: v for k, v in d.items() if k in BASE})
    return out


def poner(estilo, clave, valor):
    d = _leer()
    e = d.setdefault(str(estilo), {})
    if clave in LIMITES and valor is not None:
        a, b = LIMITES[clave]
        valor = round(max(a, min(b, float(valor))), 3)
    e[clave] = valor
    _escribir(d)
    return valor


def ajustar(estilo, clave, factor=None, suma=None):
    """ritmo/sat: se multiplica; calido: se suma. -> valor nuevo."""
    actual = de(estilo)[clave]
    nuevo = actual * factor if factor is not None else actual + (suma or 0)
    return poner(estilo, clave, nuevo)


def contar(estilo, clave, sub=None):
    d = _leer()
    e = d.setdefault(str(estilo), {})
    if sub is None:
        e[clave] = int(e.get(clave, 0)) + 1
    else:
        e.setdefault(clave, {})
        e[clave][sub] = int(e[clave].get(sub, 0)) + 1
    _escribir(d)


# ----------------------------------------------------------------------------- música
FAMILIAS = (("bachata", r"bachat"), ("funk", r"\bfunk|montagem|automotivo|mandel"), ("phonk", r"phonk"),
            ("reggaetón", r"reg+a?eton|regueton|perreo"), ("dembow", r"dembow"), ("cumbia", r"cumbia"),
            ("salsa y merengue", r"salsa|merengue"), ("corridos", r"corrido"), ("trap latino", r"trap lat|latin trap"),
            ("trap", r"\btrap|hip ?hop|\brap\b|drill"), ("lo-fi", r"lo ?fi|chill"), ("humor", r"meme|humor|comed"),
            ("orquestal", r"orquest|epic|trailer|cinemat|instrumental|piano|neoclas"), ("rock", r"rock|metal|punk"),
            ("indie", r"indie|folk"), ("balada", r"balada|ballad"),
            ("electrónica", r"electr|house|synth|techno|wave|dubstep|edm|dance"), ("pop", r"pop|soul|r b\b|disco"))
LATINAS = {"bachata", "funk", "reggaetón", "dembow", "cumbia", "salsa y merengue", "corridos", "trap latino"}


def familia(genero):
    """«bachata remix» -> «bachata», «funk brasileño» -> «funk»… (lo que se cuenta y se compara). "" si no se sabe."""
    x = unicodedata.normalize("NFD", str(genero or "").lower())
    x = re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in x if unicodedata.category(c) != "Mn"))
    return next((f for f, p in FAMILIAS if re.search(p, x)), "")


def musica():
    """-> {"usadas": [{"id", "titulo", "artista", "genero", "grupo", "gusto"}], "generos": {familia: veces},
    "mostradas", "referencias": [{"id", "titulo", "generos", "nota"}]}"""
    return {"usadas": [], "generos": {}, "mostradas": [], "referencias": [], **(_leer().get("_musica") or {})}


def musica_referencia(ficha):
    """Algo que dijiste que te gusta (un video o una canción de ejemplo): afina lo que se te recomienda."""
    m = musica()
    m["referencias"] = [r for r in m["referencias"] if r.get("id") != ficha.get("id")][-7:] + [ficha]
    _guardar_musica(m)


def _guardar_musica(m):
    d = _leer()
    d["_musica"] = m
    _escribir(d)


def _ficha(c):
    return {k: c.get(k) for k in ("id", "titulo", "artista", "genero", "grupo")}


def musica_elegida(c):
    """La canción que se queda en el edit (recomendada o dicha por ti)."""
    m = musica()
    antes = next((u for u in m["usadas"] if u.get("id") and u["id"] == c.get("id")), {})
    m["usadas"] = [u for u in m["usadas"] if u is not antes][-39:] + [dict(_ficha(c), gusto=antes.get("gusto", 0))]
    # una que dijiste tú no trae género: se mira si el título lo dice («Imitadora Funk», «Bachata Mix»)
    f = familia(c.get("genero")) or c.get("genero") or familia(f"{c.get('titulo')} {c.get('artista') or ''}")
    if f:
        m["generos"][f] = m["generos"].get(f, 0) + 1
    _guardar_musica(m)


def musica_mostrada(canciones):
    m = musica()
    m["mostradas"] = (m["mostradas"] + [_ficha(c) for c in canciones])[-30:]
    _guardar_musica(m)


def musica_gusto(id_, valor):
    """valor = 1 (me gusta: se puede volver a recomendar) o -1 (la cambiaste)."""
    m = musica()
    for u in m["usadas"]:
        if id_ and u.get("id") == id_ and not (valor < 0 < u.get("gusto", 0)):
            u["gusto"] = valor
    _guardar_musica(m)


def resumen(estilo):
    """Texto corto de lo que se aplicó como punto de partida, o "" si no hay nada elegido."""
    p = de(estilo)
    partes = []
    if abs(p["ritmo"] - 1) >= 0.05:
        partes.append("planos más largos" if p["ritmo"] > 1 else "planos más cortos")
    if abs(p["sat"] - 1) >= 0.05:
        partes.append("colores más vivos" if p["sat"] > 1 else "colores más apagados")
    if abs(p["calido"]) >= 3:
        partes.append("más cálido" if p["calido"] > 0 else "más frío")
    if p["texto"]:
        partes.append(f"texto «{p['texto']}»")
    return ", ".join(partes)
