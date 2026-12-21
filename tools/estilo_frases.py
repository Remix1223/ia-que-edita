"""
Estilo «FRASES CLAVE» (como los edits de películas de Instagram):

  - El video va en vertical con el fondo desenfocado (lo hace el editor).
  - NO se subtitula todo: solo salen en grande las frases fuertes (remates, giros), de 1 a 4 palabras,
    de UN solo color (rojo por defecto) y con una letra distinta en cada frase (bloque o serif).
  - Al final, cierre en negro con una palabra.

La IA (Groq) elige las frases; sin IA se eligen por reglas (frases cortas con fuerza después de una pausa).

Uso suelto:
    from tools import editor_video as ED, estilo_frases as EF
    EF.editar_frases(ED, "mi_clip.mp4", llm_json=handler._llm_json, cierre="HISTORIA")

Lo usa también el asistente de edición como el diseño «Frases clave».
Necesita los dos retoques de aplicar_parches.py en editor_video.py (parámetro capas_extra).
"""
import json
import math
import re
import unicodedata

from PIL import Image, ImageDraw, ImageFilter

from tools import tipografias as F

COLORES = {"rojo": (230, 0, 0), "amarillo": (255, 220, 20), "blanco": (255, 255, 255),
           "azul": (60, 170, 255), "verde": (70, 235, 120), "dorado": (240, 188, 78), "naranja": (255, 130, 35)}
FUENTES_BLOQUE = ["luckiest", "anton", "pathway", "blackops"]          # letras gruesas, en MAYÚSCULAS
FUENTES_SERIF = ["cormorant", "dmserif", "playfair", "lobster"]        # letras tipo libro, como se escribe
ANCHO_TEXTO = 0.70            # el bloque de texto ocupa ~70 % del ancho del video
Y_TEXTO = 0.50                # centro vertical


def _n(x) -> str:
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", " ", x).strip()


def _clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def _out_back(x, s=1.7):
    x = _clamp(x) - 1
    return 1 + (s + 1) * x ** 3 + s * x ** 2


def color_de(c):
    if isinstance(c, (tuple, list)) and len(c) == 3:
        return tuple(int(v) for v in c)
    return COLORES.get(_n(c), COLORES["rojo"])


