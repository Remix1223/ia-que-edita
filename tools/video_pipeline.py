"""
Generación automática del reel promocional de un producto.

Flujo:
  1. Guion en 4 escenas (Groq, JSON). Si la IA falla, usa una plantilla.
  2. 3 imágenes con IA (Pollinations/Flux). Si fallan, fondo de la marca.
  3. Voz opcional por escena (hombre / mujer) con edge-tts.
  4. Render con el motor de animación (texto 3D, letrero, giros, cámara).
  5. Mezcla de audio y exportación a MP4 vertical 1080x1920.
"""
import copy
import json
import os
import random
import re
import shutil
import time

from dotenv import load_dotenv
from groq import Groq
from moviepy import AudioFileClip, CompositeAudioClip, concatenate_videoclips
from PIL import Image

from tools import escenas as E
from tools import biblioteca as BIB, fuentes, personajes as PJ, sfx, stickers as ST
from tools.animaciones import ALTO, ANCHO, FPS, Acabado
from tools.imagenes_ia import ALTO_GEN, ANCHO_GEN, fondo_de_respaldo, generar_imagen
from tools.marca import NOMBRE_TIENDA
from tools.opciones import (normalizar_efecto, normalizar_estilo_letra, normalizar_fondo,
                             normalizar_objeto3d)
from tools.voces import generar_audio

load_dotenv()

CARPETA_SALIDA = "videos_generados"
CARPETA_PROYECTOS = os.path.join(CARPETA_SALIDA, "proyectos")
CARPETA_VERSIONES = os.path.join(CARPETA_SALIDA, "versiones")
MODELO = "openai/gpt-oss-120b"

INFO_PRODUCTOS = {
    "diamantes_free_fire": "diamantes de Free Fire",
    "robux": "Robux para Roblox",
    "gamepass_xbox": "Game Pass de Xbox",
    "gamepass_ps": "suscripción de juegos para PlayStation",
    "spotify": "membresía de Spotify Premium",
    "nitro": "Discord Nitro",
    "boost_nitro": "boosts de servidor de Discord",
}
NOMBRES_CORTOS = {
    "diamantes_free_fire": "Diamantes Free Fire",
    "robux": "Robux",
    "gamepass_xbox": "Game Pass Xbox",
    "gamepass_ps": "Gamepass PS",
    "spotify": "Spotify Premium",
    "nitro": "Discord Nitro",
    "boost_nitro": "Boost de Discord",
}

# Fondos LLAMATIVOS y relacionados con el producto (sin personas).
# Cada producto: (concepto para la IA del guion, [gancho, beneficios, cierre]) en inglés.
VISUAL_PRODUCTO = {
    "diamantes_free_fire": (
        "gemas/diamantes azules brillantes, fuego, explosiones, campo de batalla épico",
        ["giant glowing cyan and blue diamonds floating above a burning battlefield, orange fire "
         "sparks and embers, dramatic cinematic lighting, epic game art",
         "huge pile of shiny sparkling blue diamonds on dark metal, orange flames glowing behind, "
         "lens flare, dramatic rim light",
         "overflowing treasure chest full of glowing blue diamonds, golden light rays, magical "
         "particles, epic cinematic glow"]),
    "robux": (
        "monedas doradas brillantes, mundo de bloques de juguete colorido, cajas de regalo",
        ["shiny golden coins raining down in a colorful blocky toy world, bright playful 3D render, "
         "confetti, vibrant saturated colors",
         "colorful toy bricks world with glowing golden coins floating, bright cheerful lighting, "
         "vibrant 3D render",
         "glowing gift box bursting with golden coins and confetti, festive light rays, vibrant 3D render"]),
    "gamepass_xbox": (
        "control de videojuego verde neón, energía, discos de juegos, humo verde",
        ["glowing green neon game controller floating in dark space, energy beams and particles, "
         "dramatic lighting, cinematic",
         "wall of glowing green neon light beams and floating game discs, futuristic gaming, vibrant",
         "green neon game controller on a podium with light rays and sparks, epic cinematic glow"]),
    "gamepass_ps": (
        "control de videojuego azul neón, energía, luces azules y blancas",
        ["glowing blue neon game controller floating in dark space, light beams and sparkles, "
         "dramatic cinematic lighting",
         "futuristic gaming scene with blue and white neon light streaks and floating shapes, vibrant",
         "blue neon game controller on a podium with light rays and particles, epic glow"]),
    "spotify": (
        "audífonos, ondas de sonido verdes neón, ecualizador, ambiente de concierto",
        ["glowing green neon sound waves and equalizer bars exploding from headphones, dark "
         "background, vibrant cinematic",
         "concert stage lights with green neon beams and floating music notes, vibrant, dramatic",
         "giant headphones surrounded by glowing green sound waves and sparkles, cinematic glow"]),
    "nitro": (
        "nebulosa neón morada y azul, rayos de energía, orbes brillantes, gaming futurista",
        ["purple and blue neon cosmic nebula with glowing lightning energy orbs, futuristic gaming "
         "vibe, vibrant cinematic",
         "glowing purple energy crystals and lightning arcs in dark space, vibrant, dramatic light",
         "swirling purple galaxy with bright energy burst and sparkles, epic cinematic glow"]),
    "boost_nitro": (
        "rayos de energía rosa y morado subiendo como cohete, partículas, cosmos neón",
        ["pink and purple neon energy beams launching upward like a rocket in space, sparkling "
         "particles, vibrant cinematic",
         "glowing pink and purple crystals with lightning in a neon cosmos, vibrant, dramatic light",
         "huge burst of pink and purple energy with stars and sparkles, epic cinematic glow"]),
}

LIMITES_PALABRAS = {
    ("gancho", "texto"): 5, ("gancho", "narracion"): 16,
    ("solucion", "letrero"): 3, ("solucion", "subletrero"): 6, ("solucion", "narracion"): 16,
    ("beneficios", "encabezado"): 4, ("beneficios", "narracion"): 18,
    ("cierre", "texto"): 3, ("cierre", "narracion"): 14,
}

SISTEMA = ("Eres guionista de reels de ventas para una tienda de productos gamer y digitales. "
           "Respondes SOLO con un objeto JSON válido, sin texto adicional.")


# ----------------------------------------------------------------------------
# Guion
# ----------------------------------------------------------------------------

