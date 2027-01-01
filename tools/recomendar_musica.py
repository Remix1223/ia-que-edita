"""
CANCIONES ACTUALES PARA ESE VIDEO, por secciones y comprobadas en YouTube antes de mostrarlas.

    from tools import recomendar_musica as RM
    rec = RM.Recomendador(on_estado=print)
    rec.nuevo(mapa, estilo="amv")   # 1 petición a la IA con TODAS las secciones y los demás estilos
    rec.secciones()                 # [{"titulo": "Para tu video", "canciones": [3]}, phonk, reggaetón]
    rec.de("bachata")               # tocó «Bachata»: 3 de ese estilo (0 peticiones mientras alcancen)
    rec.otras()                     # «Otras»: las que sobraron, sin gastar otra petición mientras alcancen

- Lo que suena ahora sale de listas públicas de YouTube de este año (tendencias()); la IA elige de ahí o propone, y
  se comprueba la fecha: nada de hace más de ANIOS años, salvo que pidas clásicos.
- Aquí NO se descarga nada: solo se busca en YouTube. La canción se baja al darle «Usar esta».
- Nunca se muestra una canción que YouTube no encuentre (título Y artista tienen que coincidir; en mixes y remixes
  se enseña el título real del video de YouTube).
- No se recomiendan las de tus últimos edits (salvo que te gustaran) ni las que ya te enseñó hace poco.
- Sin IA disponible: las que más suenan en esas listas.
Lo que eliges se guarda en luna_preferencias.json (tools/preferencias.py).
"""
import datetime
import difflib
import json
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools import musica_youtube as MY
from tools import preferencias as PF

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_TENDENCIAS = RAIZ / "edicion_cache" / "tendencias"
ANIOS = 3                                   # «actual» = de los últimos 3 años
VIDEO = "video"                             # la sección «Para tu video»
# clave -> (título, cuántas se piden, búsqueda de listas de YouTube de este año)
SECCIONES = {VIDEO: ("Para tu video", 8, None),
             "phonk": ("Phonk", 6, "phonk {a} viral tiktok"),
             "reggaetón": ("Reggaetón", 6, "reggaeton {a} exitos"),
             "dembow": ("Dembow", 5, "dembow dominicano {a} exitos"),
             "funk": ("Funk brasileño", 5, "funk brasileiro {a} tiktok viral"),
             "bachata": ("Bachata", 5, "bachata {a} exitos nuevas"),
             "trap": ("Trap", 5, "trap latino {a} exitos"),
             "electrónica": ("Electrónica", 5, "edm {a} viral hits")}
INICIALES = (VIDEO, "phonk", "reggaetón")
OTROS = ("dembow", "funk", "bachata", "trap", "electrónica")
# lo que se usa en cada tipo de edit
POR_ESTILO = {"amv": "anime edit songs {a}", "cinematico": "sad emotional edit songs {a}", "mezcla": "emotional epic edit songs {a}",
              "viaje": "travel reels songs {a}", "vlog": "aesthetic vlog songs {a}", "motion": "chill background music reels {a}",
              "tendencia": "glow up edit songs phonk funk {a}"}
RESERVA = {"amv": "phonk", "mezcla": "phonk", "tendencia": "phonk"}          # si faltan para «Para tu video», de dónde se completa
TIPO_EDIT = {"amv": "AMV (cortes rápidos al beat, energía)", "cinematico": "cinemático (planos largos, emoción)",
             "mezcla": "mezcla de cinemático y AMV", "viaje": "viaje cinematográfico", "vlog": "vlog con efectos de sonido",
             "motion": "YouTuber hablando, con motion graphics (la música va de fondo)",
             "tendencia": "trend de fotos de TikTok (glow up): phonk o funk brasileño con un drop muy marcado, donde cambia la foto"}

