"""
3 CANCIONES DISTINTAS PARA ESE VIDEO (tipo, ánimo, ritmo y diálogo), comprobadas en YouTube antes de mostrarlas.

    from tools import recomendar_musica as RM
    rec = RM.Recomendador(on_estado=print)
    rec.nuevo(mapa)                 # 1 petición a la IA: 3 grupos (géneros/ánimos distintos) con 3 canciones cada uno
    rec.tres()                      # 3 canciones reales, una de cada grupo -> [{"id", "titulo", "artista", ...}]
    rec.tres()                      # «Otras 3»: las que sobraron, sin gastar otra petición mientras alcancen
    RM.fragmento(cancion)           # mp3 de ~13 s con el estribillo o clímax (el tramo que usaría el edit)

- Nunca se muestra una canción que YouTube no encuentre (título Y artista tienen que coincidir).
- No se recomiendan las de tus últimos edits (salvo que te gustaran) ni las que ya te enseñó hace poco.
- Sin IA disponible: lista de respaldo variada por ánimo, también comprobada en YouTube.
Lo que eliges se guarda en luna_preferencias.json (tools/preferencias.py).
"""
import json
import random
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools import musica_youtube as MY
from tools import preferencias as PF

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_ESCUCHAR = RAIZ / "edicion_cache" / "escuchar"      # lo que solo se escuchó no ensucia musica/
SEG_FRAGMENTO = 13.0

SISTEMA = """Eres supervisor musical de edits virales (AMV, Reels, TikTok). Eliges canciones REALES y publicadas, que
existen en YouTube con ese título y ese artista exactos. Si dudas de que una exista, no la pongas.
Responde SOLO JSON:
{"grupos": [{"grupo": "épica|rápida|emotiva|... (2 palabras como mucho)", "canciones": [
  {"titulo": "...", "artista": "...", "genero": "phonk|rock|orquestal|synthpop|...",
   "por_que": "una frase corta en español, sobre algo CONCRETO de este video"}]}]}
Reglas:
- EXACTAMENTE 3 grupos con géneros y ánimos claramente distintos entre sí, los 3 posibles para ESTE video. Pelea o
  acción: p. ej. épica, rápida/phonk y emotiva. Viaje, humor, comida, charla…: otros tres que le vayan a ese tema.
- Manda el ánimo del video; el ritmo de cortes solo ayuda a elegir el tempo.
- EXACTAMENTE 3 canciones por grupo, la mejor primero. 9 artistas distintos.
- Si hay mucho diálogo, prefiere canciones con poca voz o instrumentales, para que se entienda lo que dicen.
- Conocidas, pero no las de siempre: evita «Time» de Hans Zimmer, «Experience» de Einaudi, «Metamorphosis» de
  Interworld, «Eye of the Tiger» y parecidas que se ponen en cualquier edit.
- Título y artista en alfabeto latino, sin «feat.», sin remixes, covers ni versiones slowed."""

# Sin IA: ánimo del video -> 3 grupos. Se baraja y se comprueba igual que lo demás.
_EPICA = ("épica", "rock / épico", [("Eye of the Tiger", "Survivor"), ("Centuries", "Fall Out Boy"),
          ("Warriors", "Imagine Dragons"), ("Heart of Courage", "Two Steps From Hell"), ("Legends Never Die", "Against The Current"),
          ("The Phoenix", "Fall Out Boy"), ("Victory", "Two Steps From Hell")])
_RAPIDA = ("rápida", "phonk / electrónica", [("Murder In My Mind", "Kordhell"), ("Metamorphosis", "Interworld"),
           ("Close Eyes", "DVRST"), ("Neon Blade", "MoonDeity"), ("Rave", "Dxrk"), ("Bangarang", "Skrillex")])
_EMOTIVA = ("emotiva", "cinemático", [("Time", "Hans Zimmer"), ("Experience", "Ludovico Einaudi"),
            ("Outro", "M83"), ("Another Love", "Tom Odell"), ("Arrival of the Birds", "The Cinematic Orchestra"),
            ("Runaway", "AURORA")])