def _respaldo(producto: str) -> dict:
    desc, corto = INFO_PRODUCTOS[producto], NOMBRES_CORTOS[producto]
    base = {
        "gancho": {
            "narracion": f"¿Buscando {desc}? Deja de dar vueltas.",
            "texto": f"¿Buscas {corto}?",
            "prompt_imagen": ("a young adult in their twenties walking down a city street at "
                              "golden hour looking at their phone, full body shot"),
        },
        "solucion": {
            "narracion": f"Lo encuentras aquí, en {NOMBRE_TIENDA}.",
            "letrero": corto,
            "subletrero": f"Solo en {NOMBRE_TIENDA}",
        },
        "beneficios": {
            "narracion": "Atención directa, variedad y una compra fácil.",
            "encabezado": "Todo en un solo lugar",
            "puntos": ["Atención directa", "Variedad de productos", "Compra fácil"],
            "prompt_imagen": ("a dimly lit gamer room at night with neon lights, a smartphone "
                              "and a game controller on a desk"),
        },
        "cierre": {
            "narracion": "Escríbenos y haz tu pedido hoy.",
            "texto": "¡Únete ahora!",
            "prompt_imagen": ("a smiling young adult in their twenties looking at their phone, "
                              "warm indoor light, medium shot"),
        },
    }
    return base


def _recortar(texto, max_palabras: int) -> str:
    palabras = str(texto or "").replace("\n", " ").split()
    return " ".join(palabras[:max_palabras]).strip(" \"'")


def _extraer_json(texto: str):
    try:
        return json.loads(texto)
    except Exception:  # noqa: BLE001
        m = re.search(r"\{.*\}", texto, re.DOTALL)
        return json.loads(m.group(0)) if m else None


def _fusionar(datos, base: dict) -> dict:
    """Usa lo que devolvió la IA cuando es válido; si no, deja la plantilla."""
    salida = copy.deepcopy(base)
    if not isinstance(datos, dict):
        return salida
    for seccion, campos in salida.items():
        d = datos.get(seccion)
        if not isinstance(d, dict):
            continue
        for clave in list(campos):
            nuevo = d.get(clave)
            if clave == "puntos":
                if isinstance(nuevo, list):
                    limpios = [_recortar(x, 4) for x in nuevo if str(x).strip()]
                    if len(limpios) >= 3:
                        campos[clave] = limpios[:3]
            elif clave == "prompt_imagen":
                if isinstance(nuevo, str) and len(nuevo.strip()) > 20:
                    campos[clave] = nuevo.strip()[:500]
            else:
                texto = _recortar(nuevo, LIMITES_PALABRAS.get((seccion, clave), 16))
                if len(texto) >= 2:
                    campos[clave] = texto
    return salida


TOQUES = ["golden hour glow", "neon blue and orange palette", "sparks and embers floating in the air",
          "dark moody background with rim light", "dramatic fog and light beams",
          "deep contrast and glossy reflections", "explosion of light in the center"]


def _prompts_visuales(producto: str, tema: str, rnd: random.Random):
    """[gancho, beneficios, cierre]: curados por producto (o por el tema que dio el usuario)."""
    tema = (tema or "").strip()
    if tema:
        return [f"{tema}, wide cinematic shot, vibrant saturated colors, dramatic lighting",
                f"{tema}, close-up detail, glowing light, vibrant saturated colors",
                f"{tema}, epic atmosphere, light rays and sparkles, vibrant saturated colors"]
    _, base = VISUAL_PRODUCTO[producto]
    return [f"{b}, {rnd.choice(TOQUES)}" for b in base]


def _sin_personas(prompt: str) -> str:
    return prompt.rstrip(". ") + ", no people, no faces, no hands"


def _storyboard(producto: str, tema_fondo: str = "", con_personas: bool = False) -> tuple[dict, bool]:
    """Devuelve (guion, lo_hizo_la_ia)."""
    base = _respaldo(producto)
    concepto, _ = VISUAL_PRODUCTO[producto]
    base_prompts = _prompts_visuales(producto, tema_fondo, random.Random())
    if not con_personas:
        for k, pv in zip(("gancho", "beneficios", "cierre"), base_prompts):
            base[k]["prompt_imagen"] = pv
    desc = INFO_PRODUCTOS[producto]
    if con_personas:
        instr_img = ("gancho: una persona joven adulta (20-30 años) en una situación cotidiana ligada "
                     "al producto, plano medio. beneficios: ambiente o producto sin personas. "
                     "cierre: persona joven adulta sonriendo con su celular, luz cálida.")
    else:
        instr_img = ("SIN personas ni caras: solo OBJETOS y escenas del producto, muy llamativos "
                     f"(ideas: {concepto}). Colores saturados, luz dramática, estilo ilustración "
                     "cinematográfica. Cada imagen debe verse claramente relacionada con el producto.")
    if tema_fondo.strip():
        instr_img += f" Tema obligatorio de las imágenes: {tema_fondo.strip()}."
    prompt = f"""Tienda: {NOMBRE_TIENDA}. Producto a promocionar: {desc}.
Crea el guion de un reel vertical de unos 15 segundos, en español latino, tono cercano y energético.
Devuelve un JSON con EXACTAMENTE esta estructura:
{{
 "gancho": {{"narracion": "", "texto": "", "prompt_imagen": ""}},
 "solucion": {{"narracion": "", "letrero": "", "subletrero": ""}},
 "beneficios": {{"narracion": "", "encabezado": "", "puntos": ["", "", ""], "prompt_imagen": ""}},
 "cierre": {{"narracion": "", "texto": "", "prompt_imagen": ""}}
}}
Reglas:
- narracion: máximo 14 palabras, frases cortas y naturales, sin emojis.
- gancho.texto: máximo 5 palabras, impactante (pregunta o afirmación), va escrito en pantalla.
- solucion.letrero: nombre corto del producto (máximo 3 palabras). subletrero: máximo 6 palabras.
- beneficios.encabezado: máximo 4 palabras. puntos: 3 ideas de máximo 4 palabras cada una.
- cierre.texto: máximo 3 palabras (llamada a la acción).
- NO inventes precios, descuentos, cifras, tiempos de entrega, garantías ni promesas.
- prompt_imagen: en INGLÉS, imagen vibrante, llamativa y concreta (objetos específicos).
  {instr_img}
  Nunca pidas texto, logos ni marcas dentro de la imagen."""
    try:
        cliente = Groq(api_key=os.getenv("GROQ_API_KEY"))
        r = cliente.chat.completions.create(
            model=MODELO,
            messages=[{"role": "system", "content": SISTEMA}, {"role": "user", "content": prompt}],
            max_tokens=3000, temperature=0.9, reasoning_effort="low",
            response_format={"type": "json_object"},
        )
        datos = _extraer_json(r.choices[0].message.content or "")
        if isinstance(datos, dict):
            sb = _fusionar(datos, base)
            if not con_personas:   # por si la IA igual pidió personas
                for k in ("gancho", "beneficios", "cierre"):
                    sb[k]["prompt_imagen"] = _sin_personas(sb[k]["prompt_imagen"])
            if not con_personas and not (tema_fondo or "").strip():
                # sin tema del usuario: fondos curados del producto (siempre relacionados)
                for k, pv in zip(("gancho", "beneficios", "cierre"), base_prompts):
                    sb[k]["prompt_imagen"] = pv
            return sb, True
    except Exception:  # noqa: BLE001
        pass
    return base, False


