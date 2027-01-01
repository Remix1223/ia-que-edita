"""
TENDENCIAS: edits hechos solo con fotos. Es una parte de AgenteEditor (tools/agente_editor.py). 0 peticiones a la IA
(solo 1 si pides que recomiende la música): tus fotos no salen de tu PC.

Plantillas (PLANTILLAS):
- «antes_despues» (glow up): foto 1 con tu etiqueta en un rectángulo negro y fuego abajo; en el drop de la canción, corte
  a la foto 2 con destello y zoom lento. 11 s, vertical.
- «fotos_ritmo»: todas las fotos, cambiando en los beats; más rápido desde el drop.

Cada foto es una escena de la biblioteca (tools/escenas.py) y un clip del proyecto. Lo elegido queda en
proyecto.d["fotos"] = {"plantilla", "rutas", "etiqueta"}, para rehacerlo con otra canción, etiqueta u orden.
"""
import re
from pathlib import Path

from tools.proyecto import EXT_AUDIO, EXT_VIDEO

EXT_FOTO = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
PLANTILLAS = {"antes_despues": "antes y después", "fotos_ritmo": "fotos al ritmo"}
DUR_GLOW, ANTES = 11.0, 4.6                     # segundos: el edit entero y cuánto se ve la foto de «antes»
MAX_FOTOS = 20
_GLOW = re.compile(r"\b(antes y (el )?(despues|ahora)|glow ?up|de nino a|transformacion|evolucion)\b")
_TREND = re.compile(r"\b(tendencias?|trends?)\b")
_CON_FOTOS = re.compile(r"\b(edit\w*|video|reel|tiktok|haz\w*|crea\w*|arma\w*)\b.{0,40}\b(fotos?|imagenes)\b|\bsolo (con )?fotos\b")
_PEGAR = re.compile(r"\b(pon|ponla|ponle|agrega|agregala|mete|metela|pega|inserta|sticker)\b")
_ETIQUETA = re.compile(r"(?:etiqueta|cartel|letrero|rectangulo|texto)\s*(?:negr[oa]\s*)?(?:que diga|diga|con|dice|por|a|es|:)*\s*[:«\"“']+\s*([^»\"”']+?)\s*[»\"”']?\s*$"
                       r"|(?:etiqueta|cartel|letrero)\s+(?:negr[oa]\s+)?(?:que (?:diga|dice)|diga|por|:)\s+(.+?)\s*$", re.I)


def _n(t):
    from tools.agente_editor import _n as n
    return n(t)


def fotos_de(archivos):
    return [str(a) for a in archivos or [] if str(a).lower().endswith(EXT_FOTO)]


def para_mi(texto, archivos=()):
    """¿Este mensaje (sin editor abierto) es para hacer un edit con fotos?"""
    x = _n(texto)
    if any(str(a).lower().endswith(EXT_VIDEO) for a in archivos or []):
        return False
    if fotos_de(archivos):
        return not re.search(r"\b(sticker|gif|fondo|miniatura|portada)\b", x)
    return bool(re.search(r"\b(haz\w*|quiero|edit\w*|crea\w*|un|una)\b", x) and (_GLOW.search(x) or _CON_FOTOS.search(x))
                or re.search(r"\b(haz\w*|quiero|crea\w*)\b.*\b(tendencia|trend)\b", x))


def leer_etiqueta(texto):
    m = _ETIQUETA.search(re.sub(r"\s+", " ", texto or ""))
    return (m.group(1) or m.group(2)).strip(" .«»\"“”'")[:60] if m else None


_SEGUNDA = re.compile(r"\b(?:y )?en la (?:segunda|2|de ahora|de despues|de después|otra(?= foto))(?: foto)?,?\s+(?:(?:pon(?:le)?|que)\s+)?(?:(?:otra |una |la )?(?:etiqueta|letrero|texto)\s+)?"
                      r"(?:que )?(?:diga|dice|con|:)?\s*[:«\"“']*\s*(.+?)\s*$", re.I)


def leer_dos(texto):
    """-> (etiqueta, etiqueta de la segunda foto); None lo que no diga. «yo en 2010 y en la segunda que diga yo hoy»."""
    t = re.sub(r"\s+", " ", texto or "")
    m = _SEGUNDA.search(t)
    if not m:
        return leer_etiqueta(t), None
    dos = m.group(1).strip(" .«»\"“”'")[:60]
    return leer_etiqueta(t[:m.start()].rstrip(" ,.")), "" if re.match(r"(?i)^(nada|sin (etiqueta|letrero|texto))$", dos) else dos


