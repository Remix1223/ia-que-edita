"""
EXPLICATIVO CON MOTION GRAPHICS. Es una parte de AgenteEditor (tools/agente_editor.py).

Das un tema, un guion o un video tuyo hablando -> 1 petición a la IA: el guion corto y, para cada frase, UNA escena de la
biblioteca con sus textos y números (la IA nunca escribe animaciones) -> lo lees y lo apruebas -> música -> render.
Cada frase es un clip: la escena dibujada (tools/escenas.py) con su voz. Cambiar algo = 1 petición y solo se redibuja
lo que cambió. Todo queda en proyecto.d["explica"] = {"titulo", "color", "formato", "frases": [{"voz", "escena"}], "video"}.
"""
import asyncio
import hashlib
import json
import re
import subprocess
from pathlib import Path

from tools.flujo_fotos import _b, _n, fotos_de
from tools.proyecto import EXT_AUDIO, EXT_IMAGEN, EXT_VIDEO, ErrorEdicion

COLORES = {"rojo": "#ff3b30", "azul": "#2f6bff", "verde": "#12b76a", "naranja": "#ff6a13", "morado": "#8b46ff", "amarillo": "#ffcf00", "rosa": "#ff3d8b"}
MAX_FRASES = 18
NOMBRES = {"titulo": "título gigante", "numero": "número que sube", "buscador": "barra de búsqueda", "mapa": "mapa de puntos", "cuadricula": "cuadrícula",
           "clip": "texto sobre imagen", "frase": "frase animada", "cta": "llamada a la acción", "persona": "tú hablando"}
_TEMA = re.compile(r"\b(?:video|reel|tiktok|short)s?\s+(?:corto\s+)?(?:explicativo|explicando(?:me)?|que expl[ií](?:que|ca)|educativo|con motion graphics|de motion graphics)\b"
                   r"|\bexplicativo\b|\bexpl[ií]ca(?:me|r)? en (?:un )?video\b|\bmotion graphics\b", re.I)
_LIMPIA_TEMA = re.compile(r"^.*?\b(?:explicativo|explicando(?:me)?|que expl[ií](?:que|ca)|educativo|motion graphics|expl[ií]ca(?:me|r)? en (?:un )?video)\b\s*"
                          r"(?:(?:sobre|acerca de|de|del|con|para|en|horizontal|vertical|corto|el tema|este guion|el guion|guion|tema)\b\s*)*[:,.-]*\s*", re.I | re.S)

SISTEMA = """Eres guionista y director de videos explicativos cortos con motion graphics (Reels, TikTok), en español neutro y directo.
Devuelves SOLO JSON:
{"titulo": "...", "color": "rojo|azul|verde|naranja|morado|amarillo|rosa", "frases": [{"voz": "lo que dice el narrador", "escena": {"tipo": "...", ...}}]}
Por cada frase eliges UNA escena de esta biblioteca y rellenas sus campos (no hay otras y no puedes inventar campos):
- {"tipo": "titulo", "antes": "2-4 palabras chicas (opcional)", "texto": "1-3 palabras gigantes"}
- {"tipo": "numero", "antes": "opcional", "valor": 2.5, "prefijo": "$ o vacío", "sufijo": "%, millones, años… o vacío", "texto": "qué cuenta, 2-5 palabras", "baja": false}
  (valor es un número, sin comas; «2 millones» = valor 2 y sufijo «millones»; baja = true si el dato es una caída)
- {"tipo": "buscador", "consulta": "lo que alguien escribiría en un buscador, máximo 32 letras, con sus tildes", "texto": "remate corto opcional"}
- {"tipo": "mapa", "pais": "un país, «Latinoamérica», «Europa», «África», «Asia» o «mundo»", "texto": "2-5 palabras"}
- {"tipo": "cuadricula", "iconos": ["4 a 6 nombres de iconos de Lucide en inglés: brain, rocket, coins…"], "texto": "2-4 palabras"}  (para «muchas cosas»)
- {"tipo": "clip", "busca": "2-3 palabras EN INGLÉS de una foto de eso: «ocean waves»", "texto": "3-6 palabras", "clave": "una palabra de texto"}
- {"tipo": "frase", "clave": "la palabra más importante de voz"}  (la frase sale escrita, palabra a palabra)
- {"tipo": "cta", "texto": "2-5 palabras", "boton": "1-2 palabras: Sígueme, Comenta, Guárdalo", "despues": "opcional"}
Opcional en cualquiera: "fondo": "oscuro" (normal), "color" (todo del color del video: para 1 o 2 momentos fuertes) o "claro".
REGLAS DE LAS ESCENAS:
- La escena muestra lo que dice SU frase, no otra cosa. Nunca dos seguidas del mismo tipo; usa al menos 5 tipos distintos si hay 7 frases o más.
- Los textos no afirman nada que la frase no diga.
- «numero» solo si la frase dice ese número; «mapa» solo si nombra ese lugar. Nada de marcas ni logos."""
GUION_NUEVO = """
EL GUION: lo escribes tú. De 7 a 10 frases, cada una de 6 a 16 palabras (unos 35-45 s en total). La primera engancha con una pregunta o un dato que sorprende
(escena titulo o buscador); cada frase lleva a la siguiente; la última pide una acción (escena cta). Frases para decir en voz alta: con su puntuación (¿?, ¡!, puntos y comas) y sin paréntesis, emojis ni asteriscos.
DATOS: solo hechos de los que estés muy seguro. Si no estás seguro de una cifra, no la pongas: di lo mismo sin número. No inventes fuentes, fechas ni nombres."""
GUION_DADO = """
EL GUION YA ESTÁ ESCRITO por el usuario: úsalo TAL CUAL. Solo lo partes en frases de 4 a 18 palabras, en orden, sin cambiar, añadir ni quitar palabras
(no metas datos ni números que no estén). La última escena es cta solo si su última frase pide algo."""
GUION_VIDEO = """
EL GUION ES LO QUE YA DICE EL USUARIO EN SU VIDEO (frases numeradas). Devuelve UNA entrada por cada número, en orden, con "n" en vez de "voz":
{"n": 1, "escena": {...}}. Además tienes la escena {"tipo": "persona"}: se le ve hablando. Úsala en la primera o la segunda frase y en un tercio del total,
repartidas. En las demás, escenas que muestren lo que dice. No pongas datos que no diga."""
CAMBIO = """
AHORA CAMBIAS un video que ya existe. Te paso el actual y lo que pide el usuario. Devuelve el JSON completo con SOLO ese cambio: lo demás, idéntico."""