# ----------------------------------------------------------------------------
# Video
# ----------------------------------------------------------------------------

def _palabra_clave(texto: str, producto: str, ultima: bool = False) -> str:
    """Palabra que lleva el efecto: la del producto si aparece; si no, la más larga."""
    palabras = [re.sub(r"\W", "", w) for w in texto.split()]
    palabras = [w for w in palabras if w]
    tokens = {t.upper() for t in re.findall(r"\w+", NOMBRES_CORTOS.get(producto, "")) if len(t) >= 4}
    if not ultima:
        for w in palabras:
            if w.upper() in tokens:
                return w
    cands = [w for w in palabras if len(w) >= 4]
    if not cands:
        return palabras[0] if palabras else ""
    return max(reversed(cands) if ultima else cands, key=len)


def _objeto3d(producto: str, modo: str):
    """(tipo, color) del objeto 3D según el producto, o None."""
    if modo == "ninguno":
        return None
    auto = {
        "diamantes_free_fire": ("gema", (70, 190, 255)),
        "robux": ("moneda", (255, 205, 90)),
        "gamepass_xbox": ("gema", (60, 220, 110)),
        "gamepass_ps": ("gema", (70, 130, 255)),
        "spotify": ("moneda", (40, 215, 100)),
        "nitro": ("gema", (150, 90, 255)),
        "boost_nitro": ("gema", (255, 90, 190)),
    }
    tipo, color = auto[producto]
    if modo in ("gema", "moneda"):
        tipo = modo
    return tipo, color



def _p(cb, msg):
    """Avisa el estado (para la interfaz) y lo imprime en consola."""
    print(f"[reel] {msg}")
    if cb:
        try:
            cb(msg)
        except Exception:  # noqa: BLE001
            pass


# ----------------------------------------------------------------------------
# Proyectos: cada video se guarda para poder EDITARLO sin rehacerlo desde cero
# ----------------------------------------------------------------------------

def _ruta_proyecto(nombre_base: str) -> str:
    return os.path.join(CARPETA_PROYECTOS, f"{nombre_base}.json")


def _guardar(pr: dict):
    os.makedirs(CARPETA_PROYECTOS, exist_ok=True)
    with open(_ruta_proyecto(pr["nombre_base"]), "w", encoding="utf-8") as f:
        json.dump(pr, f, ensure_ascii=False, indent=2)


def cargar_proyecto(video=None) -> dict:
    """
    video: nombre base ('robux_1790...'), ruta al .mp4 / .json, o None = el último que se hizo.
    """
    if video:
        base = os.path.splitext(os.path.basename(str(video)))[0]
        base = re.sub(r"_v\d+$", "", base)
        ruta = _ruta_proyecto(base)
        if not os.path.exists(ruta):
            raise FileNotFoundError(f"No encuentro el proyecto de ese video ({base}). "
                                    "Solo se pueden editar los videos hechos con esta versión.")
    else:
        if not os.path.isdir(CARPETA_PROYECTOS):
            raise FileNotFoundError("Todavía no hay ningún video para editar.")
        js = [os.path.join(CARPETA_PROYECTOS, f) for f in os.listdir(CARPETA_PROYECTOS)
              if f.endswith(".json")]
        if not js:
            raise FileNotFoundError("Todavía no hay ningún video para editar.")
        ruta = max(js, key=os.path.getmtime)
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def ultimo_proyecto():
    try:
        return cargar_proyecto()
    except FileNotFoundError:
        return None


def _a_lista(v) -> list:
    if not v:
        return []
    return [str(x) for x in ([v] if isinstance(v, str) else v) if x]


# ----------------------------------------------------------------------------
# Piezas del video (cada una se puede rehacer por separado)
# ----------------------------------------------------------------------------

def _carpeta_assets(pr) -> str:
    c = os.path.join(CARPETA_SALIDA, "assets", pr["nombre_base"])
    os.makedirs(c, exist_ok=True)
    return c


def _preparar_imagenes(pr: dict, cb=None):
    """Genera (IA) o prepara (archivo / negro / marca) las 3 imágenes de fondo."""
    carpeta = _carpeta_assets(pr)
    modo, claves = pr["fondo_modo"], ["A", "B", "C"]
    rutas = {}
    if modo == "archivo":
        fuentes_img = [r for r in _a_lista(pr.get("ruta_fondo")) if os.path.exists(r)]
        if not fuentes_img:
            raise ValueError("Elegiste usar tu propia imagen de fondo, pero no encuentro el archivo.")
        for i, c in enumerate(claves):
            rutas[c] = fuentes_img[i % len(fuentes_img)]
    elif modo in ("negro", "color"):
        for i, c in enumerate(claves):
            ruta = os.path.join(carpeta, f"{c}_{modo}.jpg")
            if modo == "negro":
                Image.new("RGB", (ANCHO_GEN, ALTO_GEN), (0, 0, 0)).save(ruta, quality=95)
            else:
                fondo_de_respaldo(pr["semilla"] + i).convert("RGB").save(ruta, quality=92)
            rutas[c] = ruta
    else:
        tipos = ("persona", "ambiente", "persona") if pr["con_personas"] else ("llamativo",) * 3
        pedidos = [pr["sb"][k]["prompt_imagen"] for k in ("gancho", "beneficios", "cierre")]
        oks = []
        for i, (c, prompt) in enumerate(zip(claves, pedidos)):
            _p(cb, f"Generando imagen de fondo {i + 1} de 3…")
            ruta, ok = generar_imagen(prompt, tipos[i], os.path.join(carpeta, f"{c}.jpg"),
                                      semilla=pr["semilla"] + i * 11 + pr.get("n_regen", 0) * 101)
            rutas[c] = ruta
            oks.append(ok)
        pr["imagenes_ia_ok"] = int(sum(oks))
        buenas = [rutas[c] for c, ok in zip(claves, oks) if ok]
        if buenas:      # si alguna falló, reutiliza una que sí salió (mejor que un fondo liso)
            for i, (c, ok) in enumerate(zip(claves, oks)):
                if not ok:
                    rutas[c] = buenas[i % len(buenas)]
    pr["imgs"] = rutas


