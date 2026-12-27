"""
USAR CUALQUIER VIDEO COMO EJEMPLO («edita el mío como este»): analizarlo y sacar de él una plantilla temporal.

    from tools import ejemplo as EJ
    ruta, datos = EJ.bajar("https://www.tiktok.com/…")      # a edicion_cache/ejemplos/, solo para mirarlo
    an = EJ.analizar(ruta, datos=datos)                      # números (en la PC) + 1 petición a Gemini; queda en caché
    pl = EJ.plantilla(an)                                    # el estilo más parecido + lo que midió distinto
    EJ.resumen(pl)                                           # 2-3 líneas: qué entendí
    pl2 = EJ.mezclar(pl, otra, {"texto"})                    # «el texto como este otro»

De un ejemplo solo se copian NÚMEROS y forma (ritmo, tamaños, colores…): nunca sus imágenes, sus textos, su @usuario,
su marca de agua ni sus logos.
"""
import copy
import hashlib
import json
import os
import re
import subprocess
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CACHE = RAIZ / "edicion_cache" / "ejemplos"
PLANTILLAS = RAIZ / "plantillas"
VERSION = 1
MAX_SEG = 120                           # de un ejemplo largo alcanza con mirar los primeros 2 minutos
MAX_BAJADOS = 8                         # ejemplos de links que se guardan (los más viejos se borran solos)
BASES = {"amv": "amv", "cinematico": "cinematico", "motion": "motion_youtuber", "viaje": "viaje_cinematico",
         "vlog": "vlog_sfx"}
NOMBRE_BASE = {"amv": "AMV", "cinematico": "cinemático", "motion": "motion youtuber", "viaje": "viaje cinematográfico",
               "vlog": "vlog con SFX"}
PARTES = {"sonidos": r"efectos de sonido|sonidos?|sfx", "ritmo": r"ritmos?|cortes?|velocidad|duracion de (?:los )?planos",
          "texto": r"textos?|letras?|tipografias?|fuentes?|subtitulos?|titulos?",
          "color": r"color(?:es)?|filtros?|look|tonos?",
          "efectos": r"efectos?|transicion(?:es)?|zooms?|flash(?:es)?", "final": r"final|cierre",
          "musica": r"musica|cancion(?:es)?"}
FUENTES_LETRA = {"bloque": "anton", "serif": "playfair", "caligrafia": "pacifico", "neon": "tiltneon",
                 "redonda": "nunito", "maquina": "courier", "moderna": "poppins_xb", "comic": "luckiest"}
COLORES = ("blanco", "amarillo", "rojo", "negro", "azul", "verde", "naranja", "rosa", "dorado", "morado")

PROMPT = """Este video es un EJEMPLO de edición que quiero imitar con otras imágenes. Míralo y escúchalo entero y
describe CÓMO ESTÁ EDITADO (no de qué trata). Los cortes y colores ya los medí yo: cuéntame lo que los números no dicen.
Responde SOLO este JSON:
{"tipo": "amv|cinematico|viaje|vlog|motion", "resumen": "una frase corta de cómo está editado", "animo": "1-3 palabras",
 "captura_editor": false, "caja": null,
 "texto": {"que": "nada|letra|frases|titulos|dialogo", "tamano": "chico|mediano|grande|gigante",
   "posicion": "arriba|centro|abajo", "colores": ["blanco"],
   "letra": "bloque|serif|caligrafia|neon|redonda|maquina|moderna|comic",
   "animacion": "ninguna|fundido|pop|glitch|neon|palabra por palabra", "mayusculas": true, "detras": false,
   "distintos": 5, "fraccion": 0.6, "hora": false},
 "transiciones": [{"tipo": "fundido|negro|blanco|disolver|deslizar|barrido|zoom|circulo|pixeles|desenfoque", "cuantas": 2}],
 "efectos": ["zoom_golpe|sacudida|destello|glitch|camara_lenta|rampas|paneles|desenfoque|vineta|bn|graficos"],
 "franja": false, "voz": false, "musica": true, "sonidos": {"cuantos": 8, "cuales": ["whoosh"]},
 "final": "corte|fundido_negro|negro_con_texto|texto",
 "cancion": {"titulo": "", "artista": "", "segura": false}}
- captura_editor: true SOLO si es una grabación de la pantalla de un editor (CapCut, Premiere…). "caja" = dónde está
  la vista previa, [y0, x0, y1, x1] de 0 a 1000. Entonces describe SOLO lo que se ve en la vista previa.
- texto: solo el puesto al editar. "letra" = letra de la canción; "frases" = frases sueltas; "titulos" = 1-3 palabras
  (lugar, nombre); "dialogo" = subtítulos de lo que dicen. "detras" = el texto pasa por detrás de la persona.
  "distintos" = cuántos textos distintos salen; "fraccion" = parte del video (0-1) con texto; "hora" = sale un reloj.
  IGNORA marcas de agua, @usuario, logos y botones de la app: no cuentan como texto.
- colores: de blanco, amarillo, rojo, negro, azul, verde, naranja, rosa, dorado, morado.
- transiciones: solo las que NO son corte seco. efectos: solo los que de verdad se ven ([] si no hay). "paneles" = la
  pantalla partida en franjas con varios clips; "graficos" = motion graphics (iconos, listas animadas).
- franja: true si el video va en una franja con su propio fondo desenfocado arriba y abajo.
- sonidos.cuantos: efectos de sonido (whoosh, click, pop, golpe…) añadidos al editar, sin contar la música.
- cancion: solo si la reconoces o la cantan; "segura": true únicamente si no tienes duda. Si no, null."""


def _n(x):
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", x)).strip()