def pide(texto):
    return bool(_TEMA.search(texto or ""))


def tema_de(texto):
    """Lo que queda quitando «hazme un video explicativo sobre»."""
    t = (texto or "").strip()
    m = re.search(r"\bguion\s*:\s*(.+)$", t, re.I | re.S)
    if m:
        return m.group(1).strip()
    return _LIMPIA_TEMA.sub("", t, count=1).strip(" .:,-«»\"") if _TEMA.search(t) else t


def es_guion(t):
    return len(re.findall(r"\w+", t)) >= 28 and len(re.findall(r"[.!?\n]", t.strip())) >= 2


def _txt(v, tope):
    """Un texto corto de la IA, sin emojis ni símbolos raros, cortado por palabras."""
    t = re.sub(r"\s+", " ", re.sub(r"[^\w\s.,;:¿?¡!%$€+\-'«»/&]", "", str(v or ""))).strip()
    while len(t) > tope and " " in t:
        t = t.rsplit(" ", 1)[0]
    return t[:tope].strip(" ,;:")


def _numeros(t):
    return {re.sub(r"[.,]", "", x) for x in re.findall(r"\d+(?:[.,]\d+)*", str(t))}


def limpiar(escena, voz, con_persona=False):
    """Lo que devolvió la IA -> una escena válida (si algo no cuadra con la biblioteca o con la frase: «frase»)."""
    from tools import mapas, motion
    e = escena if isinstance(escena, dict) else {}
    t = str(e.get("tipo") or "")
    frase = {"tipo": "frase", "clave": _txt(e.get("clave"), 30)}
    out = None
    if t == "persona" and con_persona:
        return {"tipo": "persona"}
    if t == "titulo" and _txt(e.get("texto"), 26):
        out = {"tipo": t, "texto": _txt(e["texto"], 26), "antes": _txt(e.get("antes"), 30)}
    elif t == "numero":
        try:
            v = float(str(e.get("valor")).replace(",", "").strip("%$ "))
        except ValueError:
            v = None
        dicho = {_n(w) for w in re.findall(r"\w+", voz)}
        cifra = f"{v:g}" if v is not None else ""
        # el número de la pantalla tiene que ser el que se oye
        suena = v is not None and (re.sub(r"[.,]", "", cifra) in _numeros(voz) or f"{v:.0f}" in _numeros(voz) or any(
            (motion.NUMEROS | motion.DECENAS | {"uno": 1, "un": 1, "una": 1}).get(w) == v for w in dicho))
        if suena and v >= 0:
            out = {"tipo": t, "valor": v, "decimales": 0 if v == int(v) else min(2, len(cifra.split(".")[-1])), "prefijo": _txt(e.get("prefijo"), 2),
                   "sufijo": (lambda s: s if s in ("%", "") else " " + s)(_txt(e.get("sufijo"), 14)), "antes": _txt(e.get("antes"), 32), "texto": _txt(e.get("texto"), 44),
                   "baja": bool(e.get("baja"))}
    elif t == "buscador" and _txt(e.get("consulta"), 36):
        out = {"tipo": t, "consulta": _txt(e["consulta"], 36), "texto": _txt(e.get("texto"), 40)}
    elif t == "mapa":
        m = mapas.buscar(e.get("pais"))
        if m:
            out = {"tipo": t, "pais": m["nombre"], "texto": _txt(e.get("texto"), 44)}
    elif t == "cuadricula" and _txt(e.get("texto"), 32):
        ic = [x for x in (re.sub(r"[^a-z0-9-]", "", str(i).lower()) for i in e.get("iconos") or []) if x and motion.svg(x)]
        out = {"tipo": t, "iconos": (ic if len(ic) >= 2 else ["sparkles", "star", "zap", "rocket"])[:6], "texto": _txt(e["texto"], 32)}
    elif t == "clip" and _txt(e.get("texto"), 44):
        out = {"tipo": t, "busca": re.sub(r"[^a-z ]", "", str(e.get("busca") or "").lower())[:40].strip(), "texto": _txt(e["texto"], 44),
               "clave": _txt(e.get("clave"), 20) if _n(e.get("clave") or "-") in _n(e["texto"]).split() else ""}
        if e.get("archivo"):
            out["archivo"] = e["archivo"]
    elif t == "cta" and _txt(e.get("boton"), 16):
        out = {"tipo": t, "texto": _txt(e.get("texto"), 40), "boton": _txt(e["boton"], 16), "despues": _txt(e.get("despues"), 32), "fondo": "color"}
    out = out or frase
    if e.get("fondo") in ("oscuro", "color", "claro") and out["tipo"] not in ("cta", "clip", "cuadricula"):
        out["fondo"] = e["fondo"]
    return {k: v for k, v in out.items() if v not in ("", None)}