def _narraciones(pr):
    return [pr["sb"][k]["narracion"] for k in ("gancho", "solucion", "beneficios", "cierre")]


def _preparar_voces(pr: dict, indices=None, cb=None):
    """Graba la voz de cada escena (solo las que pidas en `indices`)."""
    if pr["voz"] == "ninguna":
        pr["voces"], pr["voz_usada"] = [None] * 4, None
        return
    carpeta = _carpeta_assets(pr)
    voces = list(pr.get("voces") or [None] * 4)
    for i, texto in enumerate(_narraciones(pr)):
        if indices is not None and i not in indices and voces[i] and os.path.exists(voces[i]):
            continue
        _p(cb, f"Grabando la voz ({i + 1} de 4)…")
        ruta = os.path.join(carpeta, f"voz_{i + 1}_{int(time.time())}.mp3")
        _, pr["voz_usada"] = generar_audio(texto, ruta, pr["voz"])
        voces[i] = ruta
    pr["voces"] = voces


def _preparar_stickers(pr: dict, cb=None):
    """Resuelve de dónde salen los stickers: tus archivos, tu carpeta o la tendencia."""
    modo = pr.get("stickers_modo") or "ninguno"
    pr["aviso_stickers"] = ""
    rutas = []
    try:
        if modo == "archivos":
            rutas = [r for r in _a_lista(pr.get("stickers_archivos")) if os.path.exists(r)]
        elif modo == "carpeta":
            rutas = ST.listar_carpeta()
            if not rutas:
                pr["aviso_stickers"] = (f"La carpeta de stickers está vacía ({ST.CARPETA_STICKERS}). "
                                        "Pon ahí tus GIF/PNG y edita el video.")
        elif modo == "tendencia":
            _p(cb, "Buscando stickers en tendencia…")
            rutas = ST.buscar_para_producto(pr["producto"], pr.get("cantidad_stickers", 4))
            if not rutas:
                pr["aviso_stickers"] = "No encontré stickers en tendencia ahora mismo."
    except ST.SinClaveError as e:
        pr["aviso_stickers"] = str(e)
    except Exception as e:  # noqa: BLE001
        pr["aviso_stickers"] = f"No pude traer los stickers ({e.__class__.__name__})."
    random.Random(pr["semilla"]).shuffle(rutas)
    pr["stickers_rutas"] = rutas[: max(0, min(8, int(pr.get("cantidad_stickers", 4))))]


def _preparar_imagenes_usuario(pr: dict, cb=None):
    """Tus imágenes (logo, foto del producto, capturas): las que elegiste o algunas de tu carpeta imagenes/."""
    modo = pr.get("imagenes_modo") or "ninguno"
    pr["aviso_imagenes"] = ""
    rutas = []
    if modo == "archivos":
        rutas = [r for r in _a_lista(pr.get("imagenes_archivos")) if os.path.exists(r)]
        if not rutas:
            pr["aviso_imagenes"] = "No encontré los archivos de imagen que elegiste."
    elif modo == "carpeta":
        rutas = BIB.azar("imagenes", pr.get("cantidad_imagenes", 3), semilla=pr.get("semilla"))
        if not rutas:
            pr["aviso_imagenes"] = (f"Tu carpeta de imágenes está vacía ({BIB.CARPETA_IMAGENES}). "
                                    "Pon ahí tus fotos y edita el video.")
    pr["imagenes_rutas"] = rutas[:4]


def _preparar_banner(pr: dict, cb=None):
    """Banner de arriba: el archivo que pediste, o la imagen de tu carpeta imagenes/ con «banner» en el nombre."""
    pr["banner_ruta"], pr["aviso_banner"] = "", ""
    if (pr.get("banner_modo") or "ninguno") == "ninguno":
        return
    ref = (pr.get("banner_ref") or "").strip()
    ruta = ref if ref and os.path.exists(ref) else None
    if not ruta and ref:
        h = BIB.buscar("imagenes", ref, 1)
        ruta = h[0] if h else None
    ruta = ruta or BIB.buscar_banner()
    if ruta:
        pr["banner_ruta"] = ruta
    else:
        pr["aviso_banner"] = ("No encontré un banner. Pon en tu carpeta de imágenes una con «banner» en el "
                              f"nombre: {BIB.CARPETA_IMAGENES}")


def _preparar_personaje(pr: dict, cb=None):
    """Personaje en video: busca el clip, le quita el fondo (queda en caché) y avisa si no se pudo."""
    pr["personaje_rutas"], pr["aviso_personaje"] = [], ""
    if (pr.get("personaje_modo") or "ninguno") == "ninguno":
        return
    ruta = None
    for ref in pr.get("personaje_refs") or []:
        if os.path.exists(ref):
            ruta = ref
            break
        h = BIB.buscar("personajes", ref, 1)
        if h:
            ruta = h[0]
            break
    if not ruta:
        todos = BIB.listar("personajes")
        if todos:
            ruta = random.Random(pr.get("semilla")).choice(todos)
        else:
            pr["aviso_personaje"] = ("Todavía no tienes personajes: pon tus videos en la carpeta "
                                     f"{BIB.CARPETA_PERSONAJES}")
            return
    datos = PJ.cargar(ruta, lambda m: _p(cb, m))
    if datos["ok"]:
        pr["personaje_rutas"] = [ruta]
    else:
        pr["aviso_personaje"] = f"No pude poner a «{os.path.basename(ruta)}»: {datos['motivo']}"


