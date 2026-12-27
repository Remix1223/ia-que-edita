"""
«EDITA EL MÍO COMO ESTE»: la conversación y el edit que sigue un video de ejemplo. Es una parte de AgenteEditor
(tools/agente_editor.py); el análisis del ejemplo vive en tools/ejemplo.py.

Pasos: cuál es el ejemplo y cuál el tuyo (si hay duda, pregunta) -> analizarlo (1 petición) -> «¿Lo hago así?» ->
música si falta -> edit (1 plan) -> medirlo, compararlo y corregir (0 peticiones) -> «¿Lo guardo como estilo nuevo?».
El video de ejemplo nunca entra en self.adjuntos ni en el proyecto: sus imágenes no se pueden usar en tu edit.
"""
import re
from pathlib import Path

from tools import cerebro as CB
from tools import ejemplo as EJ
from tools import memoria as MEM
from tools import prompt_luna as PL
from tools.proyecto import EXT_AUDIO, EXT_VIDEO, ErrorEdicion

SI = r"^(si|dale|ok|okay|va|claro|perfecto|hazlo|asi|vale|listo|me gusta|sip)\b"
CAMBIOS = [("⚡ Más rápido", "Ejemplo más rápido"), ("🐢 Más lento", "Ejemplo más lento"),
           ("🔤 Sin texto", "Ejemplo sin texto"), ("✨ Sin efectos", "Ejemplo sin efectos"),
           ("🔊 Sin sonidos", "Ejemplo sin efectos de sonido"), ("🎨 Con mis colores", "Ejemplo sin color"),
           ("🎵 Con otra música", "Ejemplo con otra música")]


def _b(texto, valor):
    return {"texto": texto, "valor": valor, "accion": None}


def _repartir(puntos, n):
    """n puntos bien repartidos de la lista."""
    puntos = sorted(puntos)
    if n <= 0 or not puntos:
        return []
    if n >= len(puntos):
        return puntos
    return [puntos[int((i + 0.5) * len(puntos) / n)] for i in range(n)]


