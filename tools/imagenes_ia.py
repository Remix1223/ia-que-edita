"""
Generación de imágenes con IA (gratis) usando Pollinations (modelo Flux).

- Sin API key funciona con el endpoint anónimo (límite: 1 imagen cada ~15 s).
- Si creas una cuenta gratis en https://enter.pollinations.ai y pones
  POLLINATIONS_API_KEY=... en tu .env, es más rápido y con menos límites.
- Si algo falla, NUNCA rompe el video: usa un fondo de color de la marca
  y avisa que esa imagen no se pudo generar con IA.

Para verse "menos IA" se hacen 3 cosas:
  1) prompts de fotografía documental (luz natural, grano, imperfecciones),
  2) el texto NUNCA lo dibuja la IA (lo pone el motor de animación),
  3) un acabado propio: desaturado suave, contraste, nitidez y grano.
"""
import io
import os
import time
import urllib.parse

import numpy as np
import requests
from dotenv import load_dotenv
from PIL import Image, ImageEnhance, ImageFilter

VERDE, VERDE_OSCURO, ORO = (19, 51, 24), (6, 20, 10), (240, 188, 78)   # colores del fondo de respaldo

load_dotenv()

API_KEY = os.getenv("POLLINATIONS_API_KEY")
MODELO_IMAGEN = os.getenv("MODELO_IMAGEN", "flux")

ANCHO_GEN, ALTO_GEN = 864, 1536   # 9:16, múltiplos de 32

ESTILOS = {
    "persona": (
        "candid documentary photograph of a real young adult in their twenties, "
        "shot on 35mm film, natural available light, realistic skin with pores "
        "and small imperfections, slight film grain, muted natural colors, "
        "shallow depth of field, everyday real-world location, "
        "vertical 9:16 composition, no text, no letters, no logos, no watermark"
    ),
    "producto": (
        "cinematic close-up photograph, moody lighting with warm golden accents "
        "and deep green shadows, realistic materials, slight film grain, "
        "shallow depth of field, vertical 9:16 composition, "
        "no text, no letters, no logos, no watermark"
    ),
    "llamativo": (
        "vibrant cinematic digital illustration, ultra detailed, dramatic lighting, volumetric "
        "light rays, high contrast, rich saturated colors, glowing highlights, no people, "
        "no faces, vertical 9:16 composition, no text, no letters, no logos, no watermark"
    ),
    "libre": (
        "realistic photograph, cinematic moody lighting with warm golden accents, "
        "natural imperfections, slight film grain, muted colors, no people, no faces, "
        "vertical 9:16 composition, no text, no letters, no logos, no watermark"
    ),
    "ambiente": (
        "realistic photograph of a lived-in gamer room at night, soft neon "
        "practical lights, natural imperfections, slight film grain, "
        "muted colors, vertical 9:16 composition, "
        "no text, no letters, no logos, no watermark"
    ),
}


def _urls(prompt_final: str, semilla: int):
    q = urllib.parse.quote(prompt_final)
    params = (f"width={ANCHO_GEN}&height={ALTO_GEN}&seed={semilla}"
              f"&model={MODELO_IMAGEN}&nologo=true&enhance=false")
    if API_KEY:
        yield (f"https://gen.pollinations.ai/image/{q}?{params}",
               {"Authorization": f"Bearer {API_KEY}"})
    yield (f"https://image.pollinations.ai/prompt/{q}?{params}", {})


def _acabado_natural(img: Image.Image) -> Image.Image:
    """Quita el 'brillo plástico' típico de la IA."""
    img = img.convert("RGB")
    img = ImageEnhance.Color(img).enhance(0.90)
    img = ImageEnhance.Contrast(img).enhance(1.07)
    img = img.filter(ImageFilter.UnsharpMask(radius=1.6, percent=60, threshold=3))
    return img


def _acabado_llamativo(img: Image.Image) -> Image.Image:
    """Realza color y contraste sin apagarlo (para fondos llamativos)."""
    img = img.convert("RGB")
    img = ImageEnhance.Color(img).enhance(1.12)
    img = ImageEnhance.Contrast(img).enhance(1.06)
    return img.filter(ImageFilter.UnsharpMask(radius=1.4, percent=45, threshold=3))


def fondo_de_respaldo(semilla: int = 0) -> Image.Image:
    """Fondo de marca (verde oscuro con luz dorada suave) por si falla la IA."""
    rng = np.random.default_rng(semilla)
    h, w = ALTO_GEN, ANCHO_GEN
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    t = yy / h
    base = np.zeros((h, w, 3), np.float32)
    for i in range(3):
        base[..., i] = VERDE_OSCURO[i] * (1 - t) + VERDE[i] * t * 0.9
    cx, cy = w * rng.uniform(0.3, 0.7), h * rng.uniform(0.25, 0.45)
    d = np.sqrt(((xx - cx) / w) ** 2 + ((yy - cy) / h) ** 2)
    brillo = np.clip(1 - d * 2.2, 0, 1) ** 2
    for i in range(3):
        base[..., i] += ORO[i] * 0.30 * brillo
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))


def generar_imagen(prompt: str, tipo: str, ruta_salida: str,
                   semilla: int = 1, intentos: int = 3) -> tuple[str, bool]:
    """
    Genera y guarda una imagen. Devuelve (ruta, se_genero_con_ia).
    tipo: "llamativo" | "persona" | "producto" | "ambiente" | "libre"
    """
    estilo = ESTILOS.get(tipo, ESTILOS["producto"])
    prompt_final = f"{prompt.strip().rstrip('.')}. {estilo}"

    for intento in range(intentos):
        for url, headers in _urls(prompt_final, semilla + intento):
            try:
                r = requests.get(url, headers=headers, timeout=150)
                tipo_resp = r.headers.get("content-type", "")
                if r.status_code == 200 and tipo_resp.startswith("image"):
                    img = Image.open(io.BytesIO(r.content))
                    img.load()
                    if img.width >= 256 and img.height >= 256:
                        acab = _acabado_llamativo if tipo == "llamativo" else _acabado_natural
                        acab(img).save(ruta_salida, quality=93)
                        return ruta_salida, True
                elif r.status_code == 429:
                    time.sleep(16)   # límite del tier anónimo
            except Exception:  # noqa: BLE001
                pass
        time.sleep(4)

    fondo_de_respaldo(semilla).save(ruta_salida, quality=92)
    return ruta_salida, False