def _repartir_stickers(rutas: list, rnd, sin_fondo=()) -> dict:
    """Reparte los stickers entre las escenas (máx. 2 por escena)."""
    orden = ["gancho", "beneficios", "solucion", "cierre"]
    out = {k: [] for k in orden}
    for i, r in enumerate(rutas[:8]):
        try:
            out[orden[i % 4]].append(ST.cargar_sticker(r, sin_fondo=True if r in sin_fondo else None))
        except Exception:  # noqa: BLE001
            continue
    return out


# ----------------------------------------------------------------------------
# Render
# ----------------------------------------------------------------------------

def _logger(cb):
    try:
        from proglog import ProgressBarLogger

        class _L(ProgressBarLogger):
            def bars_callback(self, bar, attr, value, old_value=None):
                if attr == "index" and bar in ("t", "frame_index"):
                    total = self.bars[bar].get("total") or 0
                    if total:
                        _p(cb, f"Renderizando el video… {int(100 * value / total)}%")
        return _L(min_time_interval=1.0)
    except Exception:  # noqa: BLE001
        return "bar"


def _normalizar_estilo_video(v) -> str:
    x = str(v or "").lower()
    return "motion" if any(k in x for k in ("motion", "tarjeta", "marca", "limpio")) else "clasico"


def _mover_version_anterior(pr: dict) -> str:
    """La nueva versión reemplaza al video; la anterior se guarda en /versiones."""
    os.makedirs(CARPETA_SALIDA, exist_ok=True)
    ruta_video = os.path.join(CARPETA_SALIDA, f"{pr['nombre_base']}.mp4")
    if os.path.exists(ruta_video):
        os.makedirs(CARPETA_VERSIONES, exist_ok=True)
        shutil.move(ruta_video, os.path.join(CARPETA_VERSIONES,
                                             f"{pr['nombre_base']}_v{pr.get('version', 1) - 1}.mp4"))
    return ruta_video


def _render_motion(pr: dict, cb=None) -> str:
    """Estilo motion graphics (tarjetas, titulares, subtítulos): sin imágenes de IA, sin moviepy."""
    from tools import estilo_motion as EM
    t0 = time.time()
    ruta_video = _mover_version_anterior(pr)
    imagenes, sin_exito = [], []
    for r in pr.get("imagenes_rutas") or []:
        try:
            im = EM.cargar_imagen(r)
            if pr.get("imagenes_sin_fondo"):
                im, ok = ST.quitar_fondo_imagen(im)
                if not ok:
                    sin_exito.append(os.path.basename(r))
            imagenes.append(im)
        except Exception:  # noqa: BLE001
            continue
    if sin_exito:
        pr["aviso_imagenes"] = ((pr.get("aviso_imagenes") or "") + " No pude quitarle el fondo a: "
                                + ", ".join(sin_exito) + " (su fondo es complicado; instala la IA local: "
                                "pip install rembg onnxruntime).").strip()
    banner = EM.cargar_imagen(pr["banner_ruta"]) if pr.get("banner_ruta") else None
    personaje = None
    if pr.get("personaje_rutas"):
        pj = PJ.cargar(pr["personaje_rutas"][0], lambda m: _p(cb, m))
        personaje = pj if pj["ok"] else None
    stickers = []
    for r in (pr.get("stickers_rutas") or [])[:3]:
        try:
            stickers.append(ST.cargar_sticker(r, lado_max=360))
        except Exception:  # noqa: BLE001
            continue
    dur = EM.render(pr["sb"], pr["producto"], NOMBRES_CORTOS[pr["producto"]],
                    pr.get("voces") or [None] * 4, ruta_video, sonidos=pr.get("sonidos", True),
                    musica=pr.get("musica"), imagenes=imagenes, stickers=stickers,
                    personaje=personaje, banner=banner, progreso=lambda m: _p(cb, m))
    pr["ruta_video"] = os.path.abspath(ruta_video)
    pr["duracion"] = dur
    _guardar(pr)
    partes = [f"Video listo (versión {pr.get('version', 1)}): {pr['ruta_video']}.",
              f"Estilo: motion (tarjetas y titulares). Duración: {dur:.0f} s "
              f"(render en {time.time() - t0:.0f} s).",
              f"Voz: {pr.get('voz_usada')} ({pr['voz']})." if pr.get("voz_usada") else "Sin voz.",
              f"Imágenes tuyas: {len(imagenes)}{' (sin fondo)' if pr.get('imagenes_sin_fondo') else ''}. "
              f"GIFs/stickers: {len(stickers)}." + (" Banner arriba." if banner is not None else "")
              + (" Personaje sin fondo incluido." if personaje is not None else "")]
    for av in (pr.get("aviso_imagenes"), pr.get("aviso_stickers"), pr.get("aviso_banner"),
               pr.get("aviso_personaje")):
        if av:
            partes.append("Aviso: " + av)
    partes.append("Narración: " + " ".join(_narraciones(pr)))
    return " ".join(partes)


