"""
3 CANCIONES DISTINTAS PARA ESE VIDEO (tipo, ánimo, ritmo y diálogo), comprobadas en YouTube antes de mostrarlas.

    from tools import recomendar_musica as RM
    rec = RM.Recomendador(on_estado=print)
    rec.nuevo(mapa)                 # 1 petición a la IA: 3 grupos de géneros distintos + 3 grupos latinos
    rec.tres()                      # 3 canciones reales, una de cada grupo -> [{"id", "titulo", "artista", ...}]
    rec.tres(latino=True)           # «Algo latino»: bachata, funk, reggaetón… para ESE video (0 peticiones)
    rec.otras()                     # «Otras 3»: las que sobraron, sin gastar otra petición mientras alcancen
    RM.enlace_escuchar(cancion)     # link de YouTube que empieza cerca del estribillo

- Aquí NO se descarga nada: solo se busca en YouTube. La canción se baja al darle «Usar esta».
- Nunca se muestra una canción que YouTube no encuentre (título Y artista tienen que coincidir; en mixes y remixes
  se enseña el título real del video de YouTube).
- No se recomiendan las de tus últimos edits (salvo que te gustaran) ni las que ya te enseñó hace poco.
- Sin IA disponible: lista de respaldo variada por ánimo, también comprobada en YouTube.
Lo que eliges se guarda en luna_preferencias.json (tools/preferencias.py).
"""
import difflib
import json
import random
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools import musica_youtube as MY
from tools import preferencias as PF

RAIZ = Path(__file__).resolve().parent.parent

SISTEMA = """Eres supervisor musical de edits virales (AMV, Reels, TikTok) para un público hispano. Eliges canciones REALES
que existen en YouTube con ese título y ese artista. Si dudas de que una exista, no la pongas.
Responde SOLO JSON:
{"grupos": [{"grupo": "2 palabras como mucho", "canciones": [
  {"titulo": "...", "artista": "...", "genero": "...", "por_que": "una frase corta en español, sobre algo CONCRETO de este video"}]}],
 "latinas": [igual que grupos]}
"grupos": EXACTAMENTE 3, de géneros claramente distintos entre sí, los que mejor le vayan a ESTE video.
"latinas": EXACTAMENTE 3, de géneros latinos distintos entre sí, los que mejor le vayan a ESTE video.
Cada grupo: EXACTAMENTE 3 canciones, la mejor primero, de artistas distintos. Ninguna canción repetida.
Géneros que puedes usar: orquestal, rock, phonk, electrónica, synthpop, indie, pop, balada, cinemática, trap, lo-fi, meme;
latinos: bachata, bachata remix o mix, funk brasileño, funk phonk, montagem, reggaetón, dembow, cumbia, trap latino, salsa;
y versiones slowed o sped up de edits. Otros que encajen, también.
Guía (no la sigas siempre igual, varía):
- pelea, deporte o hype: phonk, funk brasileño, montagem, orquestal, rock, trap.
- romance o emotivo: bachata, balada, cinemática, slowed.
- vlog o viaje: indie, bachata suave, lo-fi, reggaetón suave, electrónica.
- humor: funk, dembow, meme, cumbia.
Reglas:
- Manda el ánimo del video; el ritmo de cortes ayuda a elegir el tempo.
- "generos_recientes" son los que ya le enseñaste: no repitas los mismos 3 en "grupos"; cambia al menos uno.
- "le_gusta" son sus gustos: si alguno encaja, que UNO de los "grupos" vaya por ahí. Solo uno: siempre variedad.
- funk brasileño, montagem y funk phonk cuentan como el MISMO género; reggaetón y dembow, no.
- "artista" es el nombre real del artista, nunca un género ni una palabra suelta. Mayúsculas y minúsculas normales.
- Si hay mucho diálogo que se entiende, prefiere canciones con poca voz.
- Conocidas, pero no las de siempre: evita «Time» de Hans Zimmer, «Experience» de Einaudi, «Metamorphosis» de
  Interworld, «Eye of the Tiger» y parecidas que se ponen en cualquier edit.
- Título en alfabeto latino, sin «feat.». Pon «(Slowed)», «Remix», «Funk» o «Mix» en el título SOLO si es esa
  versión, tal como se llama en YouTube. En un mix de varios artistas, "artista" puede ir vacío."""

