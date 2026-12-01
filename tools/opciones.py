"""
Opciones de estilo del reel y las PREGUNTAS que la app le hace al usuario antes de generar.

Para conectarlo con el chat (llm_handler.py) hacen falta solo 2 cosas:
  1) sumar PARAMETROS_HERRAMIENTA a las 'properties' de la herramienta generar_video_promocional
  2) pegar INSTRUCCIONES_PREGUNTAS dentro del prompt de sistema del modelo
Las funciones normalizar_* aceptan frases libres ("sci-fi", "fuego azul", "mi imagen"...).
"""
import unicodedata

from tools.fuentes import DESCRIPCION_ESTILOS


def _limpio(x) -> str:
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower().strip()
    return x


# ---------------------------------------------------------------- normalizadores

def normalizar_fondo(v) -> str:
    x = _limpio(v)
    if any(k in x for k in ("negro", "black", "solo letra", "sin fondo", "solo texto")):
        return "negro"
    if any(k in x for k in ("archivo", "mi imagen", "mia", "subir", "foto", "propia", "tengo")):
        return "archivo"
    if any(k in x for k in ("color", "liso", "sin imagen", "marca", "simple")):
        return "color"
    return "ia"


def normalizar_estilo_letra(v) -> str:
    x = _limpio(v)
    mapa = [
        ("variad", "variado"), ("mezcla", "variado"), ("mixto", "variado"), ("mucha", "variado"),
        ("sci", "futurista"), ("futur", "futurista"), ("geometr", "futurista"), ("tecno", "futurista"),
        ("eleg", "elegante"), ("serif", "elegante"), ("lujo", "elegante"), ("fino", "elegante"),
        ("gamer", "gamer"), ("militar", "gamer"),
        ("comic", "comic"), ("caricatura", "comic"),
        ("manuscrit", "manuscrita"), ("mano", "manuscrita"), ("marcador", "manuscrita"),
        ("cursiva", "manuscrita"),
        ("normal", "normal"), ("clasic", "normal"), ("basic", "normal"), ("simple", "normal"),
    ]
    for k, e in mapa:
        if k in x:
            return e
    return "variado"


def normalizar_efecto(v):
    """None = sin efecto; si no, 'fuego' | 'azul' | 'verde' | 'morado'."""
    x = _limpio(v)
    if x in ("", "ninguno", "ninguna", "no", "sin efecto", "none", "false"):
        return None
    if "azul" in x:
        return "azul"
    if "verde" in x:
        return "verde"
    if "moro" in x or "morado" in x or "violeta" in x or "purpura" in x:
        return "morado"
    return "fuego"


def normalizar_objeto3d(v) -> str:
    x = _limpio(v)
    if x in ("ninguno", "ninguna", "no", "sin", "none", "false"):
        return "ninguno"
    if "gema" in x or "diamante" in x or "joya" in x:
        return "gema"
    if "moneda" in x:
        return "moneda"
    return "auto"


# ---------------------------------------------------------------- textos para el chat

PARAMETROS_HERRAMIENTA = {
    "fondo_modo": {
        "type": "string", "enum": ["ia", "archivo", "negro", "color"],
        "description": "ia = la IA genera el fondo; archivo = usa la imagen del usuario "
                       "(ruta_fondo); negro = fondo negro solo letras; color = fondo liso de la marca.",
    },
    "ruta_fondo": {"type": "string", "description": "Ruta de la imagen del usuario (si fondo_modo=archivo)."},
    "tema_fondo": {
        "type": "string",
        "description": "De qué quiere el usuario el fondo (ej. 'diamantes azules y fuego'). "
                       "Úsalo con fondo_modo=ia.",
    },
    "estilo_letra": {
        "type": "string",
        "enum": ["normal", "elegante", "futurista", "gamer", "comic", "manuscrita", "variado"],
        "description": "Estilo de letra. futurista = sci-fi geométrica. variado = una letra distinta por texto.",
    },
    "efecto_palabra": {
        "type": "string", "enum": ["ninguno", "fuego", "fuego azul", "fuego verde", "fuego morado"],
        "description": "Efecto animado de llamas en una palabra clave del texto.",
    },
    "palabra_efecto": {"type": "string", "description": "Palabra que lleva el efecto (opcional; si no, se elige sola)."},
    "objeto3d": {
        "type": "string", "enum": ["auto", "gema", "moneda", "ninguno"],
        "description": "Objeto 3D giratorio (auto = según el producto).",
    },
}

INSTRUCCIONES_PREGUNTAS = """ANTES de llamar a generar_video_promocional, pregúntale al usuario (UNA pregunta a la vez, corta, con opciones numeradas) lo que aún no haya dicho:
1) FONDO: "¿Tienes una imagen de fondo? 1) Sí, la subo yo  2) No, que la genere la IA  3) Fondo liso de la marca". Si elige IA, pregunta "¿De qué quieres el fondo? (ej. diamantes y fuego, neón gamer, ciudad de noche)" y pásalo en tema_fondo. Hazlo llamativo y relacionado con el producto.
2) ESTILO DE LETRA: "¿Qué estilo de letra? 1) Normal  2) Elegante  3) Futurista / sci-fi geométrica  4) Gamer  5) Cómic  6) Manuscrita  7) Mucha variedad".
3) EFECTO: "¿Quieres que una palabra tenga fuego? 1) Sí, fuego  2) Fuego azul  3) Fuego verde  4) Fuego morado  5) No".
4) 3D: "¿Quieres un objeto 3D girando (gema/moneda)? 1) Sí  2) No".
5) VOZ: hombre, mujer o ninguna (si no la dijo).
Si el usuario ya respondió algo (o dice "tú decide"), no lo repitas: usa un valor por defecto. Cuando tengas todo, llama a la herramienta."""


def describir_estilos() -> str:
    return "\n".join(f"- {k}: {v}" for k, v in DESCRIPCION_ESTILOS.items())