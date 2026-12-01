"""
Mejora la selección de clips:
  - refinar():          el modelo lee lo que se dice en cada clip candidato y le da una nota de "potencial viral"
                        (así rescata chistes, historias y giros que ni el volumen ni el chat delatan).
  - ajustar_a_frases(): mueve el inicio y el final a una pausa o fin de frase, para no cortar a mitad de palabra.
"""
import json
import re

PAUSA = 0.45          # segundos de silencio que cuentan como "fin de frase"


def _texto(palabras, a, b):
    return " ".join(p["w"] for p in palabras if a <= p["t0"] <= b)


def refinar(client, modelo, clips, palabras, peso=0.4):
    """Mezcla la nota del modelo (0-100) con el puntaje por señales. Si algo falla, deja los clips igual."""
    if not client or not palabras or not clips:
        return clips
    items = []
    for i, c in enumerate(clips):
        t = _texto(palabras, c.inicio, c.fin)
        if len(t.split()) >= 6:
            items.append({"id": i, "texto": t[:700]})
    if not items:
        return clips
    sistema = ("Eres editor de clips virales para TikTok/Reels/Shorts. Te doy fragmentos de un video (transcripción). "
               "Califica de 0 a 100 qué tan buen clip sería cada uno (gancho, emoción, humor, giro, historia "
               "completa, algo que alguien compartiría). Responde SOLO JSON: "
               '[{"id": int, "puntos": int, "motivo": "máx 6 palabras"}]')
    try:
        r = client.chat.completions.create(
            model=modelo, max_tokens=1500, temperature=0.2,
            messages=[{"role": "system", "content": sistema},
                      {"role": "user", "content": json.dumps(items, ensure_ascii=False)}])
        txt = r.choices[0].message.content or ""
        datos = json.loads(re.search(r"\[.*\]", txt, re.S).group(0))
    except Exception:  # noqa: BLE001
        return clips
    for d in datos:
        try:
            c, pts = clips[int(d["id"])], max(0, min(100, float(d["puntos"])))
        except Exception:  # noqa: BLE001
            continue
        c.puntaje = round((1 - peso) * c.puntaje + peso * pts, 1)
        c.senales["ia"] = pts / 100
        if pts >= 70 and d.get("motivo"):
            c.razon = (c.razon + " + " if c.razon else "") + str(d["motivo"])[:40]
    return clips


def ajustar_a_frases(clips, palabras, margen=4.0, relleno_ini=0.25, relleno_fin=0.35):
    """Inicio -> comienzo de frase cercano; final -> fin de frase cercano (dentro de `margen` segundos)."""
    if not palabras:
        return clips
    ps = sorted(palabras, key=lambda p: p["t0"])
    inicios, finales = [], []
    for i, p in enumerate(ps):
        antes = ps[i - 1] if i else None
        despues = ps[i + 1] if i + 1 < len(ps) else None
        if antes is None or p["t0"] - antes["t1"] >= PAUSA or re.search(r"[.!?…]$", antes["w"]):
            inicios.append(p["t0"])
        if despues is None or despues["t0"] - p["t1"] >= PAUSA or re.search(r"[.!?…]$", p["w"]):
            finales.append(p["t1"])
    for c in clips:
        ini_c = [t for t in inicios if c.inicio - margen <= t <= c.inicio + 1.5]
        fin_c = [t for t in finales if c.fin - 1.5 <= t <= c.fin + margen]
        if ini_c:
            c.inicio = round(max(0.0, min(ini_c, key=lambda t: abs(t - c.inicio)) - relleno_ini), 2)
        if fin_c:
            c.fin = round(min(fin_c, key=lambda t: abs(t - c.fin)) + relleno_fin, 2)
    return clips