# ----------------------------------------------------------------------------------------- entender el pedido
_LINK = re.compile(r"https?://[^\s<>\"'«»]+", re.I)
_SITIOS = re.compile(r"(tiktok\.com|instagram\.com|youtube\.com|youtu\.be|facebook\.com|fb\.watch|//(www\.)?x\.com|"
                     r"twitter\.com)", re.I)
_PIDE = [
    r"\b(como|igual que|igual a|parecid[oa] a|estilo de|tipo) (este|esta|estos|ese|esa|aquel|el otro|la otra)\b",
    r"\b(como|igual que|igual a|parecid[oa] a|estilo de) (el|la|del|de la) (link|video|tiktok|reel|short|primero|segundo)\b",
    r"\bmismo estilo\b", r"\bcopia(le|r)? (el |su |ese |este )?estilo\b",
    r"\b(que quede|que se vea|dejalo|hazlo|hazmelo|lo quiero|editalo|edita el mio) asi\b"]
_NOMBRA = r"(?<!por )\b(el|la|de|como|otro|un|mi|del) (ejemplo|referencia|inspiracion)\b"


def links(texto):
    """Links de video del mensaje -> [{"url", "rol": "ejemplo" | "musica"}] («con la canción <link>» es música)."""
    out = []
    for m in _LINK.finditer(texto or ""):
        u = m.group(0).rstrip(".,;)!?")
        if not _SITIOS.search(u):
            continue
        antes = _n(re.split(r"https?://\S+", texto[: m.start()])[-1])[-45:]
        musica = re.search(r"\b(cancion|musica|rola|tema|audio)( de)?( este| ese)?( link)?$", antes)
        out.append({"url": u, "rol": "musica" if musica else "ejemplo"})
    return out


def pide(texto, hay_medio=False):
    """¿Quiere editar siguiendo un ejemplo? «como este» solo cuenta si manda un video o un link."""
    x = _n(_LINK.sub(" ", str(texto or "")))
    if re.search(_NOMBRA, x):
        return True
    if not hay_medio:
        return False
    for k in links(texto):                               # «edita este como <link>», «el ritmo de <link>»
        antes = _n(str(texto)[: str(texto).index(k["url"])])[-40:]
        if k["rol"] == "ejemplo" and (re.search(r"\b(como|igual que|igual a|parecid[oa] a|estilo de|imita|copia)( a| el| este| al)?$", antes)
                                      or re.search(rf"\b({'|'.join(v for p, v in PARTES.items() if p != 'musica')}) (de|del|como)$", antes)):
            return True
    return any(re.search(p, x) for p in _PIDE) or \
        bool(re.search(r"\b(solo|solamente) (el|la|los|las) \w+ (de|del)\b", x))


def partes_pedidas(texto):
    """-> (solo, quitar, musica). «solo el ritmo de este» -> ({"ritmo"}, …); «pero sin texto» -> (…, {"texto"}, …);
    musica: "misma" | "otra" | "sin" | None."""
    x = _n(_LINK.sub(" ", str(texto or "")))
    solo, quitar_, musica = set(), set(), None
    if re.search(r"\b(misma|su|esa misma) (cancion|musica)\b|\b(cancion|musica) del ejemplo\b", x):
        musica = "misma"
    elif re.search(r"\botra (cancion|musica)\b|\bcambia(ndo)?(le)? la (cancion|musica)\b", x):
        musica = "otra"
    elif re.search(r"\bsin (musica|cancion)\b", x):
        musica = "sin"
    for parte, pal in PARTES.items():                    # «efectos de sonido» antes que «efectos»
        pat = rf"\b(?:sin|quitale|quita|ni) (?:el |la |los |las )?(?:{pal})\b"
        if re.search(pat, x):
            if parte != "musica":
                quitar_.add(parte)
            x = re.sub(pat, " ", x)
    for m in re.finditer(r"\b(?:solo|solamente|unicamente) (.+?)(?= pero | con |$)", x):
        solo |= _nombra_partes(m.group(1))
    # «el texto como este otro», «los colores de este»
    for m in re.finditer(r"\b(?:el|la|los|las) ([a-z ]{4,45}?) (?:como|igual que|igual a|de|del) "
                         r"(?:l |el |la )?(?:este|esta|ese|esa|otro|otra|ejemplo)\b", x):
        solo |= _nombra_partes(m.group(1))
    solo.discard("musica")
    return solo, quitar_ - solo, musica


def _nombra_partes(x):
    out = set()
    for parte, pal in PARTES.items():
        if re.search(rf"\b(?:{pal})\b", x):
            out.add(parte)
            x = re.sub(rf"\b(?:{pal})\b", " ", x)
    return out


def cual_es(texto, rutas):
    """Con 2 o más videos: el índice del ejemplo si el mensaje (o el nombre del archivo) lo deja claro; si no, None."""
    x = _n(texto)
    num = {"primero": 0, "primer": 0, "1": 0, "segundo": 1, "2": 1, "tercero": 2, "3": 2, "ultimo": len(rutas) - 1}
    o = r"(primero|primer|segundo|tercero|ultimo|1|2|3)"
    for p in (rf"\b{o}(?: video)? (?:es|como|de|sirve de|sea) (?:el |de )?(?:ejemplo|referencia)\b",
              rf"\bejemplo (?:es|sea) (?:el )?(?:video )?(?:numero )?{o}\b",
              rf"\b(?:como|igual que) (?:el|al) {o}\b"):
        m = re.search(p, x)
        if m and num[m.group(1)] < len(rutas):
            return num[m.group(1)]
    m = re.search(rf"\b(?:edita|edites) (?:el )?{o}\b", x)
    if m and len(rutas) == 2 and num[m.group(1)] < 2:
        return 1 - num[m.group(1)]
    marcados = [i for i, r in enumerate(rutas) if re.search(r"\b(ejemplo|referencia)\b", _n(Path(r).stem))]
    if len(marcados) == 1:
        return marcados[0]
    mios = [i for i, r in enumerate(rutas) if re.search(r"\b(mio|mi video)\b", _n(Path(r).stem))]
    return 1 - mios[0] if len(rutas) == 2 and len(mios) == 1 else None


