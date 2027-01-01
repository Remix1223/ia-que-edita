"""
ANTES DE EDITAR: qué parte del video, cuánto dura, el estilo y la música. Una pregunta a la vez, con botones, y nunca
lo que ya dijiste («haz un clip de 30 s de lo mejor»). Es una parte de AgenteEditor (tools/agente_editor.py).

self._pendiente["paso"]: que -> parte -> dur -> momentos -> estilo -> musica. Todo esto son 0 peticiones a la IA (el
análisis del video ya está hecho); la música gasta 1. Lo elegido viaja al plan en self._alcance:
    {"que": "mejor|completo|parte", "dur": segundos o None, "tramos": [[ruta, desde, hasta]] o None}
"""
import hashlib
import re

from tools.proyecto import EXT_AUDIO, ErrorEdicion

_T = r"(?:el |la )?(?:(minuto|min|segundo|seg) )?(\d{1,3})(?::(\d{2})(?::(\d{2}))?)?(?: ?(minutos?|min|segundos?|segs?|s)\b)?"
_RANGO = re.compile(rf"\b(?:del?|desde|entre|de el)\s+{_T}\s*(?:a|al|hasta|y|-)\s*(?:el\s+)?{_T}")
_RANGO_RELOJ = re.compile(r"\b(\d{1,2}):(\d{2})\s*(?:a|al|hasta|-|–)\s*(\d{1,2}):(\d{2})\b")
_VACIAS = set("el la los las un una de del en que y a al con por para cuando donde parte momento video pelea edita quiero solo se su le lo".split())


def _x(texto):
    """Minúsculas y sin tildes, pero con los «1:20» enteros."""
    import unicodedata
    t = unicodedata.normalize("NFD", re.sub(r"https?://\S+", " ", str(texto or "")).lower()).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9: -]", " ", t)).strip()


def _seg(g, unidad):
    """Los grupos de _T -> segundos."""
    antes, a, b, c, desp = g
    if c:
        return int(a) * 3600 + int(b) * 60 + int(c)
    if b:
        return int(a) * 60 + int(b)
    return int(a) * (60 if (desp or antes or unidad or "s").startswith("min") else 1)


def leer(texto, total=None):
    """Lo que el mensaje ya dice -> {"que", "tramo": [a, b], "dur"} (solo lo que haya; dur = 0 es «lo que necesite»)."""
    x, out = _x(texto), {}
    m = _RANGO_RELOJ.search(x)
    if m:
        a, b, c, d = map(int, m.groups())
        out["tramo"] = [a * 60 + b, c * 60 + d]
    else:
        m = _RANGO.search(x)
        if m:
            g = m.groups()
            u = g[9] or g[5] or g[4] or g[0]
            out["tramo"] = [_seg(g[:5], u), _seg(g[5:], u)]
    if m is None:
        m = re.search(r"\b(primer|ultim)(?:o|os|a|as)? (\d+)? ?(minutos?|min|segundos?|segs?|s|mitad)\b", x)
        if m:
            if m.group(3) == "mitad":
                if total:
                    out["tramo"] = [0, total / 2] if m.group(1) == "primer" else [total / 2, total]
            else:
                n = int(m.group(2) or 1) * (60 if m.group(3).startswith("min") else 1)
                if m.group(1) == "primer":
                    out["tramo"] = [0, n]
                elif total:
                    out["tramo"] = [max(0, total - n), total]
        elif total and re.search(r"\b(segunda mitad)\b", x):
            m = re.search(r"segunda mitad", x)
            out["tramo"] = [total / 2, total]
    if out.get("tramo") and out["tramo"][1] > out["tramo"][0]:
        out["que"] = "parte"
        x = x[:m.start()] + " " + x[m.end():]
    else:
        out.pop("tramo", None)
    if re.search(r"\blo que (necesit|haga falta|quieras|sea)|\bsin limite\b", x):
        out["dur"] = 0
    elif re.search(r"\b(minuto y medio|min y medio)\b", x):
        out["dur"] = 90
    elif re.search(r"\bmedio minuto\b", x):
        out["dur"] = 30
    else:
        m = re.search(r"(?<!segundo )(?<!minuto )(?<![:\d])\b(\d{1,3}) ?(s|seg|segs|segundos?|min|mins|minutos?)\b", x)
        if m:
            out["dur"] = int(m.group(1)) * (60 if m.group(2).startswith("min") else 1)
        elif re.search(r"\b(un|1) (minuto|min)\b", x):
            out["dur"] = 60
    if "que" not in out:
        if re.search(r"\blo mejor\b|\b(los |las )?mejores (momentos|partes|escenas|golpes|jugadas|clips)\b|\bhighlights?\b|\bclip corto\b|\bun resumen\b", x):
            out["que"] = "mejor"
        elif re.search(r"\b(video|pelea|partida) (completo|completa|entero|entera)\b|\btod[oa] (el video|la pelea|la partida)\b|^(completo|entero|todo)$", x):
            out["que"] = "completo"
        elif re.search(r"\byo te digo (que|cual) parte\b|\buna parte\b", x):
            out["que"] = "parte"
    if out.get("que") == "completo" and out.get("dur"):
        out["que"] = "mejor"                         # «todo el video en 30 s» = un resumen
    return out


