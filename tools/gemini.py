"""
Gemini: el "ojo" de Luna. Ve el video COMPLETO (imagen + audio) y dice qué pasa y en qué segundo.

    from tools import gemini
    if gemini.disponible():
        an = gemini.analizar_video("gameplay.mp4")      # tipo, juego, ambiente, momentos con segundos...
        d = gemini.json_("Eres...", "texto del usuario")  # cualquier pedido que devuelva JSON
        d = gemini.vision(lista_jpg_base64, "prompt")    # mirar capturas sueltas

Necesita en el .env:   GEMINI_API_KEY=tu_clave      (gratis en aistudio.google.com)
Opcional:              GEMINI_MODELO=gemini-flash-latest   (por defecto se actualiza solo al último Flash)
Solo usa `requests` (no hace falta instalar nada más).
"""
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv()

BASE = "https://generativelanguage.googleapis.com"
CACHE = Path(tempfile.gettempdir()) / "luna_gemini"

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"


def _clave():
    return (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()


def _modelo():
    return (os.getenv("GEMINI_MODELO") or "gemini-flash-latest").strip()


def disponible() -> bool:
    return bool(_clave())


def _json_de(texto):
    texto = (texto or "").strip()
    if texto.startswith("```"):
        texto = texto.strip("`")
        texto = texto[texto.find("\n") + 1:] if "\n" in texto else texto
    try:
        return json.loads(texto)
    except Exception:  # noqa: BLE001
        i, j = texto.find("{"), texto.rfind("}")
        if i >= 0 and j > i:
            try:
                return json.loads(texto[i: j + 1])
            except Exception:  # noqa: BLE001
                return None
    return None


def _generar(partes, sistema=None, como_json=True, max_tokens=2000, timeout=180):
    # Los modelos nuevos «piensan» antes de responder y eso gasta del mismo límite: se deja margen de sobra
    # (solo se cobra lo que de verdad escribe).
    cuerpo = {"contents": [{"role": "user", "parts": partes}],
              "generationConfig": {"maxOutputTokens": max(max_tokens, 6000), "temperature": 0.7}}
    if como_json:
        cuerpo["generationConfig"]["responseMimeType"] = "application/json"
    if sistema:
        cuerpo["systemInstruction"] = {"parts": [{"text": sistema}]}
    for intento in range(3):
        r = requests.post(f"{BASE}/v1beta/models/{_modelo()}:generateContent",
                          headers={"x-goog-api-key": _clave()}, json=cuerpo, timeout=timeout)
        if r.status_code == 429:                                   # se cuenta y se aprende el límite real
            try:
                from tools import cuotas
                if cuotas.registrar_429_gemini(_modelo(), r.json())["por_dia"]:
                    raise RuntimeError(f"Gemini 429: se acabó la cuota gratis de hoy de {_modelo()}")
            except ValueError:
                pass
        if r.status_code in (429, 500, 503) and intento < 2:      # ocupado: espera y reintenta
            time.sleep(4 * (intento + 1))
            continue
        if r.status_code != 200:
            raise RuntimeError(f"Gemini {r.status_code}: {r.text[:200]}")
        d = r.json()
        try:
            from tools import cuotas
            cuotas.registrar_uso(_modelo())
        except Exception:  # noqa: BLE001
            pass
        try:
            texto = "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError):
            raise RuntimeError("Gemini no devolvió respuesta (puede que la bloqueara su filtro).") from None
        return _json_de(texto) if como_json else texto
    raise RuntimeError("Gemini está ocupado, intenta en un momento.")


def json_(sistema, usuario, max_tokens=1500):
    """Pedido de texto que devuelve un dict (o None)."""
    return _generar([{"text": usuario}], sistema, True, max_tokens)


def texto(sistema, usuario, max_tokens=800):
    return _generar([{"text": usuario}], sistema, False, max_tokens)


def vision(imagenes_b64, prompt, max_tokens=1400):
    """Mira capturas JPG en base64 (sin el límite de 5 imágenes de Groq) y devuelve un dict."""
    partes = [{"inline_data": {"mime_type": "image/jpeg", "data": b}} for b in imagenes_b64[:30]]
    return _generar(partes + [{"text": prompt}], None, True, max_tokens)


# ----------------------------------------------------------------------------
# Video completo
# ----------------------------------------------------------------------------

def _duracion(ruta) -> float:
    import re
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=60)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr.decode(errors="ignore"))
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def _version_ligera(ruta, max_seg=1800, desde=0.0) -> str:
    """Copia pequeña para subir rápido (360p). Los videos largos van a 2 cuadros por segundo (Gemini mira 1 por
    segundo de todas formas) para que la copia pese poco. `desde` = para analizar por partes."""
    CACHE.mkdir(parents=True, exist_ok=True)
    st = os.stat(ruta)
    h = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{desde:.0f}|{max_seg:.0f}".encode()).hexdigest()[:14]
    destino = CACHE / f"ligero_{h}.mp4"
    fps = 10 if max_seg <= 600 and _duracion(ruta) <= 600 else 2
    if not destino.exists():
        subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{desde:.2f}", "-t", str(max_seg), "-i", str(ruta), "-vf",
                        f"scale='if(gt(iw,ih),-2,360)':'if(gt(iw,ih),360,-2)',fps={fps}", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "32", "-c:a", "aac", "-b:a", "64k", "-ac", "1",
                        str(destino)], check=True, capture_output=True, timeout=3600)
    return str(destino)