def _b(texto, valor):
    return {"texto": texto, "valor": valor, "accion": None}


class FlujoFotos:
    def _espera_letrero(self):
        """Lo próximo que escribas es el texto de la etiqueta, aunque parezca una pregunta («¿quién dijo que no?»)."""
        return bool(getattr(self, "_espera_etiqueta", False) or (self._pendiente or {}).get("paso") == "etiqueta")

    # ------------------------------------------------------------------ conversación
    def _turno_fotos(self, texto, nuevos):
        """-> (respuesta, pregunta) si el mensaje es de un edit con fotos; None si no."""
        x, fotos = _n(texto), fotos_de(nuevos)
        x = "" if x == "estos son mis archivos" else x             # (lo que manda la ventana si no escribes nada)
        pend = self._pendiente if (self._pendiente or {}).get("fotos") else None
        if any(a.lower().endswith(EXT_VIDEO) for a in nuevos):
            return None
        if pend and pend["paso"] != "musica":
            return self._paso_fotos(texto, x, fotos)
        if fotos and not pend:
            abierto = self.proyecto is not None or self._pendiente
            pide = _GLOW.search(x) or _TREND.search(x) or _CON_FOTOS.search(x)
            if abierto and not pide and (x or self._pendiente):
                return None                                  # «pon esta foto en el segundo 5»: es para el edit abierto
            return self._empezar_fotos(texto, x, fotos, nuevos)
        if not fotos and not pend and not self._pendiente and para_mi(texto) and not (
                self.proyecto is not None and _PEGAR.search(x)):
            return self._empezar_fotos(texto, x, [], nuevos)
        if self.proyecto is not None and self.proyecto.d.get("fotos") and not self._pendiente and not fotos:
            return self._cambio_fotos(texto, x)
        return None

    def _empezar_fotos(self, texto, x, fotos, nuevos):
        from tools import musica_youtube as MY
        if not any(a.lower().endswith(EXT_AUDIO) for a in nuevos) and not MY.buscar_link(texto):
            self.adjuntos = [a for a in self.adjuntos if not a.lower().endswith(EXT_AUDIO)]   # la canción del edit anterior
        self._rec, self._tres_ultimas, self._ab = None, [], None
        plantilla = "antes_despues" if _GLOW.search(x) else "fotos_ritmo" if re.search(
            r"\b(al ritmo|al beat|todas|collage|album|recuerdos)\b", x) or len(fotos) > 2 else None
        self._pendiente = {"fotos": {"plantilla": plantilla, "rutas": fotos[:MAX_FOTOS], "etiqueta": leer_dos(texto)[0], "etiqueta2": leer_dos(texto)[1]},
                           "videos": [], "pedido": texto, "propuesta": "tendencia", "estilo": "tendencia", "paso": "plantilla",
                           "sin_musica": bool(re.search(r"\bsin (musica|cancion)\b", x)), "total": DUR_GLOW}
        if len(fotos) > MAX_FOTOS:
            self.notas.append(f"uso las primeras {MAX_FOTOS} fotos")
        link = MY.buscar_link(texto)
        if link:
            self._bajar_para_edit(link)
        return self._avanzar_fotos()

    def _paso_fotos(self, texto, x, fotos):
        pend = self._pendiente
        fo, paso = pend["fotos"], pend["paso"]
        if re.match(r"^\W*(cancela|cancelar|olvidalo|dejalo|ya no)\b", x):
            self._pendiente = None
            return "Vale, lo dejamos.", ""
        fo["rutas"] = (fo["rutas"] + fotos)[:MAX_FOTOS]
        if re.search(r"\bsin (musica|cancion)\b", x):
            pend["sin_musica"] = True
        if _GLOW.search(x):
            fo["plantilla"] = "antes_despues"
        elif re.search(r"\bal ritmo\b", x):
            fo["plantilla"] = "fotos_ritmo"
        if paso == "etiqueta" and not fotos:
            if re.search(r"\b(al reves|cambia el orden|invierte)\b", x):
                fo["rutas"][:2] = fo["rutas"][1::-1]
            elif re.match(r"^\W*sin (etiqueta|texto|letrero)\b", x):
                fo["etiqueta"] = ""
            elif texto.strip():
                una, dos = leer_dos(texto)
                if dos is not None:
                    fo["etiqueta2"] = dos
                    una = una or _SEGUNDA.split(texto)[0].strip(" ,.«»\"“”'")[:60]
                    if una:
                        fo["etiqueta"] = una
                else:
                    fo["etiqueta"] = una or texto.strip(" «»\"“”'")[:60]
        elif any(v is not None for v in leer_dos(texto)):
            una, dos = leer_dos(texto)
            fo.update({k: v for k, v in (("etiqueta", una), ("etiqueta2", dos)) if v is not None})
        return self._avanzar_fotos()

    def _avanzar_fotos(self):
        pend = self._pendiente
        fo = pend["fotos"]
        n = len(fo["rutas"])
        if not fo["plantilla"]:
            pend["paso"] = "plantilla"
            self._opciones = [_b("🔥 Antes y después (glow up)" + (" (Recomendado)" if n <= 2 else ""), "Antes y después"),
                              _b("🎞️ Fotos al ritmo" + (" (Recomendado)" if n > 2 else ""), "Fotos al ritmo")]
            return (f"Tengo {n} foto{'s' if n != 1 else ''}." if n else ""), "¿Qué tendencia hacemos?"
        faltan = 2 - n
        if faltan > 0:
            pend["paso"] = "fotos"
            if fo["plantilla"] == "antes_despues":
                return "", ("Mándame 2 fotos con el clip 📎: primero la de antes y después la de ahora." if not n else
                            "Esa es la de antes. Mándame con 📎 la de ahora.")
            return "", f"Mándame {'al menos 2 fotos' if not n else 'más fotos'} con el clip 📎."
        if fo["plantilla"] == "antes_despues":
            if n > 2:
                self.notas.append("en el antes y después van 2 fotos: uso las dos primeras")
                fo["rutas"] = fo["rutas"][:2]
            if fo["etiqueta"] is None:
                pend["paso"] = "etiqueta"
                self._opciones = [_b("🔁 Cambia el orden", "Cambia el orden"), _b("Sin etiqueta", "Sin etiqueta")]
                a, b = (Path(r).name for r in fo["rutas"])
                return f"Antes: «{a}». Después: «{b}».", "¿Qué escribo en la etiqueta negra? Escríbelo tal cual (por ejemplo: «yo en 2010»)."
        pend["paso"] = "musica"
        if pend["sin_musica"] or any(a.lower().endswith(EXT_AUDIO) for a in self.adjuntos):
            return self._fotos_musica_lista("", False)
        glow = fo["plantilla"] == "antes_despues"
        mapa = {"duracion": DUR_GLOW, "titulo": PLANTILLAS[fo["plantilla"]], "tipo": "fotos",
                "resumen": ("Trend de antes y después con 2 fotos de una persona: la de antes con fuego abajo"
                            + (f" y la etiqueta «{fo['etiqueta']}»" if fo["etiqueta"] else "") + "; en el drop, corte a la foto de ahora con destello."
                            if glow else f"Edit de {n} fotos que cambian con el beat y se aceleran en el drop.")}
        pend["mapa"] = mapa
        return "", self._recomendar_tres(mapa)

    def _fotos_musica_lista(self, texto, sin_musica):
        """Ya hay canción (o la quiere sin música): a editar."""
        pend = self._pendiente
        pend["sin_musica"] = pend["sin_musica"] or sin_musica
        if not (pend["sin_musica"] or any(a.lower().endswith(EXT_AUDIO) for a in self.adjuntos)):
            if leer_etiqueta(texto):
                pend["fotos"]["etiqueta"] = leer_etiqueta(texto)
            self._tres, self._opciones = list(self._tres_ultimas), self._botones_musica()
            return "", "¿Qué canción uso: una de estas, otra que me digas, o sin música?"
        self._pendiente, self._sin_musica = None, pend["sin_musica"]
        self.h_nuevo_proyecto("vertical", f"tendencia_{pend['fotos']['plantilla']}", "recorte")
        cancion = None if pend["sin_musica"] else next(a for a in reversed(self.adjuntos) if a.lower().endswith(EXT_AUDIO))
        try:
            return self._armar_fotos(pend["fotos"], cancion), ""
        except Exception:
            self._pendiente, self.proyecto = pend, None      # falló (p. ej. sin memoria): vuelve a intentarlo sin empezar de cero
            raise

    # ------------------------------------------------------------------ cambios sobre el edit hecho
    @staticmethod
    def _botones_fotos():
        return [("🏷️ Cambia la etiqueta", "Cambia la etiqueta"), ("🔁 Cambia el orden", "Cambia el orden"),
                ("🎵 Otra música", "Cambia la canción del edit"), ("❤️ Me gusta", "Me gusta, haz el render final")]

    def _cancion_fotos(self):
        m = self.proyecto.pistas["musica"]
        return m[0]["ruta"] if m else None

    def _cambio_fotos(self, texto, x):
        fo = dict(self.proyecto.d["fotos"], rutas=list(self.proyecto.d["fotos"]["rutas"]))
        espera, self._espera_etiqueta = getattr(self, "_espera_etiqueta", False), False
        nueva, dos = leer_dos(texto)
        if dos is not None and not self._es_boton(x) and fo["plantilla"] == "antes_despues":
            fo["etiqueta2"] = dos
            if nueva:
                fo["etiqueta"] = nueva
            return self._armar_fotos(fo, self._cancion_fotos()), ""
        if re.match(r"^\W*(cambia|pon|edita)(le)? (otra|la|una) etiqueta\W*$", x):
            self._espera_etiqueta = True
            self._opciones = [_b("Sin etiqueta", "Sin etiqueta")]
            return "", "¿Qué escribo en la etiqueta? Escríbelo tal cual (o «en la segunda que diga…» para la otra foto)."
        if re.search(r"\b(sin|quita(le)?) (la )?etiqueta\b", x):
            fo["etiqueta"] = fo["etiqueta2"] = ""
        elif nueva or espera and not self._es_boton(x):
            fo["etiqueta"] = nueva or texto.strip(" «»\"“”'")[:60]
        elif re.search(r"\b(al reves|cambia el orden|invierte)\b", x):
            fo["rutas"] = fo["rutas"][::-1]
        else:
            return None
        return self._armar_fotos(fo, self._cancion_fotos()), ""

    def _fotos_otra_cancion(self, cancion=None, evitar=()):
        cancion = cancion or next((a for a in reversed(self.adjuntos) if a.lower().endswith(EXT_AUDIO)), None)
        if not cancion:
            return "No encontré la canción."
        return self._armar_fotos(self.proyecto.d["fotos"], cancion, evitar)

    # ------------------------------------------------------------------ el edit
    def _armar_fotos(self, fo, cancion, evitar=()):
        """Escenas + canción con el drop en el cambio de foto + SFX + preview. Un solo «deshacer». -> respuesta"""
        from tools import escenas as ES
        from tools.agente_editor import _nombre_cancion
        p = self._p()
        glow = fo["plantilla"] == "antes_despues"
        total = DUR_GLOW if glow else max(8.0, min(24.0, 1.5 * len(fo["rutas"])))
        pos = ANTES / total if glow else 0.5
        cl, desde, beats = None, 0.0, []
        if cancion:
            self._estado("Buscando el drop de la canción…")
            cl, desde, beats = _drop(cancion, total, pos, evitar)
        corte = round(cl - desde, 3) if cl else ANTES if glow else round(total * pos, 3)
        if not beats:
            beats = [0.5 * i for i in range(int(total * 2) + 1)]
        W, H = p.tamano()
        fps = p.d["fps"]
        cortes = [0.0, corte, total] if glow else _cortes_ritmo(len(fo["rutas"]), corte, total, beats)
        cortes = [round(round(c * fps) / fps, 4) for c in cortes]
        esc = []
        for i, (a, b) in enumerate(zip(cortes, cortes[1:])):
            e = {"tipo": "foto", "dur": round(b - a, 4), "imagen": fo["rutas"][i]}
            if glow and i == 0:
                e.update(etiqueta=fo.get("etiqueta") or "", fuego=True, zoom=[1.0, 1.1])
            else:
                golpe = abs(a - corte) < 0.05
                e.update(golpe=golpe, zoom=[1.0, 1.16] if i % 2 or glow else [1.14, 1.0])
                # cada dos beats, un latido chiquito (solo después del drop)
                if a >= corte - 0.05:
                    e["pulsos"] = [int(round((t - a) * fps)) for t in beats[::2] if a + 0.4 < t < b - 0.1]
                if glow and fo.get("etiqueta2"):
                    e["etiqueta"] = fo["etiqueta2"]
            esc.append(e)
        rutas = ES.render(esc, W, H, fps, p.carpeta / "escenas", progreso=self._estado)
        sfx = [{"nombre": "impacto", "en": corte, "volumen": 0.8, "por": "accion"}] + (
            [{"nombre": "pop", "en": 0.15, "volumen": 0.6, "por": "texto"}] if glow and fo.get("etiqueta") else
            [{"nombre": "swish", "en": max(0.0, c - 0.1), "volumen": 0.5, "por": "corte"} for c in cortes[1:-1] if abs(c - corte) > 0.05])
        n = len(p._historial)
        p._cambiar("fotos", lambda: (p.pistas["video"].clear(), p.pistas["musica"].clear(), p.pistas["sfx"].clear(),
                                     p.d.update(fotos={k: fo.get(k) for k in ("plantilla", "rutas", "etiqueta", "etiqueta2")}, estilo_luna="tendencia"),
                                     [p._poner(r) for r in rutas]))
        if cancion:
            p.poner_musica(cancion, desde=desde, volumen=0.95, fade_in=0.05, fade_out=1.2, bajar_con_voz=False)
            m = p.pistas["musica"][0]
            m.update(self._fichas.get(str(cancion)) or {})
            if cl:
                m["climax"] = cl
        p.poner_sfx(sfx)
        # todo junto se deshace de una vez (y el primer edit no se deshace: quedaría vacío)
        p._historial[n:] = [("el último cambio de la tendencia", p._historial[n][1])] if p._historial[n][1].get("fotos") else []
        p.guardar()
        self.ejecutar("preview", {})
        que = [f"{PLANTILLAS[fo['plantilla']].capitalize()}: {p.duracion():.0f} s, vertical, con {len(rutas)} fotos."]
        if glow:
            que.append(f"La de antes {'con «' + fo['etiqueta'] + '» y ' if fo.get('etiqueta') else 'con '}fuego abajo; la de ahora entra en el segundo {corte:.1f}"
                       + (", justo en el drop, con destello y zoom lento." if cl else ", con destello y zoom lento."))
        else:
            que.append("Cambian con el beat" + (f" y se aceleran desde el drop (segundo {corte:.1f})." if cl else "."))
        if cancion:
            m = p.pistas["musica"][0]
            que.append("Música: " + " — ".join(x for x in (m.get("titulo") or _nombre_cancion(cancion), m.get("artista")) if x) + ".")
        return "\n".join(que)


