"""
CEREBRO CON ROTACIÓN DE MODELOS GRATIS: Gemini Flash → Gemini Flash-Lite → Groq (gpt-oss-120b, Qwen, gpt-oss-20b).
Cada modelo tiene su propia cuota gratis; cuando uno se agota (lo dice la API), se pasa al siguiente.

    from tools import cerebro
    d, quien = cerebro.pedir_json(sistema, usuario, max_tokens=2500)            # -> (dict, "Gemini Flash")
    d, quien = cerebro.pedir_json(sistema, usuario, video=ruta_mp4)             # solo modelos que ven video

- 503 / saturado: espera y reintenta el mismo modelo; si sigue, pasa al siguiente.
- 429 por minuto: espera lo que dice la API (máx. 60 s) y reintenta una vez.
- 429 por día: lo marca agotado hasta que se renueve y pasa al siguiente sin esperar.
- Si todos fallan: SinCuota con el motivo de cada uno y a qué hora vuelve cada uno.
Cada petición se cuenta en tools/cuotas.py. LUNA_MODELOS en el .env cambia el orden (ids separados por coma).
"""
import json
import os
import re
import time
from pathlib import Path

import requests

from tools import cuotas

try:                                   # las claves del .env, aunque nadie más lo haya cargado todavía
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except Exception:  # noqa: BLE001
    pass

ORDEN = ["gemini-flash-latest", "gemini-flash-lite-latest", "openai/gpt-oss-120b", "qwen/qwen3.8-27b",
         "openai/gpt-oss-20b"]
TPM_GROQ = 8000                     # tokens por minuto de cada modelo de Groq (cabecera x-ratelimit-limit-tokens)
CHARS_POR_TOKEN = 3.2               # español: estimación conservadora
ESPERAS_503 = (6, 15)
GEMINI_BASE = "https://generativelanguage.googleapis.com"


class SinCuota(RuntimeError):
    """Ningún modelo pudo responder. El mensaje es para el usuario."""


class _Falla(Exception):
    def __init__(self, msg, siguiente=True, espera=0.0):
        super().__init__(msg)
        self.siguiente, self.espera = siguiente, espera


def modelos():
    lista = [m.strip() for m in os.getenv("LUNA_MODELOS", "").split(",") if m.strip()] or ORDEN
    out = []
    for m in lista:
        if m.startswith("gemini") and (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
            out.append(m)
        elif not m.startswith("gemini") and os.getenv("GROQ_API_KEY"):
            out.append(m)
    return out


def nombre(m):
    return cuotas.NOMBRES.get(m, m)


def tokens_estimados(*textos):
    return int(sum(len(t or "") for t in textos) / CHARS_POR_TOKEN) + 1


def _json_de(texto):
    texto = (texto or "").strip()
    texto = re.sub(r"^<think>.*?</think>", "", texto, flags=re.S).strip()
    if texto.startswith("```"):
        texto = texto.strip("`")
        texto = texto[texto.find("\n") + 1:] if "\n" in texto else texto
    try:
        return json.loads(texto)
    except Exception:  # noqa: BLE001
        i, j = texto.find("{"), texto.rfind("}")
        if i >= 0 and j > i:
            try:
                return json.loads(texto[i:j + 1])
            except Exception:  # noqa: BLE001
                return None
    return None


# ----------------------------------------------------------------------------- Gemini
def _gemini(modelo, sistema, usuario, max_tokens, video_parte, espera=300):
    partes = ([video_parte] if video_parte else []) + [{"text": usuario}]
    cuerpo = {"systemInstruction": {"parts": [{"text": sistema}]},
              "contents": [{"role": "user", "parts": partes}],
              "generationConfig": {"temperature": 0.5, "maxOutputTokens": max(max_tokens, 8000),
                                   "responseMimeType": "application/json"}}
    clave = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    try:
        r = requests.post(f"{GEMINI_BASE}/v1beta/models/{modelo}:generateContent",
                          headers={"x-goog-api-key": clave}, json=cuerpo, timeout=espera)
    except requests.RequestException as e:
        raise _Falla(f"sin conexión ({e.__class__.__name__})", True, 5) from None
    if r.status_code == 429:
        try:
            info = cuotas.registrar_429_gemini(modelo, r.json())
        except ValueError:
            info = {"por_dia": False, "espera": 20}
        if info["por_dia"]:
            raise _Falla(f"se acabó su cuota gratis de hoy (límite {info['limite'] or '?'} peticiones; vuelve "
                         f"{cuotas.renovacion(modelo)})")
        raise _Falla("límite por minuto", False, min(60.0, (info["espera"] or 20) + 1))
    if r.status_code in (500, 502, 503, 504):
        raise _Falla(f"saturado ({r.status_code})", False, 0)
    if r.status_code != 200:
        raise _Falla(f"rechazó el pedido ({r.status_code}: {r.text[:150]})")
    cuotas.registrar_uso(modelo)
    d = r.json()
    cand = (d.get("candidates") or [{}])[0]
    texto = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or [] if not p.get("thought"))
    if not texto:
        raise _Falla(f"no respondió ({cand.get('finishReason') or 'vacío'})")
    return texto, d.get("modelVersion") or modelo