def subir(ruta, progreso=None) -> dict:
    """Sube un archivo a Gemini y espera a que esté listo. -> {"uri", "mime"}"""
    datos = Path(ruta).read_bytes()
    mime = "video/mp4"
    r = requests.post(f"{BASE}/upload/v1beta/files", headers={
        "x-goog-api-key": _clave(), "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(len(datos)), "X-Goog-Upload-Header-Content-Type": mime,
        "Content-Type": "application/json"}, json={"file": {"display_name": Path(ruta).name}}, timeout=60)
    r.raise_for_status()
    url = r.headers.get("x-goog-upload-url") or r.headers.get("X-Goog-Upload-URL")
    r = requests.post(url, headers={"Content-Length": str(len(datos)), "X-Goog-Upload-Offset": "0",
                                    "X-Goog-Upload-Command": "upload, finalize"}, data=datos, timeout=600)
    r.raise_for_status()
    f = r.json()["file"]
    for _ in range(90):                                       # Gemini procesa el video unos segundos
        if f.get("state") == "ACTIVE":
            return {"uri": f["uri"], "mime": f.get("mimeType", mime)}
        if f.get("state") == "FAILED":
            raise RuntimeError("Gemini no pudo procesar el video.")
        if progreso:
            progreso("Gemini está viendo tu video…")
        time.sleep(2)
        f = requests.get(f"{BASE}/v1beta/{f['name']}", headers={"x-goog-api-key": _clave()}, timeout=30).json()
    raise RuntimeError("Gemini tardó demasiado en procesar el video.")


PROMPT_VIDEO = """Eres un editor profesional de videos virales (TikTok, Reels, Shorts). Mira y ESCUCHA todo este video.
Responde SOLO un JSON válido con esta forma exacta:
{
 "tipo": "gameplay|anime|pelicula|charla|meme|deporte|podcast|tutorial|vlog|receta|producto|viaje|concierto|evento|educativo|otro",
 "juego": "minecraft|fortnite|roblox|free fire|gta|call of duty|valorant|counter strike|fnaf|terror|league of legends|fifa|among us|otro|ninguno",
 "ambiente": "accion|epico|gracioso|calmado|triste|misterio",
 "resumen": "una frase corta en español de lo que pasa",
 "hay_voz": true/false (si alguien habla o narra),
 "idioma": "es|en|otro|ninguno",
 "momentos": [{"inicio": segundos, "fin": segundos, "que_pasa": "corto", "intensidad": 1-10,
               "tipo": "kill|muerte|clutch|gracioso|epico|construccion|exploracion|dialogo|golpe|susto|victoria|aburrido",
               "emocion": "rabia|determinacion|alegria|tristeza|miedo|sorpresa|ninguna (la de las caras)"}],
 "aburrido": [[inicio, fin, "menu|carga|inventario|caminar|silencio|afk"], ...] (lo que sobra en un edit),
 "mejor_gancho": segundos (el momento más fuerte para abrir el video y que no hagan scroll),
 "musica_sugerida": {"generos": ["phonk|trap|electro|dembow|bachata|lofi", ...], "por_que": "corto"},
 "titulo": "título corto y llamativo en español",
 "stickers": ["3 a 5 búsquedas en INGLÉS de 1-3 palabras para GIFs virales del tema"]
}
Los segundos son del video que ves y son segundos TOTALES (3:04 = 184, nunca 304). Incluye entre 4 y 15 momentos, los más interesantes primero en intensidad."""