def _render(pr: dict, cb=None) -> str:
    if pr.get("estilo_video") == "motion":
        return _render_motion(pr, cb)
    t0 = time.time()
    rnd = random.Random(pr["semilla_anim"])
    imgs = {c: Image.open(r).convert("RGB") for c, r in pr["imgs"].items()}
    sb = pr["sb"]
    duraciones = list(E.DURACION_MIN)
    for i, ruta in enumerate(pr.get("voces") or []):
        if ruta and os.path.exists(ruta):
            a = AudioFileClip(ruta)
            duraciones[i] = max(duraciones[i], a.duration + 0.75)
            a.close()

    _p(cb, "Armando las escenas…")
    acabado = Acabado(pr["semilla"])
    giro = rnd.choice([-0.05, 0.0, 0.05])
    fuentes.usar_estilo(pr["estilo_letra"], pr["semilla"])
    efecto = pr.get("efecto")
    palabra1 = (pr.get("palabra_efecto") or "").strip() or _palabra_clave(sb["gancho"]["texto"],
                                                                            pr["producto"])
    op = dict(efecto=efecto, palabra=palabra1, objeto=_objeto3d(pr["producto"], pr["objeto3d"]),
              palabra2=_palabra_clave(sb["cierre"]["texto"], pr["producto"], ultima=True),
              stickers=_repartir_stickers((pr.get("imagenes_rutas") or []) + (pr.get("stickers_rutas") or []), rnd,
                                          set(pr.get("imagenes_rutas") or []) if pr.get("imagenes_sin_fondo") else ()))
    if pr.get("personaje_rutas"):                       # el personaje va primero en cada escena que lo admite
        from tools import estilo_motion as EM_
        pj = PJ.cargar(pr["personaje_rutas"][0])
        if pj["ok"]:
            for k in ("gancho", "solucion", "cierre"):
                op["stickers"][k].insert(0, pj)
    if pr.get("banner_ruta"):
        from tools import estilo_motion as EM_
        op["banner"] = EM_._banner_img(EM_.cargar_imagen(pr["banner_ruta"]))
    s = pr["semilla"]
    escenas = [
        E.escena_gancho(imgs["A"], sb["gancho"]["texto"], duraciones[0], rnd, acabado, s, giro, op=op),
        E.escena_solucion(imgs["A"], sb["solucion"]["letrero"], sb["solucion"]["subletrero"],
                          duraciones[1], rnd, acabado, s + 5, giro, op=op),
        E.escena_beneficios(imgs["B"], sb["beneficios"]["encabezado"], sb["beneficios"]["puntos"],
                            duraciones[2], rnd, acabado, s + 9, op=op),
        E.escena_cierre(imgs["C"], sb["cierre"]["texto"], duraciones[3], rnd, acabado, s + 13, op=op),
    ]
    video = concatenate_videoclips([e.clip() for e in escenas], method="chain")

    # Audio: voz por escena + efectos de sonido
    pistas, t = [], 0.0
    eventos = []
    for i, e in enumerate(escenas):
        ruta = (pr.get("voces") or [None] * 4)[i]
        if ruta and os.path.exists(ruta):
            pistas.append(AudioFileClip(ruta).with_start(t + 0.3))
        eventos += [(t + ts, nombre) for ts, nombre in e.sfx]
        t += duraciones[i]
    if pr.get("sonidos", True):
        pista_fx = sfx.pista(eventos, sum(duraciones))
        if pista_fx is not None:
            pistas.append(pista_fx.with_start(0))
    if pistas:
        video = video.with_audio(CompositeAudioClip(pistas).with_duration(video.duration))

    ruta_video = _mover_version_anterior(pr)
    _p(cb, "Renderizando el video…")
    video.write_videofile(
        ruta_video, fps=FPS, codec="libx264", audio_codec="aac", preset="veryfast", threads=4,
        ffmpeg_params=["-pix_fmt", "yuv420p", "-crf", "22", "-movflags", "+faststart"],
        logger=_logger(cb),
    )
    for p in pistas:
        p.close()
    video.close()

    pr["ruta_video"] = os.path.abspath(ruta_video)
    pr["duracion"] = sum(duraciones)
    pr["palabra_usada"] = palabra1
    _guardar(pr)
    return _resumen(pr, time.time() - t0)


def _resumen(pr: dict, segundos: float) -> str:
    op3d = _objeto3d(pr["producto"], pr["objeto3d"])
    partes = [
        f"Video listo (versión {pr.get('version', 1)}): {pr['ruta_video']}.",
        f"Duración: {pr['duracion']:.0f} s (render en {segundos:.0f} s).",
        f"Voz: {pr.get('voz_usada')} ({pr['voz']})." if pr.get("voz_usada") else "Sin voz.",
    ]
    f = pr["fondo_modo"]
    if f == "ia":
        n = pr.get("imagenes_ia_ok", 0)
        partes.append(f"Fondo con IA: {n} de 3 imágenes generadas."
                      + ("" if n == 3 else " Las que fallaron reutilizan otra imagen o el fondo de la marca."))
    else:
        partes.append({"archivo": "Fondo: tu propia imagen.", "negro": "Fondo negro, solo letras.",
                       "color": "Fondo: color de la marca."}[f])
    partes.append(f"Letra: {pr['estilo_letra']}. "
                  + (f"Efecto en '{pr.get('palabra_usada')}': {pr['efecto']}." if pr.get("efecto")
                     else "Sin efecto de fuego.")
                  + (f" Objeto 3D: {op3d[0]}." if op3d else " Sin objeto 3D."))
    n_st = len(pr.get("stickers_rutas") or [])
    partes.append(f"Stickers/GIFs: {n_st}." if n_st else "Sin stickers.")
    n_im = len(pr.get("imagenes_rutas") or [])
    if n_im:
        partes.append(f"Imágenes tuyas: {n_im}.")
    if pr.get("banner_ruta"):
        partes.append("Banner arriba.")
    if pr.get("personaje_rutas"):
        partes.append("Personaje sin fondo incluido.")
    for av in (pr.get("aviso_imagenes"), pr.get("aviso_stickers"), pr.get("aviso_banner"),
               pr.get("aviso_personaje")):
        if av:
            partes.append("Aviso: " + av)
    partes.append("Narración: " + " ".join(_narraciones(pr)))
    return " ".join(partes)


# ----------------------------------------------------------------------------
# API pública
# ----------------------------------------------------------------------------