_SUAVE = ("tranquila", "indie / chill", [("Sunset Lover", "Petit Biscuit"), ("Snowfall", "Oneheart"),
          ("Riptide", "Vance Joy"), ("Intro", "The xx"), ("Coffee", "Beabadoobee"), ("A Moment Apart", "ODESZA")])
_ALEGRE = ("alegre", "pop / funk", [("Feel It Still", "Portugal. The Man"), ("Electric Feel", "MGMT"),
           ("Good Days", "SZA"), ("Sunflower", "Post Malone"), ("Tongue Tied", "Grouplove"), ("Adventure of a Lifetime", "Coldplay")])
_HUMOR = ("divertida", "humor", [("Sneaky Snitch", "Kevin MacLeod"), ("Danza Kuduro", "Don Omar"),
          ("Gangnam Style", "PSY"), ("Yakety Sax", "Boots Randolph"), ("Rasputin", "Boney M"), ("Monkeys Spinning Monkeys", "Kevin MacLeod")])
_OSCURA = ("oscura", "dark pop", [("Bury a Friend", "Billie Eilish"), ("Cradles", "Sub Urban"), ("Sail", "AWOLNATION"),
           ("Mount Everest", "Labrinth"), ("Sweet Dreams", "Eurythmics"), ("Gangsta's Paradise", "Coolio")])
RESPALDO = {"epico": (_EPICA, _RAPIDA, _EMOTIVA), "accion": (_RAPIDA, _EPICA, _OSCURA),
            "triste": (_EMOTIVA, _SUAVE, _EPICA), "calmado": (_SUAVE, _ALEGRE, _EMOTIVA),
            "gracioso": (_HUMOR, _ALEGRE, _RAPIDA), "misterio": (_OSCURA, _EMOTIVA, _RAPIDA)}


# ----------------------------------------------------------------------------- lo que se sabe del video
def datos_video(mapa):
    """Lo que la IA necesita para elegir: tipo, ánimo, ritmo medido, diálogo y momentos."""
    dur = float(mapa.get("duracion") or 0)
    moms = sorted(mapa.get("momentos") or [], key=lambda m: -(m.get("intensidad") or 0))
    d = {k: mapa.get(k) for k in ("titulo", "tipo", "juego", "ambiente", "resumen", "idioma")
         if mapa.get(k) not in (None, "", "ninguno")}
    d["duracion_s"] = round(dur)
    escenas = len(mapa.get("cambios_de_escena") or [])
    if dur > 0 and escenas:                         # la lista se corta en 80: se mide hasta el último que hay
        hasta = dur if escenas < 80 else max(1.0, float(mapa["cambios_de_escena"][-1]))
        pm = 60 * escenas / hasta
        d["ritmo"] = f"{'rápido' if pm > 25 else 'medio' if pm > 10 else 'lento'} ({pm:.0f} cambios de plano por minuto)"
    if moms:
        d["intensidad_media"] = round(sum(float(m.get("intensidad") or 0) for m in moms) / len(moms), 1)
        d["momentos"] = [m.get("que_pasa") for m in moms[:7] if m.get("que_pasa")]
    frases = mapa.get("frases") or []
    habla = sum(max(0.0, float(f["fin"]) - float(f["inicio"])) for f in frases)
    d["dialogo"] = ("no hay" if not frases else
                    f"{'mucho' if dur and habla / dur > 0.35 else 'algo'} ({len(frases)} frases)")
    return d


# ----------------------------------------------------------------------------- ¿es la misma canción?
_RELLENO = re.compile(r"\b(official|audio|video|music|lyrics?|letra|remaster(ed)?|hd|hq|4k|mv|visualizer|sub|espanol|"
                      r"english|version|single|(19|20)\d\d)\b")


def _artista(a):
    return re.split(r"\s*(?:,|&| feat\.?| ft\.?| x | y | and )\s*", str(a or ""), flags=re.I)[0].strip()


def _titulo(t):
    return re.sub(r"\s*[\(\[].*?[\)\]]", "", str(t or "")).strip() or str(t or "")