PARTE_SEG = 1200          # los videos largos se analizan en partes de 20 min (Gemini ve mejor y no se pasa del límite)


def _analizar_parte(ruta, desde, largo, progreso=None, etiqueta="") -> dict:
    archivo = subir(_version_ligera(ruta, largo, desde), progreso)
    if progreso:
        progreso(f"Gemini está analizando tu video{etiqueta}…")
    prompt = PROMPT_VIDEO
    if largo > 300:
        prompt += (f"\nEste video dura {largo / 60:.0f} minutos: incluye entre 10 y 25 momentos repartidos por TODO el "
                   "video (no solo el principio), y marca bien lo aburrido.")
    d = _generar([{"file_data": {"mime_type": archivo["mime"], "file_uri": archivo["uri"]}},
                  {"text": prompt}], None, True, 8000 if largo > 300 else 4000, timeout=600)
    if not isinstance(d, dict):
        raise RuntimeError("Gemini no devolvió un análisis válido.")
    return d


def _juntar(partes) -> dict:
    """Une los análisis de cada parte (con los segundos corridos al video completo)."""
    from collections import Counter
    momentos, aburrido, voto = [], [], Counter()
    for desde, d in partes:
        for m in d.get("momentos") or []:
            try:
                m = dict(m, inicio=float(m["inicio"]) + desde, fin=float(m["fin"]) + desde)
            except (KeyError, TypeError, ValueError):
                continue
            momentos.append(m)
        for par in d.get("aburrido") or []:
            try:
                aburrido.append([float(par[0]) + desde, float(par[1]) + desde] + [str(x) for x in par[2:3]])
            except (TypeError, ValueError, IndexError):
                continue
        voto[(d.get("tipo"), d.get("juego"), d.get("ambiente"))] += len(d.get("momentos") or []) + 1
    base = dict(next(d for _desde, d in partes if (d.get("tipo"), d.get("juego"), d.get("ambiente")) == voto.most_common(1)[0][0]))
    momentos.sort(key=lambda m: -float(m.get("intensidad") or 0))
    base["momentos"] = momentos[:40]
    base["aburrido"] = aburrido
    if momentos:
        base["mejor_gancho"] = momentos[0]["inicio"]
    base["resumen"] = " / ".join(str(d.get("resumen") or "") for _desde, d in partes if d.get("resumen"))[:300]
    base["hay_voz"] = any(d.get("hay_voz") for _desde, d in partes)
    st = sorted({s for _desde, d in partes for s in (d.get("stickers") or [])})
    base["stickers"] = st[:5]
    return base


def analizar_video(ruta, progreso=None) -> dict:
    """Gemini ve el video completo (los largos, por partes de 20 min). Se guarda en caché para no gastar dos veces."""
    CACHE.mkdir(parents=True, exist_ok=True)
    st = os.stat(ruta)
    h = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{_modelo()}".encode()).hexdigest()[:14]
    f = CACHE / f"analisis_{h}.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    if progreso:
        progreso("Preparando el video para que Gemini lo vea…")
    dur = _duracion(ruta)
    if dur <= PARTE_SEG * 1.25:
        d = _analizar_parte(ruta, 0.0, max(dur + 1, 60), progreso, " completo")
    else:
        n = int(-(-dur // PARTE_SEG))
        partes = []
        for k in range(n):
            desde = k * PARTE_SEG
            if progreso:
                progreso(f"Preparando la parte {k + 1} de {n} para Gemini (min {desde / 60:.0f}–"
                         f"{min(dur, desde + PARTE_SEG) / 60:.0f})…")
            try:
                partes.append((desde, _analizar_parte(ruta, desde, PARTE_SEG, progreso, f" (parte {k + 1} de {n})")))
            except Exception:  # noqa: BLE001
                if not partes and k == n - 1:
                    raise
        if not partes:
            raise RuntimeError("Gemini no pudo analizar ninguna parte del video.")
        d = _juntar(partes)
        d["partes_analizadas"] = f"{len(partes)} de {n}"
    f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return d


if __name__ == "__main__":
    import sys
    print(json.dumps(analizar_video(sys.argv[1], print), ensure_ascii=False, indent=2))