def _icono(e):
    return {"titulo": "🅰️", "numero": "🔢", "buscador": "🔎", "mapa": "🗺️", "cuadricula": "🔳", "clip": "🖼️", "frase": "💬", "cta": "👉", "persona": "🧑"}.get(e["tipo"], "▫️")


def _muestra(e):
    """Qué se verá, en pocas palabras (para leer el guion antes de hacerlo)."""
    if e["tipo"] == "numero":
        v = f"{e['valor']:,.{e.get('decimales', 0)}f}"
        return f"{e.get('prefijo', '')}{v}{e.get('sufijo', '')}"
    return {"mapa": e.get("pais"), "buscador": e.get("consulta"), "cta": e.get("boton")}.get(e["tipo"]) or e.get("texto") or ""


class FlujoExplicativo:
    def _espera_tema(self):
        """Lo próximo es el tema («¿por qué el cielo es azul?»): no es una pregunta para mí."""
        return (self._pendiente or {}).get("explica") is not None and self._pendiente["paso"] == "tema"

    # ------------------------------------------------------------------ conversación
    def _turno_explica(self, texto, nuevos):
        """-> (respuesta, pregunta) si el mensaje es de un video explicativo; None si no."""
        x = _n(texto)
        pend = self._pendiente if (self._pendiente or {}).get("explica") is not None else None
        if pend and not any(a.lower().endswith(EXT_VIDEO) for a in nuevos):
            return None if pend["paso"] == "musica" else self._paso_explica(texto, x, nuevos)
        if pide(texto):
            vids = [a for a in nuevos if a.lower().endswith(EXT_VIDEO)]
            if not vids and (self._pendiente or {}).get("videos") and not tema_de(texto):
                vids = list(self._pendiente["videos"])            # lo eligió como estilo para el video que ya mandó
            return self._empezar_explica(texto, x, vids, fotos_de(nuevos))
        if self.proyecto is not None and self.proyecto.d.get("explica") and not self._pendiente:
            return self._cambio_explica(texto, x) if not nuevos else self._imagen_explica(x, nuevos)
        return None

    def _empezar_explica(self, texto, x, vids, fotos):
        self.adjuntos = [a for a in self.adjuntos if not a.lower().endswith(EXT_AUDIO) or a in vids]
        self._rec, self._tres_ultimas, self._ab, self._espera_cambio = None, [], None, False
        self._pendiente = {"explica": {}, "videos": [], "pedido": texto, "propuesta": "motion", "estilo": "motion", "paso": "tema", "total": 40.0,
                           "sin_musica": bool(re.search(r"\bsin (musica|cancion)\b", x)), "fotos_tuyas": fotos,
                           "formato": "horizontal" if re.search(r"\bhorizontal|16:9|apaisad", x) else "vertical"}
        if vids:
            return self._guion(video=vids[0])
        tema = tema_de(texto)
        if len(_n(tema)) < 4:
            self._opciones = [_b("🎲 Propón tú", "Propón tú un tema curioso")]
            return "", "¿Sobre qué tema lo hago? Escríbelo (por ejemplo «por qué el cielo es azul»), pega tu guion o mándame un video tuyo hablando."
        return self._guion(tema)

    def _paso_explica(self, texto, x, nuevos):
        pend = self._pendiente
        if re.match(r"^\W*(cancela|cancelar|olvidalo|dejalo|ya no)\b", x):
            self._pendiente = None
            return "Vale, lo dejamos.", ""
        pend["fotos_tuyas"] = pend["fotos_tuyas"] + fotos_de(nuevos)
        if pend["paso"] == "tema":
            return self._guion("un tema curioso que elijas tú y sorprenda" if re.search(r"\b(propon|elige) tu\b", x) else tema_de(texto) or texto)
        if re.match(r"^\W*(si|dale|hazlo( asi)?|ok|okay|perfecto|me gusta|vale|va|listo|asi)\b", x) and len(x.split()) <= 5:
            return self._explica_musica()
        if re.match(r"^\W*(otro guion|escribe otro|otra version)\b", x) and pend.get("tema"):
            return self._guion(pend["tema"], otro=True)
        if re.match(r"^\W*cambia algo\W*$", x) or not x:
            return "", "Dime qué cambio, por ejemplo «en la 3 pon un mapa de México» o «la 5 que diga…»."
        pend["explica"] = self._pedir_cambio(pend["explica"], texto)
        return self._ensenar_guion("Cambiado.")

    # ------------------------------------------------------------------ guion: 1 petición
    def _guion(self, tema=None, video=None, otro=False):
        pend = self._pendiente
        frases_v = []
        if video:
            self._estado("Escuchando lo que dices…")
            from tools.agente_editor import _frases
            ws = self._palabras_habla(video)
            frases_v = _juntar(_frases(ws, 16))
            if len(frases_v) < 2:
                self._pendiente = None
                raise ErrorEdicion("no entendí lo que dices en ese video, y de ahí saco las escenas; prueba con uno donde se oiga tu voz")
            if len(frases_v) > 40:
                self._pendiente = None
                raise ErrorEdicion("ese video es largo para un explicativo; mándame uno de 2 minutos o menos")
            usuario = "FRASES DEL VIDEO:\n" + "\n".join(f"{i}. {f['texto']}" for i, f in enumerate(frases_v, 1))
            reglas = GUION_VIDEO
        else:
            pend["tema"] = tema
            dado = es_guion(tema)
            usuario = ("GUION DEL USUARIO:\n" if dado else "TEMA: ") + tema[:4000]
            if otro and pend["explica"].get("frases"):
                usuario += "\n\nYa le diste este y quiere OTRO distinto (otro enganche y otros datos):\n" + " ".join(f["voz"] for f in pend["explica"]["frases"])
            reglas = GUION_DADO if dado else GUION_NUEVO
        self._estado("Luna está escribiendo el guion y eligiendo las escenas…")
        d = self._ia(SISTEMA + reglas, usuario, 3500)
        pend["explica"] = self._leer_guion(d, frases_v)
        if video:
            pend["explica"]["video"] = video
        pend["explica"]["formato"] = pend["formato"]
        return self._ensenar_guion()

    def _leer_guion(self, d, frases_v=()):
        brutas = [f for f in d.get("frases") or [] if isinstance(f, dict)]
        frases = []
        if frases_v:
            por_n = {int(f["n"]): f.get("escena") for f in brutas if str(f.get("n", "")).isdigit()}
            for i, f in enumerate(frases_v, 1):
                frases.append({"voz": f["texto"], "t0": f["t0"], "t1": f["t1"], "escena": limpiar(por_n.get(i), f["texto"], True)})
        else:
            for f in brutas[:MAX_FRASES]:
                voz = re.sub(r"\s+", " ", re.sub(r"[*_#«»\"]", "", str(f.get("voz") or ""))).strip()
                if voz:
                    frases.append({"voz": voz[:220], "escena": limpiar(f.get("escena"), voz)})
        if len(frases) < 2:
            raise ErrorEdicion("la IA no me dio un guion completo; vuelve a pedírmelo")
        color = str(d.get("color") or "").lower()
        return {"titulo": _txt(d.get("titulo"), 60) or "Explicativo", "color": color if color in COLORES else "rojo", "frases": frases}

    def _ensenar_guion(self, antes=""):
        pend = self._pendiente
        ex = pend["explica"]
        pend["paso"] = "guion"
        lineas = [f"{i}. {_icono(f['escena'])} {f['voz']}" + (f"  → {_muestra(f['escena'])}" if f["escena"]["tipo"] != "frase" and _muestra(f["escena"]) else "")
                  for i, f in enumerate(ex["frases"], 1)]
        seg = sum(len(f["voz"]) for f in ex["frases"]) / 15 + 0.35 * len(ex["frases"]) if not ex.get("video") else ex["frases"][-1]["t1"]
        datos = [str(i) for i, f in enumerate(ex["frases"], 1) if re.search(r"\d", f["voz"]) or f["escena"]["tipo"] == "numero"]
        aviso = ""
        if datos and not ex.get("video") and not es_guion(pend.get("tema") or ""):
            aviso = f"\n\nOjo: los datos de la{'s' if len(datos) > 1 else ''} {', '.join(datos)} los escribió la IA. Compruébalos antes de publicar."
        self._opciones = [_b("✅ Hazlo así", "Sí, hazlo así"), _b("✏️ Cambia algo", "Cambia algo")] + ([] if ex.get("video") else [_b("🔁 Otro guion", "Otro guion")])
        return f"{antes} **{ex['titulo']}** (unos {seg:.0f} s)\n".strip() + "\n" + "\n".join(lineas) + aviso, "¿Lo hago así?"

    def _pedir_cambio(self, ex, pedido):
        """1 petición: el mismo video con un cambio."""
        v = bool(ex.get("video"))
        actual = {"titulo": ex["titulo"], "color": ex["color"],
                  "frases": [{**({"n": i, "dice": f["voz"]} if v else {"voz": f["voz"]}), "escena": f["escena"]} for i, f in enumerate(ex["frases"], 1)]}
        self._estado("Luna está cambiando el guion…")
        d = self._ia(SISTEMA + (GUION_VIDEO if v else "") + CAMBIO, f"ACTUAL:\n{json.dumps(actual, ensure_ascii=False)}\n\nPIDE: {pedido[:1500]}", 3500)
        nuevo = self._leer_guion(d, [{"texto": f["voz"], "t0": f["t0"], "t1": f["t1"]} for f in ex["frases"]] if v else ())
        viejas = {f["voz"]: f["escena"] for f in ex["frases"]}
        for f in nuevo["frases"]:                        # la foto ya elegida se queda si la escena es la misma
            a = viejas.get(f["voz"]) or {}
            if a.get("archivo") and a.get("busca") == f["escena"].get("busca"):
                f["escena"]["archivo"] = a["archivo"]
        return dict(ex, **nuevo)

    # ------------------------------------------------------------------ música
    def _explica_musica(self):
        pend = self._pendiente
        pend["paso"] = "musica"
        if pend["sin_musica"] or any(a.lower().endswith(EXT_AUDIO) for a in self.adjuntos):
            return self._explica_lista("", False)
        ex = pend["explica"]
        mapa = {"duracion": 40, "titulo": ex["titulo"], "tipo": "video explicativo con motion graphics y narrador",
                "resumen": " ".join(f["voz"] for f in ex["frases"])[:900], "frases": [{"inicio": 0, "fin": 36}]}
        return "", "El guion está listo. " + self._recomendar_tres(mapa)

    def _explica_lista(self, texto, sin_musica):
        pend = self._pendiente
        pend["sin_musica"] = pend["sin_musica"] or sin_musica
        if not (pend["sin_musica"] or any(a.lower().endswith(EXT_AUDIO) for a in self.adjuntos)):
            self._tres, self._opciones = list(self._tres_ultimas), self._botones_musica()
            return "", "¿Qué canción pongo de fondo: una de estas, otra que me digas, o sin música?"
        previo, self._pendiente, self._sin_musica = self.proyecto, None, pend["sin_musica"]
        cancion = None if pend["sin_musica"] else next(a for a in reversed(self.adjuntos) if a.lower().endswith(EXT_AUDIO))
        self.h_nuevo_proyecto(pend["explica"]["formato"], "explicativo_" + "_".join(_n(pend["explica"]["titulo"]).split()[:4]), "recorte")
        try:
            return self._armar_explica(pend["explica"], cancion, pend["fotos_tuyas"]), ""
        except Exception:
            self._pendiente, self.proyecto = pend, previo                # «dale» lo vuelve a intentar sin gastar otra petición
            pend["paso"] = "guion"
            raise

    # ------------------------------------------------------------------ cambios sobre el video hecho
    BOTONES_EXPLICA = [("✏️ Cambia una escena", "Cambia una escena"), ("🎨 Otro color", "Otro color"), ("🎵 Otra música", "Cambia la canción del edit"),
                       ("❤️ Me gusta", "Me gusta, haz el render final")]

    def _cambio_explica(self, texto, x):
        ex = self.proyecto.d["explica"]
        m = self.proyecto.pistas["musica"]
        cancion = m[0]["ruta"] if m else None
        if re.match(r"^\W*cambia (una|la) escena\W*$", x):
            lista = "\n".join(f"{i}. {_icono(f['escena'])} {f['voz']}" for i, f in enumerate(ex["frases"], 1))
            self._espera_cambio = True
            return lista, "¿Cuál cambio y cómo? Por ejemplo «en la 3 pon un mapa de México» o «la 5 que diga…»."
        if re.match(r"^\W*otro color\W*$", x):
            self._opciones = [_b(c.capitalize(), f"Color {c}") for c in COLORES if c != ex["color"]]
            return "", "¿Qué color?"
        c = re.match(r"^\W*(?:ponlo |hazlo )?(?:en |de )?color (\w+)\W*$", x)
        if c and c.group(1) in COLORES:
            return self._armar_explica(dict(ex, color=c.group(1)), cancion), ""
        espera, self._espera_cambio = getattr(self, "_espera_cambio", False), False
        if self._es_boton(x) or re.search(r"\b(musica|cancion|volumen|formato|velocidad)\b", x) and not espera:
            return None
        if espera or re.search(r"\b(la|en la|frase|escena|numero) (\d+|primera|segunda|tercera|ultima)\b|\b(escena|frase|guion|mapa|titulo|final)\b", x):
            return self._armar_explica(self._pedir_cambio(ex, texto), cancion), ""
        return None

    def _imagen_explica(self, x, nuevos):
        """Tu foto o clip en una escena: en la que digas («en la 3») o en la que se quedó sin imagen."""
        medios = [a for a in nuevos if a.lower().endswith(EXT_IMAGEN + EXT_VIDEO)]
        m = re.search(r"\b(?:en |de )?la (?:escena |frase )?(\d+)\b", x)
        solo = not x or x == "estos son mis archivos"
        if not medios or not (m or solo and len(medios) == 1 and medios[0].lower().endswith(EXT_IMAGEN)):
            return None
        ex = json.loads(json.dumps(self.proyecto.d["explica"]))
        fs = ex["frases"]
        k = int(m.group(1)) - 1 if m else next((i for i, f in enumerate(fs) if f["escena"]["tipo"] == "clip" and not f["escena"].get("archivo")), None)
        if k is None or not 0 <= k < len(fs):
            return "", f"¿En qué escena la pongo? Mándala otra vez y dime «en la 3» (hay {len(fs)})."
        s = fs[k]["escena"]
        if s["tipo"] != "clip":
            fs[k]["escena"] = s = {"tipo": "clip", "texto": _txt(s.get("texto") or fs[k]["voz"], 44), "clave": s.get("clave", "")}
        s["archivo"] = medios[0]
        mu = self.proyecto.pistas["musica"]
        return self._armar_explica(ex, mu[0]["ruta"] if mu else None), ""

    def _explica_otra_cancion(self, cancion=None, evitar=()):
        cancion = cancion or next((a for a in reversed(self.adjuntos) if a.lower().endswith(EXT_AUDIO)), None)
        return self._armar_explica(self.proyecto.d["explica"], cancion, evitar=evitar) if cancion else "No encontré la canción."

    # ------------------------------------------------------------------ el video
    def _armar_explica(self, ex, cancion, tuyas=(), evitar=()):
        from tools import apoyo, mapas
        from tools import escenas as ES
        from tools.agente_editor import _nombre_cancion
        p = self._p()
        W, H = p.tamano()
        fps, carpeta = p.d["fps"], p.carpeta / "escenas"
        carpeta.mkdir(parents=True, exist_ok=True)
        ex = json.loads(json.dumps(ex))
        voces = []
        for i, f in enumerate(ex["frases"]):                          # 1) la voz: manda en los tiempos
            self._estado(f"Grabando la voz… {i + 1} de {len(ex['frases'])}")
            if ex.get("video"):
                sig = ex["frases"][i + 1]["t0"] if i + 1 < len(ex["frases"]) else f["t1"] + 0.5
                a = max(0.0, f["t0"] - 0.08) if i else max(0.0, f["t0"] - 0.3)
                voces.append({"ruta": ex["video"], "desde": a, "dur": max(0.6, min(sig - 0.08, f["t1"] + 0.5) - a), "palabras": None})
            else:
                v = voz(f["voz"], carpeta)
                voces.append(dict(v, desde=0.0, dur=v["dur"] + (0.9 if i == len(ex["frases"]) - 1 else 0.22)))
        tuyas = list(tuyas)
        esc, sin_foto = [], []
        for i, (f, v) in enumerate(zip(ex["frases"], voces)):        # 2) las escenas, con sus imágenes y mapas
            s = dict(f["escena"])
            v["dur"] = round(round(v["dur"] * fps) / fps, 4)
            e = {**s, "dur": v["dur"], "ultima": i == len(voces) - 1, "acentoClaro": ex["color"] == "amarillo"}
            if s["tipo"] == "mapa":
                m = mapas.buscar(s["pais"])
                e["puntos"] = {k: m[k] for k in ("cols", "filas", "celdas")}
            elif s["tipo"] == "clip":
                if not (s.get("archivo") and Path(s["archivo"]).is_file()):
                    self._estado(f"Buscando una imagen para la frase {i + 1}…")
                    ruta = tuyas.pop(0) if tuyas else apoyo.libre(s["busca"]) if s.get("busca") else None
                    s["archivo"] = f["escena"]["archivo"] = str(ruta) if ruta else None
                    if not ruta:
                        sin_foto.append(str(i + 1))
                e.pop("archivo", None)
                e.pop("busca", None)
                if s.get("archivo"):
                    e["imagen" if s["archivo"].lower().endswith(EXT_IMAGEN) else "clip"] = (
                        s["archivo"] if s["archivo"].lower().endswith(EXT_IMAGEN) else {"ruta": s["archivo"], "desde": 0})
            elif s["tipo"] == "frase":
                ps = v["palabras"] or _repartir(f["voz"], v["dur"] - 0.3)
                e["palabras"] = [{"w": w["w"], "c": int(round(w["t"] * fps))} for w in ps]
            esc.append(None if s["tipo"] == "persona" else e)
        tema = dict(ES.TEMAS["explica"], acento=COLORES[ex["color"]])
        dibujar = [e for e in esc if e]
        mudas = iter(ES.render(dibujar, W, H, fps, carpeta, tema=tema, progreso=self._estado))
        self._estado("Juntando la voz y las escenas…")
        clips = [None if e is None else _con_voz(next(mudas), v, carpeta) for e, v in zip(esc, voces)]
        # 3) la línea de tiempo: un clip por frase
        n, t, cortes, subs = len(p._historial), 0.0, [], []
        for f, v, e in zip(ex["frases"], voces, esc):
            cortes.append(round(t, 3))
            if e is None or e["tipo"] not in ("frase", "cta", "titulo"):           # donde la escena ya lo escribe, no
                ps = v["palabras"] or _repartir(f["voz"], v["dur"] - 0.3)
                for k in range(0, len(ps), 4):
                    fin = ps[k + 4]["t"] if k + 4 < len(ps) else v["dur"] - 0.05
                    subs.append({"texto": " ".join(w["w"] for w in ps[k:k + 4]), "en": t + ps[k]["t"], "dur": max(0.2, fin - ps[k]["t"])})
            t += v["dur"]

        def poner():
            for k in ("video", "musica", "sfx", "subtitulos"):
                p.pistas[k].clear()
            p.d.update(explica=ex, estilo_luna="motion")
            for c, v in zip(clips, voces):
                if c:
                    p._poner(c)
                else:
                    cid = p._poner(v["ruta"])
                    c_ = next(x for x in p.pistas["video"] if x["id"] == cid)
                    c_.update(desde=round(v["desde"], 3), hasta=round(min(c_["hasta"], v["desde"] + v["dur"]), 3))
        p._cambiar("explicativo", poner)
        if subs:
            p.poner_subtitulos(subs, {"posicion": "abajo", "tamano": "chico" if W > H else "mediano", "fuente": "poppins_b", "color": "blanco"})
        if cancion:
            desde = 0.0
            try:
                from tools import cancion as CN
                tr = CN.mejor_tramo(cancion, p.duracion(), evitar=evitar)
                desde = float(tr["desde"]) if tr else 0.0
            except Exception:  # noqa: BLE001
                pass
            p.poner_musica(cancion, desde=desde, volumen=0.22, fade_in=0.4, fade_out=1.5, bajar_con_voz=True)
            p.pistas["musica"][0].update(self._fichas.get(str(cancion)) or {})
        p.poner_sfx(_sonidos(esc, cortes))
        p._historial[n:] = [("el último cambio del explicativo", p._historial[n][1])] if p._historial[n][1].get("explica") else []
        p.guardar()
        self.ejecutar("preview", {})
        cuenta = {}
        for f in ex["frases"]:
            cuenta[f["escena"]["tipo"]] = cuenta.get(f["escena"]["tipo"], 0) + 1
        que = [f"Explicativo «{ex['titulo']}»: {p.duracion():.0f} s, {p.d['formato']}, {len(esc)} escenas ("
               + ", ".join(f"{n_} {NOMBRES[t_]}" for t_, n_ in cuenta.items()) + ").",
               "La voz es la tuya, del video." if ex.get("video") else "Voz en español hecha por el programa (gratis)."]
        if cancion:
            m = p.pistas["musica"][0]
            que.append("De fondo: " + " — ".join(x for x in (m.get("titulo") or _nombre_cancion(cancion), m.get("artista")) if x) + ", bajita para que se oiga la voz.")
        if sin_foto:
            que.append(f"No encontré imagen libre para la {', '.join(sin_foto)}: va con fondo animado. Si me mandas una foto o un clip, lo pongo.")
        return "\n".join(que)