def es_la_misma(c, usada):
    """usada = {"id", "titulo", "artista"}; el título puede ser el nombre de un archivo o de un video de YouTube."""
    if c.get("id") and c["id"] == usada.get("id"):
        return True
    t = MY._n(_titulo(c["titulo"])).split()
    texto = MY._n(f"{usada.get('titulo')} {usada.get('artista') or ''}")
    if not t or not re.search(rf"\b{re.escape(' '.join(t))}\b", re.sub(r"\s+", " ", texto)):
        return False
    if MY._cubre(_artista(c["artista"]), texto) >= 0.5:
        return True
    return re.sub(r"\s+", " ", _RELLENO.sub(" ", MY._n(usada.get("titulo")))).split() == t     # «Gold 2003 Remaster»


def usadas_en_proyectos(n=10):
    """La música de tus últimos proyectos (también los de antes de que se guardaran las elecciones)."""
    out = []
    archivos = sorted((RAIZ / "proyectos").glob("*/proyecto.json"), key=lambda f: -f.stat().st_mtime)[:n]
    for f in archivos:
        try:
            pista = json.loads(f.read_text(encoding="utf-8"))["pistas"]["musica"]
        except Exception:  # noqa: BLE001
            continue
        for m in pista:
            st = Path(str(m.get("ruta", ""))).stem
            v = re.search(rf"\[({MY.ID})\]$", st)
            out.append({"id": v.group(1) if v else None, "titulo": re.sub(r"\s*\[[^\]]*\]$", "", st).replace("_", " "),
                        "artista": ""})
    return out


def _vetadas():
    """-> (usadas hace poco sin contar las que gustaron, enseñadas hace poco)."""
    m = PF.musica()
    gustan = [u for u in m["usadas"] if u.get("gusto", 0) > 0]
    usadas = [u for u in m["usadas"][-10:] if u.get("gusto", 0) <= 0] + [u for u in usadas_en_proyectos()
              if not any(g.get("id") and g["id"] == u["id"] for g in gustan)]
    return usadas, [x for x in m["mostradas"] if not any(g.get("id") and g["id"] == x.get("id") for g in gustan)]


# ----------------------------------------------------------------------------- comprobar en YouTube
def verificar(c):
    """-> la canción con su video de YouTube, o None si no existe con ese título y ese artista."""
    titulo, artista = _titulo(c["titulo"]), _artista(c["artista"])
    rs = MY.buscar(f"{artista} {titulo} official audio")
    buenas = []
    for i, r in enumerate(rs):
        p, malo, _cob = MY.puntuar(r, f"{titulo} {artista}")
        donde = f"{r['titulo']} {r['canal']}"
        if not malo and MY._cubre(titulo, r["titulo"]) >= 0.99 and MY._cubre(artista, donde) >= 0.99:
            # palabras de más en el título = otra versión («… (Resurrection)»): gana la que solo dice la canción
            suyas = set(MY._tokens(f"{titulo} {artista} {c['artista']} {r['canal']}"))
            sobran = [w for w in MY._tokens(_RELLENO.sub(" ", MY._n(r["titulo"]))) if w not in suyas]
            buenas.append((p - 0.3 * i - 0.7 * len(sobran), r))
    if not buenas:
        return None
    r = max(buenas, key=lambda x: x[0])[1]
    if MY._cubre(titulo, r["canal"]) >= 0.99 > MY._cubre(artista, r["canal"]):      # la IA los dio al revés
        c = dict(c, titulo=c["artista"], artista=c["titulo"])
    return dict(c, id=r["id"], url=r["url"], dur=r["dur"], canal=r["canal"], titulo_youtube=r["titulo"])


