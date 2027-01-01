"""
ESTILO C — MOTION YOUTUBER (plantillas/motion_youtuber.json), sin peticiones de IA:
de lo que DICE la persona (transcripción con tiempos) el código saca las escenas de motion graphics:

- «tarjeta»: pantalla completa con fondo animado de color; las palabras salen a la par de la voz y la clave
  más grande, con un icono que la ilustra (reloj para «horas», cámara para «cámara»…).
- «numero»: número gigante («7») con lo que cuenta alrededor («reglas de la edición»).
- «lista»: mind map: una línea que se abre en ramas hacia cada cosa que enumera («cámara, iluminación y efectos»).
- «contador»: tarjeta con un número que sube («13,690 suscriptores»), sobre la persona.
- «logo»: el icono de la app o red que nombra (YouTube, Instagram…), entra con rebote.
- «titulo»: la palabra de la que más habla, grande y con marcador, la primera vez que la dice.
- «inserto»: un clip o una foto corta de lo que nombra («explosión»): tools/apoyo.py.
- «junto»: la palabra clave grande junto a la persona (fondo transparente: se la sigue viendo).

Iconos: Lucide (licencia ISC, libre), solo los SVG que se usan, bajados a remotion/public/iconos/.
Lo dibuja Remotion (remotion/src/Motion.tsx).
"""
import hashlib
import json
import os
import random
import re
import shutil
import tempfile
import unicodedata
import urllib.request
from pathlib import Path

CARPETA_REMOTION = Path(__file__).resolve().parent.parent / "remotion"
ICONOS_DIR = CARPETA_REMOTION / "public" / "iconos"
LUCIDE = "https://unpkg.com/lucide-static@0.469.0/icons/{}.svg"
VERSION = 11

# raíz de la palabra (sin tildes) -> icono de Lucide
ICONOS = {
    "hora": "clock", "minuto": "timer", "segundo": "timer", "tiempo": "hourglass", "reloj": "clock",
    "dia": "calendar", "semana": "calendar", "mes": "calendar-days", "ano": "calendar-days", "fecha": "calendar",
    "camara": "camera", "foto": "camera", "grab": "video", "video": "clapperboard", "edit": "scissors",
    "luz": "lightbulb", "ilumin": "lightbulb", "idea": "lightbulb", "efecto": "wand-sparkles", "magia": "wand-sparkles",
    "computador": "laptop", "ordenador": "laptop", "laptop": "laptop", "pc": "monitor", "pantalla": "monitor",
    "regla": "key", "secreto": "key", "clave": "key", "llave": "key", "truco": "sparkles",
    "dinero": "banknote", "plata": "banknote", "pago": "wallet", "gratis": "gift", "precio": "tag",
    "musica": "music", "cancion": "music", "sonido": "volume-2", "audio": "audio-lines", "micro": "mic", "voz": "mic",
    "celular": "smartphone", "telefono": "smartphone", "movil": "smartphone", "app": "smartphone",
    "corazon": "heart", "amor": "heart", "gust": "thumbs-up", "like": "thumbs-up", "seguidor": "users", "suscri": "users", "visita": "eye",
    "gente": "users", "persona": "user", "amigo": "users", "equipo": "users", "client": "users",
    "estrella": "star", "mejor": "trophy", "ganar": "trophy", "gana": "trophy", "premio": "trophy",
    "fuego": "flame", "viral": "flame", "crec": "trending-up", "subir": "trending-up", "vista": "eye", "ver": "eye",
    "mirar": "eye", "ojo": "eye", "error": "circle-x", "mal": "circle-x", "bien": "circle-check", "correcto": "circle-check",
    "pregunta": "circle-help", "duda": "circle-help", "libro": "book-open", "aprend": "graduation-cap",
    "curso": "graduation-cap", "escuela": "graduation-cap", "casa": "house", "mundo": "globe", "internet": "globe",
    "mensaje": "message-circle", "comentario": "message-circle", "canal": "tv", "youtube": "youtube",
    "instagram": "instagram", "tiktok": "music-2", "rapido": "zap", "energia": "zap", "cohete": "rocket",
    "empez": "rocket", "lanz": "rocket", "objetivo": "target", "meta": "target", "plan": "list-checks",
    "paso": "footprints", "trabajo": "briefcase", "negocio": "briefcase", "marca": "badge-check", "color": "palette",
    "diseno": "palette", "fuente": "type", "texto": "type", "letra": "type", "comida": "utensils", "viaje": "plane",
    "salud": "heart-pulse", "dormir": "moon", "noche": "moon", "sol": "sun", "manana": "sunrise", "cafe": "coffee",
    "problema": "triangle-alert", "cuidado": "triangle-alert", "seguro": "shield-check", "gratuito": "gift",
}
NUMEROS = {"dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
           "once": 11, "doce": 12, "veinte": 20, "treinta": 30, "cien": 100, "mil": 1000}