# ---------------------------------------------------------------------------------------- voz
def voz(texto, carpeta):
    """La frase hablada -> {"ruta", "dur", "palabras": [{"w", "t"}]}, en caché. Voz neuronal gratis de Edge, con el segundo de cada palabra."""
    import edge_tts
    from tools.luna_voz import VOCES_LUNA
    from tools.proyecto import info_medio
    base = Path(carpeta) / ("voz_" + hashlib.md5(texto.encode()).hexdigest()[:12])
    mp3, ficha = base.with_suffix(".mp3"), base.with_suffix(".json")
    if not (mp3.is_file() and ficha.is_file()):
        error = None
        for v in VOCES_LUNA:
            ps = []

            async def grabar(v=v, ps=ps):
                datos = bytearray()
                async for c in edge_tts.Communicate(texto, v, rate="+8%", boundary="WordBoundary").stream():
                    if c["type"] == "audio":
                        datos += c["data"]
                    elif c["type"] == "WordBoundary":
                        ps.append({"w": c["text"], "t": round(c["offset"] / 1e7, 3)})
                return bytes(datos)
            try:
                datos = asyncio.run(grabar())
                if len(datos) > 800:
                    mp3.write_bytes(datos)
                    ficha.write_text(json.dumps(ps, ensure_ascii=False), encoding="utf-8")
                    break
            except Exception as e:  # noqa: BLE001  (otra voz)
                error = e
        else:
            raise ErrorEdicion(f"no pude grabar la voz (necesita internet): {error}")
    ps = json.loads(ficha.read_text(encoding="utf-8"))
    dur = info_medio(mp3)["dur"]
    escritas = texto.split()                              # con su puntuación y tildes, tal como se escribió
    if len(ps) == len(escritas):
        ps = [{"w": w, "t": x["t"]} for w, x in zip(escritas, ps)]
    fin = (ps[-1]["t"] + 0.14 + 0.065 * len(ps[-1]["w"])) if ps else dur
    return {"ruta": str(mp3), "dur": min(dur, fin + 0.15), "palabras": ps or None}