# ----------------------------------------------------------------------------- Groq
def _groq(modelo, sistema, usuario, max_tokens, espera=None):
    from groq import Groq
    necesita = tokens_estimados(sistema, usuario) + max_tokens
    if necesita > TPM_GROQ - 300:
        raise _Falla(f"el pedido (~{necesita} tokens) no cabe en su límite de {TPM_GROQ} tokens por minuto")
    extra = {"reasoning_effort": "low"} if "gpt-oss" in modelo else {}
    if "qwen" in modelo:
        extra = {"reasoning_format": "hidden"}
    cli = Groq(api_key=os.getenv("GROQ_API_KEY"), **({"timeout": espera, "max_retries": 0} if espera else {}))
    try:
        raw = cli.chat.completions.with_raw_response.create(
            model=modelo, messages=[{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
            max_tokens=max_tokens, temperature=0.5, response_format={"type": "json_object"}, **extra)
    except Exception as e:  # noqa: BLE001
        txt = str(e)
        cab = getattr(getattr(e, "response", None), "headers", {}) or {}
        if cab:
            cuotas.registrar_cabeceras_groq(modelo, cab)
        low = txt.lower()
        if "per day" in low or "(rpd)" in low:
            espera = cuotas._duracion(cab.get("retry-after", "") + "s") if cab.get("retry-after") else None
            cuotas.registrar_agotado(modelo, espera, None, True)
            raise _Falla(f"sin peticiones por ahora (vuelve {cuotas.renovacion(modelo)})") from None
        if "tokens per minute" in low or "request too large" in low or "413" in low:
            raise _Falla("el pedido es más grande que su límite de tokens por minuto") from None
        if "429" in low or "rate" in low:
            raise _Falla("límite por minuto", False, 20) from None
        if "503" in low or "timeout" in low or "overloaded" in low:
            raise _Falla("saturado", False, 0) from None
        if "json_validate_failed" in low or "tool_use_failed" in low:
            raise _Falla("devolvió un JSON roto") from None
        raise _Falla(f"falló ({e.__class__.__name__}: {txt[:120]})") from None
    cuotas.registrar_uso(modelo)
    cuotas.registrar_cabeceras_groq(modelo, raw.headers)
    r = raw.parse()
    return (r.choices[0].message.content or ""), modelo


# ----------------------------------------------------------------------------- rotación
def pedir_json(sistema, usuario, max_tokens=2500, video=None, on_estado=None, registro=None, imagen=None,
               una_respuesta=False, lista_en=None, prisa=None, ligero=False,
               rescatar=None):
    """-> (dict, nombre_legible). video = ruta de un mp4; imagen = bytes de un JPEG (p. ej. una hoja de
    miniaturas). Video e imagen solo los pueden ver los modelos Gemini.
    una_respuesta = si el modelo contesta algo que no es JSON no se gasta otra petición en el siguiente.
    prisa = segundos que se espera a cada modelo; si está saturado se pasa al siguiente sin reintentar.
    ligero = empieza por los modelos rápidos (Flash-Lite) y deja los de poca cuota para los edits.
    rescatar = función(texto) -> dict o None: saca lo útil de un JSON con una llave de más o de menos.
    lista_en = clave donde se mete la respuesta si el modelo devolvió la lista suelta en vez del objeto.
    registro = lista donde se anota cada petición hecha [(modelo, ok, motivo)]."""
    errores = []
    video_parte = None
    if imagen:
        import base64
        video_parte = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(imagen).decode()}}
    ve = bool(video or imagen)
    candidatos = [m for m in modelos() if (m.startswith("gemini") or not ve)]
    if ligero:
        candidatos.sort(key=lambda m: not (m.startswith("gemini") and "lite" in m))
    if not candidatos:
        if ve:
            raise SinCuota("solo los modelos Gemini pueden ver imágenes o video y ninguno está configurado "
                           "(falta GEMINI_API_KEY o LUNA_MODELOS no incluye Gemini)")
        raise SinCuota("no hay ninguna clave de IA en el .env (GEMINI_API_KEY o GROQ_API_KEY)")
    for m in candidatos:
        if not cuotas.disponible(m):
            errores.append(f"{nombre(m)}: agotado (vuelve {cuotas.renovacion(m)})")
            continue
        if video and video_parte is None:
            from tools import gemini as GM
            archivo = GM.subir(GM._version_ligera(video), on_estado)        # subir no gasta peticiones de texto
            video_parte = {"file_data": {"mime_type": archivo["mime"], "file_uri": archivo["uri"]}}
        intentos = 0
        while True:
            intentos += 1
            try:
                if m.startswith("gemini"):
                    texto, version = _gemini(m, sistema, usuario, max_tokens, video_parte, prisa or 300)
                else:
                    texto, version = _groq(m, sistema, usuario, max_tokens, prisa)
                d = _json_de(texto)
                if lista_en and isinstance(d, list):
                    d = {lista_en: d}
                if not isinstance(d, dict) and rescatar:
                    d = rescatar(texto)
                if not isinstance(d, dict):
                    if registro is not None:
                        registro.append((m, False, "JSON inválido"))
                    if una_respuesta:
                        raise SinCuota(f"{nombre(m)} devolvió algo que no es JSON")
                    raise _Falla("devolvió algo que no es JSON")
                if registro is not None:
                    registro.append((m, True, version))
                return d, f"{nombre(m)} ({version})"
            except _Falla as f:
                if registro is not None and "JSON" not in str(f):
                    registro.append((m, False, str(f)))
                reintentable = not f.siguiente and not prisa
                if reintentable and intentos <= len(ESPERAS_503):
                    espera = max(f.espera, ESPERAS_503[intentos - 1])
                    if on_estado:
                        on_estado(f"{nombre(m)} está ocupado; reintento en {espera:.0f} s…")
                    time.sleep(espera)
                    continue
                errores.append(f"{nombre(m)}: {f}")
                if on_estado and m != candidatos[-1]:
                    on_estado(f"{nombre(m)} no pudo ({f}); paso al siguiente modelo…")
                break
    raise SinCuota(" | ".join(errores))


def mensaje_sin_cuota(err: SinCuota) -> str:
    """Texto claro para el usuario cuando no queda ningún modelo."""
    vueltas = []
    for m in modelos():
        vueltas.append(f"{nombre(m)} vuelve {cuotas.renovacion(m)}")
    return ("Se me acabaron las peticiones gratis de todos los modelos por ahora, así que no pude terminar. "
            f"Detalle: {err}. Cuándo vuelven (hora de tu PC): " + "; ".join(vueltas) + ".")
