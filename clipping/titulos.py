"""Título y hashtags por clip con el modelo de Luna (Groq). Sin modelo: reglas simples, nunca falla."""
import json
import re

BASE = {"tiktok": ["#fyp", "#parati", "#viral"], "reels": ["#reels", "#viral", "#explorar"],
        "shorts": ["#shorts", "#viral", "#clips"]}

SISTEMA = ("Eres un experto en retención en TikTok, Reels y Shorts. Con la transcripción de un clip escribe en "
           "español: un título corto (máx. 60 caracteres, con gancho, sin clickbait falso) y hashtags para cada "
           "plataforma. Responde SOLO JSON: {\"titulo\": str, \"tiktok\": [str], \"reels\": [str], \"shorts\": [str]} "
           "con 5 a 8 hashtags por plataforma, cada uno empezando con #.")


def _regla(texto, razon):
    palabras = [w for w in re.findall(r"[a-záéíóúñ]{5,}", texto.lower())]
    comunes = {}
    for w in palabras:
        comunes[w] = comunes.get(w, 0) + 1
    top = [w for w, _ in sorted(comunes.items(), key=lambda kv: -kv[1])[:4]]
    tags = ["#" + w for w in top]
    titulo = ("¡No vas a creer esto! " if "audio" in razon or "chat" in razon else "Mira esto: ") + (
        " ".join(texto.split()[:6]) if texto else "momento épico")
    return {"titulo": titulo[:60], **{k: tags + v for k, v in BASE.items()}}


def generar(client, modelo, texto_clip: str, razon: str = "") -> dict:
    texto_clip = (texto_clip or "").strip()
    if client is None:
        return _regla(texto_clip, razon)
    try:
        r = client.chat.completions.create(
            model=modelo, max_tokens=500, temperature=0.8,
            messages=[{"role": "system", "content": SISTEMA},
                      {"role": "user", "content": f"Por qué es buen clip: {razon}\nTranscripción:\n{texto_clip[:2500] or '(sin voz)'}"}])
        txt = r.choices[0].message.content or ""
        d = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
        for k in ("tiktok", "reels", "shorts"):
            d[k] = [("#" + h.lstrip("#")) for h in d.get(k, [])][:8] or BASE[k]
        d["titulo"] = str(d.get("titulo", ""))[:70]
        return d
    except Exception:  # noqa: BLE001
        return _regla(texto_clip, razon)