# Sin IA: ánimo del video -> 3 grupos. Se baraja y se comprueba igual que lo demás.
_EPICA = ("épica", "rock / épico", [("Centuries", "Fall Out Boy"),
          ("Warriors", "Imagine Dragons"), ("Heart of Courage", "Two Steps From Hell"), ("Legends Never Die", "Against The Current"),
          ("The Phoenix", "Fall Out Boy"), ("Victory", "Two Steps From Hell")])
_RAPIDA = ("rápida", "phonk / electrónica", [("Murder In My Mind", "Kordhell"), ("Close Eyes", "DVRST"), ("Neon Blade", "MoonDeity"), ("Rave", "Dxrk"), ("Bangarang", "Skrillex")])
_EMOTIVA = ("emotiva", "cinemático", [("Outro", "M83"), ("Another Love", "Tom Odell"), ("Arrival of the Birds", "The Cinematic Orchestra"),
            ("Runaway", "AURORA")])
_SUAVE = ("tranquila", "indie / chill", [("Sunset Lover", "Petit Biscuit"),
          ("Riptide", "Vance Joy"), ("Intro", "The xx"), ("Coffee", "Beabadoobee"), ("A Moment Apart", "ODESZA")])
_ALEGRE = ("alegre", "pop / funk", [("Feel It Still", "Portugal. The Man"), ("Electric Feel", "MGMT"),
           ("Good Days", "SZA"), ("Sunflower", "Post Malone"), ("Tongue Tied", "Grouplove"), ("Adventure of a Lifetime", "Coldplay")])
_HUMOR = ("divertida", "humor", [("Sneaky Snitch", "Kevin MacLeod"), ("Danza Kuduro", "Don Omar"),
          ("Gangnam Style", "PSY"), ("Yakety Sax", "Boots Randolph"), ("Rasputin", "Boney M"), ("Monkeys Spinning Monkeys", "Kevin MacLeod")])
_OSCURA = ("oscura", "dark pop", [("Bury a Friend", "Billie Eilish"), ("Cradles", "Sub Urban"), ("Sail", "AWOLNATION"),
           ("Mount Everest", "Labrinth"), ("Sweet Dreams", "Eurythmics"), ("Gangsta's Paradise", "Coolio")])
_BACHATA = ("bachata", "bachata", [("Propuesta Indecente", "Romeo Santos"), ("Obsesión", "Aventura"), ("Imitadora", "Romeo Santos"),
            ("Darte un Beso", "Prince Royce"), ("La Bachata", "Manuel Turizo"), ("Eres Mía", "Romeo Santos")])
_FUNK = ("funk", "funk brasileño", [("IMITADORA FUNK (Slowed)", ""), ("Montagem Coral", "DJ Holanda"), ("Bum Bum Tam Tam", "MC Fioti"),
         ("Tubarão Te Amo", "DJ LK da Escócia"), ("Montagem Mysterious Game", "LXNGVX"), ("Baile de Favela", "MC João")])
_REGGAETON = ("reggaetón", "reggaetón", [("Gasolina", "Daddy Yankee"), ("Danza Kuduro", "Don Omar"), ("Safaera", "Bad Bunny"),
              ("Yo Perreo Sola", "Bad Bunny"), ("Ginza", "J Balvin"), ("Moscow Mule", "Bad Bunny")])
_DEMBOW = ("dembow", "dembow", [("Gogo Dance", "El Alfa"), ("Singapur", "El Alfa"), ("Acuetate", "El Alfa"),
           ("Suave", "El Alfa"), ("Linda", "Tokischa")])