# ----------------------------------------------------------------------------------------- bajar el ejemplo
def _bajado(clave):
    return next((p for p in CACHE.glob(f"{clave}.*") if p.suffix in (".mp4", ".mkv", ".webm")), None)


def bajar(url, progreso=None):
    """Baja el video del link SOLO para analizarlo -> (ruta, datos). datos: título y canción que dice la página."""
    from clipping import descargas as D
    CACHE.mkdir(parents=True, exist_ok=True)
    clave = hashlib.sha1(url.encode()).hexdigest()[:12]
    ficha = CACHE / f"{clave}.json"
    ya = _bajado(clave)
    if ya and ficha.is_file():
        return str(ya), json.loads(ficha.read_text(encoding="utf-8"))
    if progreso:
        progreso("Bajando el ejemplo para mirarlo…")
    from yt_dlp.utils import download_range_func
    errores = []
    for cliente, nav in D._intentos(url):
        o = D._base(cliente, nav)
        o.update(outtmpl=str(CACHE / f"{clave}.%(ext)s"), merge_output_format="mp4", socket_timeout=20, retries=2,
                 format="bv*[height<=720][vcodec^=avc1]+ba[ext=m4a]/b[height<=720][ext=mp4]/bv*[height<=720]+ba/b")
        try:
            with D._yt().YoutubeDL(o) as y:
                d = y.extract_info(url, download=False)
            if d.get("entries"):
                d = next(iter(d["entries"]))
            if d.get("is_live"):
                raise RuntimeError("ese link es un directo en vivo")
            if float(d.get("duration") or 0) > MAX_SEG * 1.5:      # largo: solo el principio
                o["download_ranges"] = download_range_func(None, [(0, MAX_SEG)])
            with D._yt().YoutubeDL(o) as y:
                y.download([url])
            ya = _bajado(clave)
            if ya:
                datos = {"url": url, "titulo": d.get("title") or "", "sitio": D.plataforma(url),
                         "pista": d.get("track") or "",
                         "artista": d.get("artist") or ", ".join(d.get("artists") or []) or ""}
                ficha.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
                _limpiar_bajados(ya)
                return str(ya), datos
            errores.append(RuntimeError("no llegó ningún video"))
        except Exception as e:  # noqa: BLE001
            errores.append(e)
            if D._sin_red(e) or "directo" in str(e):
                break
    raise RuntimeError(f"no pude bajar el ejemplo de {D.plataforma(url)} ({D.mensaje_error(D._elegir_error(errores))}). "
                       "Guárdalo en tu PC y mándamelo con 📎")


def _limpiar_bajados(actual):
    vids = sorted((p for p in CACHE.iterdir() if re.fullmatch(r"[0-9a-f]{12}\.(mp4|mkv|webm)", p.name)),
                  key=lambda p: -p.stat().st_mtime)
    for p in vids[MAX_BAJADOS:]:
        if p != actual:
            p.unlink(missing_ok=True)


# ----------------------------------------------------------------------------------------- analizar
def _clave(ruta):
    st = os.stat(ruta)
    return hashlib.sha1(f"{Path(ruta).resolve()}|{st.st_mtime_ns}|{st.st_size}|{VERSION}".encode()).hexdigest()[:14]


def guardado(ruta):
    f = CACHE / f"analisis_{_clave(ruta)}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def analizar(ruta, on_estado=None, registro=None, datos=None):
    """Números (en la PC) + lo que ve Gemini (1 petición). Se guarda: el mismo ejemplo no se analiza dos veces."""
    ruta = str(Path(ruta).resolve())
    an = guardado(ruta)
    if an and an.get("visto"):
        return an
    from tools import medir_referencia as MR
    CACHE.mkdir(parents=True, exist_ok=True)
    decir = on_estado or (lambda _m: None)
    if not an:                              # (si ya están los números, solo faltaba que lo viera Gemini)
        decir("Mirando si el ejemplo es una grabación de CapCut…")
        caja, captura = MR.vista_previa(ruta)
        an = {"ruta": ruta, "nombre": (datos or {}).get("titulo") or Path(ruta).stem,
              "recorte": list(caja) if caja else None, "captura": captura, "datos": datos or {}, "visto": None}
    antes = an["recorte"]
    try:
        decir("Luna está mirando el ejemplo…")
        an["visto"] = _limpiar_visto(_ver(ruta, an["recorte"], decir, registro))
        an.pop("sin_ver", None)
    except Exception as e:  # noqa: BLE001  (sin cuota o sin internet: se sigue solo con los números)
        an["sin_ver"] = str(e)[:240]
    v = an["visto"] or {}
    if v.get("captura_editor"):
        an["captura"] = True
        if not an["recorte"] and v.get("caja"):
            _f, _k, W, H = MR._info(ruta)
            y0, x0, y1, x1 = v["caja"]
            an["recorte"] = [int(x0 * W / 1000), int(y0 * H / 1000), int((x1 - x0) * W / 1000),
                             int((y1 - y0) * H / 1000)]
    if not an.get("medido") or antes != an["recorte"]:
        decir("Midiendo el ejemplo: cortes, ritmo, color…")
        an["medido"] = medir(ruta, an["recorte"])
    (CACHE / f"analisis_{_clave(ruta)}.json").write_text(json.dumps(an, ensure_ascii=False), encoding="utf-8")
    return an