SISTEMA = """Eres supervisor musical de edits virales (AMV, Reels, TikTok, CapCut) para un público hispano. Te paso lo que se VE en
un video y listas de lo que suena AHORA en YouTube. Eliges las canciones que mejor le van a ESE video.
Responde SOLO JSON, con una lista por sección:
{"video": [...], "phonk": [...], ...}
Cada canción es un objeto, de una de estas dos formas:
- De las listas: {"id": "b3", "por": "la frase"}  (id = el código que sale delante de la canción; no copies su título).
- Tuya, si le va mejor: {"t": "título", "a": "artista", "g": "género", "y": año, "por": "la frase"}. Solo canciones REALES que estén en YouTube con ese
  título y ese artista. Si dudas de que exista, no la pongas.
REGLAS:
- "video" son las que MEJOR le van a este video, de cualquier lista (vale p. ej. "b4") o tuyas, las mejores primero. Decide por el
  tipo de edit, el ánimo, el ritmo de la acción y el personaje o tema. AMV de pelea o acción: SOLO phonk, montagem, funk agresivo,
  hardtekk o rap duro (nada de pop, house alegre ni openings). Triste o emotivo: algo lento y emotivo. Viaje o vlog: algo
  luminoso y con groove. Alguien hablando: algo suave que no tape la voz.
- Las demás secciones: solo canciones de ESE género, la que mejor le vaya primero.
- Pon en cada sección cuántas dice "cuantas". Ninguna repetida, ni dos seguidas del mismo artista.
- "por" (obligatorio): UNA frase en español, de 8 a 16 palabras, que nombre algo que SE VE en este video (un personaje, un golpe, un lugar,
  un momento) y diga qué hace la canción ahí. Prohibido lo genérico («tiene mucha energía», «ideal para edits»).
  Bien: «El bajo entra justo cuando Sendo le revienta la cara a Ippo». Cada frase con un momento distinto si se puede.
  Solo cosas que estén en "resumen" o "lo_que_se_ve": no inventes escenas (ni público, ni campanas, ni miradas).
  No inventes datos de la canción que no conozcas (no cites su letra).
- "no_repitas": ya las conoce, no las pongas. "le_gusta": sus gustos, si encajan."""
ACTUALES = """
- SOLO canciones actuales: publicadas de {desde} a hoy ({hoy}), de las que se usan en edits ahora. Nada de clásicos."""
CLASICAS = """
- El usuario pidió CLÁSICOS: canciones viejas y muy conocidas; aquí no importa el año y las listas son solo una ayuda."""


# ----------------------------------------------------------------------------- lo que suena ahora
_BASURA = re.compile(r"\b(playlist|mix|megamix|mixtape|compilation|top \d+|hour|hora|live|en vivo|tutorial|reaction|teaser|trailer|"
                     r"behind the scenes|amv|edit audios?|audios? para|vs|episode|opening|ending|parody|cover|prod by|karaoke|instrumental|deleted|private)\b")
_ADORNO = re.compile(r"\s*[\(\[][^\)\]]*\b(official|oficial|video|audio|lyrics?|letra|visuali[sz]er|music|clip|mv|hd|4k|prod)\b[^\)\]]*[\)\]]"
                     r"|\s*[|/]\s*(official|video|audio|lyrics?|letra|visuali[sz]er).*$", re.I)


def _limpia(t):
    t = unicodedata.normalize("NFKC", str(t or ""))                 # «𝙁𝙐𝙉𝙆» -> «FUNK»
    t = re.sub(r"\s*#\S+", "", _ADORNO.sub("", t))
    partes = [p for p in re.split(r"\s+[|]\s+", t) if p.strip()]
    t = partes[0] if partes and len(partes[0]) >= 4 else t
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s()\[\]&'’+,.:|/\-–$!¿?¡]", " ", t)).strip(" |-–,")


def _partir(titulo, canal, canales=()):
    """«Karol G - Provenza (Official Video)» -> ("Provenza", "Karol G"); sin guion, el artista es el canal."""
    t = _limpia(titulo)
    m = re.match(r"^(.{2,60}?)\s+[-–—|]\s+(.{2,})$", t)
    if m:
        a, b = m.group(1).strip(), m.group(2).strip(" \"'")
        gente = re.compile(r"\b(dj|mc)\b|,", re.I)          # «Posso até… - DJ Japa NK, MC Jacaré»: aquí va al revés
        c = MY._n(re.sub(r"\s*(- Topic|VEVO)$", "", str(canal or ""), flags=re.I)).strip()
        del_canal = [w for w in c.split() if len(w) >= 5]
        if any(w in MY._n(b).split() and w not in MY._n(a).split() for w in del_canal) or len(gente.findall(b)) > len(gente.findall(a)) + 1 \
                or MY._n(b).strip() in canales and MY._n(a).strip() not in canales:
            a, b = b, a
        return b, a
    return t, re.sub(r"\s*(- Topic|VEVO)$", "", _limpia(canal) or str(canal or ""), flags=re.I).strip()