def _repartir(texto, dur):
    """Sin tiempos por palabra: según lo larga que es cada una."""
    ws = texto.split()
    total = sum(len(w) + 2 for w in ws) or 1
    out, t = [], 0.0
    for w in ws:
        out.append({"w": w, "t": round(t, 3)})
        t += max(0.3, dur) * (len(w) + 2) / total
    return out


def _juntar(frases, minimo=1.6):
    """Frases demasiado cortas para una escena: se juntan con la siguiente."""
    out = []
    for f in frases:
        if out and (out[-1]["t1"] - out[-1]["t0"] < minimo or f["t1"] - f["t0"] < 0.7) and len(out[-1]["texto"]) < 90:
            out[-1] = {"texto": out[-1]["texto"] + " " + f["texto"], "t0": out[-1]["t0"], "t1": f["t1"]}
        else:
            out.append(dict(f))
    return out


def _con_voz(muda, v, carpeta):
    """La escena dibujada + su voz -> un clip (el video se copia tal cual)."""
    from tools.agente_editor import _ffmpeg
    clave = hashlib.md5(f"{Path(muda).name}|{v['ruta']}|{v['desde']:.3f}|{v['dur']}".encode()).hexdigest()[:12]
    destino = Path(carpeta) / f"clip_{clave}.mp4"
    if not destino.is_file():
        tmp = destino.with_name("parcial_" + destino.name)
        r = subprocess.run([_ffmpeg(), "-y", "-v", "error", "-i", str(muda), "-ss", f"{v['desde']:.3f}", "-t", f"{v['dur']:.3f}", "-i", str(v["ruta"]),
                            "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", f"aresample=44100,apad=whole_dur={v['dur']:.3f}", "-ac", "2", "-c:a", "aac", "-b:a", "160k",
                            "-t", f"{v['dur']:.3f}", str(tmp)], capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise ErrorEdicion(f"no pude juntar la voz con la escena: {r.stderr[-150:]}")
        tmp.replace(destino)
    return str(destino)


def _sonidos(esc, cortes):
    """Un efecto al entrar cada escena, según lo que hace."""
    out = []
    for i, (e, t) in enumerate(zip(esc, cortes)):
        if e is None:
            continue
        if i:
            out.append({"nombre": "whoosh" if i % 2 else "swish", "en": max(0.0, t - 0.12), "volumen": 0.45, "por": "corte"})
        if e["tipo"] == "numero":
            out.append({"nombre": "ding", "en": t + min(1.27, e["dur"] * 0.55), "volumen": 0.4, "por": "texto"})
        elif e["tipo"] == "buscador":
            n = len(e["consulta"])
            fin = min(e["dur"] * 0.55, (8 + n * 1.7) / 30)
            out += [{"nombre": "click", "en": t + 0.27 + (fin - 0.27) * k / max(1, n // 2), "volumen": 0.35, "por": "texto"} for k in range(n // 2)]
        elif e["tipo"] in ("titulo", "cta"):
            out.append({"nombre": "golpe" if e["tipo"] == "titulo" else "pop", "en": t + (0.1 if e["tipo"] == "titulo" else 0.3), "volumen": 0.5, "por": "texto"})
        elif e["tipo"] in ("mapa", "cuadricula"):
            out.append({"nombre": "pop", "en": t + 0.15, "volumen": 0.45, "por": "texto"})
    return out