def medir(ruta, recorte=None):
    """medir_referencia.medir + ritmo de la canción, secciones y ráfagas."""
    from tools import medir_referencia as MR
    m = MR.medir(ruta, recorte=recorte, max_seg=MAX_SEG)
    dur, cortes = m["duracion"], m["cortes"]["tiempos"]
    m["secciones"] = {n: {"desde": round(dur * a, 2), "hasta": round(dur * b, 2),
                          "cortes_por_segundo": round(sum(dur * a <= c < dur * b for c in cortes)
                                                      / max(0.1, dur * (b - a)), 2)}
                      for n, a, b in (("inicio", 0, 1 / 3), ("medio", 1 / 3, 2 / 3), ("final", 2 / 3, 1.001))}
    raf = [c for c in cortes if sum(c <= k < c + 1.2 for k in cortes) >= 5]
    m["rafaga"] = round(raf[0], 2) if raf else None
    m["ritmo"] = None
    try:
        from tools import modo_amv as AMV
        r = AMV.analizar_ritmo(ruta)
        beats = [float(b) for b in r["beats"]] if r else []
        if len(beats) >= 8 and len(cortes) >= 5:
            medio = (beats[-1] - beats[0]) / (len(beats) - 1) / 2
            rej = sorted(beats + [(a + b) / 2 for a, b in zip(beats, beats[1:])])
            f = sum(min(abs(c - g) for g in rej) <= 0.06 for c in cortes) / len(cortes)
            azar = min(1.0, 0.12 / medio)                 # lo que saldría cortando sin mirar el beat
            m["ritmo"] = {"bpm": round(float(r["bpm"]), 1), "cortes_en_beat": round(f, 2), "azar": round(azar, 2),
                          "al_beat": bool(f - azar >= 0.18)}
    except Exception:  # noqa: BLE001  (sin música o sin ritmo claro)
        pass
    return m


def _copia_chica(ruta, recorte):
    """Lo que se le enseña a Gemini: chico, sin la interfaz del editor y como mucho 2 minutos."""
    from tools.editor_libre import FFMPEG
    f = CACHE / f"chico_{_clave(ruta)}.mp4"
    vf = (f"crop={recorte[2] // 2 * 2}:{recorte[3] // 2 * 2}:{recorte[0]}:{recorte[1]}," if recorte else "") + \
        "scale='if(gt(iw,ih),-2,360)':'if(gt(iw,ih),360,-2)',fps=12"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-t", str(MAX_SEG), "-i", str(ruta), "-vf", vf, "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k", "-ac", "1",
                    str(f)], check=True, capture_output=True, timeout=600)
    return str(f)


def _ver(ruta, recorte, on_estado, registro):
    import requests
    from tools import cerebro as CB
    sistema = "Eres editor de video profesional. Responde SOLO JSON."
    chico = _copia_chica(ruta, recorte)
    try:
        try:
            d, _q = CB.pedir_json(sistema, PROMPT, 1800, chico, on_estado, registro, una_respuesta=True, prisa=75)
        except requests.RequestException:                 # no se pudo subir el video: una hoja de miniaturas
            d, _q = CB.pedir_json(sistema, "(No tienes el video: es una hoja con sus cuadros en orden; no oyes el "
                                  "audio.)\n" + PROMPT, 1800, None, on_estado, registro, imagen=_hoja(chico),
                                  una_respuesta=True, prisa=75)
    finally:
        Path(chico).unlink(missing_ok=True)
    return d


def _hoja(ruta, n=40):
    from tools import medir_referencia as MR
    from tools import seleccion as SEL
    fps, k, _w, _h = MR._info(ruta)
    ims = [SEL._miniatura(ruta, (i + 0.5) * k / fps / n) for i in range(n)]
    return SEL.hoja([i for i in ims if i is not None])[1]


def _num(x, defecto, a, b):
    try:
        return max(a, min(b, float(x)))
    except (TypeError, ValueError):
        return defecto