def _s(d):
    d = int(round(d))
    return f"{d} s" if d < 120 or d % 60 else f"{d // 60} min"


def _b(texto, valor):
    return {"texto": texto, "valor": valor, "accion": None}


class FlujoInicio:
    _alcance = None               # lo elegido, para el plan que se está armando
    _cartas = None                # miniaturas de los momentos propuestos (salen como tarjeta)

    # ------------------------------------------------------------------ conversación
    def _empezar(self, texto, videos, estilo=None, duda=None, sin_musica=False):
        """Video nuevo: lo mira y pregunta lo que falte. -> (respuesta, pregunta)"""
        from tools.agente_editor import _proponer_estilo
        mapas = []
        for v in videos:
            r = self.ejecutar("analizar_video", {"archivo": v})
            if r["ok"]:
                mapas.append((v, r))
        if not mapas:
            raise ErrorEdicion("no pude abrir ese video; prueba con otro archivo")
        propuesta, razon = _proponer_estilo(mapas[0][1])
        total = sum(float(m["duracion"]) for _v, m in mapas)
        dicho = leer(texto, total)
        self._pendiente = {"videos": [v for v, _m in mapas], "pedido": texto, "propuesta": propuesta, "razon": razon,
                           "estilo": estilo, "sin_musica": sin_musica, "duda": duda, "total": total, "paso": "que", **dicho}
        if any("ver el video" in a or "ve video" in a for a in mapas[0][1].get("avisos") or []):
            self.notas.append("Gemini no pudo mirar tu video ahora, así que me guío por el sonido, los cortes y lo que dicen")
        return self._avanzar()

    def _paso(self, texto, x, estilo, genero=None):
        """Respuesta a una de las preguntas de antes de editar. -> (respuesta, pregunta)"""
        pend = self._pendiente
        paso, dicho = pend["paso"], leer(texto, pend["total"])
        if estilo:
            pend["estilo"] = estilo
        if genero:
            pend["genero"] = genero
        if not texto:                                    # eligió la canción: sigue lo que falte
            return self._avanzar()
        if paso == "momentos" and not dicho.get("que"):
            m = re.search(r"\b(quita|cambia)\w* (?:el )?momento (\d+)", x)
            if m:
                return self._tocar_momento(m.group(1), int(m.group(2)))
            if re.search(r"\b(otros|busca|cambialos)\b", x):
                pend["vistos"] = pend.get("vistos", []) + pend["momentos"]
                pend["momentos"] = None
                return self._avanzar()
            if re.match(r"^(si|dale|ok|okay|esos|estos|perfecto|me gustan?|va|listo|vale|bien)\b", x):
                pend["momentos_ok"] = True
                return self._avanzar()
        if paso == "estilo" and not estilo and re.match(r"^(si|dale|ok|el que (quieras|digas|recomiendas)|vale|va)\b", x):
            pend["estilo"] = pend["propuesta"]
            return self._avanzar()
        if paso == "parte" and not dicho.get("tramo"):
            t = self._parte_por_nombre(x)
            if t:
                dicho = {"que": "parte", "tramo": t, **({"dur": dicho["dur"]} if "dur" in dicho else {})}
            elif not dicho.get("que") and not estilo and not genero:
                return "", ("No encuentro esa parte. Dímela con los tiempos, por ejemplo «del 1:20 al 2:05», "
                            "o «el último minuto».")
        if dicho:
            if "que" in dicho and dicho["que"] != pend.get("que") or "tramo" in dicho or "dur" in dicho and dicho["dur"] != pend.get("dur"):
                pend["momentos"] = pend["momentos_ok"] = None
            if dicho.get("que") == "parte" and "tramo" not in dicho:
                pend.pop("tramo", None)
            pend.update(dicho)
        elif not (estilo or genero or any(a.lower().endswith(EXT_AUDIO) for a in self.adjuntos) and len(x.split()) <= 8) and \
                len(x.split()) > 1:
            pend["pedido"] += f" — {texto}"                 # un detalle más para el edit
        return self._avanzar()

    def _avanzar(self):
        """La siguiente pregunta que falte, o a editar si ya está todo."""
        pend = self._pendiente
        total = pend["total"]
        intro = ""
        if not pend.get("saludo"):
            pend["saludo"] = True
            res = str((self.mapas.get(pend["videos"][0]) or {}).get("resumen") or "").strip()
            intro = f"Ya vi tu video ({_mmss(total)}). {res}".strip()
        # 1) qué edito
        if not pend.get("que"):
            pend["paso"] = "que"
            self._opciones = [_b("⭐ Lo mejor del video (clip corto)", "Edita lo mejor del video"),
                              _b("🎞️ El video completo", "Edita el video completo"),
                              _b("✋ Yo te digo qué parte", "Yo te digo qué parte")]
            return intro, "¿Qué edito?"
        if pend["que"] == "parte" and not pend.get("tramo"):
            pend["paso"] = "parte"
            return intro, (f"¿Qué parte? Dímela con los tiempos («del 1:20 al 2:05», «el último minuto») o con lo que pasa. "
                           f"El video dura {_mmss(total)}.")
        if pend.get("tramo"):
            a, b = (max(0.0, min(float(t), total)) for t in pend["tramo"])
            if b - a < 2:
                pend.pop("tramo")
                pend["paso"] = "parte"
                return intro, f"Esa parte no está en el video, que dura {_mmss(total)}. ¿De dónde a dónde?"
            pend["tramo"] = [a, b]
        # 2) cuánto dura
        hay = pend["tramo"][1] - pend["tramo"][0] if pend.get("tramo") else total
        if pend["que"] == "completo":
            pend["dur"] = 0
        elif pend.get("dur") and pend["dur"] > hay:
            self.notas.append(f"pediste {_s(pend['dur'])}, pero ahí solo hay {_s(hay)}: uso todo lo que hay")
            pend["dur"] = 0
        if pend.get("dur") is None:
            ops, rec, por = self._duraciones(hay)
            if not ops:
                pend["dur"] = 0
            else:
                pend["paso"] = "dur"
                libre = "Lo que necesite" if pend["que"] == "mejor" else f"Toda la parte ({_s(hay)})"
                self._opciones = [_b(f"⏱️ {_s(d)}" + (" (Recomendado)" if d == rec else ""), f"Que dure {d} segundos") for d in ops]
                self._opciones.append(_b(f"♾️ {libre}", "Que dure lo que necesite"))
                return intro, f"¿Cuánto dura? Te recomiendo {_s(rec)}: {por}"
        # 3) los momentos que elegí, a la vista
        if pend["que"] == "mejor" and not pend.get("momentos_ok"):
            if not pend.get("momentos"):
                pend["momentos"] = self._elegir_momentos(pend["dur"], pend.get("vistos", []))
            if pend["momentos"]:
                pend["paso"] = "momentos"
                return intro, self._ensenar_momentos()
        # 4) estilo
        if not pend.get("estilo"):
            from tools.agente_editor import NOMBRES_ESTILO, _alternativas, _sin_emoji
            pend["paso"] = "estilo"
            self._opciones = [_b(NOMBRES_ESTILO[e] + (" (Recomendado)" if e == pend["propuesta"] else ""), f"Sí, estilo {e}")
                              for e in _alternativas(pend["propuesta"])]
            if sum(len((self.mapas.get(v) or {}).get("frases") or []) for v in pend["videos"]) >= 3 and total <= 150 and len(pend["videos"]) == 1:
                self._opciones.append(_b("📊 Explicativo", "Hazlo explicativo"))      # tu voz con gráficos encima
            return intro, f"¿Qué estilo quieres? {pend['razon']}, así que te recomiendo **{_sin_emoji(pend['propuesta'])}**."
        # 5) música (según el estilo que ya eligió)
        tiene = any(a.lower().endswith(EXT_AUDIO) for a in self.adjuntos)
        if not (tiene or pend["sin_musica"]):
            pend["paso"] = "musica"
            if pend.get("duda"):
                return intro, pend.pop("duda")
            return intro, self._recomendar_tres(self.mapas.get(pend["videos"][0]) or {}, pend.pop("genero", None))
        return self._lanzar_pendiente()

    def _lanzar_pendiente(self, extra=""):
        from tools.agente_editor import PALABRAS_ESTILO
        pend, self._pendiente = self._pendiente, None
        est = pend.get("estilo") or pend["propuesta"]
        self._pedido = f"{pend['pedido']}{extra} ({PALABRAS_ESTILO[est]})"
        self._sin_musica = pend["sin_musica"]
        self._alcance = self._alcance_de(pend)
        return self._planificar(self._pedido, pend["videos"], est)

    def _alcance_de(self, pend):
        if not pend.get("que"):
            return None
        tramos = None
        if pend["que"] == "parte":
            tramos = self._a_archivos(pend["videos"], *pend["tramo"])
        elif pend["que"] == "mejor" and pend.get("momentos"):
            tramos = [[m["ruta"], m["desde"], m["hasta"]] for m in pend["momentos"]]
        dur = pend.get("dur") or (sum(b - a for _r, a, b in tramos) if tramos else None)
        return {"que": pend["que"], "dur": round(dur, 1) if dur else None, "tramos": tramos}

    def _a_archivos(self, videos, a, b):
        """Segundos contados sobre todos los videos seguidos -> [[ruta, desde, hasta]] de cada archivo."""
        out, ini = [], 0.0
        for v in videos:
            d = float((self.mapas.get(v) or {}).get("duracion") or 0)
            x, y = max(a, ini) - ini, min(b, ini + d) - ini
            if y - x > 0.5:
                out.append([v, round(x, 2), round(y, 2)])
            ini += d
        return out

    # ------------------------------------------------------------------ duración
    def _duraciones(self, hay):
        """-> (opciones que caben, la recomendada, por qué)."""
        pend = self._pendiente
        est = pend.get("estilo") or pend["propuesta"]
        ops = [d for d in (15, 30, 60, 90) if d < hay - 1]
        if not ops:
            return [], None, ""
        ideal = {"amv": 30, "viaje": 30, "mezcla": 60, "cinematico": 60, "vlog": 60, "motion": 60}.get(est, 30)
        moms = [m for v in pend["videos"] for m in (self.mapas.get(v) or {}).get("momentos") or [] if (m.get("intensidad") or 0) >= 7]
        if pend["que"] == "mejor" and moms:
            suma = sum(max(0, float(m["fin"]) - float(m["inicio"])) for m in moms)
            caben = [d for d in ops if d <= max(15, suma)]
            rec = max([d for d in caben if d <= ideal] or caben[:1] or ops[:1])
            motivo = f"hay {len(moms)} momentos fuertes que suman unos {_s(suma)}"
        else:
            rec = max([d for d in ops if d <= ideal] or ops[:1])
            motivo = f"hay {_s(hay)} de material"
        por_estilo = {"amv": "un AMV corto engancha más", "viaje": "así no se hace largo", "cinematico": "da tiempo a que se entienda la escena",
                      "mezcla": "caben el diálogo y la acción", "vlog": "da tiempo a contar el día", "motion": "da tiempo a explicar la idea"}
        return ops, rec, f"{motivo} y {por_estilo.get(est, 'funciona bien en redes')}."

    # ------------------------------------------------------------------ los mejores momentos
    def _candidatos_momentos(self):
        """Todos los momentos buenos, del más fuerte al menos -> [{"ruta", "desde", "hasta", "que", "fuerza"}]."""
        out = []
        for v in self._pendiente["videos"]:
            mapa = self.mapas.get(v) or {}
            total = float(mapa.get("duracion") or 0)
            for m in mapa.get("momentos") or []:
                a, b = max(0.0, float(m["inicio"])), min(total, float(m["fin"]))
                if b - a >= 1:
                    out.append({"ruta": v, "desde": a, "hasta": b, "que": str(m.get("que_pasa") or ""), "fuerza": float(m.get("intensidad") or 5)})
            if len(mapa.get("momentos") or []) < 12:         # además de los que vio Gemini, los golpes medidos (sonido + movimiento)
                from tools import golpes
                try:
                    medidos = golpes.momentos(v, n=24, min_sep=6.0, min_mov=0.3)
                except Exception:  # noqa: BLE001
                    medidos = []
                for k, g in enumerate(medidos):
                    a, b = max(0.0, g["t"] - 2.5), min(total, g["t"] + 3.5)
                    if b - a >= 2 and all(o["ruta"] != v or b <= o["desde"] or a >= o["hasta"] for o in out):
                        out.append({"ruta": v, "desde": round(a, 1), "hasta": round(b, 1), "que": "", "fuerza": 5 - k * 0.1})
        return sorted(out, key=lambda m: -m["fuerza"])

    def _elegir_momentos(self, dur, evitar=()):
        """Los más fuertes que hagan falta para esa duración (con material de sobra para poder cortar), en orden."""
        def ya(m, lista):
            return any(m["ruta"] == e["ruta"] and m["desde"] < e["hasta"] and m["hasta"] > e["desde"] for e in lista)
        todos = self._candidatos_momentos()
        nuevos = [m for m in todos if not ya(m, evitar)]
        cands = nuevos + [m for m in todos if ya(m, evitar)]
        if evitar and not nuevos:
            self.notas.append("no encontré otros momentos fuertes: vuelvo a los de antes")
        if not dur:
            fuertes = [m for m in cands if m["fuerza"] >= 7] or cands[:6]
            return sorted(fuertes[:12], key=lambda m: (m["ruta"], m["desde"]))
        tope = max(6.0, dur / 2.5)
        out, suma = [], 0.0
        for m in cands:
            if suma >= dur * 1.5 and len(out) >= 3 or len(out) >= 14:
                break
            m = dict(m, hasta=round(min(m["hasta"], m["desde"] + tope), 1))
            out.append(m)
            suma += m["hasta"] - m["desde"]
        return sorted(out, key=lambda m: (m["ruta"], m["desde"]))

    def _tocar_momento(self, verbo, n):
        pend = self._pendiente
        ms = pend["momentos"]
        if not 1 <= n <= len(ms):
            return "", f"No hay momento {n}. " + self._ensenar_momentos()
        fuera = ms.pop(n - 1)
        pend.setdefault("vistos", []).append(fuera)
        if verbo == "cambia":
            otro = next((m for m in self._candidatos_momentos() if not any(
                m["ruta"] == e["ruta"] and m["desde"] < e["hasta"] and m["hasta"] > e["desde"] for e in ms + pend["vistos"])), None)
            if otro:
                ms.append(otro)
                ms.sort(key=lambda m: (m["ruta"], m["desde"]))
            else:
                self.notas.append("no quedan otros momentos fuertes, así que solo lo quité")
        if not ms:
            pend["momentos"] = None
        return self._avanzar()

    def _ensenar_momentos(self):
        from concurrent.futures import ThreadPoolExecutor
        from tools import seleccion as SEL
        from tools.agente_editor import RAIZ
        ms = self._pendiente["momentos"]
        carpeta = RAIZ / "edicion_cache" / "momentos"
        carpeta.mkdir(parents=True, exist_ok=True)

        def una(x):
            n, m = x
            t = (m["desde"] + m["hasta"]) / 2
            png = carpeta / (hashlib.md5(f"{m['ruta']}|{t:.2f}".encode()).hexdigest()[:12] + ".jpg")
            if not png.is_file():
                im = SEL._miniatura(m["ruta"], t)
                if im is not None:
                    im.save(png, quality=85)
            return {"n": n, "png": str(png), "t": m["desde"], "id": "", "pie": _mmss(m["desde"]),
                    "ayuda": f"{_mmss(m['desde'])}–{_mmss(m['hasta'])} {m['que']}".strip()}
        with ThreadPoolExecutor(3) as ex:
            self._cartas = list(ex.map(una, enumerate(ms, 1)))
        suma = sum(m["hasta"] - m["desde"] for m in ms)
        dur = self._pendiente.get("dur")
        lista = "\n".join(f"{n}. {_mmss(m['desde'])}–{_mmss(m['hasta'])} {m['que'] or 'mucho movimiento y golpe de sonido'}"
                          for n, m in enumerate(ms, 1))
        self._opciones = [_b("✅ Sí, con estos", "Sí, con esos momentos"), _b("🔄 Busca otros", "Busca otros momentos")]
        return (f"Estos son los mejores momentos que encontré ({_s(suma)}" + (f", de ahí saco los {_s(dur)}" if dur else "") +
                f"):\n{lista}\n¿Uso estos? Con ✕ quitas uno y con ↻ lo cambias.")

    def _parte_por_nombre(self, x):
        """«cuando Sendo se levanta» -> el tramo de ese momento; «el final» / «el principio» también valen."""
        total = self._pendiente["total"]
        if re.search(r"\b(el final|al final)\b", x):
            return [max(0.0, total - min(60.0, total / 4)), total]
        if re.search(r"\b(el principio|el inicio|el comienzo|la intro)\b", x):
            return [0.0, min(60.0, total / 4)]
        pal = {w[:5] for w in x.split() if len(w) > 3 and w not in _VACIAS}
        mejor, ini = (0, None), 0.0
        for v in self._pendiente["videos"]:
            mapa = self.mapas.get(v) or {}
            for m in mapa.get("momentos") or []:
                n = len(pal & {w[:5] for w in _x(m.get("que_pasa")).split()})
                if n > mejor[0]:
                    mejor = (n, [ini + max(0.0, float(m["inicio"]) - 1), ini + float(m["fin"]) + 1])
            ini += float(mapa.get("duracion") or 0)
        return mejor[1] if mejor[0] >= min(2, len(pal)) and mejor[0] else None

    # ------------------------------------------------------------------ que el plan respete lo elegido
    def _texto_alcance(self, videos):
        """Lo elegido, para el prompt del plan."""
        a = self._alcance
        if not a:
            return ""
        t = "\n\nLO QUE ELIGIÓ EL USUARIO (manda sobre todo lo demás):"
        if a["que"] == "completo":
            return t + " el video COMPLETO: un solo clip por archivo, de principio a fin, sin cortar nada."
        if a["tramos"]:
            t += " usa SOLO estos tramos del original: " + "; ".join(
                f"archivo {videos.index(r) + 1 if r in videos else 1} de {x:.1f} a {y:.1f}" for r, x, y in a["tramos"]) + "."
        if a["dur"]:
            t += f" Los clips tienen que SUMAR {a['dur']:.0f} segundos."
        return t

    def _ajustar_alcance(self, plan, mapas, estirar=True):
        """Los clips del plan, dentro de lo elegido y con la duración pedida. Los textos y efectos siguen a su momento
        del video original."""
        al = self._alcance
        if not al or not isinstance(plan.get("clips"), list) or not plan["clips"]:
            return
        rutas = [v for v, _m in mapas]
        topes = [float(m.get("duracion") or 0) for _v, m in mapas]
        viejos = []
        for c in plan["clips"]:
            try:
                i = max(0, min(len(mapas) - 1, int(c.get("archivo") or 1) - 1))
                viejos.append([i, float(c["desde"]), min(float(c["hasta"]), topes[i])])
            except (KeyError, TypeError, ValueError):
                viejos.append([0, 0.0, 0.0])
        if al["que"] == "completo":
            nuevos = [[i, 0.0, t, 0.0, t] for i, t in enumerate(topes)]
            plan["rafaga_drop"], plan["camara_lenta"], plan["transiciones"] = None, [], []
        else:
            perm = [[rutas.index(r) if r in rutas else 0, a, b] for r, a, b in al["tramos"] or []] or \
                [[i, 0.0, t] for i, t in enumerate(topes)]
            nuevos = []
            for i, a, b in viejos:                                   # cada clip, dentro del tramo permitido que más toca
                if b - a < 0.2:
                    continue
                dentro = max(perm, key=lambda p: min(b, p[2]) - max(a, p[1]) if p[0] == i else -1e9)
                x, y = max(a, dentro[1]), min(b, dentro[2])
                if dentro[0] == i and y - x >= 0.4:
                    nuevos.append([i, x, y, dentro[1], dentro[2]])
            total = sum(y - x for _i, x, y, _l, _h in nuevos)
            obj = al["dur"] or total
            for i, lo, hi in perm:                                   # falta: lo que quede sin usar de los tramos elegidos
                if total >= obj - 0.3:
                    break
                libres, t = [], lo
                for _i, x, y, _l, _h in sorted(n for n in nuevos if n[0] == i and n[1] >= lo - 0.01 and n[2] <= hi + 0.01):
                    libres.append((t, x))
                    t = max(t, y)
                for x, y in libres + [(t, hi)]:
                    if y - x >= 1.0 and total < obj - 0.3:
                        y = min(y, x + max(1.0, obj - total))
                        nuevos.append([i, x, y, lo, hi])
                        total += y - x
                nuevos.sort()
            if total > obj + 0.3 and total:                           # sobra
                if estirar:
                    for n in nuevos:
                        medio, centro = (n[2] - n[1]) * obj / total / 2, (n[1] + n[2]) / 2
                        n[1], n[2] = centro - medio, centro + medio
                else:                                                # con diálogo: fuera los planos menos fuertes, enteros
                    def fuerza(n):
                        return max([float(m.get("intensidad") or 0) for m in mapas[n[0]][1].get("momentos") or []
                                    if float(m["inicio"]) < n[2] and float(m["fin"]) > n[1]] or [0])
                    for n in sorted(nuevos, key=fuerza):
                        largo = n[2] - n[1]
                        if total - obj <= 0.3 or len(nuevos) == 1:
                            break
                        if largo <= total - obj:
                            nuevos.remove(n)
                            total -= largo
                        elif largo - (total - obj) >= 1.2:
                            n[2] -= total - obj
                            total = obj
        if not nuevos:
            raise ErrorEdicion("no pude sacar clips de la parte que elegiste")

        def donde(k, en):
            """(clip viejo, segundo dentro) -> (clip nuevo, segundo dentro) del mismo instante del video, o None."""
            if not 0 <= k < len(viejos):
                return None
            i, a, _b2 = viejos[k]
            for j, n in enumerate(nuevos):
                if n[0] == i and n[1] - 0.05 <= a + en < n[2]:
                    return j, max(0.0, a + en - n[1])
            return min(k, len(nuevos) - 1), 0.1                     # su instante ya no está: al clip que toca por orden
        for clave in ("textos", "efectos", "camara_lenta"):
            for t in plan.get(clave) or []:
                try:
                    d = donde(int(t.get("clip") or 0), float(t.get("en") or 0))
                except (TypeError, ValueError):
                    d = None
                t["clip"], t["en"] = (d[0], round(d[1], 2)) if d else (0, 0.1)
        mu = plan.get("musica")
        if isinstance(mu, dict) and mu.get("drop_en_clip") is not None:
            try:
                mu["drop_en_clip"] = donde(int(mu["drop_en_clip"]), 0.0)[0]
            except (TypeError, ValueError):
                mu["drop_en_clip"] = None
        plan["clips"] = [{"archivo": i + 1, "desde": round(x, 2), "hasta": round(y, 2), "velocidad": 1} for i, x, y, _l, _h in nuevos]

    def _permitido(self, ruta, t):
        """¿Ese segundo del video está en lo que eligió el usuario?"""
        al = (self.proyecto.d.get("alcance") if self.proyecto is not None else None) or {}
        return not al.get("tramos") or any(r == ruta and a - 0.3 <= t <= b + 0.3 for r, a, b in al["tramos"])

    def _golpes(self, ruta, n, **k):
        """golpes.momentos, pero solo en los tramos que eligió el usuario."""
        from tools import golpes
        al = (self.proyecto.d.get("alcance") if self.proyecto is not None else None) or {}
        suyos = [(a, b) for r, a, b in al.get("tramos") or [] if r == ruta]
        if not al.get("tramos"):
            return golpes.momentos(ruta, n=n, **k)
        out = [g for a, b in suyos for g in golpes.momentos(ruta, n=n, desde=a, hasta=b, **k)]
        return sorted(out, key=lambda g: -g["fuerza"])[:n]


def _mmss(t):
    t = int(round(float(t)))
    return f"{t // 60}:{t % 60:02d}"