VACIAS = set("""a al algo algun alguna algunas alguno algunos ante antes aqui asi aun bien cada casi como con contra
cual cuales cuando de del desde donde dos el ella ellas ello ellos en entre era eran es esa esas ese eso esos esta
estaba estan estar estas este esto estos fue fueron ha hace hacer hacia han has hasta hay he la las le les lo los mas
me mi mis mucho muchos muy nada ni no nos nosotros o otra otras otro otros para pero poco por porque pues que quien
se sea ser si sido sin sobre solo son su sus tambien tan tanto te tener tengo tiene tienen todo todos tu tus un una
uno unos usted va vamos van ya yo eh este bueno entonces osea o sea vale okay ok cosa cosas tipo digo decir dice
puedes puede pueden quiero quieres hacerlo hago haces voy vas creo esto aqui alli ahi asi verdad mismo misma ver""".split())


def _n(t):
    t = unicodedata.normalize("NFD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", t)


def icono_de(palabra):
    w = _n(palabra)
    if len(w) < 2:
        return None
    for raiz in sorted(ICONOS, key=len, reverse=True):
        if w.startswith(raiz) or (len(raiz) >= 5 and raiz in w):
            return ICONOS[raiz]
    return None


def svg(nombre):
    """El SVG del icono (blanco), bajado una vez a remotion/public/iconos/. None si no se pudo."""
    ICONOS_DIR.mkdir(parents=True, exist_ok=True)
    ruta = ICONOS_DIR / f"{nombre}.svg"
    if not ruta.is_file():
        try:
            urllib.request.urlretrieve(LUCIDE.format(nombre), ruta)
        except Exception:  # noqa: BLE001
            return None
        lic = ICONOS_DIR / "LICENCIA_LUCIDE.txt"
        if not lic.is_file():
            lic.write_text("Iconos de Lucide (https://lucide.dev), licencia ISC: uso libre, también comercial.\n",
                           encoding="utf-8")
    t = ruta.read_text(encoding="utf-8")
    if "<svg" not in t:
        ruta.unlink(missing_ok=True)
        return None
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S).replace("currentColor", "#ffffff")
    return re.sub(r'\s(width|height)="24"', ' width="100%" height="100%"', t).strip()


CORTAN_TITULO = {"que", "porque", "pero", "y", "o", "ni", "cuando", "si", "para", "como", "donde"}


def _numero(w):
    x = _n(w)
    if x.isdigit():
        return int(x)
    return NUMEROS.get(x)


LOGOS = {"youtube": ("youtube", "#ff0033"), "instagram": ("instagram", "#e1306c"), "tiktok": ("music-2", "#111111"), "twitch": ("twitch", "#9146ff"),
         "facebook": ("facebook", "#1877f2"), "internet": ("globe", "#1f6feb"), "github": ("github", "#24292f")}
DECENAS = {"veinte": 20, "treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90,
           "cien": 100, "ciento": 100, "doscientos": 200, "trescientos": 300, "quinientos": 500, "trece": 13, "catorce": 14, "quince": 15}
MONEDAS = {"dolares": "$", "dolar": "$", "euros": "€", "pesos": "$"}