class Recomendador:
    def __init__(self, on_estado=None, registro=None):
        self.on_estado, self.registro = on_estado, registro
        self.mapa, self.grupos = {}, []          # grupos = [{"grupo", "canciones": [por comprobar]}]
        self.descartadas = []                     # [(canción, motivo)] para el log y las pruebas
        self.sin_ia = None                        # motivo si se usó la lista de respaldo

    def _estado(self, t):
        if self.on_estado:
            self.on_estado(t)

    def nuevo(self, mapa):
        """1 petición (como mucho): 9 canciones en 3 grupos distintos."""
        from tools import cerebro as CB
        self.mapa, self.sin_ia = mapa or {}, None
        usadas, mostradas = _vetadas()
        pref = PF.musica()
        nombres = [f"{u['titulo']} {u.get('artista') or ''}".strip() for u in usadas + mostradas]
        pedido = {"video": datos_video(self.mapa), "no_repitas": list(dict.fromkeys(nombres))[-45:]}
        if pref["generos"]:
            pedido["generos_que_suele_elegir"] = pref["generos"]
            pedido["nota"] = "si uno de esos géneros encaja con el video, que uno de los 3 grupos vaya por ahí"
        gustaron = [f"{u['titulo']} {u.get('artista') or ''}".strip() for u in pref["usadas"] if u.get("gusto", 0) > 0]
        if gustaron:
            pedido["le_gustaron"] = gustaron[-6:]
        self._estado("Luna está pensando qué música le va a tu video…")
        try:
            d, _quien = CB.pedir_json(SISTEMA, json.dumps(pedido, ensure_ascii=False), 2500, None, self.on_estado,
                                      self.registro, una_respuesta=True, lista_en="grupos")
            self.grupos = self._leer(d)
        except CB.SinCuota as e:
            self.sin_ia, self.grupos = str(e), []
        if len(self.grupos) < 3:
            self.sin_ia = self.sin_ia or "la IA no dio 3 grupos distintos"
            self.grupos = self._respaldo()
        return self

    @staticmethod
    def _leer(d):
        grupos, vistos = [], set()
        for g in (d or {}).get("grupos") or []:
            if not isinstance(g, dict):
                continue
            nombre = str(g.get("grupo") or "").strip()[:24]
            canciones = [{"titulo": str(c["titulo"]).strip()[:80], "artista": str(c["artista"]).strip()[:60],
                          "genero": str(c.get("genero") or nombre).strip().lower()[:30], "grupo": nombre,
                          "por_que": str(c.get("por_que") or "").strip()[:180]}
                         for c in g.get("canciones") or [] if isinstance(c, dict) and c.get("titulo") and c.get("artista")]
            if canciones and MY._n(nombre) not in vistos:
                vistos.add(MY._n(nombre))
                grupos.append({"grupo": nombre, "canciones": canciones})
        return grupos[:3]

    def _respaldo(self):
        animo = str(self.mapa.get("ambiente") or "epico")
        moms = sorted(self.mapa.get("momentos") or [], key=lambda m: -(m.get("intensidad") or 0))
        que = f"«{moms[0]['que_pasa'][:90]}»" if moms and moms[0].get("que_pasa") else f"un video de ánimo {animo}"
        out = []
        for nombre, genero, lista in RESPALDO.get(animo, RESPALDO["epico"]):
            cs = [{"titulo": t, "artista": a, "genero": genero, "grupo": nombre,
                   "por_que": f"opción {nombre} para {que}"} for t, a in lista]
            random.shuffle(cs)
            out.append({"grupo": nombre, "canciones": cs})
        return out

    def _siguiente(self, grupo, usadas, mostradas):
        """La próxima canción de ese grupo que exista de verdad y no se repita, o None."""
        while grupo["canciones"]:
            c = grupo["canciones"].pop(0)
            if any(es_la_misma(c, u) for u in usadas):
                self.descartadas.append((c, "ya la usaste hace poco"))
                continue
            if any(es_la_misma(c, u) for u in mostradas):
                self.descartadas.append((c, "ya te la enseñé hace poco"))
                continue
            v = verificar(c)
            if v is None:
                self.descartadas.append((c, "YouTube no la encuentra"))
                continue
            if any(es_la_misma(v, u) for u in usadas):
                self.descartadas.append((c, "ya la usaste hace poco"))
                continue
            return v
        return None

    def tres(self):
        """-> hasta 3 canciones reales, una por grupo. RuntimeError si YouTube no responde."""
        usadas, mostradas = _vetadas()
        self._estado("Comprobando en YouTube que las canciones existan…")
        with ThreadPoolExecutor(3) as ex:
            out = [c for c in ex.map(lambda g: self._siguiente(g, usadas, mostradas), self.grupos) if c]
        unicas = []
        for c in out:
            if not any(es_la_misma(c, u) for u in unicas):
                unicas.append(c)
        PF.musica_mostrada(unicas)
        return unicas

    def otras(self):
        """«Otras 3»: primero las que sobraron (0 peticiones); si no alcanzan, se pide una tanda nueva (1)."""
        if len(self.grupos) == 3 and all(g["canciones"] for g in self.grupos):
            r = self.tres()
            if len(r) == 3:
                return r
        return self.nuevo(self.mapa).tres()