def tendencias(clave, consulta, dias=7):
    """Canciones de las listas públicas de YouTube de este año -> [{"id", "titulo", "artista", "dur", "vistas", …}].
    Solo títulos (no se descarga nada) y se guardan una semana. [] si YouTube no responde."""
    f = CARPETA_TENDENCIAS / f"{re.sub(r'[^a-z0-9]+', '_', MY._n(clave))}.json"
    viejas = []
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        viejas = d["canciones"]
        if d.get("consulta") == consulta and time.time() - d["cuando"] < dias * 86400:
            return viejas
    except (OSError, ValueError, KeyError):
        pass
    try:
        crudas = MY.canciones_de_listas(consulta)
    except RuntimeError:
        return viejas
    canales = {MY._n(re.sub(r"\s*(- Topic|VEVO)$", "", r["canal"], flags=re.I)).strip() for r in crudas}
    out, vistos = [], set()
    for r in crudas:
        n = MY._n(r["titulo"])
        if not r.get("dur") or not 60 <= r["dur"] <= 420 or _BASURA.search(n) or (r.get("vistas") or 0) < 100_000:
            continue
        titulo, artista = _partir(r["titulo"], r["canal"], canales)
        clave_c = MY._n(_titulo(titulo)).strip()
        if not clave_c or not artista or clave_c in vistos or len(titulo) > 70:
            continue
        vistos.add(clave_c)
        out.append({"id": r["id"], "titulo": titulo, "artista": artista, "dur": r["dur"], "canal": r["canal"],
                    "url": r["url"], "titulo_youtube": r["titulo"], "vistas": r["vistas"]})
    if not out:
        return viejas
    CARPETA_TENDENCIAS.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"cuando": time.time(), "consulta": consulta, "canciones": out[:60]}, ensure_ascii=False),
                 encoding="utf-8")
    return out[:60]


# ----------------------------------------------------------------------------- lo que se sabe del video
def datos_video(mapa, estilo=None):
    """Lo que la IA necesita para elegir: tipo de edit, ánimo, ritmo medido, diálogo y lo que se ve en cada momento."""
    dur = float(mapa.get("duracion") or 0)
    moms = sorted(mapa.get("momentos") or [], key=lambda m: -(m.get("intensidad") or 0))
    d = {k: mapa.get(k) for k in ("titulo", "tipo", "juego", "ambiente", "resumen", "idioma")
         if mapa.get(k) not in (None, "", "ninguno")}
    if estilo:
        d["tipo_de_edit"] = TIPO_EDIT.get(estilo, estilo)
    d["duracion_s"] = round(dur)
    escenas = len(mapa.get("cambios_de_escena") or [])
    if dur > 0 and escenas:                         # la lista se corta en 80: se mide hasta el último que hay
        hasta = dur if escenas < 80 else max(1.0, float(mapa["cambios_de_escena"][-1]))
        pm = 60 * escenas / hasta
        d["ritmo"] = f"{'rápido' if pm > 25 else 'medio' if pm > 10 else 'lento'} ({pm:.0f} cambios de plano por minuto)"
    if moms:
        d["intensidad_media"] = round(sum(float(m.get("intensidad") or 0) for m in moms) / len(moms), 1)
        d["lo_que_se_ve"] = [f"{MY.mmss(m.get('inicio'))} {m['que_pasa']}" + (f" ({m['emocion']})" if m.get("emocion") else "")
                             for m in moms[:9] if m.get("que_pasa")]
    frases = mapa.get("frases") or []
    habla = sum(max(0.0, float(f["fin"]) - float(f["inicio"])) for f in frases)
    d["dialogo"] = ("no hay" if not frases else
                    f"{'mucho' if dur and habla / dur > 0.35 else 'algo'} ({len(frases)} frases)")
    return d


