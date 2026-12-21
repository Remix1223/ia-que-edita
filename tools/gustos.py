"""
Luna aprende tus gustos: cuando dices 👍 «me gustó» o 👎 «no me gustó» guarda el diseño, el color y la música,
y la próxima vez recomienda lo que más te gusta.  (archivo: luna_gustos.json junto a main.py)
"""
import json
from pathlib import Path

ARCHIVO = Path(__file__).resolve().parent.parent / "luna_gustos.json"


def _leer():
    try:
        return json.loads(ARCHIVO.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def registrar(info, valor):
    """info = {"diseno": "amv", "grado": "oscuro", "musica": "phonk", "estilo": "..."}; valor = +1 o -1"""
    d = _leer()
    for clave, v in (info or {}).items():
        if v:
            d.setdefault(clave, {})
            d[clave][str(v)] = d[clave].get(str(v), 0) + valor
    ARCHIVO.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def favorito(clave, opciones=None, minimo=2):
    """Lo que más te gusta de esa clave (si le diste 👍 al menos `minimo` veces más que 👎), o None."""
    puntos = _leer().get(clave) or {}
    cand = [(p, k) for k, p in puntos.items() if (opciones is None or k in opciones) and p >= minimo]
    return max(cand)[1] if cand else None


def evitar(clave):
    return {k for k, p in (_leer().get(clave) or {}).items() if p <= -2}