# ----------------------------------------------------------------------------- escuchar y usar
_CANDADOS = {}                       # por canción: si ya se está preparando en segundo plano, se espera a esa
_ANALISIS = threading.Lock()         # una sola canción a la vez en la memoria


def _candado(id_):
    return _CANDADOS.setdefault(id_, threading.Lock())


def preparar(canciones, vigente=lambda: True):
    """Baja y recorta en segundo plano las que se acaban de enseñar, para que ▶️ Escuchar sea inmediato."""
    def una(c):
        try:
            if vigente():
                fragmento(c, vigente=vigente)
        except Exception:  # noqa: BLE001  (si falla, el botón lo vuelve a intentar y dice el motivo)
            pass
    try:                                            # la caché de escuchar no crece sin fin: lo de las últimas ~12
        viejos = sorted(CARPETA_ESCUCHAR.glob("*.*"), key=lambda f: -f.stat().st_mtime)[36:]
        for f in viejos:
            f.unlink()
    except OSError:
        pass
    for c in canciones:
        threading.Thread(target=una, args=(c,), daemon=True).start()


def fragmento(c, on_estado=None, dur_edit=30.0, vigente=lambda: True):
    with _candado(c["id"]):
        return _fragmento(c, on_estado, dur_edit, vigente)


def _fragmento(c, on_estado, dur_edit, vigente):
    """-> {"ruta", "etiqueta", "desde"}: ~13 s con el clímax del tramo que usaría el edit."""
    from tools import cancion as CN
    destino = CARPETA_ESCUCHAR / f"{c['id']}_corte.mp3"
    ficha = destino.with_suffix(".json")
    if destino.is_file() and ficha.is_file():
        return json.loads(ficha.read_text(encoding="utf-8"))
    ruta = MY.bajar_audio(c["url"], on_estado, carpeta=CARPETA_ESCUCHAR, mp3=False, vigente=vigente)
    if on_estado:
        on_estado("Buscando el estribillo…")
    try:
        with _ANALISIS:
            if not vigente():                       # ya eligió: no competir con el edit
                return None
            t = CN.mejor_tramo(str(ruta), dur_edit)
    except Exception:  # noqa: BLE001  (sin ritmo claro: un trozo del medio)
        t = None
    total = float(c.get("dur") or 0)
    desde = max(0.0, t["climax"] - 4.0) if t else total * 0.35
    subprocess.run([CN.FFMPEG, "-v", "error", "-y", "-ss", f"{desde:.2f}", "-t", str(SEG_FRAGMENTO), "-i", str(ruta),
                    "-vn", "-af", f"afade=t=in:d=0.3,afade=t=out:st={SEG_FRAGMENTO - 1}:d=1", "-b:a", "160k",
                    str(destino)], check=True, capture_output=True, timeout=120)
    r = {"ruta": str(destino), "etiqueta": t["etiqueta"] if t else "un trozo del medio", "desde": round(desde, 1)}
    ficha.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    return r


def pasar_a_musica(url):
    """Si ya se bajó para escucharla, se mueve a musica/ (no se baja dos veces)."""
    candado = _candado(MY._id(url))
    if not candado.acquire(timeout=25):             # se está atascando en segundo plano: se baja aparte
        return
    try:
        f = MY.ya_bajada(url, CARPETA_ESCUCHAR)
        if f and not MY.ya_bajada(url):
            MY.CARPETA.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(MY.CARPETA / f.name))
    finally:
        candado.release()