def cantidad(ws, i):
    """Un número «de contar» que empieza en la palabra i -> {"valor", "decimales", "prefijo", "sufijo", "n" (palabras)} o None.
    «13,690», «14 mil», «catorce mil», «2 millones», «50 %», «$500». Los años y los números chicos («7 reglas») no."""
    t = str(ws[i]["w"]).strip(" .,;:!?¡¿").lower()
    m = re.fullmatch(r"([$€])?(\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d{1,2})?)(k|m|%)?", t)
    sig = [_n(w["w"]) for w in ws[i + 1:i + 3]] + ["", ""]
    n, pre, suf, dec = 1, "", "", 0
    if m:
        cifra, pre = m.group(2), m.group(1) or ""
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", cifra):
            v = float(re.sub(r"[.,]", "", cifra))
        else:
            v = float(cifra.replace(",", "."))
            dec = len(cifra) - cifra.replace(",", ".").index(".") - 1 if re.search(r"[.,]", cifra) else 0
        if m.group(3) == "k":
            v, dec = v * 1000, 0
        elif m.group(3) == "m":
            suf = " M"
        elif m.group(3) == "%":
            suf = "%"
    else:
        v = DECENAS.get(_n(t)) or NUMEROS.get(_n(t))
        if v is None or _n(t) == "mil" or not (sig[0] in ("mil", "millones") or v >= 20):
            return None
        v = float(v)
    if sig[0] == "mil":
        v, dec, n = v * 1000, 0, 2
    elif sig[0] in ("millones", "millon"):
        suf, n = f" {'millón' if v == 1 else 'millones'}", 2
    elif sig[0] == "por" and sig[1] == "ciento" or str(ws[i + 1]["w"]).strip(" .,") == "%" if i + 1 < len(ws) else False:
        suf, n = "%", 3 if sig[0] == "por" else 2
    k = i + n
    if k < len(ws) and _n(ws[k]["w"]) == "de" and k + 1 < len(ws) and _n(ws[k + 1]["w"]) in MONEDAS:
        k += 1
    if k < len(ws) and _n(ws[k]["w"]) in MONEDAS:
        pre, n = pre or MONEDAS[_n(ws[k]["w"])], k - i + 1
    if not (suf or pre) and (v < 20 or 1900 <= v <= 2100 and not re.search(r"[.,]", t)):
        return None
    return {"valor": v, "decimales": dec, "prefijo": pre, "sufijo": suf, "n": n}


def _clave(w):
    x = _n(w)
    return len(x) >= 5 and x not in VACIAS and not x.isdigit() and not x.endswith("mente")