def fuente_para(i: int, texto: str = "") -> tuple:
    """(clave de fuente, ¿en mayúsculas?). Alterna bloque y serif para que no se vea siempre igual."""
    if i % 3 == 2:
        return FUENTES_SERIF[(i // 3) % len(FUENTES_SERIF)], False
    return FUENTES_BLOQUE[(i - i // 3) % len(FUENTES_BLOQUE)], True


# ----------------------------------------------------------------------------
# Dibujo
# ----------------------------------------------------------------------------

def _envolver(texto, f, maxw):
    lineas, act = [], ""
    for pal in texto.split():
        prueba = (act + " " + pal).strip()
        if act and f.getlength(prueba) > maxw:
            lineas.append(act)
            act = pal
        else:
            act = prueba
    if act:
        lineas.append(act)
    return lineas


def render_texto(texto, clave, W, color, mayus=True, ancho=ANCHO_TEXTO, tam_max=None):
    """Imagen RGBA con el texto: letra gruesa con borde oscuro y sombra suave, ajustada a `ancho` del cuadro."""
    texto = texto.upper() if mayus else texto
    maxw = W * ancho
    tam = int(tam_max or W * 0.15)
    while True:
        f = F._cargar_clave(clave, tam)
        lineas = _envolver(texto, f, maxw)
        if (len(lineas) <= 3 and all(f.getlength(l) <= maxw for l in lineas)) or tam <= 28:
            break
        tam -= 4
    alto_l = int(tam * 1.08)
    borde = max(2, int(tam * 0.055))
    pad = borde + int(tam * 0.25)
    w = int(max(f.getlength(l) for l in lineas)) + 2 * pad
    h = alto_l * len(lineas) + 2 * pad
    sombra = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ds, di = ImageDraw.Draw(sombra), ImageDraw.Draw(img)
    for i, l in enumerate(lineas):
        x = (w - f.getlength(l)) / 2
        y = pad + i * alto_l
        ds.text((x + tam * 0.03, y + tam * 0.06), l, font=f, fill=(0, 0, 0, 200), stroke_width=borde,
                stroke_fill=(0, 0, 0, 200))
        di.text((x, y), l, font=f, fill=tuple(color) + (255,), stroke_width=borde, stroke_fill=(25, 0, 0, 255))
    sombra = sombra.filter(ImageFilter.GaussianBlur(max(1.5, tam * 0.04)))
    sombra.alpha_composite(img)
    return sombra


def _pegar(fr, img, cx, cy, alfa=1.0, escala=1.0):
    if escala != 1.0:
        img = img.resize((max(2, int(img.width * escala)), max(2, int(img.height * escala))), Image.BILINEAR)
    a = img.getchannel("A")
    if alfa < 0.999:
        a = a.point([int(v * alfa) for v in range(256)])
    fr.paste(img.convert("RGB"), (int(cx - img.width / 2), int(cy - img.height / 2)), a)
    return fr


class FraseClave:
    """Una frase grande, quieta, que entra con un golpecito y sale con un fundido."""

    def __init__(self, t0, dur, texto, clave, mayus=True, color=COLORES["rojo"], y=Y_TEXTO):
        self.t0, self.t1 = float(t0), float(t0) + max(0.6, float(dur))
        self.texto, self.clave, self.mayus, self.color, self.y = texto, clave, mayus, color_de(color), y
        self._cache = {}

    def pintar(self, fr, t):
        if not (self.t0 <= t <= self.t1):
            return fr
        W, H = fr.size
        if W not in self._cache:
            self._cache[W] = render_texto(self.texto, self.clave, W, self.color, self.mayus)
        entrada = (t - self.t0) / 0.16
        escala = 0.78 + 0.22 * _out_back(entrada) if entrada < 1 else 1.0
        alfa = min(_clamp(entrada * 2.5), _clamp((self.t1 - t) / 0.18))
        return _pegar(fr, self._cache[W], W / 2, H * self.y, alfa, escala)


class CierreNegro:
    """Pantalla negra al final con una palabra (como el «HISTORIA» del video de referencia)."""

    def __init__(self, t0, texto, color=COLORES["rojo"], clave="blackops"):
        self.t0, self.texto, self.color, self.clave = float(t0), texto, color_de(color), clave
        self._cache = {}

    def pintar(self, fr, t):
        if t < self.t0:
            return fr
        W, H = fr.size
        a = _clamp((t - self.t0) / 0.45)
        fr = Image.blend(fr, Image.new("RGB", fr.size, (0, 0, 0)), a)
        if W not in self._cache:
            self._cache[W] = render_texto(self.texto, self.clave, W, self.color, True, 0.6, int(W * 0.07))
        return _pegar(fr, self._cache[W], W / 2, H * 0.5, _clamp((t - self.t0 - 0.2) / 0.4))


# ----------------------------------------------------------------------------
# Elegir las frases
# ----------------------------------------------------------------------------

def _grupos(palabras):
    out, act = [], []
    for p in palabras:
        w = str(p.get("w", "")).strip()
        if not w:
            continue
        if act and p["t0"] - act[-1]["t1"] > 0.35:
            out.append(act)
            act = []
        act.append(p)
        if w[-1] in ".?!…":
            out.append(act)
            act = []
    if act:
        out.append(act)
    return out


def _limpiar(texto):
    t = re.sub(r"\s+", " ", str(texto)).strip(" ,;:-–—¿¡\"'«»")
    return t[:1].upper() + t[1:] if t else t


def planear_por_reglas(palabras, total, max_n):
    """Sin IA: se queda con el remate (últimas 1-4 palabras) de las frases más 'fuertes'."""
    cand = []
    prev_fin = 0.0
    for g in _grupos(palabras):
        remate = g[-4:] if len(g) > 4 else g
        texto = _limpiar(" ".join(p["w"] for p in remate))
        if len(texto) < 3:
            prev_fin = g[-1]["t1"]
            continue
        fuerza = 0.0
        fuerza += 2.0 if g[-1]["w"].strip()[-1:] in "!?" else (0.8 if g[-1]["w"].strip()[-1:] == "." else 0.0)
        fuerza += sum(min(len(p["w"]), 9) for p in remate) / 14.0
        fuerza += 1.0 if len(g) <= 4 else 0.0
        fuerza += 1.0 if g[0]["t0"] - prev_fin > 0.6 else 0.0
        cand.append((fuerza, remate[0]["t0"], remate[-1]["t1"], texto))
        prev_fin = g[-1]["t1"]
    elegidas = []
    for fuerza, t0, t1, texto in sorted(cand, key=lambda c: -c[0]):
        if 0.3 <= t0 <= total - 2.0 and all(abs(t0 - e["t0"]) >= 3.5 for e in elegidas):
            elegidas.append({"t0": t0, "dur": _clamp(t1 - t0 + 0.9, 1.4, 2.8, ), "texto": texto})
        if len(elegidas) >= max_n:
            break
    return sorted(elegidas, key=lambda e: e["t0"])


def _lineas_tiempo(palabras):
    lineas, frase, t_ini = [], [], None
    for p in palabras:
        if t_ini is None:
            t_ini = p["t0"]
        frase.append(p["w"])
        if len(frase) >= 10 or p["w"][-1:] in ".?!":
            lineas.append(f"[{t_ini:.1f}s] " + " ".join(frase))
            frase, t_ini = [], None
    if frase:
        lineas.append(f"[{t_ini:.1f}s] " + " ".join(frase))
    return lineas


def _anclar(palabras, texto, t_pedido):
    """Busca en la transcripción las palabras de `texto` cerca de `t_pedido` -> (t0, t1) reales o None."""
    toks = _n(texto).split()
    if not toks:
        return None
    norm = [_n(p["w"]) for p in palabras]
    mejor = None
    for i in range(len(palabras) - len(toks) + 1):
        if all(norm[i + k] == toks[k] for k in range(len(toks))):
            d = abs(palabras[i]["t0"] - t_pedido)
            if d <= 3.0 and (mejor is None or d < mejor[0]):
                mejor = (d, palabras[i]["t0"], palabras[i + len(toks) - 1]["t1"])
    return (mejor[1], mejor[2]) if mejor else None


def planear_con_ia(palabras, total, llm_json, max_n):
    sistema = (
        "Eres editor de edits virales de películas y series para Instagram y TikTok. Te paso lo que se dice en el "
        "video con el segundo en que se dice. Elige las %d frases MÁS FUERTES para poner en pantalla en letras "
        "grandes: remates, giros, frases memorables o con carga emocional. Cada una de 1 a 4 palabras, copiada "
        "LITERALMENTE de lo que se dice (no inventes ni resumas). Sepáralas al menos 4 segundos y no pongas "
        "ninguna en los primeros 0.5 s. Responde SOLO JSON: "
        '{"frases":[{"t": segundo en que se dice la primera palabra, "texto": "la frase"}]}' % max_n)
    r = llm_json(sistema, "\n".join(_lineas_tiempo(palabras))[:6000], 900)
    out = []
    for e in (r or {}).get("frases", []) if isinstance(r, dict) else []:
        try:
            t, texto = float(e["t"]), _limpiar(e["texto"])
        except (KeyError, TypeError, ValueError):
            continue
        if not texto or len(texto.split()) > 5 or not (0.3 <= t <= total - 2.0):
            continue
        anc = _anclar(palabras, texto, t)
        if anc:
            t0, t1 = anc
        else:
            t0, t1 = t, t + 0.3 * len(texto.split())
        if all(abs(t0 - o["t0"]) >= 3.0 for o in out):
            out.append({"t0": t0, "dur": _clamp(t1 - t0 + 0.9, 1.4, 2.8), "texto": texto})
        if len(out) >= max_n:
            break
    return sorted(out, key=lambda e: e["t0"])


def planear(palabras, total, llm_json=None, max_n=None):
    """-> lista de {t0, dur, texto} (tiempos del video ORIGINAL)."""
    max_n = max_n or max(2, min(12, int(total / 6)))
    if len(palabras) < 4:
        return []
    if llm_json is not None:
        try:
            r = planear_con_ia(palabras, total, llm_json, max_n)
            if r:
                return r
        except Exception:  # noqa: BLE001
            pass
    return planear_por_reglas(palabras, total, max_n)


# ----------------------------------------------------------------------------
# Conexión con el editor
# ----------------------------------------------------------------------------

def fabrica(frases, color="rojo", cierre="HISTORIA", cierre_dur=3.0):
    """Función que el editor llama con (linea, total) para crear las capas con los tiempos ya recortados."""
    col = color_de(color)

    def _crear(linea, total):
        capas, limite = [], (total - cierre_dur - 0.2) if cierre else total
        for i, fr in enumerate(frases):
            t0 = linea.a_salida(fr["t0"])
            dur = min(fr["dur"], limite - t0)
            if dur < 0.8:
                continue
            clave, mayus = fuente_para(i, fr["texto"])
            capas.append(FraseClave(t0, dur, fr["texto"], clave, mayus, col))
        if cierre:
            capas.append(CierreNegro(max(0.0, total - cierre_dur), cierre, col))
        return capas
    return _crear


def preparar(ED, ruta, llm_json=None, color="rojo", cierre="HISTORIA", cierre_dur=3.0, max_n=None,
             progreso=None, idioma=None):
    """Transcribe, elige las frases y devuelve (opciones_para_editar, avisos)."""
    avisos, palabras = [], []
    try:
        palabras = ED.transcribir(ruta, progreso, idioma)
    except Exception as e:  # noqa: BLE001
        avisos.append(f"Sin frases clave: {e}")
    total = ED.info_video(ruta)["duracion"]
    frases = planear(palabras, total, llm_json, max_n) if palabras else []
    if palabras and not frases:
        avisos.append("No encontré frases fuertes en lo que se dice.")
    if not palabras and not avisos:
        avisos.append("Sin frases clave: no se escuchó voz en el video.")
    return {"palabras": palabras, "subtitulos": False, "ritmo": "ninguno",
            "capas_extra": [fabrica(frases, color, cierre, cierre_dur)]}, avisos


def editar_frases(ED, ruta, llm_json=None, color="rojo", cierre="HISTORIA", cierre_dur=3.0, formatos=("vertical",),
                  progreso=None, **extra):
    """Edita el video con este estilo de una vez. `extra` se pasa a editor_video.editar (musica=..., salida=...)."""
    opciones, avisos = preparar(ED, ruta, llm_json, color, cierre, cierre_dur, progreso=progreso)
    base = dict(filtro="cine", zoom="suave", transiciones="ninguna", emojis=False, stickers=False,
                minivideos=False, vertical_modo="blur")
    base.update(opciones)
    base.update(extra)
    r = ED.editar(ruta, formatos, progreso=progreso, llm_json=llm_json, **base)
    r.setdefault("avisos", []).extend(avisos)
    return r