def visto(mapa):
    """¿Gemini llegó a mirar este video? (si no, solo se sabe el audio y los cortes)"""
    return bool(mapa.get("momentos") or mapa.get("resumen"))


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
    m = re.match(r"^(?:luna |mejor |prefiero |quiero |dame |ponle |pon |usa |con |que sea |otra |otro |recomiendame |estilo |"
                 r"una? |algo (?:de )?|musica (?:de )?|canciones (?:de )?|mas )*"
                 r"(latino|latina|[a-z ]{3,20}?)(?: (?:mix|remix|slowed|brasileno|porfa|por favor))*$", re.sub(r"\s+", " ", MY._n(texto)).strip())
    if not m:
        return None
    g = m.group(1).strip()
    if g in ("latino", "latina"):
        return "latino"
    if g in ("clasicos", "clasicas", "clasico", "viejitas", "viejas", "antiguas"):
        return "clásicos"
    claros = ("bachata", "funk", "phonk", "funk phonk", "montagem", "reggaeton", "regueton", "dembow", "cumbia", "salsa", "merengue", "lofi",
              "lo fi", "trap", "trap latino", "rock", "indie", "corridos", "balada", "electronica", "orquestal", "epica", "rap", "hip hop",
              "drill", "pop", "house", "techno", "metal")
    otros = {"hardstyle": "hardstyle", "jersey club": "jersey club", "k pop": "k-pop", "kpop": "k-pop", "j pop": "j-pop", "jpop": "j-pop",
             "afrobeat": "afrobeat", "afrobeats": "afrobeat", "corridos tumbados": "corridos tumbados", "hardtekk": "hardtekk",
             "breakcore": "breakcore", "rnb": "r&b", "r b": "r&b", "jazz": "jazz", "flamenco": "flamenco"}
    if g in otros:
        return otros[g]
    f = PF.familia(g) if g in claros else None
    return "trap" if f == "trap latino" else f


def pide_clasicos(texto):
    """«ponle un clásico», «algo de los 80», «música vieja»."""
    return bool(re.search(r"\b(clasic[oa]s?|viejit[oa]s?|antigu[oa]s?|retro|(musica|canci\w+) viej\w+|de los (19)?[6-9]0|de los 2000|noventas?|ochentas?)\b",
                          MY._n(texto)))


def _rescatar(texto):
    """Flash-Lite a veces cierra mal una llave: se lee sección por sección lo que venga entero."""
    out = {}
    cabezas = list(re.finditer(r'"([^"]{3,14})"\s*:\s*(?=\[)', texto))
    for m, sig in zip(cabezas, cabezas[1:] + [None]):
        cs = []
        for t in re.finditer(r"\{[^{}]+\}", texto[m.end():sig.start() if sig else None]):
            try:
                cs.append(json.loads(t.group(0)))
            except ValueError:
                continue
        if cs:
            out[m.group(1)] = cs
    return out or None


