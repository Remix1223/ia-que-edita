"""
El DIRECTOR del AMV: decide qué plano va en cada corte y con qué efecto, para que el edit cuente una historia
(subida de tensión -> negro y silencio -> la caída coincide con el golpe más fuerte -> repetición -> final).

    from tools import director
    plan = director.planear(cortes, i_caida, dur_fuente, momentos, candidatos, llm_json)
    # plan[i] = {"src": segundo del video, "efecto": "normal|rampa|negro|congelar|repetir|lento", "zoom": 1.0}

Si hay IA (Gemini/Groq) le pide el guion plano por plano; si no, o si responde algo raro, lo arma con reglas.
"""
import json

EFECTOS = ("normal", "rampa", "negro", "congelar", "repetir", "lento")


def _clima(momentos, candidatos, dur):
    """El segundo del golpe más fuerte (el clímax): el momento más intenso de la IA, o el de más movimiento."""
    if momentos:
        m = max(momentos, key=lambda m: m.get("intensidad", 5))
        return float(m["inicio"]) + min(1.0, max(0.0, (float(m["fin"]) - float(m["inicio"])) * 0.3))
    if candidatos:
        return float(max(candidatos, key=lambda c: c[1])[0])
    return dur * 0.6


def _final(momentos, dur, clima):
    """El cierre: el último momento que dijo la IA (la victoria, el cinturón…) o el final del tramo."""
    despues = [m for m in momentos or [] if float(m["inicio"]) > clima + 2]
    if despues:
        return float(despues[-1]["inicio"])
    return max(clima + 2.0, dur - 3.0)


def por_reglas(cortes, i_caida, dur, momentos=None, candidatos=None):
    n = len(cortes)
    clima = min(max(0.0, _clima(momentos, candidatos, dur)), max(0.0, dur - 1.0))
    fin = min(_final(momentos, dur, clima), max(0.0, dur - 1.5))
    if i_caida is None or not (2 <= i_caida < n - 2):
        i_caida = max(2, min(n - 3, int(n * 0.55)))
    # fuentes antes del clímax: los planos con más movimiento, en orden (la tensión sube)
    antes = sorted([c for c in (candidatos or []) if c[0] < clima - 1.0], key=lambda c: -c[1])[:max(1, i_caida)]
    antes = sorted(c[0] for c in antes)
    while len(antes) < i_caida:                          # faltan planos: se reparten antes del clímax
        antes.append(clima * (len(antes) + 1) / (i_caida + 1))
    antes = sorted(antes)[:i_caida]
    despues_n = n - i_caida - 3
    despues = [clima + 1.2 + (fin - clima - 1.2) * k / max(1, despues_n) for k in range(max(0, despues_n))]
    plan = []
    for i in range(n):
        dur_c = cortes[i][1] - cortes[i][0]
        if i < i_caida - 1:
            ef = "rampa" if (i % 3 == 2 and dur_c >= 0.45) else "normal"
            plan.append({"src": antes[i], "efecto": ef, "zoom": 1.0})
        elif i == i_caida - 1:                            # justo antes de la caída: lento y luego negro + silencio
            plan.append({"src": max(0.0, clima - 1.6), "efecto": "negro", "zoom": 1.0})
        elif i == i_caida:                                # LA CAÍDA = el golpe más fuerte, congelado un instante
            plan.append({"src": clima, "efecto": "congelar", "zoom": 1.0})
        elif i in (i_caida + 1, i_caida + 2):             # el mismo golpe otra vez, cada vez más cerca
            plan.append({"src": clima, "efecto": "repetir", "zoom": 1.25 if i == i_caida + 1 else 1.55})
        elif i == n - 1:
            plan.append({"src": fin, "efecto": "lento", "zoom": 1.0})
        else:
            k = i - i_caida - 3
            ef = "rampa" if (k % 3 == 1 and dur_c >= 0.45) else "normal"
            plan.append({"src": despues[k] if k < len(despues) else fin, "efecto": ef, "zoom": 1.0})
    return separar(plan, cortes, dur)


CONSUMO = {"normal": 1.0, "rampa": 1.15, "negro": 0.5, "congelar": 0.7, "repetir": 0.8, "lento": 0.45,
           "cine": 0.8, "final": 0.5}