def _normalizar_comunes(pr: dict, kw: dict):
    """Aplica al proyecto las opciones que vengan en kw (ya normalizadas)."""
    if "voz" in kw:
        v = str(kw["voz"] or "ninguna").lower()
        pr["voz"] = v if v in ("hombre", "mujer") else "ninguna"
    if "fondo_modo" in kw:
        pr["fondo_modo"] = normalizar_fondo(kw["fondo_modo"])
    if "ruta_fondo" in kw:
        pr["ruta_fondo"] = _a_lista(kw["ruta_fondo"])
    if "tema_fondo" in kw:
        pr["tema_fondo"] = str(kw["tema_fondo"] or "").strip()
    if "con_personas" in kw:
        pr["con_personas"] = bool(kw["con_personas"])
    if "estilo_letra" in kw:
        pr["estilo_letra"] = normalizar_estilo_letra(kw["estilo_letra"])
    if "efecto_palabra" in kw:
        pr["efecto"] = normalizar_efecto(kw["efecto_palabra"])
    if "palabra_efecto" in kw:
        pr["palabra_efecto"] = str(kw["palabra_efecto"] or "").strip()
    if "objeto3d" in kw:
        pr["objeto3d"] = normalizar_objeto3d(kw["objeto3d"])
    if "sonidos" in kw:
        pr["sonidos"] = bool(kw["sonidos"])
    if "cantidad_stickers" in kw:
        try:
            pr["cantidad_stickers"] = max(0, min(8, int(kw["cantidad_stickers"])))
        except (TypeError, ValueError):
            pass
    if "imagenes_sin_fondo" in kw:
        pr["imagenes_sin_fondo"] = bool(kw["imagenes_sin_fondo"])
    if "banner" in kw:
        v = kw["banner"]
        if isinstance(v, (list, tuple)):
            v = v[0] if v else "ninguno"
        t = str(v or "ninguno").strip()
        if t.lower() in ("ninguno", "ninguna", "no", "false", "quitar"):
            pr["banner_modo"], pr["banner_ref"] = "ninguno", ""
        else:
            pr["banner_modo"] = "banner"
            pr["banner_ref"] = "" if t.lower() in ("auto", "si", "sí", "true") else t
    if "personaje" in kw:
        v = kw["personaje"]
        if isinstance(v, str) and v.lower() in ("ninguno", "ninguna", "no", "false"):
            pr["personaje_modo"], pr["personaje_refs"] = "ninguno", []
        else:
            refs = [] if (isinstance(v, str) and v.lower() in ("auto", "si", "sí", "true")) else _a_lista(v)
            pr["personaje_modo"], pr["personaje_refs"] = "personaje", refs
    if "cantidad_imagenes" in kw:
        try:
            pr["cantidad_imagenes"] = max(1, min(4, int(kw["cantidad_imagenes"])))
        except (TypeError, ValueError):
            pass
    if "imagenes" in kw:
        v = kw["imagenes"]
        if isinstance(v, str) and v.lower() in ("carpeta", "ninguno", "ninguna", "no"):
            pr["imagenes_modo"] = "ninguno" if v.lower() in ("ninguno", "ninguna", "no") else "carpeta"
            pr["imagenes_archivos"] = []
        else:
            lista = _a_lista(v)
            pr["imagenes_modo"] = "archivos" if lista else "ninguno"
            pr["imagenes_archivos"] = lista
    if "stickers" in kw:
        v = kw["stickers"]
        if isinstance(v, str) and v.lower() in ("carpeta", "tendencia", "ninguno", "ninguna", "no"):
            pr["stickers_modo"] = "ninguno" if v.lower() in ("ninguno", "ninguna", "no") else v.lower()
            pr["stickers_archivos"] = []
        else:
            lista = _a_lista(v)
            pr["stickers_modo"] = "archivos" if lista else "ninguno"
            pr["stickers_archivos"] = lista
            if lista and "cantidad_stickers" not in kw:
                pr["cantidad_stickers"] = min(8, len(lista))


def generar_video_promocional(producto: str, voz: str = "ninguna", fondo_modo: str = "ia",
                              ruta_fondo=None, tema_fondo: str = "", con_personas: bool = False,
                              estilo_letra: str = "variado", efecto_palabra: str = "fuego",
                              palabra_efecto: str = "", objeto3d: str = "auto",
                              stickers=None, cantidad_stickers: int = 4, sonidos: bool = True,
                              estilo_video: str = "clasico", imagenes="ninguno",
                              cantidad_imagenes: int = 3, imagenes_sin_fondo: bool = False,
                              banner="ninguno", personaje="ninguno", progreso=None, **_ignorados) -> str:
    """
    Crea un video NUEVO (y lo deja guardado como proyecto para poder editarlo después).

    fondo_modo: "ia" (la IA lo genera; usa tema_fondo) | "archivo" (ruta_fondo: tu imagen)
                | "negro" (solo letras) | "color" (verde de la marca)
    estilo_letra: normal | elegante | futurista (sci-fi geométrica) | gamer | comic | manuscrita | variado
    efecto_palabra: ninguno | fuego | fuego azul | fuego verde | fuego morado
    objeto3d: auto | gema | moneda | ninguno
    estilo_video: "clasico" (fondos con IA, letras con efectos) | "motion" (titulares y tarjetas
                  limpias sobre fondo crema, subtítulos sincronizados; no usa imágenes de IA)
    imagenes: lista de rutas (tus imágenes) | "carpeta" (algunas al azar de tu carpeta imagenes/) | "ninguno"
    imagenes_sin_fondo: True = quita el fondo a tus imágenes (liso, o complicado con rembg)
    banner: "ninguno" | "auto" (la imagen de tu carpeta imagenes/ con «banner» en el nombre) | nombre o ruta
    personaje: "ninguno" | "auto" | nombre o ruta de un VIDEO de tu carpeta personajes/ (se le quita todo el fondo)
    stickers: lista de rutas (tus GIF/PNG) | "carpeta" (tu carpeta gifs/) | "tendencia"
              (Giphy/Tenor, necesita clave en .env) | None
    """
    if producto not in INFO_PRODUCTOS:
        raise ValueError(f"Producto desconocido: {producto}")
    t_inicio = time.time()
    nombre_base = f"{producto}_{int(t_inicio)}"
    rnd = random.Random()
    pr = dict(version=1, nombre_base=nombre_base, producto=producto, voz="ninguna",
              estilo_video=_normalizar_estilo_video(estilo_video),
              fondo_modo="ia", ruta_fondo=[], tema_fondo="", con_personas=False,
              estilo_letra="variado", efecto="fuego", palabra_efecto="", objeto3d="auto",
              stickers_modo="ninguno", stickers_archivos=[], stickers_rutas=[],
              cantidad_stickers=4, sonidos=True,
              imagenes_modo="ninguno", imagenes_archivos=[], imagenes_rutas=[], cantidad_imagenes=3,
              imagenes_sin_fondo=False, banner_modo="ninguno", banner_ref="", banner_ruta="",
              personaje_modo="ninguno", personaje_refs=[], personaje_rutas=[],
              semilla=rnd.randint(1, 99999), semilla_anim=rnd.randint(1, 99999), n_regen=0)
    _normalizar_comunes(pr, dict(
        voz=voz, fondo_modo=fondo_modo, ruta_fondo=ruta_fondo, tema_fondo=tema_fondo,
        con_personas=con_personas, estilo_letra=estilo_letra, efecto_palabra=efecto_palabra,
        palabra_efecto=palabra_efecto, objeto3d=objeto3d, stickers=stickers,
        cantidad_stickers=cantidad_stickers, sonidos=sonidos, imagenes=imagenes,
        cantidad_imagenes=cantidad_imagenes, imagenes_sin_fondo=imagenes_sin_fondo, banner=banner,
        personaje=personaje))
    if pr["fondo_modo"] == "archivo" and not [r for r in pr["ruta_fondo"] if os.path.exists(r)]:
        raise ValueError("Elegiste usar tu propia imagen, pero no encuentro el archivo.")

    _p(progreso, "Escribiendo el guion…")
    pr["sb"], pr["guion_con_ia"] = _storyboard(producto, pr["tema_fondo"], pr["con_personas"])
    motion = pr["estilo_video"] == "motion"
    if not motion:
        _preparar_imagenes(pr, progreso)
    _preparar_voces(pr, None, progreso)
    _preparar_imagenes_usuario(pr, progreso)
    _preparar_banner(pr, progreso)
    _preparar_personaje(pr, progreso)
    _preparar_stickers(pr, progreso)
    _guardar(pr)
    return _render(pr, progreso)


