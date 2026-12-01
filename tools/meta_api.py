"""
Publicación en Instagram y Facebook vía Meta Graph API.

Requisitos previos (una sola vez):
1. Cuenta de Instagram tipo Profesional (Business/Creator) vinculada a una Página de Facebook.
2. App creada en https://developers.facebook.com
3. Page Access Token de larga duración (60 días) con permisos:
   instagram_content_publish, pages_manage_posts, pages_read_engagement
4. El ID de tu cuenta de Instagram Business (IG_USER_ID) y el ID de tu Página (PAGE_ID)

Meta NO acepta archivos locales directamente: necesita una URL pública.
Por eso primero subimos el archivo a un hosting propio (ver subir_a_hosting).
"""
import os
import time
import requests
from dotenv import load_dotenv

load_dotenv()

GRAPH_URL = "https://graph.facebook.com/v20.0"

PAGE_ACCESS_TOKEN = os.getenv("META_PAGE_ACCESS_TOKEN")
IG_USER_ID = os.getenv("META_IG_USER_ID")
PAGE_ID = os.getenv("META_PAGE_ID")


def subir_a_hosting(ruta_archivo: str) -> str:
    """
    Sube el archivo a tu propio hosting/bucket y devuelve una URL pública.
    Reemplaza esta función con tu propio servicio (S3, Cloudflare R2,
    un endpoint Flask propio, etc). Aquí queda un placeholder que
    debes completar antes de usar publicar_post/publicar_historia de verdad.
    """
    raise NotImplementedError(
        "Configura subir_a_hosting() en tools/meta_api.py con tu propio "
        "servicio de almacenamiento (S3, R2, tu servidor Flask, etc.) "
        "para obtener una URL pública del archivo."
    )


def _crear_contenedor_media(url_publica: str, caption: str, es_video: bool, es_historia: bool) -> str:
    endpoint = f"{GRAPH_URL}/{IG_USER_ID}/media"
    payload = {
        "access_token": PAGE_ACCESS_TOKEN,
        "caption": caption,
    }
    if es_video:
        payload["media_type"] = "STORIES" if es_historia else "REELS"
        payload["video_url"] = url_publica
    else:
        if es_historia:
            payload["media_type"] = "STORIES"
        payload["image_url"] = url_publica

    r = requests.post(endpoint, data=payload)
    r.raise_for_status()
    return r.json()["id"]


def _publicar_contenedor(container_id: str) -> str:
    endpoint = f"{GRAPH_URL}/{IG_USER_ID}/media_publish"
    payload = {"access_token": PAGE_ACCESS_TOKEN, "creation_id": container_id}

    # A veces el contenedor tarda unos segundos en procesarse
    for _ in range(10):
        r = requests.post(endpoint, data=payload)
        if r.status_code == 200:
            return r.json()["id"]
        time.sleep(2)

    r.raise_for_status()
    return ""


def _publicar_en_instagram(ruta_archivo: str, caption: str, es_historia: bool) -> str:
    url_publica = subir_a_hosting(ruta_archivo)
    es_video = ruta_archivo.lower().endswith((".mp4", ".mov"))
    container_id = _crear_contenedor_media(url_publica, caption, es_video, es_historia)
    post_id = _publicar_contenedor(container_id)
    return f"Instagram OK (id: {post_id})"


def _publicar_en_facebook(ruta_archivo: str, caption: str, es_historia: bool) -> str:
    url_publica = subir_a_hosting(ruta_archivo)
    es_video = ruta_archivo.lower().endswith((".mp4", ".mov"))

    if es_historia:
        tipo = "video_stories" if es_video else "photo_stories"
        endpoint = f"{GRAPH_URL}/{PAGE_ID}/{tipo}"
        payload = {"access_token": PAGE_ACCESS_TOKEN, "url": url_publica}
    else:
        tipo = "videos" if es_video else "photos"
        endpoint = f"{GRAPH_URL}/{PAGE_ID}/{tipo}"
        payload = {"access_token": PAGE_ACCESS_TOKEN, "caption": caption}
        payload["file_url" if es_video else "url"] = url_publica

    r = requests.post(endpoint, data=payload)
    r.raise_for_status()
    return f"Facebook OK (id: {r.json().get('id', r.json().get('post_id'))})"


def publicar_post(ruta_archivo: str, caption: str, plataformas: list[str]) -> str:
    resultados = []
    if "instagram" in plataformas:
        resultados.append(_publicar_en_instagram(ruta_archivo, caption, es_historia=False))
    if "facebook" in plataformas:
        resultados.append(_publicar_en_facebook(ruta_archivo, caption, es_historia=False))
    return " | ".join(resultados)


def publicar_historia(ruta_archivo: str, plataformas: list[str]) -> str:
    resultados = []
    if "instagram" in plataformas:
        resultados.append(_publicar_en_instagram(ruta_archivo, caption="", es_historia=True))
    if "facebook" in plataformas:
        resultados.append(_publicar_en_facebook(ruta_archivo, caption="", es_historia=True))
    return " | ".join(resultados)