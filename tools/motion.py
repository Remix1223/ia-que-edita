"""
ESTILO C — MOTION YOUTUBER (plantillas/motion_youtuber.json), sin peticiones de IA:
de lo que DICE la persona (transcripción con tiempos) el código saca las escenas de motion graphics:

- «tarjeta»: pantalla completa con fondo animado de color; las palabras salen a la par de la voz y la clave
  más grande, con un icono que la ilustra (reloj para «horas», cámara para «cámara»…).
- «numero»: número gigante («7») con lo que cuenta alrededor («reglas de la edición»).
- «lista»: mind map: una línea que se abre en ramas hacia cada cosa que enumera («cámara, iluminación y efectos»).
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
import subprocess
import tempfile
import unicodedata
import urllib.request
from pathlib import Path

CARPETA_REMOTION = Path(__file__).resolve().parent.parent / "remotion"
ICONOS_DIR = CARPETA_REMOTION / "public" / "iconos"
LUCIDE = "https://unpkg.com/lucide-static@0.469.0/icons/{}.svg"
VERSION = 6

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
    "corazon": "heart", "amor": "heart", "gust": "thumbs-up", "like": "thumbs-up", "seguidor": "users",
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


def _clave(w):
    x = _n(w)
    return len(x) >= 5 and x not in VACIAS and not x.isdigit() and not x.endswith("mente")


def escenas(palabras, total, fraccion=0.45, hueco=0.9, semilla=1):
    """palabras [{"w","t0","t1"}] (segundos de la línea de tiempo) -> lista de escenas (dicts) sin pisarse.
    fraccion: parte del video tapada por las pantallas completas (la referencia: ~45 %)."""
    rng = random.Random(semilla)
    ws = [w for w in palabras if str(w.get("w", "")).strip()]
    out, ocupado = [], []

    def libre(a, b):
        return a >= 0.6 and b <= total - 0.3 and all(b + hueco <= x or a >= y + hueco for x, y in ocupado)

    def poner(e):
        out.append(e)
        ocupado.append((e["t0"], e["t1"]))

    def tramo(i, n):
        return [{"w": str(ws[k]["w"]).strip(), "t": round(ws[k]["t0"], 3)} for k in range(i, min(len(ws), i + n))]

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
        candidatas.append(((2 if ic else 0) + min(len(_n(w["w"])), 10) / 10 + rng.random() * 0.3, i, ic))
    candidatas.sort(reverse=True)
    tapado = sum(e["t1"] - e["t0"] for e in out if e["tipo"] in ("numero", "lista"))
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
        pantalla = tapado < fraccion * total and (ic is not None or rng.random() < 0.5)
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
    escenas_r, cursor = [], 0
    for e in escenas_:
        n = max(1, int(round((e["t1"] - e["t0"]) * fps)))
        r = dict(e, inicio=cursor, frames=n)
        if r.get("icono"):
            r["svg"] = svg(r["icono"])
        for it in r.get("items") or []:
            if it.get("icono"):
                it["svg"] = svg(it["icono"])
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
    cmd = [_npx(), "remotion", "render", RL.paquete(progreso), "Motion", str(salida), f"--props={f_props}", "--sequence",
           "--image-format=png", "--log=error", f"--concurrency={max(1, min(6, (os.cpu_count() or 2) - 1))}"]
    r = subprocess.run(cmd, cwd=CARPETA_REMOTION, capture_output=True, text=True, timeout=3600)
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