CAMPOS_TEXTO = {
    "gancho.texto", "gancho.narracion", "solucion.letrero", "solucion.subletrero",
    "solucion.narracion", "beneficios.encabezado", "beneficios.puntos", "beneficios.narracion",
    "cierre.texto", "cierre.narracion",
}


def editar_video_promocional(video=None, progreso=None, **cambios) -> str:
    """
    Edita ESE MISMO video (no crea otro): solo rehace lo que cambió.
    video: nombre base / ruta del .mp4 / None = el último video hecho.
    cambios: cualquier opción de generar_video_promocional (estilo_letra, efecto_palabra,
             palabra_efecto, objeto3d, fondo_modo, ruta_fondo, tema_fondo, stickers, imagenes,
             cantidad_stickers, voz, sonidos) más:
      textos={"gancho.texto": "...", "cierre.texto": "...", ...}
      regenerar_guion=True       -> nuevo guion (y nuevas voces)
      regenerar_imagenes=True    -> nuevas imágenes de fondo con IA
      variar_animaciones=True    -> otras entradas/salidas/transiciones al azar
    Los textos, el estilo, el fuego, el 3D y los stickers NO usan internet ni IA: es rápido.
    """
    pr = cargar_proyecto(video)
    antes = copy.deepcopy(pr)
    cambios = {k: v for k, v in cambios.items() if v is not None}
    textos = cambios.pop("textos", None) or {}
    regen_guion = bool(cambios.pop("regenerar_guion", False))
    regen_img = bool(cambios.pop("regenerar_imagenes", False))
    variar = bool(cambios.pop("variar_animaciones", False))
    cambios.pop("producto", None)

    _normalizar_comunes(pr, cambios)
    if "estilo_video" in cambios:
        pr["estilo_video"] = _normalizar_estilo_video(cambios["estilo_video"])
    es_motion = pr.get("estilo_video") == "motion"
    pasa_a_clasico = (not es_motion) and antes.get("estilo_video") == "motion"
    if not es_motion and pr["fondo_modo"] == "archivo" and \
            not [r for r in _a_lista(pr.get("ruta_fondo")) if os.path.exists(r)]:
        raise ValueError("Elegiste usar tu propia imagen, pero no encuentro el archivo.")

    voces_nuevas = set()
    if regen_guion:
        pr["sb"], pr["guion_con_ia"] = _storyboard(pr["producto"], pr["tema_fondo"], pr["con_personas"])
        regen_img = pr["fondo_modo"] == "ia"
        voces_nuevas = {0, 1, 2, 3}
    for clave, valor in textos.items():
        if clave not in CAMPOS_TEXTO:
            continue
        sec, campo = clave.split(".")
        if campo == "puntos":
            pts = [_recortar(x, 4) for x in (valor if isinstance(valor, list) else [valor]) if str(x).strip()]
            if len(pts) >= 3:
                pr["sb"][sec][campo] = pts[:3]
        else:
            lim = LIMITES_PALABRAS.get((sec, campo), 16)
            nuevo = _recortar(valor, lim)
            if len(nuevo) >= 2:
                pr["sb"][sec][campo] = nuevo
    for i, (a, b) in enumerate(zip(_narraciones(antes), _narraciones(pr))):
        if a != b:
            voces_nuevas.add(i)

    # ¿hay que rehacer imágenes?
    claves_fondo = ("fondo_modo", "ruta_fondo", "tema_fondo", "con_personas")
    fondo_cambio = any(antes.get(k) != pr.get(k) for k in claves_fondo)
    if not es_motion and (fondo_cambio or regen_img or pasa_a_clasico):
        if pr["fondo_modo"] == "ia":
            if pr["tema_fondo"] != antes.get("tema_fondo") or pr["con_personas"] != antes.get("con_personas"):
                pr["sb"]["gancho"]["prompt_imagen"], pr["sb"]["beneficios"]["prompt_imagen"], \
                    pr["sb"]["cierre"]["prompt_imagen"] = (
                        _prompts_visuales(pr["producto"], pr["tema_fondo"], random.Random())
                        if not pr["con_personas"] else
                        [_respaldo(pr["producto"])[k]["prompt_imagen"] for k in ("gancho", "beneficios", "cierre")])
            pr["n_regen"] = pr.get("n_regen", 0) + 1     # otra semilla = otras imágenes
        _preparar_imagenes(pr, progreso)

    # ¿hay que rehacer la voz?
    if pr["voz"] != antes["voz"]:
        _preparar_voces(pr, None, progreso)
    elif voces_nuevas and pr["voz"] != "ninguna":
        _preparar_voces(pr, voces_nuevas, progreso)

    # ¿stickers?
    if any(antes.get(k) != pr.get(k) for k in ("imagenes_modo", "imagenes_archivos", "cantidad_imagenes")):
        _preparar_imagenes_usuario(pr, progreso)
    if any(antes.get(k) != pr.get(k) for k in ("banner_modo", "banner_ref")) or \
            (pr.get("banner_modo") == "banner" and not pr.get("banner_ruta")):
        _preparar_banner(pr, progreso)
    if any(antes.get(k) != pr.get(k) for k in ("personaje_modo", "personaje_refs")):
        _preparar_personaje(pr, progreso)
    if pasa_a_clasico or any(antes.get(k) != pr.get(k) for k in (
            "stickers_modo", "stickers_archivos", "cantidad_stickers")):
        _preparar_stickers(pr, progreso)

    if variar:
        pr["semilla_anim"] = random.randint(1, 99999)
    pr["version"] = pr.get("version", 1) + 1
    _guardar(pr)
    return _render(pr, progreso)