def escenas(palabras, total, fraccion=0.45, hueco=0.9, semilla=1, apoyo=None, cada_inserto=3.5):
    """palabras [{"w","t0","t1"}] (segundos de la línea de tiempo) -> lista de escenas (dicts) sin pisarse.
    apoyo(palabra) -> {"ruta", "de"} o None: de dónde salen los insertos (tools/apoyo.buscar); sin él no hay.
    fraccion: parte del video tapada por las pantallas completas (la referencia: ~45 %)."""
    rng = random.Random(semilla)
    ws = [w for w in palabras if str(w.get("w", "")).strip()]
    out, ocupado = [], []

    def libre(a, b, hueco=hueco):
        return a >= 0.6 and b <= total - 0.3 and all(b + hueco <= x or a >= y + hueco for x, y in ocupado)

    def poner(e):
        out.append(e)
        ocupado.append((e["t0"], e["t1"]))

    def tramo(i, n):
        return [{"w": str(ws[k]["w"]).strip(), "t": round(ws[k]["t0"], 3)} for k in range(i, min(len(ws), i + n))]

    # 0) cantidades: una tarjeta que cuenta («13,690 suscriptores en YouTube»)
    for i, w in enumerate(ws):
        c = cantidad(ws, i)
        if not c:
            continue
        titulo, ult = [], ws[i + c["n"] - 1]
        for x in [] if str(ult["w"]).rstrip().endswith((",", ".", "?", "!")) and c["n"] > 1 else ws[i + c["n"]:i + c["n"] + 4]:
            limpio = str(x["w"]).strip(" ,.;:¿?¡!")
            if x["t0"] - ult["t1"] > 0.6 or _n(limpio) in CORTAN_TITULO:
                break
            titulo.append(limpio)
            ult = x
            if str(x["w"]).rstrip().endswith((",", ".", "?", "!")) or _n(limpio) in LOGOS:
                break
        if not any(_n(t) in LOGOS for t in titulo):              # «suscriptores en dos días» -> «suscriptores»
            corte = next((k for k, t in enumerate(titulo) if k and _n(t) in VACIAS), len(titulo))
            titulo = titulo[:corte]
        while titulo and _n(titulo[-1]) in VACIAS:
            titulo.pop()
        while titulo and _n(titulo[0]) in ("de", "del"):
            titulo.pop(0)
        a, b = w["t0"] - 0.1, max(w["t0"] + 2.0, ult["t1"] + 0.5)
        if libre(a, b, 0.25):
            marca = next((LOGOS[_n(t)] for t in titulo if _n(t) in LOGOS), None)
            poner({"tipo": "contador", "t0": round(a, 3), "t1": round(b, 3), **{k: c[k] for k in ("valor", "decimales", "prefijo", "sufijo")},
                   "titulo": " ".join(titulo), "icono": marca[0] if marca else next((icono_de(t) for t in titulo if icono_de(t)), None) or
                   ("banknote" if c["prefijo"] else "trending-up"), "color": marca[1] if marca else "#2f6bff"})
    # 0b) el tema: la palabra clave que más repite, la primera vez que la dice
    veces = {}
    for i, w in enumerate(ws):
        if _clave(w["w"]) and _n(w["w"]) not in LOGOS:
            veces.setdefault(_n(w["w"])[:6], []).append(i)
    for _r, idx in sorted(veces.items(), key=lambda v: (-len(v[1]), v[1][0]))[:3]:
        i = idx[0]
        antes = [str(x["w"]).strip(" ,.;:¿?¡!") for x in ws[max(0, i - 3):i] if ws[i]["t0"] - x["t0"] < 1.5]
        a, b = ws[i]["t0"] - 0.15, ws[i]["t1"] + 1.5
        if len(idx) >= 2 and libre(a, b, 0.25):
            poner({"tipo": "titulo", "t0": round(a, 3), "t1": round(b, 3), "antes": " ".join(antes), "clave": str(ws[i]["w"]).strip(" ,.;:¿?¡!")})
            break
    # 0c) marcas que nombra (su icono) y cosas que se pueden ver (un clip o una foto)
    ult_inserto, ya = -99.0, set()
    for i, w in enumerate(ws):
        x = _n(w["w"])
        a = w["t0"] - 0.08
        u = out[-1] if out and out[-1]["tipo"] == "inserto" else None
        if x in LOGOS and x not in ya and u and u["t0"] + 1.1 <= a < u["t1"] + 0.05:      # la foto le deja sitio al icono
            ocupado.remove((u["t0"], u["t1"]))
            u["t1"] = round(a - 0.06, 3)
            ocupado.append((u["t0"], u["t1"]))
        if x in LOGOS and x not in ya and libre(a, a + 1.5, 0.05):
            ya.add(x)
            poner({"tipo": "logo", "t0": round(a, 3), "t1": round(a + 1.5, 3), "icono": LOGOS[x][0], "color": LOGOS[x][1], "clave": str(w["w"]).strip(" ,.;:¿?¡!")})
        elif apoyo and a - ult_inserto >= cada_inserto and libre(a, a + 1.5, 0.05):
            m = apoyo(w["w"])
            if m and m["raiz"] not in ya:
                ya.add(m["raiz"])
                ult_inserto = a
                poner({"tipo": "inserto", "t0": round(a, 3), "t1": round(max(a + 1.5, min(w["t1"] + 0.9, a + 2.2)), 3), "ruta": m["ruta"], "de": m["de"],
                       "clave": str(w["w"]).strip(" ,.;:¿?¡!")})
    # 1) números con lo que cuentan: «7 reglas» (hasta que la frase sigue con «que», «porque»…)
    for i, w in enumerate(ws):
        n = _numero(w["w"])
        if n is None or n < 2 or i + 1 >= len(ws):
            continue
        titulo, ult = [], w
        for x in ws[i + 1:i + 6]:
            limpio = str(x["w"]).strip(" ,.")
            if x["t0"] - ult["t1"] > 0.6 or _n(limpio) in CORTAN_TITULO:
                break
            titulo.append(limpio)
            ult = x
            if str(x["w"]).rstrip().endswith((",", ".", "?", "!")):
                break
        a, b = w["t0"] - 0.1, max(w["t0"] + 1.8, ult["t1"] + 0.6)
        if titulo and any(_clave(t) for t in titulo) and libre(a, b):
            poner({"tipo": "numero", "t0": round(a, 3), "t1": round(b, 3), "numero": str(n), "titulo": " ".join(titulo),
                   "icono": next((icono_de(t) for t in titulo if icono_de(t)), None)})
    # 2) listas: 3-4 cláusulas cortas seguidas (separadas por comas, «y», «ni», «o»), cada una con su cosa; vale
    #    si al menos 2 tienen icono o si repite el conector («ni la cámara, ni la luz, ni los efectos»)
    clausulas, act = [], []
    for k, w in enumerate(ws):
        if act and (_n(w["w"]) in ("y", "ni", "o") or str(ws[k - 1]["w"]).rstrip().endswith((",", ".", "?", "!", ";"))):
            clausulas.append(act)
            act = []
        act.append(k)
    if act:
        clausulas.append(act)

    def cosa(cl):
        cands = [k for k in cl if _clave(ws[k]["w"])]
        con_icono = [k for k in cands if icono_de(ws[k]["w"])]
        if con_icono:
            return con_icono[0]                           # «una cámara mejor» -> cámara (el sustantivo va antes)
        return max(cands, key=lambda k: len(_n(ws[k]["w"])), default=None)
    c = 0
    while c < len(clausulas) - 2:
        mejor = None
        for largo in (4, 3):
            grupo = clausulas[c:c + largo]
            if len(grupo) < largo or any(len(g) > 7 for g in grupo):
                continue
            if ws[grupo[-1][-1]]["t1"] - ws[grupo[0][0]]["t0"] > 6.0:
                continue
            ks = [cosa(g) for g in grupo]
            if None in ks or len({_n(ws[k]["w"]) for k in ks}) < len(ks):
                continue
            iconos = sum(icono_de(ws[k]["w"]) is not None for k in ks)
            conectores = [_n(ws[g[0]]["w"]) for g in grupo[1:]]
            repite = len(conectores) >= 2 and conectores.count(conectores[-1]) >= 2 and conectores[-1] in ("ni", "y", "o")
            if largo == 4 and icono_de(ws[ks[-1]]["w"]) is None:
                continue                                  # la 4.ª solo si también es una «cosa» con icono
            if iconos >= 2 or repite:
                mejor = (largo, ks)
                break
        if mejor:
            largo, ks = mejor
            a, b = ws[ks[0]]["t0"] - 0.7, ws[ks[-1]]["t1"] + 1.2
            if libre(a, b):
                poner({"tipo": "lista", "t0": round(a, 3), "t1": round(b, 3),
                       "items": [{"texto": str(ws[k]["w"]).strip(" ,.¿?¡!"), "t": round(ws[k]["t0"], 3),
                                  "icono": icono_de(ws[k]["w"])} for k in ks]})
                c += largo
                continue
        c += 1
    # 3) palabras clave: con icono primero (más vistosas), luego las largas; tarjetas hasta la fracción pedida
    candidatas = []
    for i, w in enumerate(ws):
        if not _clave(w["w"]):
            continue
        ic = icono_de(w["w"])
        if ic is None and re.search(r"(aba|abas|aban|abamos|aron|ieron|ando|iendo|aste|iste)$|^(cuento|cuenta|cambio|llegue|empece|empezar|puede|pueden|quiero|quiere)$", _n(w["w"])):
            continue                                          # un verbo suelto no dice nada en una tarjeta
        candidatas.append(((2 if ic else 0) + min(len(_n(w["w"])), 10) / 10 + rng.random() * 0.3, i, ic))
    candidatas.sort(reverse=True)
    tapado = sum(e["t1"] - e["t0"] for e in out if e["tipo"] in ("numero", "lista", "inserto"))
    for _p, i, ic in candidatas:
        w = ws[i]
        ini = max(0, i - 2)                               # la frase alrededor, como la dice
        while ini < i and w["t0"] - ws[ini]["t0"] > 1.2:
            ini += 1
        fin = i
        while fin + 1 < len(ws) and fin - ini < 4 and ws[fin + 1]["t0"] - ws[fin]["t1"] < 0.35:
            fin += 1
        a = ws[ini]["t0"] - 0.08
        b = max(ws[fin]["t1"] + 0.45, a + 1.3)
        if not libre(a, b):
            continue
        pantalla = tapado < fraccion * total and (ic is not None or not apoyo and rng.random() < 0.5)
        e = {"tipo": "tarjeta" if pantalla else "junto", "t0": round(a, 3), "t1": round(min(b, a + 2.6), 3),
             "palabras": tramo(ini, fin - ini + 1), "clave": str(w["w"]).strip(" ,.¿?¡!"), "icono": ic,
             "lado": rng.choice(("izq", "der"))}
        poner(e)
        if pantalla:
            tapado += e["t1"] - e["t0"]
    out.sort(key=lambda e: e["t0"])
    return out


