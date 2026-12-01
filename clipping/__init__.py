"""Luna Clipping Studio: clips verticales desde links, archivos o directos."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_CLIPS = RAIZ / "clips"
CARPETA_TRABAJO = RAIZ / "clipping_cache"
for _c in (CARPETA_CLIPS, CARPETA_TRABAJO):
    try:
        _c.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

ANCHO, ALTO = 1080, 1920

# Registro de errores: si algo falla, el detalle queda en  clipping.log  (junto a main.py)
import logging

LOG = logging.getLogger("luna.clipping")
if not LOG.handlers:
    LOG.setLevel(logging.INFO)
    try:
        _h = logging.FileHandler(RAIZ / "clipping.log", encoding="utf-8")
        _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOG.addHandler(_h)
    except OSError:
        LOG.addHandler(logging.NullHandler())