def _drop(ruta, total, pos, evitar=()):
    """-> (segundo del drop en la canción o None, desde qué segundo suena, beats en la línea de tiempo)."""
    from tools import cancion as CN
    from tools import modo_amv as AMV
    try:
        r = AMV.analizar_ritmo(ruta)
        beats = [float(b) for b in r["beats"]]
    except Exception:  # noqa: BLE001  (sin ritmo se usa un pulso fijo)
        r, beats = None, []
    cl = None
    try:
        t = CN.mejor_tramo(ruta, total, pos=pos, evitar=evitar)
        cl = float(t["climax"]) if t else None
    except Exception:  # noqa: BLE001
        pass
    if cl is None and r and r["caidas"]:
        cl = beats[r["caidas"][0]]
    if cl is None or cl < 1.5:
        return None, 0.0, [b for b in beats if b < total]
    desde = max(0.0, cl - total * pos)                     # si el drop llega antes, el cambio también
    return cl, desde, [round(b - desde, 3) for b in beats if 0 <= b - desde < total]


def _cortes_ritmo(n, corte, total, beats):
    """n fotos -> n+1 cortes en beats: lentas hasta el drop (la foto que entra ahí es la del golpe) y rápidas después."""
    antes = max(1, min(n - 1, round(n * 0.35)))
    beats = sorted(beats + [(a + b) / 2 for a, b in zip(beats, beats[1:])])      # y medios beats: cambios parejos
    out = [0.0]
    for lista, a, b, k in (([t for t in beats if 0.3 < t < corte - 0.3], 0.0, corte, antes), ([t for t in beats if corte + 0.3 < t < total - 0.4], corte, total, n - antes)):
        for i in range(1, k):
            quiero = a + (b - a) * i / k
            libres = [t for t in lista if t > out[-1] + 0.25]
            out.append(min(libres, key=lambda t: abs(t - quiero)) if libres else quiero)
        out.append(b)
    return out