_CUMBIA = ("cumbia", "cumbia", [("Nunca Es Suficiente", "Los Ángeles Azules"), ("Amor a Primera Vista", "Los Ángeles Azules"),
           ("La Colegiala", "Rodolfo Aicardi"), ("17 Años", "Los Ángeles Azules"), ("Como la Flor", "Selena")])
LATINO = {"epico": (_FUNK, _REGGAETON, _BACHATA), "accion": (_FUNK, _DEMBOW, _REGGAETON),
          "triste": (_BACHATA, _CUMBIA, _REGGAETON), "calmado": (_BACHATA, _CUMBIA, _REGGAETON),
          "gracioso": (_DEMBOW, _CUMBIA, _FUNK), "misterio": (_FUNK, _BACHATA, _REGGAETON)}
POR_GENERO = {"bachata": _BACHATA, "funk": _FUNK, "reggaetón": _REGGAETON, "dembow": _DEMBOW, "cumbia": _CUMBIA,
              "phonk": _RAPIDA, "rock": _EPICA, "lo-fi": _SUAVE, "indie": _SUAVE, "orquestal": _EMOTIVA, "pop": _ALEGRE}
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
_CANAL = re.compile(r"(vevo|topic|official|oficial|tv|music|musica|records|channel|canal)$")


def _parecido(a, b):
    return a == b or min(len(a), len(b)) > 4 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.88


def es_esa(titulo, artista, r):
    """¿Ese video de YouTube es de verdad ESA canción de ESE artista? No basta con que las palabras aparezcan sueltas
    («Fuego» de «Calle» no es «FUEGO | Latin Dance Hit», del canal «Calle Reggaeton»)."""
    limpio = lambda x: [w for w in _RELLENO.sub(" ", MY._n(x)).split() if w != "s"]          # noqa: E731
    t, a = limpio(titulo) or MY._n(titulo).split(), MY._n(artista).split()
    canal = "".join(MY._n(r["canal"]).split())
    while _CANAL.search(canal) and len(_CANAL.sub("", canal)) > 1:
        canal = _CANAL.sub("", canal)
    junto = "".join(a)
    lados = [MY._n(x).split() for x in re.split(r"\s+[-–—|~]+\s+|\|+|:\s|[\"“”()\[\]]", r["titulo"]) if MY._n(x).strip()]
    # el artista: es el canal, o es uno de los lados de «Artista - Canción»
    del_canal = _parecido(junto, canal) or len(a) > 1 and junto in canal
    if not (del_canal or any(_parecido(junto, "".join(la)) or len(a) > 1 and la[:len(a)] == a for la in lados)):
        return False
    # la canción: un lado empieza por su nombre (quitando el artista) y no sigue con otro título
    for la in lados:
        resto = la[len(a):] if la[:len(a)] == a and la != t else la
        resto = [w for w in _RELLENO.sub(" ", " ".join(resto)).split() if w != "s"] or resto
        if _parecido("".join(resto[:len(t)]), "".join(t)) and (len(resto) <= len(t) + 1 or resto[len(t)] in ("ft", "feat", "x", "con", "with")):
            return True
    return False


def verificar(c):
    """-> la canción con su video de YouTube, o None si no existe con ese título y ese artista. No descarga nada."""
    if MY.es_variante(c["titulo"]):
        return _verificar_variante(c)
    titulo, artista = _titulo(c["titulo"]), _artista(c["artista"])
    if not artista:
        return None
    rs = MY.buscar(f"{artista} {titulo} official audio")
    buenas = []
    for i, r in enumerate(rs):
        p, malo, _cob = MY.puntuar(r, f"{titulo} {artista}")
        if not malo and es_esa(titulo, artista, r):
            # palabras de más en el título = otra versión («… (Resurrection)»): gana la que solo dice la canción
            suyas = set(MY._tokens(f"{titulo} {artista} {c['artista']} {r['canal']}"))
            sobran = [w for w in MY._tokens(_RELLENO.sub(" ", MY._n(r["titulo"]))) if w not in suyas]
            buenas.append((p - 0.3 * i - 0.7 * len(sobran), r))
    if not buenas:
        return None
    r = max(buenas, key=lambda x: x[0])[1]
    c = dict(c, **{k: c[k].title() for k in ("titulo", "artista") if c[k].isupper() and len(c[k]) > 5})
    return dict(c, id=r["id"], url=r["url"], dur=r["dur"], canal=r["canal"], titulo_youtube=r["titulo"])