def separar(plan, cortes, dur):
    """Que ningún plano repita lo que ya se vio en el corte anterior (salvo «repetir», que es a propósito):
    cada plano empieza después de donde terminó el anterior; si no cabe, se reparte hacia atrás."""
    ultimo_fin = -1.0
    for i, p in enumerate(plan):
        usa = (cortes[i][1] - cortes[i][0]) * CONSUMO.get(p["efecto"], 1.0)
        if p["efecto"] in ("repetir",):
            continue
        if p["efecto"] == "congelar":
            ultimo_fin = max(ultimo_fin, p["src"] + usa)
            continue
        if p["src"] < ultimo_fin + 0.1:
            p["src"] = ultimo_fin + 0.1
        if p["src"] + usa > dur - 0.1:                   # se acabó el video: vuelve a un plano anterior con zoom
            p["src"] = max(0.0, dur - usa - 0.1 - 0.7 * (i % 4))
            p["zoom"] = max(p.get("zoom", 1.0), 1.2)
        ultimo_fin = p["src"] + usa
    return plan


PROMPT = """Eres un editor profesional de AMV/edits virales. Tienes que decidir el GUION del edit plano por plano.
Te doy: los cortes (duración de cada uno en segundos), en qué corte cae la CAÍDA (drop) de la música, la duración
del video fuente y los momentos que se vieron en él (segundo, qué pasa, intensidad).
Reglas de un buen edit:
- Cuenta una historia en orden: la tensión sube, la caída coincide con el golpe/momento MÁS fuerte, luego se repite
  ese golpe 1-2 veces más cerca, y el final es el cierre emocional (victoria, celebración, mirada final).
- Efectos posibles por corte: "normal", "rampa" (rápido-lento-rápido, solo en cortes de 0.45 s o más),
  "negro" (el corte ANTES de la caída: se va a negro con silencio al final), "congelar" (imagen congelada con destello,
  el corte de la caída), "repetir" (mismo segundo que el clímax, con zoom 1.2-1.6), "lento" (cámara lenta, el último).
- No uses "rampa" en más de 1 de cada 3 cortes.
- Usa la EMOCIÓN de las caras: rabia/determinación antes de la caída, el golpe en la caída, alegría o
  lágrimas al final.
Responde SOLO JSON: {"cortes": [{"src": segundo_del_video, "efecto": "...", "zoom": 1.0}, ...]} con EXACTAMENTE
un elemento por corte."""


def planear(cortes, i_caida, dur, momentos=None, candidatos=None, llm_json=None):
    base = por_reglas(cortes, i_caida, dur, momentos, candidatos)
    if llm_json is None or not momentos:
        return base, "reglas"
    try:
        datos = {"cortes_seg": [round(b - a, 2) for a, b, _v in cortes], "corte_de_la_caida": i_caida,
                 "duracion_video": round(dur, 1),
                 "momentos": [{"segundo": round(float(m["inicio"]), 1), "fin": round(float(m["fin"]), 1),
                               "que_pasa": m.get("que_pasa", ""), "intensidad": m.get("intensidad", 5),
                               "emocion": m.get("emocion", "")}
                              for m in momentos][:15]}
        r = llm_json(PROMPT, json.dumps(datos, ensure_ascii=False), 3000)
        lista = (r or {}).get("cortes") or []
        if len(lista) != len(cortes):
            return base, "reglas"
        plan = []
        for c, b in zip(lista, base):
            src = float(c.get("src", b["src"]))
            ef = c.get("efecto") if c.get("efecto") in EFECTOS else b["efecto"]
            zoom = min(1.8, max(1.0, float(c.get("zoom") or 1.0)))
            plan.append({"src": min(max(0.0, src), max(0.0, dur - 0.5)), "efecto": ef, "zoom": zoom})
        # lo esencial no se negocia: negro antes de la caída y congelado en la caída
        if i_caida is not None and 1 <= i_caida < len(plan):
            plan[i_caida - 1]["efecto"], plan[i_caida]["efecto"] = "negro", "congelar"
        return separar(plan, cortes, dur), "ia"
    except Exception:  # noqa: BLE001
        return base, "reglas"