class Recomendador:
    def __init__(self, on_estado=None, registro=None):
        self.on_estado, self.registro = on_estado, registro
        self.mapa, self.estilo = {}, None
        self.lotes = {}                           # clave de sección -> [canciones por comprobar]
        self.clasicos = False
        self.descartadas = []                     # [(canción, motivo)] para el log y las pruebas
        self.sin_ia = None                        # motivo si no se pudo preguntar a la IA
        self._ya = []                             # las que ya enseñó para este video

    def _estado(self, t):
        if self.on_estado:
            self.on_estado(t)

    # ---- pedirlas
    def nuevo(self, mapa, estilo=None, genero=None, clasicos=False):
        """1 petición (como mucho) con todas las secciones juntas. genero = solo ese género (uno que no estaba)."""
        from tools import cerebro as CB
        if mapa is not self.mapa:
            self._ya = []
        self.mapa, self.estilo, self.sin_ia, self.clasicos = mapa or {}, estilo or self.estilo, None, clasicos
        claves = [genero] if genero else list(SECCIONES)
        listas = self._listas(claves)
        usadas, mostradas = _vetadas()
        pref = PF.musica()
        nombres = [f"{u['titulo']} {u.get('artista') or ''}".strip() for u in usadas + mostradas + self._ya]
        codigos, texto_listas = {}, {}
        for i, (clave, cs) in enumerate(listas.items()):
            letra = "abcdefghijkl"[i]
            libres = [c for c in cs if not any(es_la_misma(c, u) for u in usadas + mostradas + self._ya)][:14]
            for k, c in enumerate(libres, 1):
                codigos[f"{letra}{k}"] = dict(c, genero=clave)
            texto_listas["edits de este tipo" if clave == VIDEO else clave] = [
                f"{letra}{k} {c['titulo'][:48]} — {c['artista'][:28]}" for k, c in enumerate(libres, 1)]
        pedido = {"video": datos_video(self.mapa, self.estilo),
                  "cuantas": {c: SECCIONES[c][1] if c in SECCIONES else 6 for c in claves},
                  "suena_ahora": texto_listas, "no_repitas": list(dict.fromkeys(nombres))[-45:]}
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
        hoy = datetime.date.today()
        reglas = CLASICAS if clasicos else ACTUALES.format(desde=hoy.year - ANIOS, hoy=hoy.isoformat())
        self._estado("Luna está pensando qué música le va a tu video…")
        d = {}
        try:
            d, _quien = CB.pedir_json(SISTEMA + reglas, json.dumps(pedido, ensure_ascii=False), 5000, None, self.on_estado,
                                      self.registro, una_respuesta=True, prisa=25, rescatar=_rescatar)
        except CB.SinCuota as e:
            self.sin_ia = str(e)
        vistas = []
        for clave in claves:
            leidas = self._leer(d, clave, codigos)
            if not leidas and not self.sin_ia:
                self.sin_ia = f"la IA no dio canciones de {clave}"
            # detrás de las de la IA, las que más suenan de esa lista: por si alguna no pasa la comprobación
            de = RESERVA.get(self.estilo, VIDEO) if clave == VIDEO else clave
            resto = [dict(c, genero=c["genero"] if c["genero"] != VIDEO else "", por_que="") for c in codigos.values()
                     if c["genero"] == (de if de in listas else clave)]
            if clave == VIDEO:
                resto = resto[::-1]                          # (las primeras son para la sección de ese género)
            lote = []
            for c in leidas + resto:
                if not any(es_la_misma(c, u) for u in vistas + lote):
                    lote.append(c)
            self.lotes[clave] = lote
            vistas += leidas
        return self

    def _listas(self, claves):
        """Lo que suena ahora, por sección (a la vez, y guardado una semana)."""
        a = "clasicos" if self.clasicos else datetime.date.today().year
        consultas = {}
        for c in claves:
            q = POR_ESTILO.get(self.estilo, "viral edit songs {a}") if c == VIDEO else \
                SECCIONES[c][2] if c in SECCIONES else c + " {a} viral hits"
            consultas[c] = q.format(a=a)
        self._estado("Mirando qué suena ahora en YouTube…")
        with ThreadPoolExecutor(3) as ex:
            rs = list(ex.map(lambda c: tendencias(consultas[c], consultas[c]), consultas))
        return dict(zip(consultas, rs))

    @staticmethod
    def _leer(d, clave, codigos):
        """Una sección de la respuesta -> canciones limpias."""
        lista = d.get(clave) or next((v for k, v in d.items() if (PF.familia(k) or k) == clave), None)
        out = []
        for x in lista if isinstance(lista, list) else []:
            if not isinstance(x, dict):
                continue
            c = codigos.get(str(x.get("id") or "").strip().split(" ")[0].lower())
            if c is not None:
                c = dict(c, genero="" if c["genero"] == VIDEO else c["genero"])
            elif x.get("t") and (x.get("a") or MY.es_variante(x["t"])):
                c = {"titulo": str(x["t"]).strip()[:80], "artista": str(x.get("a") or "").strip()[:60],
                     "genero": str(x.get("g") or "").strip().lower()[:30],
                     "anio": int(x["y"]) if re.fullmatch(r"(19|20)\d\d", str(x.get("y"))) else None}
            else:
                continue
            por = str(x.get("por") or "").strip()[:170]
            if len(por.split()) < 5 or MY._n(por).startswith(MY._n(c["titulo"])[:20]):
                por = ""                                         # copió el título: no es un motivo
            out.append(dict(c, por_que=por))
        return out

    # ---- comprobarlas
    def _buena(self, c, usadas, mostradas):
        """-> la canción comprobada (existe, es actual y no se repite) o None, anotando el motivo."""
        def no(motivo):
            self.descartadas.append((c, motivo))
        minimo = datetime.date.today().year - ANIOS
        if any(es_la_misma(c, u) for u in usadas):
            return no("ya la usaste hace poco")
        if any(es_la_misma(c, u) for u in mostradas):
            return no("ya te la enseñé hace poco")
        if not self.clasicos and c.get("anio") and c["anio"] < minimo:
            return no(f"es de {c['anio']}")
        v = c if c.get("id") else verificar(c)
        if v is None:
            return no("YouTube no la encuentra")
        if any(es_la_misma(v, u) for u in usadas) or any(v["id"] == u.get("id") for u in mostradas):
            return no("ya la usaste o te la enseñé hace poco")
        anio = min([x for x in (MY.anio_de(v["id"]), c.get("anio")) if x], default=None)
        if not self.clasicos and (anio is None or anio < minimo):
            return no(f"es de {anio}" if anio else "no pude comprobar de cuándo es")
        return dict(v, anio=anio)

    def _tres_de(self, clave, usadas, mostradas, n=3):
        out = []
        lote = self.lotes.get(clave) or []
        while lote and len(out) < n:
            c = lote.pop(0)
            if any(MY._n(_artista(c["artista"])) == MY._n(_artista(o["artista"])) for o in out):
                self.descartadas.append((c, "otra del mismo artista"))
                continue
            v = self._buena(c, usadas, mostradas)
            if v:
                out.append(self._con_motivo(v, clave))
        return out

    def _con_motivo(self, c, clave):
        nombre = SECCIONES[clave][0] if clave in SECCIONES else clave.capitalize()
        c = dict(c, grupo=nombre, genero=c.get("genero") or "")
        if not c["por_que"]:                          # vino de la lista de lo que suena, sin la IA
            moms = sorted(self.mapa.get("momentos") or [], key=lambda m: -(m.get("intensidad") or 0))
            que = (moms[len(self._ya) % min(3, len(moms))].get("que_pasa") or "").rstrip(".") if moms else ""
            c["por_que"] = f"Suena mucho ahora; la probaría en «{que[:90]}»." if que else "De lo que más suena ahora."
        return c

    def _secciones_de(self, claves):
        """-> [{"clave", "titulo", "canciones"}] comprobadas. RuntimeError si YouTube no responde."""
        usadas, mostradas = _vetadas()
        mostradas = mostradas + self._ya
        self._estado("Comprobando en YouTube que existan y sean actuales…")
        with ThreadPoolExecutor(3) as ex:
            rs = list(ex.map(lambda c: self._tres_de(c, usadas, mostradas), claves))
        out, vistas = [], []
        for clave, cs in zip(claves, rs):
            cs = [c for c in cs if not any(es_la_misma(c, u) for u in vistas)]
            vistas += cs
            if cs:
                out.append({"clave": clave, "titulo": SECCIONES[clave][0] if clave in SECCIONES else clave.capitalize(),
                            "canciones": cs})
        self._ya += vistas
        PF.musica_mostrada(vistas)
        return out

    def secciones(self):
        """Lo primero que se enseña: para tu video, phonk y reggaetón (3 de cada una)."""
        return self._secciones_de(INICIALES)

    def de(self, genero):
        """3 de un estilo: las que ya se pidieron (0 peticiones); si no alcanzan o no estaba, 1 petición."""
        if genero == "latino":
            return self._secciones_de(("reggaetón", "bachata", "dembow"))
        if len(self.lotes.get(genero) or []) >= 3:
            r = self._secciones_de((genero,))
            if r and len(r[0]["canciones"]) == 3:
                return r
        if genero == "clásicos":
            return self.nuevo(self.mapa, clasicos=True).secciones()
        return self.nuevo(self.mapa, genero=genero)._secciones_de((genero,))

    def otras(self, claves=INICIALES):
        """«Otras»: 3 más de cada sección que se estaba viendo."""
        if any(len(self.lotes.get(k) or []) < 3 for k in claves):
            if len(claves) == 1 and claves[0] != VIDEO:
                self.nuevo(self.mapa, genero=claves[0])
            else:
                self.nuevo(self.mapa, clasicos=self.clasicos)
        return self._secciones_de(claves)