def _verificar_variante(c):
    """Mix, remix, funk, slowed…: los sube cualquiera, así que se enseña el título y el canal REALES de YouTube."""
    titulo, artista = str(c["titulo"]), _artista(c["artista"])
    tokens = [w for w in MY._tokens(titulo) if not _RELLENO.fullmatch(w)]
    propias = [w for w in tokens if not MY.VARIANTE.fullmatch(w) and w not in ("sped", "speed", "up") and not PF.familia(w)]
    versiones = [v for v in ("slowed", "sped up", "remix", "nightcore") if v in MY._n(titulo)]    # la que se promete
    buenas = []
    for i, r in enumerate(MY.buscar(f"{titulo} {artista}".strip(), 8)):
        if not all(v in MY._n(r["titulo"]) for v in versiones):
            continue
        p, malo, _cob = MY.puntuar(r, f"{titulo} {artista}", variante=True)
        if malo or MY._cubre(" ".join(propias or tokens), r["titulo"]) < 0.99 or MY._cubre(" ".join(tokens), r["titulo"]) < 0.6:
            continue
        p += 3 * MY._cubre(" ".join(tokens), r["titulo"])
        # «Gold (Remix)» de otro: sin el artista (ni en el título ni en el canal) solo vale si el nombre ya es claro
        con_artista = not artista or MY._cubre(artista, f"{r['titulo']} {r['canal']}") >= 0.99
        if not con_artista and len(tokens) < 2:
            continue
        buenas.append((p - 0.3 * i + (3 if artista and con_artista else 0), con_artista, r))
    if not buenas:
        return None
    _p, con_artista, r = max(buenas, key=lambda x: x[0])
    nombre = re.sub(r"\s+", " ", re.sub(r"[^\w\s()\[\]&'+,.:|/-]", " ", r["titulo"])).strip(" |-")
    if artista and con_artista:                      # «Hans Zimmer - Time (Slowed)» de Hans Zimmer: una vez basta
        nombre = re.sub(rf"^{re.escape(artista)}\s*[-–:|]\s*", "", nombre, flags=re.I)
    return dict(c, titulo=nombre[:80], artista=(c["artista"] if artista and con_artista else r["canal"]) or r["canal"],
                id=r["id"], url=r["url"], dur=r["dur"], canal=r["canal"], titulo_youtube=r["titulo"])


def genero_pedido(texto):
    """«ponle una bachata», «quiero algo de funk», «algo latino» -> "bachata" / "funk" / "latino", o None."""
    m = re.match(r"^(?:luna |mejor |prefiero |quiero |dame |ponle |pon |usa |con |que sea |otra |recomiendame |"
                 r"una? |algo (?:de )?|musica (?:de )?|canciones (?:de )?|mas )*"
                 r"(latino|latina|[a-z ]{3,20}?)(?: (?:mix|remix|slowed|brasileno|porfa|por favor))*$", re.sub(r"\s+", " ", MY._n(texto)).strip())
    if not m:
        return None
    g = m.group(1).strip()
    if g in ("latino", "latina"):
        return "latino"
    claros = ("bachata", "funk", "phonk", "funk phonk", "montagem", "reggaeton", "regueton", "dembow", "cumbia", "salsa", "merengue", "lofi",
              "lo fi", "trap", "trap latino", "rock", "indie", "corridos", "balada", "electronica", "orquestal", "epica")
    return PF.familia(g) if g in claros else None


