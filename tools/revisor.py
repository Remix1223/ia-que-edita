"""
Gemini REVISA el video terminado como lo haría un editor exigente: encuentra fallos con el segundo exacto
(«la letra tapa la cara en 0:12», «plano aburrido en 0:20») y Luna lo corrige sola rehaciendo el edit una vez.

    from tools import revisor
    rev = revisor.revisar("amv.mp4")   # {"nota": 1-10, "resumen": "...", "problemas": [{"segundo", "tipo", "detalle"}]}
"""
from tools import gemini as GM

TIPOS = ("letra_tapa_cara", "texto_ilegible", "plano_aburrido", "plano_repetido", "corte_fuera_de_ritmo",
         "efecto_feo", "otro")

PROMPT = """Eres un editor profesional de AMV y edits virales, MUY exigente. Mira y escucha este edit terminado.
Busca fallos concretos con su segundo exacto:
- letra_tapa_cara: el texto tapa la cara o la acción principal
- texto_ilegible: no se lee el texto (muy rápido, mal contraste)
- plano_aburrido: un plano sin acción o que no aporta
- plano_repetido: se ve casi lo mismo varias veces sin querer
- corte_fuera_de_ritmo: el corte no cae con la música
- efecto_feo: un efecto que se ve mal o exagerado
Responde SOLO JSON: {"nota": 1-10, "resumen": "una frase honesta en español",
 "problemas": [{"segundo": 12.5, "tipo": "...", "detalle": "corto en español"}]}
Si está muy bien, nota alta y pocos problemas. No inventes fallos."""


def disponible():
    return GM.disponible()


def revisar(ruta, progreso=None):
    if progreso:
        progreso("Gemini está revisando el video terminado…")
    archivo = GM.subir(GM._version_ligera(ruta), progreso)
    d = GM._generar([{"file_data": {"mime_type": archivo["mime"], "file_uri": archivo["uri"]}}, {"text": PROMPT}],
                    None, True, 3000, timeout=300)
    if not isinstance(d, dict):
        return None
    probs = []
    for p in d.get("problemas") or []:
        try:
            probs.append({"segundo": float(p["segundo"]), "tipo": p.get("tipo") if p.get("tipo") in TIPOS else "otro",
                          "detalle": str(p.get("detalle", ""))[:140]})
        except (KeyError, TypeError, ValueError):
            continue
    try:
        nota = float(d.get("nota") or 0)
    except (TypeError, ValueError):
        nota = 0.0
    return {"nota": nota, "resumen": str(d.get("resumen", ""))[:200], "problemas": probs}


def ajustes(rev, guion):
    """Qué cambiar al rehacer: planos a evitar (en segundos del video fuente) y si el texto debe ir más arriba.
    guion = [(t0, t1, src)] del edit (segundo del edit -> segundo del video fuente)."""
    evitar, texto_arriba = [], False
    for p in (rev or {}).get("problemas") or []:
        if p["tipo"] in ("plano_aburrido", "plano_repetido", "efecto_feo"):
            for t0, t1, src in guion:
                if t0 <= p["segundo"] < t1:
                    evitar.append(src)
        elif p["tipo"] in ("letra_tapa_cara", "texto_ilegible"):
            texto_arriba = True
    return evitar, texto_arriba