def _limpiar_visto(d):
    """Lo que dijo la IA, solo con valores que el editor entiende."""
    from tools.proyecto import POSICIONES, TAMANOS, TRANSICIONES
    t = d.get("texto") if isinstance(d.get("texto"), dict) else {}
    s = d.get("sonidos") if isinstance(d.get("sonidos"), dict) else {}
    c = d.get("cancion") if isinstance(d.get("cancion"), dict) else {}
    try:
        y0, x0, y1, x1 = [float(v) for v in d.get("caja")]
        buena = 0 <= y0 < y1 <= 1000 and 0 <= x0 < x1 <= 1000 and (y1 - y0) * (x1 - x0) > 60000
        caja = [y0, x0, y1, x1] if buena else None
    except (TypeError, ValueError):
        caja = None

    def uno(x, validos, defecto):
        return next((v.strip() for v in re.split(r"[|,/]", str(x or "").lower()) if v.strip() in validos), defecto)
    ef = {e.strip() for x in (d.get("efectos") or []) for e in str(x).lower().split("|")}
    return {
        "tipo": uno(d.get("tipo"), BASES, ""), "resumen": _sin_marcas(d.get("resumen"))[:160],
        "animo": _sin_marcas(d.get("animo"))[:40], "captura_editor": d.get("captura_editor") is True, "caja": caja,
        "texto": {"que": uno(t.get("que"), ("nada", "letra", "frases", "titulos", "dialogo"), "nada"),
                  "tamano": uno(t.get("tamano"), TAMANOS, "grande"),
                  "posicion": uno(t.get("posicion"), POSICIONES, "centro"),
                  "colores": [x for x in (_n(k) for k in t.get("colores") or []) if x in COLORES][:3] or ["blanco"],
                  "letra": uno(t.get("letra"), FUENTES_LETRA, "bloque"), "mayusculas": t.get("mayusculas") is True,
                  "animacion": uno(t.get("animacion"), ("ninguna", "fundido", "pop", "glitch", "neon",
                                                        "palabra por palabra"), "fundido"),
                  "detras": t.get("detras") is True, "distintos": int(_num(t.get("distintos"), 3, 0, 200)),
                  "fraccion": round(_num(t.get("fraccion"), 0.4, 0, 1), 2), "hora": t.get("hora") is True},
        "transiciones": [{"tipo": x["tipo"], "cuantas": int(_num(x.get("cuantas"), 1, 1, 60))}
                         for x in d.get("transiciones") or [] if isinstance(x, dict) and x.get("tipo") in TRANSICIONES][:4],
        "efectos": sorted(ef & {"zoom_golpe", "sacudida", "destello", "glitch", "camara_lenta", "rampas", "paneles",
                                "desenfoque", "vineta", "bn", "graficos"}),
        "franja": d.get("franja") is True, "voz": d.get("voz") is True, "musica": d.get("musica") is not False,
        "sonidos": {"cuantos": int(_num(s.get("cuantos"), 0, 0, 300)),
                    "cuales": [str(x)[:20] for x in s.get("cuales") or []][:6]},
        "final": uno(d.get("final"), ("corte", "fundido_negro", "negro_con_texto", "texto"), "corte"),
        "cancion": {"titulo": str(c["titulo"])[:80], "artista": str(c.get("artista") or "")[:60],
                    "segura": c.get("segura") is True} if c.get("titulo") else None}


def _sin_marcas(t):
    """Fuera @usuario, links y nombres de apps: nada de eso pasa del ejemplo a tu edit."""
    t = re.sub(r"https?://\S+|www\.\S+|[@#][\w.]+", "", str(t or ""))
    return re.sub(r"\s+", " ", re.sub(r"\b(tik ?tok|capcut|instagram)\b", "", t, flags=re.I)).strip()


# ----------------------------------------------------------------------------------------- plantilla
_TEXTO_BASE = {
    "amv": {"que": "letra", "tamano": "gigante", "colores": ["amarillo", "naranja", "blanco"], "animacion": "pop"},
    "cinematico": {"que": "dialogo", "tamano": "chico", "posicion": "abajo", "fuente": "cormorant"},
    "motion": {"que": "nada"},
    "viaje": {"que": "titulos", "colores": ["dorado"], "fuente": "playfair", "tamano": "gigante"},
    "vlog": {"que": "titulos", "tamano": "gigante", "animacion": "glitch_color", "detras": True, "mayusculas": True}}


def leer(nombre):
    return json.loads((PLANTILLAS / f"{nombre}.json").read_text(encoding="utf-8"))


def parecido(medido, visto=None):
    """-> (estilo de los 5 más parecido, {estilo: distancia})."""
    import math
    dist = {}
    for e, archivo in BASES.items():
        m = leer(archivo)["medido"]
        d = abs(math.log((medido["cortes"]["por_segundo"] + 0.1) / (m["cortes"]["por_segundo"] + 0.1)))
        d += 0.5 * abs(math.log((medido["tomas"]["mediana"] or 1) / m["tomas"]["mediana"]))
        d += abs(medido["color"]["saturacion"] - m["color"]["saturacion"]) / 80
        d += abs(medido["movimiento"] - m["movimiento"]) / 0.05
        dist[e] = round(d - (1.6 if (visto or {}).get("tipo") == e else 0), 2)
    if "graficos" not in ((visto or {}).get("efectos") or []):
        dist["motion"] = round(dist["motion"] + 1.5, 2)    # sin motion graphics no es estilo C
    return min(dist, key=dist.get), dist