def _rescatar(texto):
    """Flash-Lite a veces cierra mal una llave: se leen los grupos uno a uno, que casi siempre vienen enteros."""
    corte = texto.find('"latinas"')
    out = {"grupos": [], "latinas": []}
    for m in re.finditer(r'\{\s*"grupo"\s*:', texto):
        try:
            g, _fin = json.JSONDecoder().raw_decode(texto, m.start())
        except ValueError:
            continue
        out["latinas" if 0 <= corte < m.start() else "grupos"].append(g)
    return out if out["grupos"] or out["latinas"] else None


class Recomendador:
    def __init__(self, on_estado=None, registro=None):
        self.on_estado, self.registro = on_estado, registro
        self.mapa, self.grupos, self.latinas = {}, [], []     # grupos = [{"grupo", "canciones": [por comprobar]}]
        self.genero = None                        # pidió uno concreto («ponle una bachata»)
        self.descartadas = []                     # [(canción, motivo)] para el log y las pruebas
        self.sin_ia = None                        # motivo si se usó la lista de respaldo

    def _estado(self, t):
        if self.on_estado:
            self.on_estado(t)

    def nuevo(self, mapa, genero=None):
        """1 petición (como mucho): 9 canciones en 3 grupos distintos + 9 latinas. genero = todas de ese género."""
        from tools import cerebro as CB
        self.mapa, self.sin_ia, self.genero = mapa or {}, None, genero
        usadas, mostradas = _vetadas()
        pref = PF.musica()
        nombres = [f"{u['titulo']} {u.get('artista') or ''}".strip() for u in usadas + mostradas]
        pedido = {"video": datos_video(self.mapa), "no_repitas": list(dict.fromkeys(nombres))[-45:]}
        recientes = [PF.familia(x.get("genero")) or x.get("genero") for x in pref["mostradas"][-6:]]
        if recientes:
            pedido["generos_recientes"] = list(dict.fromkeys(r for r in recientes if r))
        gusta = {}
        if pref["generos"]:
            gusta["generos_que_mas_elige"] = sorted(pref["generos"], key=lambda g: -pref["generos"][g])[:4]
        gustaron = [f"{u['titulo']} {u.get('artista') or ''}".strip() for u in pref["usadas"] if u.get("gusto", 0) > 0]
        if gustaron:
            gusta["canciones"] = gustaron[-6:]
        if pref["referencias"]:
            gusta["ejemplos"] = [f"{r['titulo']}: {r.get('nota') or ''}".strip(": ") for r in pref["referencias"][-3:]]
        if gusta:
            pedido["le_gusta"] = gusta
        if genero:
            pedido["pedido_del_usuario"] = (f"quiere {genero}: los 3 de \"grupos\" tienen que ser de ese género, con ánimos "
                                            "o subestilos distintos (original, remix, slowed…). \"latinas\" puede ir vacío")
        self._estado("Luna está pensando qué música le va a tu video…")
        try:
            d, _quien = CB.pedir_json(SISTEMA, json.dumps(pedido, ensure_ascii=False), 3600, None, self.on_estado,
                                      self.registro, una_respuesta=True, lista_en="grupos", prisa=30, rescatar=_rescatar)
            self.grupos = self._leer(d.get("grupos"), distintos=not genero)
            self.latinas = self._leer(d.get("latinas"))
        except CB.SinCuota as e:
            self.sin_ia, self.grupos, self.latinas = str(e), [], []
        if len(self.grupos) < 3:
            if not self.grupos:
                self.sin_ia = self.sin_ia or "la IA no dio canciones"
            self._completar(self.grupos, genero)
        if len(self.latinas) < 3:
            self._completar(self.latinas, "latino")
        return self

    @staticmethod
    def _leer(lista, distintos=True):
        """Lo que mandó la IA -> grupos limpios, sin dos del mismo género (si distintos)."""
        grupos, vistos = [], set()
        for g in lista if isinstance(lista, list) else []:
            if not isinstance(g, dict):
                continue
            nombre = str(g.get("grupo") or "").strip()[:24]
            canciones = [{"titulo": str(c["titulo"]).strip()[:80], "artista": str(c.get("artista") or "").strip()[:60],
                          "genero": str(c.get("genero") or nombre).strip().lower()[:30], "grupo": nombre,
                          "por_que": str(c.get("por_que") or "").strip()[:180]}
                         for c in g.get("canciones") or [] if isinstance(c, dict) and c.get("titulo")
                         and (c.get("artista") or MY.es_variante(c["titulo"]))]
            if not canciones:
                continue
            clave = PF.familia(canciones[0]["genero"]) or MY._n(nombre) if distintos else len(grupos)
            if clave not in vistos:
                vistos.add(clave)
                grupos.append({"grupo": nombre, "canciones": canciones})
        return grupos[:3]

    def _completar(self, grupos, genero=None):
        """Rellena hasta 3 grupos con la lista de respaldo, sin repetir género."""
        animo = str(self.mapa.get("ambiente") or "epico")
        moms = sorted(self.mapa.get("momentos") or [], key=lambda m: -(m.get("intensidad") or 0))
        que = f"«{moms[0]['que_pasa'][:90]}»" if moms and moms[0].get("que_pasa") else f"un video de ánimo {animo}"
        if genero and genero != "latino" and genero in POR_GENERO:
            nombre, gen, lista = POR_GENERO[genero]
            cs = random.sample(lista, len(lista))
            fuentes = [(nombre, gen, cs[k::3]) for k in range(3)]
        else:
            tabla = LATINO if genero == "latino" else RESPALDO
            fuentes = list(tabla.get(animo, tabla["epico"]))
            hay = {PF.familia(g["canciones"][0]["genero"]) for g in grupos}
            fuentes = [f for f in fuentes if PF.familia(f[1]) not in hay]
        for nombre, gen, lista in fuentes[:3 - len(grupos)]:
            cs = [{"titulo": t, "artista": a, "genero": gen, "grupo": nombre, "por_que": f"opción {nombre}, por si la prefieres así: le va a {que}"}
                  for t, a in lista]
            random.shuffle(cs)
            grupos.append({"grupo": nombre, "canciones": cs})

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
            if any(es_la_misma(v, u) for u in usadas) or any(v["id"] == u.get("id") for u in mostradas):
                self.descartadas.append((c, "ya la usaste o te la enseñé hace poco"))
                continue
            return v
        return None

    def tres(self, latino=False):
        """-> hasta 3 canciones reales, una por grupo. RuntimeError si YouTube no responde."""
        usadas, mostradas = _vetadas()
        self._estado("Comprobando en YouTube que las canciones existan…")
        with ThreadPoolExecutor(3) as ex:
            out = [c for c in ex.map(lambda g: self._siguiente(g, usadas, mostradas),
                                     self.latinas if latino else self.grupos) if c]
        unicas = []
        for c in out:
            if not any(es_la_misma(c, u) for u in unicas):
                unicas.append(c)
        PF.musica_mostrada(unicas)
        return unicas

    def otras(self, latino=False):
        """«Otras 3» / «Algo latino»: lo que ya se pidió (0 peticiones); si no alcanza, una tanda nueva (1)."""
        grupos = self.latinas if latino else self.grupos
        if len(grupos) == 3 and all(g["canciones"] for g in grupos):
            r = self.tres(latino)
            if len(r) == 3:
                return r
        return self.nuevo(self.mapa, None if latino else self.genero).tres(latino)


def enlace_escuchar(c):
    """▶️ Escuchar: el link de YouTube cerca del estribillo (no se descarga nada). -> {"url", "segundo", "que"}"""
    seg, que = MY.mejor_segundo(c["url"], c.get("dur"))
    return {"url": f"{c['url']}&t={seg}s", "segundo": seg, "que": que}