class FlujoEjemplo:
    _ej = None                    # {"paso", "ejemplos", "mios", "pedido", "pl", "musica", ...} mientras se conversa
    _ej_ultimo = None             # la última plantilla sacada de un ejemplo («como el ejemplo pero con otra música»)
    _ejemplo = None               # la plantilla que manda en el edit que se está armando
    _ej_modo = "cortes"           # cortes | voz (se sigue lo que dicen) | motion
    _ej_palabra = None
    _imagen_turno = None          # cuadros del ejemplo al lado de los tuyos

    # ================================================================== conversación
    def _turno_ejemplo(self, texto, nuevos):
        """-> (respuesta, pregunta) si este mensaje va de un ejemplo; None = que siga el flujo normal."""
        x = EJ._n(texto)
        videos = [a for a in nuevos if a.lower().endswith(EXT_VIDEO)]
        audio = any(a.lower().endswith(EXT_AUDIO) for a in nuevos)
        links = EJ.links(texto)
        de_ej = [k["url"] for k in links if k["rol"] == "ejemplo"]
        quiere = EJ.pide(texto, bool(videos or de_ej))
        paso = (self._ej or {}).get("paso")
        # --- guardar el estilo
        r = self._ej_guardar(texto, x, paso, bool(nuevos))
        if r is not None:
            return r
        # --- un estilo que guardaste antes
        pl, falta = EJ.estilo_pedido(texto)
        if pl is None and falta and EJ.mis_estilos():
            nombres = list(EJ.mis_estilos())
            self._opciones = [_b(f"🎬 {n}", f"Hazlo con mi estilo {n}") for n in nombres[:8]]
            if videos:
                self._por_editar = videos
            return "", f"No tengo ningún estilo guardado con ese nombre. Tengo {', '.join(f'«{n}»' for n in nombres)}. ¿Cuál uso?"
        if pl is not None:
            mios = videos or self._mis_videos()
            _s, quitar, musica = EJ.partes_pedidas(texto)
            self._ej = {"paso": "falta_mio", "ejemplos": [], "mios": mios, "pedido": texto,
                        "pl": EJ.quitar(pl, quitar) if quitar else pl, "musica": musica, "directo": True}
            self._ej_links_musica(links)
            return self._ej_avanzar()
        # --- respondiendo a lo que pregunté
        if paso == "cual" and not nuevos:
            m = re.search(r"\b(\d+)\b", x)
            i = int(m.group(1)) - 1 if m else EJ.cual_es(texto, self._ej["dudosos"])
            if i is not None and 0 <= i < len(self._ej["dudosos"]):
                d = self._ej.pop("dudosos")
                self._ej.update(ejemplos=[(d[i], set())], mios=[v for k, v in enumerate(d) if k != i], paso="falta_mio")
                return self._ej_avanzar()
        if paso == "falta_ejemplo" and (videos or de_ej):
            self._ej.update(ejemplos=[((de_ej or videos)[0], self._ej.get("solo") or set())], paso="falta_mio")
            if de_ej and videos:
                self._ej["mios"] = videos
            return self._ej_avanzar()
        if paso == "falta_mio" and videos and not quiere:
            self._ej["mios"] = videos
            return self._ej_avanzar()
        if paso == "confirmar" and not (quiere and (videos or de_ej)):
            return self._ej_confirmando(texto, x, videos, links, audio)
        # --- «con la misma canción» cuando ya está eligiendo música
        pend = self._pendiente
        if pend and pend.get("ejemplo") and EJ.partes_pedidas(texto)[2] == "misma":
            hecho, duda = self._misma_cancion(pend["ejemplo"])
            if not hecho:
                return "", duda
            self._pendiente = None
            return self._planificar_ejemplo(pend["pedido"], pend["videos"], pend["ejemplo"])
        if quiere:
            return self._ej_nuevo(texto, x, videos, de_ej, links, audio)
        if self._ej and paso != "guardar" and (nuevos or paso != "cual"):
            self._ej = None                              # cambió de tema
        return None

    def _mis_videos(self):
        """Los videos tuyos que ya hay: los del proyecto, los de la pregunta pendiente o los que mandaste."""
        if self.proyecto is not None:
            propia = str(self.proyecto.carpeta).lower()
            v = [m["ruta"] for m in self.proyecto.d["medios"].values()
                 if m["ruta"].lower().endswith(EXT_VIDEO) and not m["ruta"].lower().startswith(propia)]
            if v:
                return v
        if self._pendiente:
            return list(self._pendiente["videos"])
        return self._por_editar or [a for a in self.adjuntos if a.lower().endswith(EXT_VIDEO)][-3:]

    def _ej_links_musica(self, links):
        url = next((k["url"] for k in links if k["rol"] == "musica"), None)
        if url:
            self._ej["url_musica"] = url

    def _ej_nuevo(self, texto, x, videos, de_ej, links, audio=False):
        solo, quitar, musica = EJ.partes_pedidas(texto)
        previos = self._mis_videos()
        ultimo = (self._ej or {}).get("pl") or (self.proyecto.d.get("ejemplo") if self.proyecto is not None else None) \
            or self._ej_ultimo
        ej = {"paso": "falta_mio", "ejemplos": [], "mios": [], "pedido": texto, "pl": None, "musica": musica,
              "quitar": quitar, "solo": solo}
        # «el texto como este otro» se suma al ejemplo que ya había; «SOLO el ritmo de este» parte de mi estilo
        if solo and ultimo and not re.search(r"\b(solo|solamente|unicamente)\b", x):
            ej["sobre"] = ultimo
        if len(de_ej) >= 2:
            trozos = re.split(r"https?://\S+", texto)
            ej["ejemplos"] = [(u, EJ._nombra_partes(EJ._n(trozos[i])) - {"musica"} if i < len(trozos) else set())
                              for i, u in enumerate(de_ej[:2])]
            ej["mios"] = videos or previos
        elif de_ej:
            ej.update(ejemplos=[(de_ej[0], solo)], mios=videos or previos)
        elif len(videos) >= 2:
            i = EJ.cual_es(texto, videos)
            self._ej = ej
            self._ej_links_musica(links)
            if i is None:
                ej.update(paso="cual", dudosos=videos[:6])
                self._opciones = [_b(f"🎬 {k + 1}. {Path(v).name[:44]}", f"El ejemplo es el video {k + 1}")
                                  for k, v in enumerate(videos[:6])]
                return "", "Me mandaste varios videos. ¿Cuál es el EJEMPLO (el que quiero imitar)? Los demás son los tuyos."
            ej.update(ejemplos=[(videos[i], solo)], mios=[v for k, v in enumerate(videos) if k != i])
        elif len(videos) == 1:
            if ultimo and not solo and re.search(r"\b(como|igual que|con) (el|la|mi) (ejemplo|referencia)\b", x) and \
                    not re.search(r"\b(este|esta) (es|de|como)\b", x):
                ej.update(mios=videos, pl=ultimo)          # «edita este como el ejemplo»: el video nuevo es el tuyo
            else:
                ej.update(ejemplos=[(videos[0], solo)], mios=[v for v in previos if v != videos[0]])
        elif ultimo:
            ej.update(pl=ultimo, mios=previos)             # «como el ejemplo pero con otra música»
            if solo:
                ej.update(sobre=None, ejemplos=[(ultimo, solo)], pl=None)
        else:
            ej["paso"] = "falta_ejemplo"
            self._ej = ej
            return "", "Mándame el video de ejemplo: el archivo con 📎 o el link de TikTok, Instagram o YouTube."
        self._ej = ej
        self._ej_links_musica(links)
        if self.proyecto is not None and ej["mios"] and ej["mios"] != previos and not audio:
            self.adjuntos = [a for a in self.adjuntos if not a.lower().endswith(EXT_AUDIO)]    # la canción era de otro video
        return self._ej_avanzar()

    def _ej_avanzar(self):
        """Si ya sé cuál es el ejemplo y cuál el tuyo: lo analizo y pregunto. Si falta el tuyo, lo pido."""
        ej = self._ej
        if not ej["mios"]:
            ej["paso"] = "falta_mio"
            return "", ("Tengo el ejemplo. Ahora mándame TU video (con 📎), el que quieres editar así." if ej["ejemplos"]
                        else "¿Qué video edito con ese estilo? Mándamelo con 📎.")
        self._pendiente = None
        for m in ej["mios"]:
            if m not in self.adjuntos:
                self.adjuntos.append(m)
        fuera = {str(e[0]) for e in ej["ejemplos"]}
        self.adjuntos = [a for a in self.adjuntos if a not in fuera]
        if ej.get("pl") is None:
            ej["pl"] = self._ej_plantilla(ej)
        if ej.get("quitar"):
            ej["pl"] = EJ.quitar(ej["pl"], ej.pop("quitar"))
        self._ej_ultimo = ej["pl"]
        return self._ej_lanzar() if ej.get("directo") else self._ej_preguntar()

    def _ej_plantilla(self, ej):
        """Analiza el ejemplo (o los dos) y arma la plantilla temporal, con las partes que pidió de cada uno."""
        pls = []
        for fuente, partes in ej["ejemplos"]:
            if isinstance(fuente, dict):
                pls.append((fuente, partes))
                continue
            datos = None
            if str(fuente).startswith("http"):
                try:
                    fuente, datos = EJ.bajar(fuente, self._estado)
                except RuntimeError as e:
                    self._ej = None
                    raise ErrorEdicion(str(e)) from e
            pls.append((EJ.plantilla(EJ.analizar(fuente, self._estado, self.peticiones, datos)), partes))
        pl, partes = pls[0]
        if len(pls) == 2:
            return EJ.mezclar(pl, pls[1][0], pls[1][1] or ({"texto", "color", "efectos", "sonidos", "final"} - partes))
        if partes:
            sobre = ej.get("sobre")
            if sobre is None:                              # «solo el ritmo»: lo demás, del estilo que le va a TU video
                from tools.agente_editor import _proponer_estilo
                r = self.ejecutar("analizar_video", {"archivo": ej["mios"][0]})
                sobre = EJ.de_base(_proponer_estilo(r if r["ok"] else {})[0])
                sobre["ejemplo"].update({k: pl["ejemplo"][k] for k in ("musica",)})
            sobre = dict(sobre, cancion=pl.get("cancion") or sobre.get("cancion"))
            return EJ.mezclar(sobre, pl, partes)
        return pl

    def _ej_preguntar(self, antes=""):
        ej = self._ej
        ej["paso"] = "confirmar"
        pl = ej["pl"]
        cab = f"Esto entendí del ejemplo{' (es una grabación de CapCut: miré solo la vista previa)' if pl.get('captura') else ''}:"
        extra = ""
        if len({o["nombre"] for o in pl["origen"].values()}) > 1:
            por = {}
            for p, o in pl["origen"].items():
                if p != "musica":
                    por.setdefault(o["nombre"], []).append(p)
            extra = "\nMezclo: " + "; ".join(f"{', '.join(v)} de «{k}»" for k, v in por.items()) + "."
        if pl.get("sin_ver"):
            self.notas.append("no pude mirar el ejemplo con mis ojos (sin cuota de Gemini ahora); lo medí en tu PC, así "
                              "que el tipo de letra y las animaciones salen de mi estilo más parecido")
        self._opciones = [_b("✅ Sí, hazlo así", "Sí, hazlo como el ejemplo")]
        if pl.get("cancion") and ej.get("musica") is None:
            self._opciones.append(_b("🎵 Sí, con la misma canción", "Sí, con la misma canción del ejemplo"))
        self._opciones.append(_b("✏️ Cambia algo", "Cambia algo del ejemplo"))
        return antes, f"{cab}\n{EJ.resumen(pl)}{extra}\n¿Lo hago así?"

    def _ej_confirmando(self, texto, x, videos, links, audio):
        ej = self._ej
        if re.search(r"^(no|cancela|olvidalo|dejalo)( gracias| ya)?$", x):
            self._ej = None
            return "Vale, no lo hago. Tu video sigue aquí para cuando quieras.", ""
        if re.match(r"^cambia algo\b", x):
            self._opciones = [_b(t, v) for t, v in CAMBIOS]
            return "", "¿Qué cambio? Toca una opción o escríbemelo (por ejemplo «sin texto» o «más lento»)."
        cambio = bool(videos or audio)
        if videos:
            ej["mios"] = videos
            self.adjuntos += [v for v in videos if v not in self.adjuntos]
        self._ej_links_musica(links)
        cambio |= any(k["rol"] == "musica" for k in links) or bool(links)
        if links and "url_musica" not in ej:
            ej["url_musica"] = links[0]["url"]             # un link suelto aquí solo puede ser la canción
        _solo, quitar, musica = EJ.partes_pedidas(texto)
        if quitar:
            ej["pl"] = EJ.quitar(ej["pl"], quitar)
        if musica:
            ej["musica"] = musica
        m = re.search(r"\b(?:mas|muy) (rapido|lento|calmado)\b", x)
        if m:
            import copy
            ej["pl"] = copy.deepcopy(ej["pl"])
            ri = ej["pl"]["ejemplo"]["ritmo"]
            ri["escala"] = round(max(0.4, min(2.5, ri["escala"] * (0.75 if m.group(1) == "rapido" else 1.35))), 3)
        from tools.agente_editor import _pedido_cancion
        dicha = _pedido_cancion(texto) if not (musica or links or quitar or m) else None
        if dicha:
            ej["cancion"] = dicha
        cambio = cambio or bool(quitar or musica or m or dicha)
        self._ej_ultimo = ej["pl"]
        if re.match(SI, x) or dicha:
            return self._ej_lanzar()
        if not cambio:
            ej["pedido"] += f" — {texto}"                   # un detalle más para el plan («que salga más mi perro»)
        return self._ej_preguntar("Cambiado." if cambio else "Anotado.")

    # ------------------------------------------------------------------ música y a editar
    def _ej_lanzar(self):
        ej, self._ej = self._ej, None
        pl, mios, pedido = ej["pl"], ej["mios"], ej["pedido"]
        mus = ej.get("musica")

        def con_audio():
            return any(a.lower().endswith(EXT_AUDIO) for a in self.adjuntos)
        if mus in ("otra", "misma") or ej.get("url_musica") or ej.get("cancion"):
            self.adjuntos = [a for a in self.adjuntos if not a.lower().endswith(EXT_AUDIO)]
        duda = None
        if ej.get("url_musica"):
            self._bajar_para_edit(ej["url_musica"])
        elif ej.get("cancion"):
            _ok, duda = self._cancion_por_nombre(ej["cancion"])
        elif mus == "misma":
            _ok, duda = self._misma_cancion(pl)
        sin = mus == "sin" or (mus is None and not pl["ejemplo"]["musica"] and not con_audio())
        if con_audio() or sin:
            self._sin_musica = sin and not con_audio() or mus == "sin"
            return self._planificar_ejemplo(pedido, mios, pl)
        r = self.ejecutar("analizar_video", {"archivo": mios[0]})
        base = pl["base"]
        self._pendiente = {"videos": mios, "pedido": pedido, "propuesta": base, "estilo": base, "sin_musica": False,
                           "ejemplo": pl}
        if duda:
            return "", duda
        pregunta = self._recomendar_tres(r if r["ok"] else {})
        if pl.get("cancion") and mus != "otra":
            self._opciones.insert(0, _b("🎵 La misma del ejemplo", "Con la misma canción del ejemplo"))
        return "Perfecto, lo hago así.", pregunta

    def _misma_cancion(self, pl):
        """La canción del ejemplo, buscada en YouTube por su nombre (nunca se saca el audio del ejemplo)."""
        c = pl.get("cancion")
        if not c:
            self._opciones = self._botones_musica()
            return False, "No reconozco la canción del ejemplo. Dime cómo se llama o elige otra opción."
        nombre = f"{c['titulo']} {c.get('artista') or ''}".strip()
        self.adjuntos = [a for a in self.adjuntos if not a.lower().endswith(EXT_AUDIO)]
        if c.get("segura"):
            return self._cancion_por_nombre(nombre)
        r = self.ejecutar("buscar_musica", {"consulta": nombre})
        quien = f"«{c['titulo']}»" + (f" de {c['artista']}" if c.get("artista") else "")
        self._opciones = self._botones_musica()
        if not r["ok"]:
            return False, f"Creo que es {quien}, pero no la encontré en YouTube. ¿Cuál uso?"
        self._opciones = [_b(f"🎵 {o['titulo'][:40]} · {o['canal'][:20]}", f"Usa {o['url']}") for o in r["opciones"]] \
            + self._opciones
        return False, f"Creo que la del ejemplo es {quien}, pero no estoy segura. ¿Es una de estas?"

    # ------------------------------------------------------------------ guardar como estilo
    def _ej_guardar(self, texto, x, paso, trae_archivos):
        pl = self.proyecto.d.get("ejemplo") if self.proyecto is not None else None
        if paso == "nombre":
            nombre = re.sub(r"^\W*(ll[aá]ma(lo|le)|se llama|ponle(?: de nombre)?|gu[aá]rdalo como|con el nombre(?: de)?|que se llame)\s+",
                            "", texto.strip(), flags=re.I).strip(" «»\"'.")
            if re.match(r"^(no|cancela|mejor no|no lo guardes)\b", x):
                self._ej = None
                return "Vale, no lo guardo.", ""
            if trae_archivos or not nombre or len(nombre.split()) > 7 or self._es_boton(x) or pl is None:
                self._ej = None
                return None
            return self._ej_guardar_como(pl, nombre)
        if pl is None:
            return None
        if re.match(r"^no lo guardes\b", x) or paso == "guardar" and x in ("no", "no gracias"):
            self._ej = None
            return "Vale, no lo guardo. El edit sigue abierto por si quieres cambiar algo.", ""
        m = re.match(r"^(?:si )?guarda(?:lo|r)?\b.*\b(?:estilo(?: nuevo)?|plantilla)\b(.*)$|^guardalo como (.+)$", x)
        if m or paso == "guardar" and x in ("si", "si guardalo", "dale", "guardalo"):
            k = re.search(r"\b(?:como|llamado|nombre)\s+(?:estilo\s+)?(?!estilo)(.+)$", texto.strip(), flags=re.I)
            nombre = k.group(1).strip(" «»\"'.") if k else ""
            if nombre and EJ._n(nombre) not in ("estilo", "nuevo", "estilo nuevo", "plantilla", "un estilo nuevo"):
                return self._ej_guardar_como(pl, re.sub(r"^(un )?(estilo|plantilla) (nuev[oa] )?(llamad[oa] )?", "", nombre, flags=re.I))
            self._ej = {"paso": "nombre"}
            return "", "¿Qué nombre le pongo? Por ejemplo: vlog Tokio."
        return None

    def _ej_guardar_como(self, pl, nombre):
        try:
            f, ya = EJ.guardar(pl, nombre)
        except ValueError as e:
            self._ej = {"paso": "nombre"}
            return "", str(e)[0].upper() + str(e)[1:] + "."
        self._ej = None
        return (f"Listo, {'actualicé' if ya else 'guardé'} el estilo «{nombre}» (plantillas/{f.name}). La próxima vez mándame un "
                f"video y dime «hazlo con mi estilo {nombre}»."), ""

    # ================================================================== el edit
    def _planificar_ejemplo(self, pedido, videos, pl):
        """Edit con la plantilla del ejemplo: 1 petición para el plan + 1 para revisarlo; medir y corregir, 0."""
        from tools.agente_editor import CONTRATO_PLAN, PALABRAS_ESTILO
        self._ejemplo = pl
        self._pedido = pedido
        mapas = []
        try:
            for v in videos:
                r = self.ejecutar("analizar_video", {"archivo": v})
                if not r["ok"]:
                    raise ErrorEdicion(f"no pude analizar «{Path(v).name}»: {r['error']}")
                mapas.append((v, r))
            m0 = mapas[0][1]
            dur = self._ej_duracion(pl, pedido, mapas)
            partes = PL.elegir(m0.get("tipo"), m0.get("juego"), m0.get("ambiente"), PALABRAS_ESTILO[pl["base"]])
            lista = "\n".join(f"{i + 1}. «{Path(v).name}» (DURA {m.get('duracion')} s: ningún «desde»/«hasta» puede pasar de "
                              f"ahí): {self._mapa_prompt(v, m)}" for i, (v, m) in enumerate(mapas))
            limpio = re.sub(r"https?://\S+", "", pedido)
            usuario = (f"PEDIDO DEL USUARIO: {limpio}\n\nVIDEOS (mapa de cada uno):\n{lista}{EJ.para_prompt(pl, dur)}\n\n"
                       "Devuelve el JSON del plan.")
            self._estado("Luna está planeando el edit…")
            plan = self._ia(PL.componer(partes) + "\n" + CONTRATO_PLAN, usuario, 3500)
            self._ej_adaptar_plan(plan, pl, mapas, dur, limpio)
            self._estilo_turno = "ejemplo"
            self._aplicar_plan(plan, [v for v, _m in mapas])
            p = self._p()
            p.d.update(estilo_luna="ejemplo", ejemplo=pl)
            p.guardar()
            if self._ej_modo == "motion":
                self.ejecutar("plantilla_motion", {})
            palabra = (plan.get("final") or {}).get("palabra") if isinstance(plan.get("final"), dict) else None
            self.ejecutar("vestir_ejemplo", {"palabra_final": palabra or self._ej_palabra})
            if self.ejecutar("preview", {})["ok"]:
                self._ajustar_al_ejemplo()
                self._revisar()
                self._ej_comparacion_final()
                self._ej = {"paso": "guardar"}
                self._opciones = [_b("💾 Sí, guárdalo", "Guárdalo como estilo nuevo"), _b("No, gracias", "No lo guardes")]
                return "", "¿Lo guardo como estilo nuevo?"
            return "", ""
        finally:
            self._ejemplo = None

    def _ej_duracion(self, pl, pedido, mapas):
        hay = sum(float(m.get("duracion") or 0) for _v, m in mapas)
        m = re.search(r"\b(\d{1,3}) ?(?:s|seg|segs|segundos)\b", EJ._n(re.sub(r"https?://\S+", "", pedido)))
        quiere = float(m.group(1)) if m else pl["ejemplo"]["ritmo"]["dur"]
        return round(max(5.0, min(quiere, 90.0, hay * 0.95)), 1)

    def _ej_adaptar_plan(self, plan, pl, mapas, dur, pedido):
        """El plan de la IA, sin lo que pone el código (efectos, cortes, final…) y con la duración del ejemplo."""
        r = pl["ejemplo"]
        x = EJ._n(pedido)
        frases = sum(len(m.get("frases") or []) for _v, m in mapas)
        self._ej_palabra = (plan.get("final") or {}).get("palabra") if isinstance(plan.get("final"), dict) else None
        plan.update(rafaga_drop=None, golpes_al_ritmo=None, transiciones=[], efectos=[], camara_lenta=[], subtitulos=None,
                    final=None, pregunta="")
        pidio = re.search(r"\b(vertical|horizontal|cuadrado)\b", x)
        plan["formato"] = pidio.group(1) if pidio else r["formato"]
        plan["relleno"] = "desenfoque" if r["franja"] else "seguir"
        if not isinstance(plan.get("clips"), list) or not plan["clips"]:
            raise ErrorEdicion("la IA no devolvió ningún clip en el plan")
        if r["texto"]["que"] not in ("frases", "titulos"):
            plan["textos"] = []
        for t in plan.get("textos") or []:
            t["texto"] = EJ._sin_marcas(t.get("texto"))
        plan["textos"] = [t for t in plan.get("textos") or [] if t["texto"]]
        # ejemplo con motion graphics y alguien hablando: la charla entera; con voz y planos largos: se sigue lo que dice
        self._ej_modo = "cortes"
        if r["efectos"]["graficos"] and pl["base"] == "motion":
            if frases >= 3:
                self._ej_modo = "motion"
                plan["clips"] = [{"archivo": i + 1, "desde": 0.0, "hasta": float(m.get("duracion") or 0) or None}
                                 for i, (_v, m) in enumerate(mapas)]
                return
            self.notas.append("el ejemplo usa motion graphics que salen de lo que dice la persona, y en tu video casi no hablan: "
                              "copié lo demás")
        if r["voz"] and frases >= 5 and (r["ritmo"]["mediana"] or 0) >= 1.5:
            from tools.agente_editor import _partir_cine
            self._ej_modo = "voz"
            med = r["ritmo"]["mediana"] * r["ritmo"]["escala"]
            _partir_cine(plan, mapas, largo=med, maximo=max(med * 1.6, 3.0))
            return
        # los tramos de la IA, estirados o recortados para que sumen lo que dura el ejemplo
        buenos = []
        for c in plan["clips"]:
            try:
                i = max(0, min(len(mapas) - 1, int(c.get("archivo") or 1) - 1))
                a, b = float(c["desde"]), float(c["hasta"])
            except (KeyError, TypeError, ValueError):
                continue
            tope = float(mapas[i][1].get("duracion") or b)
            if a < tope and b > a:
                buenos.append([i, a, min(b, tope), tope, c])
        if not buenos:
            buenos = [[0, 0.0, min(dur, float(mapas[0][1]["duracion"])), float(mapas[0][1]["duracion"]), {}]]
        for _vuelta in range(4):
            total = sum(b - a for _i, a, b, _t, _c in buenos)
            if abs(total - dur) < 0.1:
                break
            for k in buenos:
                centro, medio = (k[1] + k[2]) / 2, (k[2] - k[1]) * dur / total / 2
                a, b = centro - medio, centro + medio
                a, b = (0.0, b - a) if a < 0 else (a, b)
                a, b = (max(0.0, a - (b - k[3])), k[3]) if b > k[3] else (a, b)
                k[1], k[2] = a, b
        plan["clips"] = [{"archivo": i + 1, "desde": round(a, 2), "hasta": round(b, 2), "velocidad": 1}
                         for i, a, b, _t, _c in buenos]

    # ------------------------------------------------------------------ cortes como los del ejemplo
    def _cortes_de_fuente(self, ruta):
        """Dónde cambia de plano TU video (para que un plano del edit no se coma un corte del original)."""
        from tools import motor_render as MR
        from tools.agente_editor import _escenas
        cache = self.__dict__.setdefault("_escenas_fuente", {})
        if ruta not in cache:
            med = next((m for m in self._p().d["medios"].values() if m["ruta"] == ruta), None)
            try:
                cache[ruta] = _escenas(MR._proxy(med)["ruta"] if med else ruta, 0.25)
            except Exception:  # noqa: BLE001
                cache[ruta] = []
        return cache[ruta]

    def h_cortes_ejemplo(self, escala=1.0):
        """Rehace la pista de video con las duraciones de plano del ejemplo (la misma curva: donde él acelera, acelera),
        en el beat de TU canción si el ejemplo corta al beat, con los momentos buenos de TU video."""
        from tools import golpes
        from tools.agente_editor import _id_corto, _mediana
        p = self._p()
        ri = (p.d.get("ejemplo") or self._ejemplo)["ejemplo"]["ritmo"]
        total, escala = p.duracion(), float(escala) * ri["escala"]
        abre = [c for c in p.pistas["video"][:1] if c.get("grupo") == "apertura"]      # los paneles se quedan
        propia = str(p.carpeta).lower()
        medios = [m for m in p.d["medios"].values() if m["ruta"].lower().endswith(EXT_VIDEO)
                  and not m["ruta"].lower().startswith(propia)]
        fin, limites = 0.0, []
        for t in ri["tomas"]:
            fin += t
            limites.append((fin, t))
        beats = self._ritmo_linea()[0] if ri["al_beat"] else []
        rej = sorted({round(b, 3) for b in beats} | {round((a + b) / 2, 3) for a, b in zip(beats, beats[1:])})
        medio = _mediana([b - a for a, b in zip(rej, rej[1:])]) if len(rej) > 8 else None
        bordes = [round(p.largo_clip(abre[0]), 3) if abre else 0.0]
        while True:
            prev = bordes[-1]
            u = (prev + 0.02) / total * fin                 # el mismo punto del ejemplo
            obj = max(0.12, next((t for f, t in limites if u < f), limites[-1][1]) * escala)
            t = prev + obj
            if medio and obj >= medio * 0.8:
                t = min((g for g in rej if g >= prev + max(0.12, obj * 0.5)), key=lambda g: abs(g - t), default=t)
            if t >= total - max(0.25, obj * 0.4):
                break
            bordes.append(round(t, 3))
        bordes.append(round(total, 3))
        n = len(bordes) - 1
        # momentos de tu video: fuertes, vistos por Gemini (1 petición, se guarda) y con más peso si los eligió el plan
        if not p.d.get("ej_tramos"):
            p.d["ej_tramos"] = [[p.d["medios"][c["medio"]]["ruta"], c["desde"], c["hasta"]] for c, _a, _b in p.posiciones()]
        de_ia = p.d["ej_tramos"]
        cands = []
        for med in medios:
            sep = max(0.5, min(0.9, float(med["dur"]) / (n * 1.5)))
            for x in golpes.momentos(med["ruta"], n=n * 2, min_sep=sep, min_mov=0.2):
                peso = 1.6 if any(r == med["ruta"] and a - 0.5 <= x["t"] <= b + 0.5 for r, a, b in de_ia) else 1.0
                cands.append((x["fuerza"] * peso, med["ruta"], float(x["t"]), float(med["dur"])))
        if len(cands) >= 3:
            cands = self._mirar_candidatos(cands, n)
        dur_de = {m["ruta"]: float(m["dur"]) for m in medios}
        ya = [(r, t) for _f, r, t, _d in cands]
        if len(cands) < n:                                  # pocos: puntos repartidos por los tramos del plan
            paso = sum(b - a for _r, a, b in de_ia) / (n + 1)
            for r, a, b in de_ia:
                t = a + paso / 2
                while t < b:
                    if all(r != r2 or abs(t - t2) > 0.4 for r2, t2 in ya):
                        cands.append((0.0, r, t, dur_de.get(r, b)))
                        ya.append((r, t))
                    t += max(0.4, paso)
        if not cands:
            raise ErrorEdicion("no encontré momentos en tu video para los planos")
        eleg = cands[:n]
        while len(eleg) < n:
            eleg += cands[: n - len(eleg)]
        orden = {r: i for i, r in enumerate(dur_de)}
        eleg.sort(key=lambda c: (orden.get(c[1], 0), c[2]))
        nuevos = []
        con_musica = bool(p.pistas["musica"])
        for (x0, x1), (_f, ruta, t, dur_m) in zip(zip(bordes, bordes[1:]), eleg):
            d = x1 - x0
            ini = max(0.0, min(t - min(0.25, d * 0.3), dur_m - d - 0.05))
            cortes = self._cortes_de_fuente(ruta)

            def tapados(s):
                return sum(s + 0.06 < c < s + d - 0.04 for c in cortes)
            opciones = [ini] + [max(0.0, min(ini + s * k * 0.12, dur_m - d - 0.05)) for k in range(1, 16) for s in (1, -1)]
            ini = min(opciones, key=lambda s: (tapados(s), abs(s - ini)))
            nuevos.append({"id": _id_corto("c"), "medio": p.registrar_medio(ruta), "desde": round(max(0.0, ini), 3),
                           "hasta": round(max(0.0, ini) + d, 3), "velocidad": 1.0, "volumen": 0.3 if con_musica else 1.0,
                           "momento": round(t, 3)})

        def poner():
            p.pistas["video"][:] = abre + nuevos
        p._cambiar("cortes como los del ejemplo", poner)
        internos = bordes[1:-1]
        return {"planos": n, "al_beat": bool(medio), "escala": round(escala, 3),
                "en_beat": round(sum(any(abs(b - g) <= 0.02 for g in rej) for b in internos) / max(1, len(internos)), 2),
                "mediana": round(_mediana([b - a for a, b in zip(bordes, bordes[1:])]), 2)}

    # ------------------------------------------------------------------ texto, efectos, color, sonidos y final
    def h_vestir_ejemplo(self, palabra_final=None):
        """Texto, final, efectos, color y sonidos del ejemplo sobre los cortes que ya están."""
        p = self._p()
        r = p.d["ejemplo"]["ejemplo"]
        hecho = {}
        total = p.duracion()
        tx, fin = r["texto"], r["final"]
        glitch = tx["animacion"] == "glitch_color"
        if fin["como"] == "negro_con_texto":
            self.ejecutar("final", {"palabra": palabra_final or "Fin", "color": tx["colores"][0], "fuente": tx["fuente"],
                                    "animacion": "glitch_fuentes" if glitch else "fundido", "dur": fin["dur"]})
        elif fin["como"] == "fundido_negro":
            d = min(fin["dur"], total * 0.2)
            p.agregar_efectos([{"tipo": "fundido_negro", "en": round(total - d, 3), "dur": d, "grupo": "final"}], "final")
            for m in p.pistas["musica"]:
                m["fade_out"] = round(max(m.get("fade_out", 0), d), 3)
        elif fin["como"] == "texto" and palabra_final:
            tid = p.agregar_texto(palabra_final, en=round(total - 1.8, 3), dur=1.75, posicion="centro", tamano=tx["tamano"],
                                  color=tx["colores"][0], fuente=tx["fuente"])
            p.buscar(tid)[2]["grupo"] = "final"
        hecho["textos"] = self._ej_textos(tx, total)
        if tx["hora"]:
            hecho["horas"] = self._poner_horas()[0]
        if r["efectos"]["paneles"] and self._ej_modo == "cortes":
            hecho["paneles"] = self._apertura_paneles()[1]
        hecho.update(self._ej_efectos(r["efectos"]))
        self._ej_color(r)
        if r["sonidos"]["por10"] >= 0.3:
            s = self.ejecutar("sfx", {})
            hecho["sfx"] = s.get("total", 0) if s["ok"] else 0
        if p.pistas["texto"] and tx["posicion"] != "abajo":
            self.ejecutar("acomodar_textos", {})
        p.guardar()
        return hecho

    def _ej_textos(self, tx, total):
        p = self._p()
        libres = [t for t in p.pistas["texto"] if t.get("grupo") is None]
        fin = min([t["en"] for t in p.pistas["texto"] if t.get("grupo") == "final"] or [total])
        if tx["que"] in ("letra", "dialogo"):
            for t in libres:
                p.pistas["texto"].remove(t)
            modo = "letra" if tx["que"] == "letra" else "dialogo"
            if modo == "letra" and not p.pistas["musica"]:
                self.notas.append("el ejemplo lleva la letra de la canción; sin música no hay letra que poner")
                return 0
            r = self.ejecutar("subtitulos", {"modo": modo, "palabras_por_frase": 1 if modo == "letra" else 4,
                                             "posicion": tx["posicion"], "tamano": tx["tamano"], "color": tx["colores"][0],
                                             "fuente": tx["fuente"]})
            if r["ok"]:
                if modo == "letra" and tx["tamano"] == "gigante":
                    p.d.setdefault("estilo_subtitulos", {})["todo_gigante"] = True
                p.pistas["subtitulos"][:] = [s for s in p.pistas["subtitulos"] if s["en"] < fin - 0.1]
                p.guardar()
            return r.get("frases", 0) if r["ok"] else 0
        if tx["que"] == "nada" or not libres:
            for t in libres:
                p.pistas["texto"].remove(t)
            return 0
        anime = self._es_anime()
        libres.sort(key=lambda t: t["en"])
        hueco = fin / len(libres)
        dur = max(0.6, min(hueco - 0.08, tx["fraccion"] * total / len(libres)))
        for i, t in enumerate(libres):
            minimo = 0.3 * len(t["texto"].split())
            d = min(hueco - 0.05, max(dur, minimo))
            t.update(en=round(i * hueco + max(0.0, (hueco - d) / 2), 3), dur=round(max(0.4, d), 3), posicion=tx["posicion"],
                     tamano=tx["tamano"], color=tx["colores"][i % len(tx["colores"])], fuente=tx["fuente"],
                     animacion=tx["animacion"], estilo="neon" if tx["animacion"] == "neon" else "normal")
            t.pop("emocion", None)
            t.pop("detras", None)
            t["texto"] = t["texto"].upper() if tx["mayusculas"] else t["texto"].capitalize() if t["texto"].isupper() else t["texto"]
            if tx["detras"] and not anime and len(t["texto"].split()) <= 3:
                t["detras"] = True
        if tx["detras"] and anime:
            self.notas.append("en el ejemplo el texto va por detrás de la persona; en anime no recorto al personaje, así que va delante")
        p.guardar()
        return len(libres)

    def _ej_efectos(self, ef):
        """Destellos, zooms, sacudidas, glitch, transiciones y filtros, tantos por segundo como en el ejemplo."""
        p = self._p()
        total = p.duracion()
        negro = min([e["en"] for e in p.pistas["efectos"] if e["tipo"] == "fundido_negro"] + [total])
        p.pistas["efectos"][:] = [e for e in p.pistas["efectos"] if e.get("grupo") != "ejemplo"]
        hecho = {"transiciones": self._ej_transiciones(ef["transiciones"])}
        if ef["rampas"]:
            hecho["rampas"] = len(self._rampas())
        beats, drops, _bpm = self._ritmo_linea()
        cortes = [round(s, 3) for c, s, _e in p.posiciones()[1:] if c.get("grupo") != "rampa_b" and s < negro - 0.3]
        unos = [u for u in (getattr(self, "_unos", None) or []) if u < negro - 0.3] if beats else []
        lista = []

        def cuantos(k):
            return int(round(ef[k] * total / 10))

        def poner(tipo, puntos, dur, fuerza):
            lista.extend({"tipo": tipo, "en": t, "dur": dur, "intensidad": fuerza, "grupo": "ejemplo"} for t in puntos)
        n = cuantos("destello")
        if n:
            cerca = [min(cortes, key=lambda c: abs(c - d)) for d in drops[:1]] if cortes else []
            resto = [c for c in cortes if c not in cerca]
            poner("destello", (cerca + _repartir(resto, n - len(cerca)))[:n] or [total * 0.4], 0.2, 0.9)
        usados = {e["en"] for e in lista}
        golpe = sorted({c for c in cortes if c not in usados} | {u for u in unos if all(abs(u - c) > 0.35 for c in cortes)})
        zoom = _repartir(golpe or [total * 0.3], cuantos("zoom"))
        poner("zoom_golpe", zoom, 0.25, 1.0)
        poner("sacudida", _repartir([g for g in golpe if g not in zoom] or golpe, cuantos("sacudida")), 0.3, 0.9)
        if ef["glitch"]:
            poner("glitch", _repartir(cortes, max(1, cuantos("glitch"))), 0.3, 1.0)
        if ef["vineta"]:
            poner("vineta", [0.0], round(total, 3), 0.8)
        lista = [e for e in lista if e["en"] + 0.05 < negro]
        if lista:
            p.agregar_efectos(lista, "efectos como los del ejemplo")
        for e in lista:
            hecho[e["tipo"]] = hecho.get(e["tipo"], 0) + 1
        return hecho

    def _ej_transiciones(self, tipos):
        """Las del ejemplo, en la misma proporción de cortes. El plano se alarga lo que dura la transición: así el resto
        del edit (música, textos y beats) no se corre."""
        p = self._p()
        vids = p.pistas["video"]
        hechas = 0
        libres = [i for i in range(len(vids) - 1) if vids[i].get("grupo") is None and vids[i + 1].get("grupo") is None
                  and min(p.largo_clip(vids[i]), p.largo_clip(vids[i + 1])) >= 0.6]
        for tipo, parte in tipos.items():
            for i in _repartir(libres, int(round(parte * (len(vids) - 1)))):
                c, d = vids[i], 0.25
                tope = float(p.d["medios"][c["medio"]].get("dur") or 0)
                if c["hasta"] + d > tope:
                    continue
                c["hasta"] = round(c["hasta"] + d, 3)
                c["transicion"] = {"tipo": tipo, "dur": d}
                libres.remove(i)
                hechas += 1
        p.guardar()
        return hechas

    def _ej_color(self, r):
        """La LUT del estilo de partida (luego se corrige hasta el color medido del ejemplo) o blanco y negro."""
        p = self._p()
        if r["efectos"]["bn"]:
            p.agregar_efecto("bn", 0.0, round(p.duracion(), 3))
        elif r["color"]:
            base = p.d["ejemplo"]["base"]
            p.agregar_efecto("lut_" + (base if base != "motion" else "vlog"), 0.0, round(p.duracion(), 3))

    def _ej_sonidos(self, elegidos, total):
        """Tantos efectos de sonido como en el ejemplo. elegidos = [(segundo, nombre, por)]. Fuera de un edit con
        ejemplo no cambia nada."""
        pl = self._p().d.get("ejemplo")
        if not pl:
            return elegidos
        n = int(round(pl["ejemplo"]["sonidos"]["por10"] * total / 10))
        out = []
        for por in ("final", "accion", "texto", "corte"):
            out += _repartir([e for e in elegidos if e[2] == por], n - len(out))
        return sorted(out)

    # ------------------------------------------------------------------ comparar y corregir (0 peticiones)
    def _ej_contar(self):
        """Lo que de verdad hay en el proyecto, por 10 segundos."""
        p = self._p()
        total = max(1.0, p.duracion())
        tramos = sorted((t["en"], t["en"] + t["dur"]) for t in p.pistas["texto"] + p.pistas["subtitulos"])
        con, hasta = 0.0, 0.0
        for a, b in tramos:
            con += max(0.0, b - max(a, hasta))
            hasta = max(hasta, b)

        def por10(tipo):
            return round(10 * sum(e["tipo"] == tipo for e in p.pistas["efectos"]) / total, 2)
        # los cortes de verdad: medidos en la imagen, los destellos y explosiones de un juego también parecen cortes
        from tools.agente_editor import _mediana
        planos = [b - a for c, a, b in p.posiciones() if c.get("grupo") != "rampa_b"]
        return {"cortes": round((len(planos) - 1) / total, 2), "plano": round(_mediana(planos), 2),
                "destello": por10("destello"), "zoom": por10("zoom_golpe"), "sacudida": por10("sacudida"),
                "texto": round(min(1.0, con / total), 2), "sfx": round(10 * len(p.pistas.get("sfx") or []) / total, 2),
                "cortes_del_ejemplo": self._ej_modo != "motion"}

    def _ej_medir(self):
        """Mide el preview con la misma regla que el ejemplo -> (medido, filas de la comparación)."""
        from tools import medir_referencia as MR
        p = self._p()
        self._estado("Comparando tu edit con el ejemplo…")
        ruta = self._video_turno or str(p.carpeta / "preview.mp4")
        m = MR.medir(ruta, max_seg=EJ.MAX_SEG)
        return m, EJ.comparar(p.d["ejemplo"], self._ej_contar(), m)

    def _ajustar_al_ejemplo(self, vueltas=2):
        """Mide el preview, y mientras los cortes o el color se alejen del ejemplo los corrige y lo rehace."""
        from tools import luts
        p = self._p()
        r = p.d["ejemplo"]["ejemplo"]
        escala, mejor, corrigio = 1.0, None, set()

        def error(filas):
            f = next((k for k in filas if k["que"] == "cortes por segundo"), None)
            return abs(f["tuyo"] - f["ejemplo"]) / max(0.05, f["ejemplo"]) if f else 0.0
        for k in range(vueltas + 1):
            med, filas = self._ej_medir()
            mal = {f["que"] for f in filas if not f["ok"]}
            if k == 0:
                self._ej_antes = filas
            if mejor is None or error(filas) < mejor[0]:
                mejor = (error(filas), escala)
            cambio = False
            if k < vueltas and self._ej_modo == "cortes" and "cortes por segundo" in mal:
                f = next(z for z in filas if z["que"] == "cortes por segundo")
                escala = round(max(0.35, min(2.8, escala * max(0.6, min(1.6, (f["tuyo"] + 0.02) / (f["ejemplo"] + 0.02))))), 3)
                cambio = self._ej_recortar(escala)
                corrigio.add("los cortes")
            ef = next((e for e in p.pistas["efectos"] if e["tipo"].startswith("lut_")), None)
            if k < vueltas and ef and mal & {"saturación", "calidez"}:
                nuevo = luts.corregir(float(ef.get("sat", 1.0)), float(ef.get("calido", 0.0)), med["color"], r["color"])
                if nuevo:
                    ef["sat"], ef["calido"] = nuevo
                    p.guardar()
                    cambio = True
                    corrigio.add("el color")
            if not cambio:
                break
            if not self.ejecutar("preview", {})["ok"]:
                break
        if mejor and mejor[1] != escala and error(filas) > mejor[0] + 0.05:      # la corrección empeoró: la anterior
            if self._ej_recortar(mejor[1]):
                self.ejecutar("preview", {})
        self._ej_corrigio = sorted(corrigio)

    def _ej_recortar(self, escala):
        """Cortes nuevos y, encima, los efectos y sonidos que dependen de ellos."""
        p = self._p()
        if not self.ejecutar("cortes_ejemplo", {"escala": escala})["ok"]:
            return False
        r = p.d["ejemplo"]["ejemplo"]
        self._ej_efectos(r["efectos"])
        if p.pistas.get("sfx"):
            self.ejecutar("sfx", {})
        return True

    def _ej_comparacion_final(self):
        _m, filas = self._ej_medir()
        p = self._p()
        pl = p.d["ejemplo"]
        antes = {f["que"]: f for f in getattr(self, "_ej_antes", [])}
        lineas = []
        for f in filas:
            era = antes.get(f["que"])
            nota = f" (antes de corregir: {EJ._dec(era['tuyo'], 2)})" if era and not era["ok"] and era["tuyo"] != f["tuyo"] else ""
            lineas.append(f"{'✅' if f['ok'] else '⚠️'} {f['que']}: {EJ._dec(f['ejemplo'], 2)} en el ejemplo, "
                          f"{EJ._dec(f['tuyo'], 2)} en el tuyo{nota}")
        p.d["comparacion"] = filas
        p.guardar()
        try:
            self._imagen_turno = EJ.lado_a_lado(pl, self._video_turno or str(p.carpeta / "preview.mp4"),
                                                p.carpeta / "comparacion.jpg")
        except Exception as e:  # noqa: BLE001  (la imagen es un extra)
            from tools.agente_editor import _log
            _log(f"lado a lado: {e}")
        self._hechos.append(("como_el_ejemplo", {}, {"ok": True, "lineas": lineas, "nombre": pl["nombre"],
                                                      "corrigio": getattr(self, "_ej_corrigio", [])}))

    # ------------------------------------------------------------------ cambios después del edit
    def _ritmo_ejemplo(self, mas_lento):
        """«Muy rápido» / «Muy lento» sobre un edit con ejemplo. 0 peticiones."""
        p = self._p()
        self._ej_modo = "cortes"
        ri = p.d["ejemplo"]["ejemplo"]["ritmo"]
        ri["escala"] = round(max(0.4, min(2.5, ri["escala"] * (1.25 if mas_lento else 0.8))), 3)
        try:
            ok = self._ej_recortar(1.0) and self.ejecutar("preview", {})["ok"]
        except (CB.SinCuota, MEM.PocaMemoria) as e:
            raise ErrorEdicion(str(e)) from e
        return ("Lo hice más calmado (planos más largos que en el ejemplo)." if mas_lento else
                "Lo hice más rápido (planos más cortos que en el ejemplo).") if ok else "No pude rehacer los cortes."