def _reglas(medido, visto, base):
    """Las reglas del ejemplo por partes: cada una se puede mezclar con la de otro ejemplo."""
    v = visto or {}
    negro = float(medido.get("negro_final_seg") or 0)
    dur = max(1.0, medido["duracion"] - negro)
    ef = set(v.get("efectos") or [])

    def por10(n):
        return round(10 * n / dur, 2)
    fl, zo, sa = (len(medido.get(k) or []) for k in ("flashes", "zooms", "sacudidas"))
    if v:                                       # los números ven golpes; Gemini sabe si los puso el editor
        zo = max(zo, 1) if "zoom_golpe" in ef else 0
        sa = max(sa, 1) if "sacudida" in ef else 0
        fl = max(fl, 1) if "destello" in ef else fl
    tx = {"que": "nada", "tamano": "grande", "posicion": "centro", "colores": ["blanco"], "fuente": "anton",
          "animacion": "fundido", "mayusculas": False, "detras": False, "hora": False, "por10": 2.0,
          "fraccion": medido["texto"]["fraccion_con_texto"]}
    if v:
        t = v["texto"]
        tx.update({k: t[k] for k in ("que", "tamano", "posicion", "colores", "mayusculas", "detras", "hora", "fraccion")})
        tx.update(fuente=FUENTES_LETRA[t["letra"]], por10=por10(t["distintos"]),
                  animacion={"ninguna": "ninguna", "glitch": "glitch_color", "neon": "neon", "pop": "pop",
                             "palabra por palabra": "pop"}.get(t["animacion"], "fundido"))
    else:
        tx.update(_TEXTO_BASE[base])
    if tx["que"] == "nada":
        tx["fraccion"] = 0.0
    n_cortes = max(1, medido["cortes"]["total"])
    sfx = v["sonidos"]["cuantos"] if v else n_cortes * medido["sfx"]["fraccion_cortes_con_sfx"]
    rec, (w, h) = medido.get("recorte"), medido["tamano"]
    if rec:
        w, h = rec[2], rec[3]
    ri = medido.get("ritmo") or {}
    return {
        "ritmo": {"tomas": [t for t in medido["tomas"].get("lista") or [] if t > 0.04] or [medido["tomas"]["mediana"] or 2.0],
                  "por_segundo": medido["cortes"]["por_segundo"], "mediana": medido["tomas"]["mediana"],
                  "al_beat": bool(ri.get("al_beat", not v and base in ("amv", "viaje"))),
                  "rafaga": medido.get("rafaga"), "dur": round(dur, 2), "escala": 1.0,
                  "secciones": {k: s["cortes_por_segundo"] for k, s in (medido.get("secciones") or {}).items()}},
        "texto": tx, "color": dict(medido["color"]),
        "efectos": {"destello": por10(fl), "zoom": por10(zo), "sacudida": por10(sa),
                    "glitch": 1.0 if "glitch" in ef else 0.0, "rampas": bool(ef & {"rampas", "camara_lenta"}),
                    "paneles": "paneles" in ef, "vineta": "vineta" in ef, "bn": "bn" in ef, "graficos": "graficos" in ef,
                    "transiciones": {t["tipo"]: round(min(0.6, t["cuantas"] / n_cortes), 2)
                                     for t in v.get("transiciones") or []}},
        "sonidos": {"por10": por10(sfx)},
        "final": {"como": v.get("final") or ("fundido_negro" if negro >= 0.4 else "corte"),
                  "dur": round(max(1.0, min(4.0, negro or 1.5)), 2)},
        "formato": "vertical" if h > w * 1.1 else "horizontal" if w > h * 1.1 else "cuadrado",
        "franja": bool(v.get("franja")), "musica": bool(v.get("musica", True)), "voz": bool(v.get("voz")),
        "animo": v.get("animo") or ""}


def plantilla(an):
    """Plantilla temporal: parte del estilo más parecido y se sobrescribe con lo medido y lo visto en el ejemplo."""
    base, dist = parecido(an["medido"], an.get("visto"))
    pl = leer(BASES[base])
    viejo, nuevo = pl["medido"], an["medido"]
    cambios = []
    for que, a, b in (("cortes por segundo", viejo["cortes"]["por_segundo"], nuevo["cortes"]["por_segundo"]),
                      ("plano típico", viejo["tomas"]["mediana"], nuevo["tomas"]["mediana"]),
                      ("saturación", viejo["color"]["saturacion"], nuevo["color"]["saturacion"]),
                      ("calidez", viejo["color"]["calido"], nuevo["color"]["calido"])):
        if b is not None and abs(a - b) > 0.15 * max(abs(a), 0.2):
            cambios.append(f"{que}: {a} → {round(b, 2)}")
    nombre = _sin_marcas(an["nombre"])[:50] or "ejemplo"
    pl.update(nombre=f"como «{nombre}»", base=base, ejemplo=_reglas(nuevo, an.get("visto"), base), cambios=cambios,
              parecido=dist, medido=nuevo, observado=[an["visto"]["resumen"]] if an.get("visto") else [],
              sin_ver=an.get("sin_ver"), cancion=cancion(an), captura=bool(an.get("captura")),
              cuando="lo que se parezca a tu ejemplo",
              origen={p: {"nombre": nombre, "ruta": an["ruta"], "recorte": an["recorte"]} for p in PARTES})
    return pl


def de_base(estilo):
    """La plantilla de uno de los 5 estilos con la misma forma que la de un ejemplo («solo el ritmo de este»)."""
    estilo = estilo if estilo in BASES else "amv"
    pl = leer(BASES[estilo])
    r = _reglas(dict(pl["medido"], tamano=[9, 16], recorte=None), None, estilo)
    r["efectos"].update({"amv": {"zoom": 4.0, "sacudida": 1.5}, "vlog": {"destello": 1.0}}.get(estilo, {}))
    r["sonidos"]["por10"] = {"vlog": 10.0, "viaje": 7.0, "motion": 8.0}.get(estilo, 0.0)
    r["final"]["como"] = "negro_con_texto"
    pl.update(base=estilo, ejemplo=r, cambios=[], cancion=None, captura=False, sin_ver=None,
              origen={p: {"nombre": f"mi estilo {NOMBRE_BASE[estilo]}", "ruta": None, "recorte": None} for p in PARTES})
    return pl


def mezclar(pl, otra, partes):
    """pl con las partes indicadas tomadas de «otra»."""
    out = copy.deepcopy(pl)
    for p in partes:
        if p in out["ejemplo"]:
            out["ejemplo"][p] = copy.deepcopy(otra["ejemplo"][p])
        out["origen"][p] = copy.deepcopy(otra["origen"][p])
    if "ritmo" in partes:
        out["medido"] = copy.deepcopy(otra["medido"])
    out["sin_ver"] = pl.get("sin_ver") or otra.get("sin_ver")
    return out


def quitar(pl, partes):
    """«sin texto», «sin efectos»… -> la plantilla sin esa parte."""
    out = copy.deepcopy(pl)
    r = out["ejemplo"]
    if "texto" in partes:
        r["texto"].update(que="nada", fraccion=0.0, hora=False)
        r["final"]["como"] = {"negro_con_texto": "fundido_negro", "texto": "corte"}.get(r["final"]["como"], r["final"]["como"])
    if "efectos" in partes:
        r["efectos"] = {k: {} if k == "transiciones" else type(v)(0) for k, v in r["efectos"].items()}
    if "sonidos" in partes:
        r["sonidos"]["por10"] = 0.0
    if "color" in partes:
        r["color"] = None
    if "final" in partes:
        r["final"]["como"] = "corte"
    return out