# ----------------------------------------------------------------------------- render con Remotion
def _npx():
    return shutil.which("npx.cmd" if os.name == "nt" else "npx") or shutil.which("npx")


def capa(escenas_, W, H, fps, carpeta_cache: Path, fuente="poppins_xb", colores=("#0b1a6b", "#1f3fd1"),
         progreso=None, paso=1):
    """Dibuja SOLO los cuadros con gráfico (escenas una detrás de otra) y arma un .ffconcat para toda la línea
    de tiempo. -> ruta de capa.json: {patron, fps, tramos [{desde, n, t0, dur}]}.
    paso=2 (preview): Remotion dibuja 1 de cada 2 cuadros con el mismo ritmo de animación y cada uno se repite;
    lo lento es la captura de cada cuadro en Chrome, no el tamaño."""
    paso = max(1, int(paso))
    if fps % paso:
        paso = 1
    from tools import remotion_letras as RL
    clave = hashlib.md5(json.dumps([VERSION, escenas_, W, H, fps, fuente, colores, paso], sort_keys=True,
                                   ensure_ascii=False).encode()).hexdigest()[:12]
    carpeta = Path(carpeta_cache) / f"mg_{clave}"
    lista = carpeta / "capa.json"
    if lista.is_file():
        return lista
    ok, motivo = RL.preparar(progreso)
    if not ok:
        raise RuntimeError(motivo)
    fuentes = RL._fuentes([(None, None, fuente)])
    paquete, mias = RL.paquete(progreso), []
    escenas_r, cursor = [], 0
    for e in escenas_:
        n = max(1, int(round((e["t1"] - e["t0"]) * fps)))
        r = dict(e, inicio=cursor, frames=n)
        if r.get("icono"):
            r["svg"] = svg(r["icono"])
        for it in r.get("items") or []:
            if it.get("icono"):
                it["svg"] = svg(it["icono"])
        if r.get("ruta"):                                # inserto: sus cuadros se copian donde Chrome los ve
            from tools import escenas as ES
            if not (Path(paquete) / "index.html").is_file():
                raise RuntimeError("no pude preparar Remotion (falló al empaquetar las animaciones)")
            pre = f"tmp_{clave}_{len(escenas_r)}"
            destino = Path(paquete) / "public" / pre
            mias.append(destino)
            destino.mkdir(parents=True, exist_ok=True)
            if str(r["ruta"]).lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                ES.foto_lista(r["ruta"], destino / "0.jpg")
                r.update(src=f"{pre}/0.jpg", **ES.encuadre(r["ruta"], W, H))
            else:
                r.update(clip={"base": pre, "n": ES._cuadros_clip({"ruta": r["ruta"]}, n, fps, destino, W, H)})
            r.pop("ruta")
        escenas_r.append(r)
        cursor += n
    props = {"width": W, "height": H, "fps": fps, "frames": max(1, cursor), "fuentes": fuentes,
             "fuente": fuentes[0]["nombre"] if fuentes else "sans-serif", "colores": list(colores),
             "escenas": escenas_r, "paso": paso}
    trabajo = Path(tempfile.gettempdir()) / "luna_remotion"
    trabajo.mkdir(parents=True, exist_ok=True)
    f_props = trabajo / f"motion_{clave}.json"
    f_props.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
    salida = carpeta / "cuadros"
    shutil.rmtree(salida, ignore_errors=True)
    if progreso:
        progreso("Animando los gráficos con Remotion…")
    cmd = [_npx(), "remotion", "render", paquete, "Motion", str(salida), f"--props={f_props}", "--sequence",
           "--image-format=png", "--log=error", f"--concurrency={RL.concurrencia()}"]
    try:
        r = RL.correr(cmd, 3600)      # en su turno, con aviso si no alcanza la memoria
    finally:
        for m in mias:
            shutil.rmtree(m, ignore_errors=True)
    pngs = sorted(salida.glob("*.png"))
    if r.returncode != 0 or not pngs:
        raise RuntimeError("Remotion falló: " + (r.stderr or r.stdout)[-300:])
    # (todos salen RGBA por la esquina sin pintar de Motion.tsx: no hace falta abrirlos, el disco aquí es lento)
    # un tramo por escena (secuencia de imágenes que ffmpeg abre una vez), y no un .ffconcat con un archivo por
    # cuadro: con ~1.000 entradas el concat tardaba ~200 s más que el video entero
    nombre = re.match(r"(.*?)(\d+)\.png$", pngs[0].name)
    patron = (salida / f"{nombre.group(1)}%0{len(nombre.group(2))}d.png").as_posix()
    tramos = [{"desde": e["inicio"] // paso, "n": max(1, -(-e["frames"] // paso)), "t0": e["t0"],
               "dur": e["frames"] / fps} for e in escenas_r]
    lista.write_text(json.dumps({"patron": patron, "fps": fps / paso, "tramos": tramos}), encoding="utf-8")
    return lista