def cancion(an):
    """La canción del ejemplo: lo que dice la página del link manda sobre lo que reconoció la IA. None si no se sabe."""
    d = an.get("datos") or {}
    if d.get("pista") and not re.search(r"original|sonido|sound|audio", _n(d["pista"])):
        return {"titulo": d["pista"], "artista": d.get("artista") or "", "segura": True}
    return (an.get("visto") or {}).get("cancion")


# ----------------------------------------------------------------------------------------- contarlo
def _dec(x, n=1):
    t = f"{x:.{n}f}"
    return (t.rstrip("0").rstrip(".") if "." in t else t).replace(".", ",")


def resumen(pl):
    """2-3 líneas: lo que entendí del ejemplo."""
    r = pl["ejemplo"]
    ri, tx, ef, s = r["ritmo"], r["texto"], r["efectos"], r["ritmo"]["secciones"]
    curva = ""
    if s and max(s.values()) > 1.6 * max(0.05, min(s.values())):
        curva = {"inicio": ", más rápido al principio", "medio": ", más rápido en el medio",
                 "final": ", más rápido hacia el final"}.get(max(s, key=s.get), "")
    l1 = (f"🎬 Ritmo: {_dec(ri['por_segundo'] / ri['escala'], 2)} cortes por segundo (plano típico de "
          f"{_dec((ri['mediana'] or 0) * ri['escala'], 2)} s)" + (", cortado al beat" if ri["al_beat"] else "") + curva
          + f". Se parece a mi estilo {NOMBRE_BASE[pl['base']]}" + (f", ánimo {r['animo']}" if r["animo"] else "") + ".")
    if tx["que"] == "nada":
        l2 = "🔤 Sin texto"
    else:
        que = {"letra": "la letra de la canción", "frases": "frases", "titulos": "títulos cortos",
               "dialogo": "subtítulos de lo que dicen"}[tx["que"]]
        donde = {"arriba": "arriba", "centro": "en el centro", "abajo": "abajo"}[tx["posicion"]]
        l2 = (f"🔤 Texto: {que}, tamaño {tx['tamano']}, {donde}, en {' y '.join(tx['colores'][:2])}"
              + (", por detrás de la persona" if tx["detras"] else "") + f" (en el {round(tx['fraccion'] * 100)} % del video)")
    c = r["color"]
    if c:
        l2 += (f". Color {'apagado' if c['saturacion'] < 60 else 'vivo' if c['saturacion'] > 110 else 'natural'}"
               f"{' y cálido' if c['calido'] > 10 else ' y frío' if c['calido'] < -10 else ''}")
    lista = [n for n, k in (("zooms de golpe", "zoom"), ("sacudidas", "sacudida"), ("destellos", "destello"),
                            ("glitch", "glitch"), ("cámara lenta", "rampas"), ("pantalla en paneles", "paneles"),
                            ("blanco y negro", "bn"), ("motion graphics", "graficos")) if ef[k]]
    lista += [f"transición {t}" for t in ef["transiciones"]]
    fin = {"corte": "termina en seco", "fundido_negro": "termina en negro",
           "negro_con_texto": "termina en negro con una palabra", "texto": "termina con un texto"}[r["final"]["como"]]
    l3 = (f"✨ {', '.join(lista[:5]).capitalize() if lista else 'Sin efectos'}; "
          + ("con efectos de sonido" if r["sonidos"]["por10"] >= 0.5 else "sin efectos de sonido") + f"; {fin}.")
    return "\n".join([l1, l2 + ".", l3])


def para_prompt(pl, dur):
    """Lo que la IA del plan tiene que saber del ejemplo (los cortes, efectos y color los pone el código)."""
    r = pl["ejemplo"]
    tx = r["texto"]
    n = max(1, min(14, round(tx["por10"] * dur / 10)))
    if tx["que"] in ("frases", "titulos"):
        que = (f"Escribe {n} textos ({'frases cortas de 2 a 6 palabras' if tx['que'] == 'frases' else 'de 1 a 3 palabras'}) "
               "repartidos por TODO el edit, sobre lo que pasa en ESTE video y en español.")
    else:
        que = "No pongas textos: \"textos\": []."
    fin = "Da «final.palabra»: 1 o 2 palabras que cierren ESTE video." if r["final"]["como"] in ("negro_con_texto", "texto") \
        else "\"final\": null."
    return (f"\n\nEL USUARIO QUIERE EL EDIT COMO UN VIDEO DE EJEMPLO. El código ya copia su ritmo, efectos, color y "
            f"sonidos. Tú elige los momentos de SU video y los textos. El edit dura {dur:.0f} s en total. "
            f"Ánimo: {r['animo'] or 'como el video'}.\n{que} {fin}\nNo pongas efectos, transiciones, ráfaga ni golpes. "
            "Nunca escribas @usuarios, marcas ni logos, ni digas que es un ejemplo.")


# ----------------------------------------------------------------------------------------- comparar
TOL_CORTES, TOL_PLANO = 0.25, 0.4


def comparar(pl, edit, medido):
    """Filas {"que", "ejemplo", "tuyo", "ok"}. medido = medir() del preview; edit = lo que hay en el proyecto."""
    from tools import luts
    r = pl["ejemplo"]
    ri = r["ritmo"]
    filas = []

    def fila(que, a, b, ok):
        filas.append({"que": que, "ejemplo": a, "tuyo": b, "ok": bool(ok)})
    if edit.get("cortes_del_ejemplo"):
        obj, cps = ri["por_segundo"] / ri["escala"], edit.get("cortes", medido["cortes"]["por_segundo"])
        fila("cortes por segundo", round(obj, 2), cps, abs(cps - obj) <= max(0.12, obj * TOL_CORTES))
        med, om = edit.get("plano") or medido["tomas"]["mediana"] or 0, (ri["mediana"] or 0) * ri["escala"]
        fila("plano típico (s)", round(om, 2), round(med, 2), abs(med - om) <= max(0.15, om * TOL_PLANO))
    if r["color"]:
        m, o = medido["color"], r["color"]
        fila("saturación", o["saturacion"], m["saturacion"],
             abs(m["saturacion"] - o["saturacion"]) <= luts.TOLERANCIA["saturacion"] * max(1, o["saturacion"]))
        fila("calidez", o["calido"], m["calido"], abs(m["calido"] - o["calido"]) <= luts.TOLERANCIA["calido"])
    for que, k in (("destellos cada 10 s", "destello"), ("zooms cada 10 s", "zoom"), ("sacudidas cada 10 s", "sacudida")):
        if r["efectos"][k] or edit[k]:
            fila(que, r["efectos"][k], edit[k], abs(edit[k] - r["efectos"][k]) <= max(1.0, r["efectos"][k] * 0.35))
    fila("% del video con texto", round(100 * r["texto"]["fraccion"]), round(100 * edit["texto"]),
         abs(edit["texto"] - r["texto"]["fraccion"]) <= 0.2)
    if r["sonidos"]["por10"] or edit["sfx"]:
        fila("efectos de sonido cada 10 s", r["sonidos"]["por10"], edit["sfx"],
             abs(edit["sfx"] - r["sonidos"]["por10"]) <= max(1.5, r["sonidos"]["por10"] * 0.35))
    return filas


def lado_a_lado(pl, video, destino, n=6):
    """Cuadros del ejemplo (arriba) y de tu edit (abajo) en los mismos puntos -> ruta de la imagen, o None."""
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    o = next((x for x in pl["origen"].values() if x.get("ruta") and Path(x["ruta"]).is_file()), None)
    if o is None:
        return None

    def cuadros(ruta, recorte, tope):
        c = cv2.VideoCapture(str(ruta))
        dur = min(c.get(cv2.CAP_PROP_FRAME_COUNT) / (c.get(cv2.CAP_PROP_FPS) or 30), tope)
        out = []
        for i in range(n):
            c.set(cv2.CAP_PROP_POS_MSEC, 1000 * dur * (i + 0.5) / n)
            ok, f = c.read()
            if not ok:
                continue
            if recorte:
                x, y, w, h = recorte
                f = f[y:y + h, x:x + w]
            f = cv2.resize(f, (max(2, int(f.shape[1] * 300 / f.shape[0])), 300), interpolation=cv2.INTER_AREA)[..., ::-1]
            out.append(np.pad(f, ((0, 0), (0, 6), (0, 0)), constant_values=18))
        c.release()
        return np.hstack(out) if out else None
    a = cuadros(o["ruta"], o.get("recorte"), MAX_SEG)
    b = cuadros(video, None, 1e9)
    if a is None or b is None:
        return None
    im = Image.new("RGB", (max(a.shape[1], b.shape[1]), 2 * 334), (18, 18, 24))
    d = ImageDraw.Draw(im)
    try:
        fu = ImageFont.truetype("arialbd.ttf", 22)
    except OSError:
        fu = ImageFont.load_default()
    for k, (t, f) in enumerate((("EL EJEMPLO", a), ("TU EDIT", b))):
        d.text((8, k * 334 + 4), t, fill=(255, 230, 0) if k else (190, 190, 210), font=fu)
        im.paste(Image.fromarray(f), (0, k * 334 + 32))
    im.save(destino, quality=88)
    return str(destino)


# ----------------------------------------------------------------------------------------- guardar como estilo
def guardar(pl, nombre):
    """plantillas/<nombre>.json. Los 5 estilos de siempre no se pisan. -> (archivo, ya_existia)."""
    from tools.proyecto import _slug
    if not re.search(r"[a-z0-9]", _n(nombre)):
        raise ValueError("ese nombre no me sirve; dime otro con letras")
    slug = _slug(nombre)[:40]
    f = PLANTILLAS / f"{slug}.json"
    ya = f.is_file()
    if ya and not leer(slug).get("tuyo"):
        raise ValueError(f"«{nombre}» es uno de mis estilos de siempre; dime otro nombre")
    out = {k: v for k, v in pl.items() if k not in ("sin_ver", "parecido")}
    out.update(nombre=str(nombre).strip()[:60], tuyo=True)
    f.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return f, ya


def mis_estilos():
    """Los que guardaste -> {nombre: archivo}."""
    out = {}
    for f in sorted(PLANTILLAS.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d.get("tuyo") and d.get("ejemplo"):
            out[d["nombre"]] = f.stem
    return out


def estilo_pedido(texto):
    """«hazlo con mi estilo vlog tokio» -> (plantilla, None); si nombra uno que no existe -> (None, "nombre")."""
    x = _n(_LINK.sub(" ", str(texto or "")))
    m = re.search(r"\b(?:con|usa|usando|en|aplica|aplicale|ponle) (mi|el) estilo (?:que guarde )?(?:llamado |de )?(.+)$", x)
    if not m:
        return None, None
    for nombre, slug in sorted(mis_estilos().items(), key=lambda k: -len(k[0])):
        if re.match(rf"{re.escape(_n(nombre))}\b", m.group(2)):
            return leer(slug), None
    return None, (m.group(2) if m.group(1) == "mi" else None)
