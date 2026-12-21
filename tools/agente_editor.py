"""
AGENTE EDITOR: Luna edita conversando, con tool calling de Gemini (respaldo: Groq gpt-oss-120b) sobre un Proyecto con línea de tiempo.

    from tools.agente_editor import AgenteEditor
    ag = AgenteEditor(cliente_groq, prompt_sistema, on_estado=print)
    r = ag.responder("hazme un edit épico de esto", ["C:/videos/pelea.mp4"])
    # r = {"texto", "video" (preview o final REAL de este turno, o None), "opciones", "fallos"}

Reglas que el código garantiza (no dependen de que el modelo obedezca):
- Cada herramienta devuelve {"ok": true, ...} o {"ok": false, "error": "..."}; nunca se oculta un error.
- Si una herramienta falló y no se resolvió en el turno, la respuesta lleva un aviso «⚠️ Lo que no salió».
- El video que se le enseña al usuario sale SOLO de un preview/render que de verdad se generó en este turno.
"""
import hashlib
import json
import os
import re
import subprocess
import time
import traceback
from pathlib import Path

from tools.proyecto import (CARPETA_PROYECTOS, EXT_AUDIO, EXT_IMAGEN, EXT_VIDEO, FORMATOS, POSICIONES,
                            RELLENOS, TAMANOS, TRANSICIONES, ErrorEdicion, Proyecto, _slug, info_medio)

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_ESTILOS = RAIZ / "estilos"
CARPETA_SALIDA = RAIZ / "videos_generados"
CARPETA_MAPAS = CARPETA_PROYECTOS / "_mapas"
MODELO = os.getenv("LUNA_MODELO_EDITOR", "openai/gpt-oss-120b")
FIRMA_COMODIN = "skip_thought_signature_validator"   # Gemini 3 la acepta en llamadas que no generó él
ESPERAS_GEMINI = (0, 6, 15, 30)    # 4 intentos: ante 503/límite por minuto espera y reintenta
ESPERAS_GROQ = (0, 5)
MAX_RONDAS = 30                 # llamadas al modelo por turno (cada una puede pedir varias herramientas)
MAX_MENSAJES = 80               # memoria de la conversación del editor
MAX_RESULTADO = 7000            # caracteres de cada resultado de herramienta que ve el modelo
FUENTES = ["anton", "bebas", "blackops", "luckiest", "pathway", "oswald", "tiltneon", "neonderthaw", "cormorant",
           "playfair", "abril", "dmserif", "marcellus", "cinzel", "lobster", "pacifico", "courier", "nunito",
           "archivoblack", "poppins_xb", "poppins_b"]
COLORES = ["blanco", "amarillo", "rojo", "negro", "azul", "verde", "naranja", "rosa", "dorado", "morado"]
GENEROS = ["phonk", "trap", "electro", "dembow", "bachata", "lofi"]
# nombres que usa el prompt -> nombres del motor
ALIAS_EFECTO = {"zoom_punch": "zoom_golpe", "shake": "sacudida", "flash": "destello", "vignette": "vineta",
                "viñeta": "vineta", "blur": "desenfoque", "blanco_y_negro": "bn", "motionblur": "motion_blur"}
ALIAS_TRANSICION = {"corte": "ninguna", "flash": "blanco", "blur": "desenfoque", "fade": "fundido",
                    "slide": "deslizar"}


class _ErrorCerebro(Exception):
    def __init__(self, mensaje, reintentable=False, espera=0.0):
        super().__init__(mensaje)
        self.reintentable = reintentable
        self.espera = espera


def _herr(nombre, descripcion, props, requeridos=()):
    return {"type": "function", "function": {"name": nombre, "description": descripcion, "parameters": {
        "type": "object", "properties": props, "required": list(requeridos)}}}


_N = {"type": "number"}
_S = {"type": "string"}

HERRAMIENTAS = [
    _herr("analizar_video", "Estudia un video ANTES de editar: duración, formato, tipo de contenido, momentos fuertes "
          "(con segundos), partes aburridas, mejor gancho, cambios de escena, picos de volumen y lo que DICEN "
          "(frases con tiempos). Los segundos son del video ORIGINAL (úsalos en agregar_clips desde/hasta).",
          {"archivo": dict(_S, description="ruta o nombre del video (de los adjuntos o de la carpeta videos/)")},
          ["archivo"]),
    _herr("nuevo_proyecto", "Empieza un proyecto vacío (línea de tiempo nueva). Úsalo al editar un video nuevo.",
          {"nombre": _S, "formato": {"type": "string", "enum": list(FORMATOS)},
           "relleno": {"type": "string", "enum": list(RELLENOS),
                       "description": "cómo meter un video de otra forma: desenfoque = el mismo video borroso "
                                      "detrás; recorte = llena cortando; negro = barras"}}, ["formato"]),
    _herr("agregar_clips", "Pone tramos de videos en la pista de video, en orden (al final o en 'posicion'). "
          "Es como se arma el edit: un tramo por plano. desde/hasta son segundos del video ORIGINAL.",
          {"clips": {"type": "array", "items": {"type": "object", "properties": {
              "archivo": _S, "desde": _N, "hasta": _N,
              "velocidad": dict(_N, description="1 normal, 0.5 cámara lenta, 2 doble")},
              "required": ["archivo", "desde", "hasta"]}},
           "posicion": dict(_N, description="índice donde insertar (0 = al principio); omítelo para el final"),
           "reemplazar": {"type": "boolean", "description": "true = borra los clips que había antes"}},
          ["clips"]),
    _herr("cortar", "Corta la LÍNEA DE TIEMPO (segundos del video editado). modo quitar = borra [inicio, fin] y "
          "junta lo demás (textos y efectos de después se corren solos); quedarse = deja solo [inicio, fin]; "
          "dividir = parte el clip que está en 'inicio' en dos.",
          {"modo": {"type": "string", "enum": ["quitar", "quedarse", "dividir"]}, "inicio": _N, "fin": _N},
          ["modo", "inicio"]),
    _herr("velocidad", "Cámara lenta (factor < 1) o rápida (> 1) solo en [inicio, fin] de la línea de tiempo.",
          {"inicio": _N, "fin": _N, "factor": _N}, ["inicio", "fin", "factor"]),
    _herr("mover_clip", "Cambia el orden de un clip de video.", {"id": _S, "posicion": _N}, ["id", "posicion"]),
    _herr("agregar_texto", "Pone un texto encima del video (segundos de la línea de tiempo). Si pasas 'id' de un "
          "texto que ya existe, CAMBIA solo los campos que mandes (para correcciones puntuales).",
          {"id": dict(_S, description="id de un texto existente para modificarlo"), "texto": _S,
           "inicio": _N, "fin": _N,
           "posicion": {"type": "string", "enum": list(POSICIONES)},
           "tamano": {"type": "string", "enum": list(TAMANOS)},
           "color": {"type": "string", "enum": COLORES}, "fuente": {"type": "string", "enum": FUENTES},
           "animacion": {"type": "string", "enum": ["fundido", "ninguna"]}}),
    _herr("subtitulos", "Subtítulos automáticos palabra por palabra o por frases cortas. modo dialogo = lo que DICEN "
          "en los clips; letra = la letra de la canción puesta con poner_musica. Reemplaza los subtítulos que "
          "hubiera.",
          {"modo": {"type": "string", "enum": ["dialogo", "letra"]},
           "palabras_por_frase": dict(_N, description="1 = palabra por palabra (TikTok); 3-6 = frases"),
           "posicion": {"type": "string", "enum": list(POSICIONES)},
           "tamano": {"type": "string", "enum": list(TAMANOS)},
           "color": {"type": "string", "enum": COLORES}, "fuente": {"type": "string", "enum": FUENTES},
           "idioma": dict(_S, description="es, en… (por defecto es)")}, ["modo"]),
    _herr("poner_musica", "Pone música de fondo (reemplaza la anterior). Usa 'archivo' (adjunto o de la carpeta "
          "musica/), 'consulta' (nombre de canción a buscar) o 'genero' (se genera sin derechos de autor). "
          "Devuelve BPM, beats y drops en segundos de la LÍNEA DE TIEMPO para cortar al ritmo.",
          {"archivo": _S, "consulta": _S, "genero": {"type": "string", "enum": GENEROS},
           "inicio": dict(_N, description="segundo de la línea de tiempo donde empieza a sonar (0)"),
           "desde": dict(_N, description="segundo de la CANCIÓN desde donde suena"),
           "volumen": dict(_N, description="0 a 1.5 (0.6 normal)"),
           "ducking": {"type": "boolean", "description": "bajarla sola cuando hablan (true por defecto)"},
           "alinear_drop_a_segundo": dict(_N, description="hace que el drop de la canción caiga en este segundo "
                                                          "de la línea de tiempo"),
           "quitar": {"type": "boolean", "description": "true = quitar toda la música"}}),
    _herr("efecto", "Efecto visual en un tramo de la línea de tiempo. Golpes: zoom_punch, shake, flash, glitch, "
          "negro, motion_blur, desenfoque, vineta, zoom. Color: bn, sepia, calido, frio, cine, vivo, oscuro, "
          "vintage, anime, nitido. Para cámara lenta usa la herramienta velocidad.",
          {"tipo": _S, "inicio": _N, "dur": dict(_N, description="segundos (omite para el valor típico)"),
           "intensidad": dict(_N, description="0.3 suave, 1 normal, 2 fuerte")}, ["tipo", "inicio"]),
    _herr("transicion", "Transición entre un clip y el SIGUIENTE. Indica el clip por 'id' o el segundo del corte en "
          "'en'. tipo corte = sin transición.",
          {"id": _S, "en": _N, "tipo": {"type": "string", "enum": ["corte"] + list(TRANSICIONES) + ["flash", "blur"]},
           "dur": dict(_N, description="segundos (0.3-1 típico)")}, ["tipo"]),
    _herr("sticker", "Pone una imagen o GIF encima (adjunto, de gifs/, imagenes/ o stickers_cache/).",
          {"archivo": _S, "inicio": _N, "dur": _N, "x": dict(_N, description="0 izquierda - 1 derecha"),
           "y": dict(_N, description="0 arriba - 1 abajo"), "escala": dict(_N, description="ancho relativo 0.05-1")},
          ["archivo", "inicio"]),
    _herr("editar_elemento", "Cambia campos de cualquier elemento por su id (clip: desde, hasta, velocidad, volumen; "
          "música: volumen, en, desde; efecto: en, dur, intensidad; sticker: en, dur, x, y, escala).",
          {"id": _S, "campos": {"type": "object"}}, ["id", "campos"]),
    _herr("quitar_elemento", "Quita un elemento (clip, texto, música, efecto, sticker) por su id.", {"id": _S},
          ["id"]),
    _herr("formato", "Cambia el formato del video y cómo se rellena.",
          {"formato": {"type": "string", "enum": list(FORMATOS)}, "relleno": {"type": "string", "enum": list(RELLENOS)}}),
    _herr("ver_proyecto", "Muestra todo lo que hay en la línea de tiempo, con ids y segundos.", {}),
    _herr("preview", "Render rápido en baja calidad para mirar. Necesario antes de enseñar el video.", {}),
    _herr("revisar_preview", "Revisa tu propio preview: Gemini lo mira y escucha y dice fallos con su segundo, y "
          "además se comprueba que el audio no sature y que los textos se puedan leer.", {}),
    _herr("render_final", "Render en calidad completa (1080p) a la carpeta videos_generados. Solo cuando el "
          "usuario aprueba.", {"nombre": _S}),
    _herr("deshacer", "Deshace el último cambio del proyecto.", {}),
    _herr("guardar_estilo", "Guarda el estilo del proyecto actual (formato, fuentes, colores, efectos, música, "
          "ritmo) con un nombre, para repetirlo después.",
          {"nombre": _S, "notas": dict(_S, description="cómo es el estilo en palabras (ritmo, cortes, efectos)")},
          ["nombre"]),
    _herr("cargar_estilo", "Carga un estilo guardado: aplica formato y subtítulos, y te devuelve la receta para que "
          "la sigas. Sin nombre (o 'ultimo') = el del último video renderizado. Si no existe, lista los que hay.",
          {"nombre": _S}),
]

CONTEXTO_APP = """
---------------------------------------------------------------------------------------------
## CONTEXTO DE ESTA APP (lo pone el sistema)
---------------------------------------------------------------------------------------------
- Tus herramientas reales son las que te llegan como funciones. Todos los tiempos de agregar_texto, efecto,
  sticker, transicion, cortar y velocidad son segundos de la LÍNEA DE TIEMPO (el video editado); los de
  analizar_video y agregar_clips (desde/hasta) son segundos del video ORIGINAL.
- Cada herramienta responde {"ok": true, ...} o {"ok": false, "error": "..."}. Si algo falla: intenta arreglarlo
  (otro valor, otra herramienta) y si no se puede, DILO con el motivo. Nunca digas que hiciste algo que no está
  confirmado con "ok": true. Si algo que pide el usuario no existe en tus herramientas (por ejemplo texto detrás del
  personaje, glow, efectos de sonido, reencuadre que sigue la cara), di que todavía no lo puedes hacer y ofrece lo
  más cercano.
- Para que el usuario vea el video tienes que llamar a preview (la app lo muestra sola). No pegues rutas.
- Tu respuesta final sale en el chat y se lee en voz alta: corta (máximo 6 líneas), sin tablas, sin código.
"""


def _json(x):
    return json.dumps(x, ensure_ascii=False, default=str)


def _mmss(t):
    t = max(0.0, float(t))
    return f"{int(t // 60)}:{t % 60:04.1f}"


class AgenteEditor:
    def __init__(self, cliente, prompt_sistema, on_estado=None, modelo=MODELO):
        self.cliente = cliente
        self.prompt = prompt_sistema
        self.on_estado = on_estado
        self.modelo = modelo
        self.proyecto = None
        self.mensajes = []            # conversación del editor (sin el system, que se arma en cada llamada)
        self.adjuntos = []            # archivos que mandó el usuario en esta sesión
        self.mapas = {}               # ruta -> mapa del video (analizar_video)
        self._turno = []              # [(herramienta, ok, error)] del turno actual
        self._avisos_cerebro = []
        self.cerebro = None           # "Gemini" o "Groq": quién respondió la última vez
        self.modelo_real = None       # modelo exacto (p. ej. gemini-3.8-flash)
        self._video_turno = None

    # ------------------------------------------------------------------ utilidades
    def _estado(self, msg):
        if self.on_estado:
            try:
                self.on_estado(msg)
            except Exception:  # noqa: BLE001
                pass

    @property
    def activo(self):
        return self.proyecto is not None

    def _p(self) -> Proyecto:
        if self.proyecto is None:
            raise ErrorEdicion("todavía no hay proyecto: primero agrega clips (o crea uno con nuevo_proyecto)")
        return self.proyecto

    def _resolver(self, nombre, extensiones, que="archivo"):
        """Nombre o ruta -> ruta existente. Busca en adjuntos, medios del proyecto y carpetas de la app."""
        if not nombre:
            raise ErrorEdicion(f"falta el {que}")
        p = Path(str(nombre).strip().strip('"'))
        if p.is_file():
            return str(p.resolve())
        objetivo = p.name.lower()
        candidatos = list(self.adjuntos)
        if self.proyecto:
            candidatos += [m["ruta"] for m in self.proyecto.d["medios"].values()]
        for carpeta in ("videos", "musica", "gifs", "imagenes", "stickers", "stickers_cache", "sonidos"):
            c = RAIZ / carpeta
            if c.is_dir():
                candidatos += [str(x) for x in c.iterdir() if x.is_file()]
        validos = [c for c in candidatos if c.lower().endswith(extensiones)]
        for c in validos:
            if Path(c).name.lower() == objetivo:
                return c
        for c in validos:
            if objetivo and (objetivo in Path(c).name.lower() or Path(c).stem.lower() in objetivo):
                return c
        hay = ", ".join(sorted({Path(c).name for c in validos})[:12]) or "ninguno"
        raise ErrorEdicion(f"no encuentro el {que} «{nombre}». Los que tengo: {hay}")

    # ------------------------------------------------------------------ herramientas
    def h_analizar_video(self, archivo):
        ruta = self._resolver(archivo, EXT_VIDEO, "video")
        st = os.stat(ruta)
        clave = hashlib.sha1(f"{ruta}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:14]
        CARPETA_MAPAS.mkdir(parents=True, exist_ok=True)
        cache = CARPETA_MAPAS / f"{clave}.json"
        if cache.is_file():
            mapa = json.loads(cache.read_text(encoding="utf-8"))
        else:
            mapa = self._mapa(ruta)
            if not mapa.get("avisos"):            # un análisis incompleto (p. ej. Gemini saturado) no se guarda:
                cache.write_text(_json(mapa), encoding="utf-8")   # la próxima vez se vuelve a intentar
        self.mapas[ruta] = mapa
        if ruta not in self.adjuntos:
            self.adjuntos.append(ruta)
        return mapa

    def _mapa(self, ruta):
        inf = info_medio(ruta)
        dur = inf["dur"]
        mapa = {"archivo": ruta, "duracion": round(dur, 2), "ancho": inf["w"], "alto": inf["h"],
                "fps": round(inf["fps"], 2), "tiene_audio": inf["audio"],
                "orientacion": "vertical" if inf["h"] > inf["w"] else ("cuadrado" if inf["h"] == inf["w"]
                                                                        else "horizontal"),
                "avisos": []}
        # 1) Gemini mira y escucha el video completo
        from tools import gemini as GM
        hay_voz = inf["audio"]
        if GM.disponible():
            self._estado("Luna está mirando tu video (Gemini)…")
            try:
                d = GM.analizar_video(ruta, self._estado)
                hay_voz = d.get("hay_voz", hay_voz) is not False and inf["audio"]
                mapa.update({k: d.get(k) for k in ("tipo", "juego", "ambiente", "resumen", "hay_voz", "idioma",
                                                   "mejor_gancho", "titulo", "musica_sugerida")})
                mapa["momentos"] = [{"inicio": round(float(m.get("inicio", 0)), 1),
                                     "fin": round(float(m.get("fin", 0)), 1), "que_pasa": m.get("que_pasa"),
                                     "intensidad": m.get("intensidad"), "tipo": m.get("tipo"),
                                     "emocion": m.get("emocion")} for m in (d.get("momentos") or [])][:30]
                mapa["aburrido"] = d.get("aburrido") or []
            except Exception as e:  # noqa: BLE001
                mapa["avisos"].append(f"Gemini no pudo ver el video: {str(e)[:160]}")
        else:
            mapa["avisos"].append("no hay GEMINI_API_KEY: no sé qué pasa en la imagen, solo audio y escenas")
        # 2) cambios de escena (dónde cambia el plano)
        if dur <= 1200:
            self._estado("Buscando los cambios de escena…")
            try:
                mapa["cambios_de_escena"] = _escenas(ruta)[:80]
            except Exception as e:  # noqa: BLE001
                mapa["avisos"].append(f"no pude detectar escenas: {str(e)[:120]}")
        # 3) picos de volumen (golpes, gritos, explosiones)
        if inf["audio"]:
            try:
                mapa["picos_de_volumen"] = _picos_audio(ruta)
            except Exception as e:  # noqa: BLE001
                mapa["avisos"].append(f"no pude medir el audio: {str(e)[:120]}")
        # 4) lo que dicen (transcripción con tiempos)
        if hay_voz and dur <= 1800:
            self._estado("Escuchando lo que dicen…")
            try:
                from tools import editor_video as ED
                palabras = ED.transcribir(ruta, self._estado, mapa.get("idioma") if mapa.get("idioma") in
                                          ("es", "en") else None)
                frases = _frases(palabras, 12)
                mapa["frases"] = [{"inicio": round(f["t0"], 2), "fin": round(f["t1"], 2), "texto": f["texto"]}
                                  for f in frases][:120]
                if len(frases) > 120:
                    mapa["avisos"].append(f"hay {len(frases)} frases; solo te muestro las primeras 120")
            except Exception as e:  # noqa: BLE001
                mapa["avisos"].append(f"no pude transcribir: {str(e)[:160]}")
        return mapa

    def h_nuevo_proyecto(self, formato="vertical", nombre=None, relleno="desenfoque"):
        self.proyecto = Proyecto.nuevo(nombre or time.strftime("edit_%Y%m%d_%H%M%S"), formato, relleno)
        return {"proyecto": self.proyecto.d["nombre"], "formato": formato, "relleno": relleno}

    def h_agregar_clips(self, clips, posicion=None, reemplazar=False):
        if not isinstance(clips, list) or not clips:
            raise ErrorEdicion("clips tiene que ser una lista con al menos un tramo")
        if self.proyecto is None:
            self.h_nuevo_proyecto()
        p = self._p()
        rutas = [self._resolver(c.get("archivo"), EXT_VIDEO, "video") for c in clips]
        antes = list(p.pistas["video"])

        def hacer():
            if reemplazar:
                p.pistas["video"] = []
            pos = None if posicion is None else int(posicion)
            ids = []
            for c, ruta in zip(clips, rutas):
                ids.append(p.agregar_clip(ruta, c.get("desde", 0), c.get("hasta"), pos, c.get("velocidad", 1.0)))
                if pos is not None:
                    pos += 1
            return ids
        n_hist = len(p._historial)
        try:
            ids = hacer()
        except ErrorEdicion:
            # todo o nada: se deshacen los clips que sí entraron
            while len(p._historial) > n_hist:
                p.deshacer()
            p.pistas["video"] = antes
            p.guardar()
            raise
        # que «deshacer» quite TODO el lote de una vez
        if len(p._historial) - n_hist > 1:
            primero = p._historial[n_hist]
            p._historial = p._historial[:n_hist] + [(f"agregar {len(ids)} clips", primero[1])]
            p.guardar()
        return {"ids": ids, "duracion_total": round(p.duracion(), 2)}

    def h_cortar(self, modo, inicio, fin=None):
        p = self._p()
        if modo == "dividir":
            izq, der = p.dividir(inicio)
            return {"partes": [izq, der], "duracion_total": round(p.duracion(), 2)}
        if fin is None:
            raise ErrorEdicion("para quitar o quedarse falta 'fin'")
        if modo == "quitar":
            p.quitar_tramo(inicio, fin)
        elif modo == "quedarse":
            p.recortar(inicio, fin)
        else:
            raise ErrorEdicion(f"modo «{modo}» no existe (quitar, quedarse, dividir)")
        return {"duracion_total": round(p.duracion(), 2)}

    def h_velocidad(self, inicio, fin, factor):
        p = self._p()
        ids = p.velocidad_tramo(inicio, fin, factor)
        return {"clips_cambiados": ids, "duracion_total": round(p.duracion(), 2)}

    def h_mover_clip(self, id, posicion):  # noqa: A002
        self._p().mover_clip(id, posicion)
        return {"orden": [c["id"] for c in self._p().pistas["video"]]}

    def h_agregar_texto(self, texto=None, inicio=None, fin=None, id=None, **est):  # noqa: A002
        p = self._p()
        est = {k: v for k, v in est.items() if v is not None and k in ("posicion", "tamano", "color", "fuente",
                                                                        "animacion")}
        if id:
            campos = dict(est)
            if texto is not None:
                campos["texto"] = texto
            _pista, _i, t = p.buscar(id)
            if inicio is not None:
                campos["en"] = float(inicio)
            if fin is not None:
                campos["dur"] = float(fin) - float(campos.get("en", t["en"]))
            p.editar(id, **campos)
            return {"id": id, "texto": p.buscar(id)[2]}
        if not texto:
            raise ErrorEdicion("falta el texto")
        ini = float(inicio or 0.0)
        dur = (float(fin) - ini) if fin is not None else max(1.5, 0.35 * len(str(texto).split()) + 1.0)
        if dur <= 0:
            raise ErrorEdicion(f"fin ({fin}) tiene que ser mayor que inicio ({ini})")
        defecto = {"posicion": "centro", "tamano": "grande", "color": "blanco", "fuente": "anton",
                   "animacion": "fundido"}
        defecto.update(est)
        tid = p.agregar_texto(texto, ini, dur, **defecto)
        aviso = None
        if dur < 0.3 * len(str(texto).split()):
            aviso = f"ojo: {dur:.1f}s es poco para leer {len(str(texto).split())} palabras"
        return {"id": tid, "aviso": aviso} if aviso else {"id": tid}

    def h_subtitulos(self, modo="dialogo", palabras_por_frase=3, idioma=None, **est):
        p = self._p()
        from tools import editor_video as ED
        n = max(1, min(8, int(palabras_por_frase or 3)))
        frases = []
        avisos = []
        if modo == "letra":
            if not p.pistas["musica"]:
                raise ErrorEdicion("no hay música puesta: primero usa poner_musica")
            m = p.pistas["musica"][0]
            self._estado("Escuchando la letra de la canción…")
            palabras = ED.transcribir(m["ruta"], self._estado, idioma)
            for f in _frases(palabras, n):
                en = m["en"] + (f["t0"] - m["desde"])
                if m["en"] <= en < m["en"] + m["dur"]:
                    frases.append({"texto": f["texto"], "en": en, "dur": max(0.3, f["t1"] - f["t0"])})
        else:
            hechos = set()
            for c in p.pistas["video"]:
                med = p.d["medios"][c["medio"]]
                if c["medio"] in hechos:
                    continue
                hechos.add(c["medio"])
                if not med.get("audio"):
                    avisos.append(f"«{Path(med['ruta']).name}» no tiene audio")
                    continue
                self._estado(f"Escuchando lo que dicen en «{Path(med['ruta']).name}»…")
                palabras = ED.transcribir(med["ruta"], self._estado, idioma)
                for f in _frases(palabras, n):
                    for en in p.fuente_a_linea(c["medio"], f["t0"]):
                        fin = p.fuente_a_linea(c["medio"], f["t1"])
                        fin = [x for x in fin if x > en]
                        dur = (min(fin) - en) if fin else (f["t1"] - f["t0"])
                        frases.append({"texto": f["texto"], "en": en, "dur": max(0.3, dur)})
        if not frases:
            raise ErrorEdicion("no se entendió ninguna palabra en lo que queda del video" +
                               (f" ({'; '.join(avisos)})" if avisos else ""))
        frases.sort(key=lambda x: x["en"])
        total = p.poner_subtitulos(frases, {k: est.get(k) for k in ("posicion", "tamano", "color", "fuente")})
        r = {"frases": total, "primeras": [f"{_mmss(f['en'])} {f['texto']}" for f in frases[:8]]}
        if avisos:
            r["avisos"] = avisos
        return r

    def h_poner_musica(self, archivo=None, consulta=None, genero=None, inicio=0.0, desde=None, volumen=0.6,
                       ducking=True, alinear_drop_a_segundo=None, quitar=False):
        p = self._p()
        if quitar:
            ids = [m["id"] for m in p.pistas["musica"]]
            if not ids:
                return {"nota": "no había música"}
            for i in ids:
                p.quitar(i)
            return {"quitadas": ids}
        descripcion = ""
        if archivo:
            ruta = self._resolver(archivo, EXT_AUDIO + EXT_VIDEO, "archivo de música")
            descripcion = Path(ruta).name
        elif consulta:
            from tools import modo_amv as AMV
            ruta, descripcion, avisos = AMV.resolver_musica(consulta, genero, p.duracion())
            if not ruta:
                raise ErrorEdicion(" ".join(avisos) or f"no encontré «{consulta}»")
        else:
            from tools import ritmos
            g = genero if genero in GENEROS else "phonk"
            self._estado(f"Creando un beat {g}…")
            ruta = ritmos.generar(g, max(20.0, p.duracion() + 4))
            descripcion = f"beat {g} generado (sin derechos de autor)"
        ritmo = None
        try:
            from tools import modo_amv as AMV
            ritmo = AMV.analizar_ritmo(ruta)
        except Exception:  # noqa: BLE001  (sin ritmo se puede poner igual; se avisa abajo)
            ritmo = None
        ini_cancion = float(desde) if desde is not None else 0.0
        en = float(inicio or 0.0)
        aviso = None
        if alinear_drop_a_segundo is not None:
            if not ritmo or not ritmo["caidas"]:
                aviso = "no encontré un drop claro en la canción; la puse desde el principio"
            else:
                drop = float(ritmo["beats"][ritmo["caidas"][0]])
                ini_cancion = drop - (float(alinear_drop_a_segundo) - en)
                if ini_cancion < 0:                    # la canción no alcanza: se retrasa su entrada
                    en = en - ini_cancion
                    ini_cancion = 0.0
        mid = p.poner_musica(ruta, en=en, desde=ini_cancion, volumen=volumen, bajar_con_voz=bool(ducking))
        m = p.buscar(mid)[2]
        r = {"id": mid, "cancion": descripcion, "en": m["en"], "desde_cancion": round(m["desde"], 2),
             "dur": m["dur"]}
        if ritmo:
            off = m["en"] - m["desde"]
            beats = [round(float(b) + off, 2) for b in ritmo["beats"] if m["en"] <= float(b) + off < m["en"] + m["dur"]]
            r.update(bpm=round(ritmo["bpm"], 1), beats_en_linea=beats[:96],
                     drops_en_linea=[round(float(ritmo["beats"][i]) + off, 2) for i in ritmo["caidas"]
                                     if m["en"] <= float(ritmo["beats"][i]) + off < m["en"] + m["dur"]])
        else:
            r["aviso_ritmo"] = "no pude analizar el ritmo de esta canción"
        if aviso:
            r["aviso"] = aviso
        return r

    def h_efecto(self, tipo, inicio, dur=None, intensidad=1.0):
        t = ALIAS_EFECTO.get(str(tipo).lower(), str(tipo).lower())
        if t in ("slow_mo", "camara_lenta"):
            raise ErrorEdicion("para cámara lenta usa la herramienta velocidad (factor 0.5)")
        eid = self._p().agregar_efecto(t, inicio, dur, intensidad)
        return {"id": eid, "tipo": t}

    def h_transicion(self, tipo, id=None, en=None, dur=0.5):  # noqa: A002
        p = self._p()
        t = ALIAS_TRANSICION.get(str(tipo).lower(), str(tipo).lower())
        if not id:
            if en is None:
                raise ErrorEdicion("dime qué clip (id) o en qué segundo está el corte (en)")
            pos = p.posiciones()
            cortes = [(abs(b - float(en)), c["id"]) for c, _a, b in pos[:-1]]
            if not cortes:
                raise ErrorEdicion("solo hay un clip: no hay cortes donde poner transición")
            distancia, id = min(cortes)  # noqa: A001
            if distancia > 1.0:
                raise ErrorEdicion(f"no hay ningún corte cerca del segundo {en} (el más cercano está a "
                                   f"{distancia:.1f}s)")
        p.transicion(id, t, dur)
        return {"clip": id, "tipo": t, "duracion_total": round(p.duracion(), 2)}

    def h_sticker(self, archivo, inicio, dur=2.0, x=0.8, y=0.2, escala=0.3):
        ruta = self._resolver(archivo, EXT_IMAGEN, "sticker")
        return {"id": self._p().agregar_sticker(ruta, inicio, dur, x, y, escala)}

    def h_editar_elemento(self, id, campos):  # noqa: A002
        if not isinstance(campos, dict) or not campos:
            raise ErrorEdicion("campos tiene que ser un objeto con lo que quieres cambiar")
        p = self._p()
        p.editar(id, **campos)
        return {"elemento": p.buscar(id)[2], "duracion_total": round(p.duracion(), 2)}

    def h_quitar_elemento(self, id):  # noqa: A002
        return {"quitado": id, "pista": self._p().quitar(id)}

    def h_formato(self, formato=None, relleno=None):
        p = self._p()
        p.cambiar_formato(formato, relleno)
        return {"formato": p.d["formato"], "relleno": p.d["relleno"]}

    def h_ver_proyecto(self):
        return {"proyecto": self._p().resumen()}

    def h_preview(self):
        from tools import motor_render as MR
        p = self._p()
        self._estado("Armando el preview…")
        r = MR.preview(p, lambda x: self._estado(f"Armando el preview… {int(x * 100)}%"))
        self._video_turno = r["ruta"]
        return {"ruta": r["ruta"], "duracion": r["duracion"], "tardo_segundos": r["segundos_render"]}

    def h_revisar_preview(self):
        p = self._p()
        ruta = p.carpeta / "preview.mp4"
        if not ruta.is_file():
            raise ErrorEdicion("no hay preview todavía: llama primero a preview")
        if ruta.stat().st_mtime < p.ruta.stat().st_mtime - 1:
            raise ErrorEdicion("el preview es más viejo que los últimos cambios: vuelve a llamar a preview")
        problemas = []
        # comprobaciones locales (siempre)
        pico = _pico_db(ruta)
        if pico is not None and pico > -1.0:
            problemas.append({"segundo": None, "tipo": "audio_satura",
                              "detalle": f"el pico de audio llega a {pico:.1f} dB (máximo recomendado -1 dB)"})
        for t in p.pistas["texto"]:
            n = len(t["texto"].split())
            if t["dur"] < max(0.3 * n, 0.3 if n == 1 else 1.0):
                problemas.append({"segundo": t["en"], "tipo": "texto_ilegible",
                                  "detalle": f"«{t['texto']}» dura {t['dur']:.1f}s, muy poco para leerlo"})
        r = {"pico_audio_db": pico, "problemas": problemas}
        # Gemini mira y escucha el preview
        from tools import revisor
        if revisor.disponible():
            self._estado("Luna está revisando su propio preview…")
            try:
                rev = revisor.revisar(str(ruta), self._estado)
                if rev:
                    r["nota"] = rev["nota"]
                    r["resumen"] = rev["resumen"]
                    problemas.extend(rev["problemas"])
                else:
                    r["revision_visual"] = "Gemini no devolvió una revisión válida"
            except Exception as e:  # noqa: BLE001
                r["revision_visual"] = f"no se pudo hacer: {str(e)[:160]}"
        else:
            r["revision_visual"] = "no disponible (falta GEMINI_API_KEY): solo se revisó audio y textos"
        return r

    def h_render_final(self, nombre=None):
        from tools import motor_render as MR
        p = self._p()
        CARPETA_SALIDA.mkdir(exist_ok=True)
        base = _slug(nombre or p.d["nombre"])
        destino = CARPETA_SALIDA / f"{base}.mp4"
        n = 2
        while destino.exists():
            destino = CARPETA_SALIDA / f"{base}_{n}.mp4"
            n += 1
        self._estado("Render final en calidad completa…")
        r = MR.render_final(p, destino, lambda x: self._estado(f"Render final… {int(x * 100)}%"))
        self._video_turno = r["ruta"]
        try:
            self.h_guardar_estilo("ultimo", "estilo del último video renderizado")
        except Exception:  # noqa: BLE001  (guardar el estilo es un extra; el render ya salió bien)
            pass
        return {"ruta": r["ruta"], "duracion": r["duracion"], "tamano": f"{r['tamano'][0]}x{r['tamano'][1]}",
                "codificador": r["codificador"], "tardo_segundos": r["segundos_render"]}

    def h_deshacer(self):
        return {"deshecho": self._p().deshacer(), "duracion_total": round(self._p().duracion(), 2)}

    def h_guardar_estilo(self, nombre, notas=""):
        p = self._p()
        from collections import Counter
        textos = p.pistas["texto"]
        receta = {
            "nombre": nombre, "guardado": time.strftime("%Y-%m-%d %H:%M"), "notas": notas or "",
            "formato": p.d["formato"], "relleno": p.d["relleno"],
            "estilo_subtitulos": p.d.get("estilo_subtitulos") or {},
            "usa_subtitulos": bool(p.pistas["subtitulos"]),
            "textos": [{k: t[k] for k in ("posicion", "tamano", "color", "fuente", "animacion")} for t in textos][:6],
            "efectos": dict(Counter(e["tipo"] for e in p.pistas["efectos"])),
            "transiciones": dict(Counter(c["transicion"]["tipo"] for c in p.pistas["video"] if c.get("transicion"))),
            "musica": [{"cancion": Path(m["ruta"]).name, "volumen": m["volumen"],
                        "ducking": m.get("bajar_con_voz")} for m in p.pistas["musica"]],
            "duracion": round(p.duracion(), 1),
            "largo_medio_plano": round(p.duracion() / max(1, len(p.pistas["video"])), 2),
        }
        CARPETA_ESTILOS.mkdir(exist_ok=True)
        (CARPETA_ESTILOS / f"{_slug(nombre)}.json").write_text(_json(receta), encoding="utf-8")
        return {"guardado": _slug(nombre), "receta": receta}

    def h_cargar_estilo(self, nombre=None):
        archivo = CARPETA_ESTILOS / f"{_slug(nombre or 'ultimo')}.json"
        if not archivo.is_file():
            hay = sorted(x.stem for x in CARPETA_ESTILOS.glob("*.json")) if CARPETA_ESTILOS.is_dir() else []
            raise ErrorEdicion(f"no hay un estilo guardado con el nombre «{nombre or 'ultimo'}». "
                               f"Guardados: {', '.join(hay) or 'ninguno'}")
        receta = json.loads(archivo.read_text(encoding="utf-8"))
        aplicado = []
        if self.proyecto is not None:
            p = self.proyecto
            if receta.get("formato") != p.d["formato"] or receta.get("relleno") != p.d["relleno"]:
                p.cambiar_formato(receta.get("formato"), receta.get("relleno"))
                aplicado.append("formato")
            if receta.get("estilo_subtitulos"):
                p.d["estilo_subtitulos"] = receta["estilo_subtitulos"]
                p.guardar()
                aplicado.append("estilo de subtítulos")
        return {"receta": receta, "ya_aplicado": aplicado,
                "falta": "aplica tú lo demás (textos, efectos, música, ritmo) con las herramientas"}

    # ------------------------------------------------------------------ ejecutar herramienta
    def ejecutar(self, nombre, argumentos):
        """-> dict resultado ({"ok": ...}). Nunca lanza."""
        f = getattr(self, f"h_{nombre}", None)
        if f is None:
            res = {"ok": False, "error": f"la herramienta «{nombre}» no existe"}
        else:
            try:
                args = json.loads(argumentos or "{}") if isinstance(argumentos, str) else (argumentos or {})
                if not isinstance(args, dict):
                    raise ErrorEdicion("los argumentos tienen que ser un objeto JSON")
                out = f(**args)
                res = {"ok": True, **(out if isinstance(out, dict) else {"resultado": out})}
            except json.JSONDecodeError:
                res = {"ok": False, "error": "los argumentos no son JSON válido"}
            except TypeError as e:
                res = {"ok": False, "error": f"parámetros incorrectos: {e}"}
            except ErrorEdicion as e:
                res = {"ok": False, "error": str(e)}
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "error": f"falló por dentro ({e.__class__.__name__}: {str(e)[:200]})"}
                _log(f"{nombre} {argumentos}\n{traceback.format_exc()}")
        self._turno.append((nombre, res["ok"], res.get("error")))
        _log(f"herramienta {nombre} {str(argumentos)[:300]} -> {'ok' if res['ok'] else res.get('error')}")
        return res

    # ------------------------------------------------------------------ conversación
    def _sistema(self):
        estado = self.proyecto.resumen() if self.proyecto else "No hay proyecto abierto todavía."
        adj = "\n".join(f"- {a}" for a in self.adjuntos[-10:]) or "- (ninguno)"
        return (self.prompt + "\n" + CONTEXTO_APP + f"\n## ESTADO ACTUAL\nArchivos del usuario:\n{adj}\n\n{estado}\n")

    def _recortar_memoria(self):
        if len(self.mensajes) <= MAX_MENSAJES:
            return
        corte = len(self.mensajes) - MAX_MENSAJES
        while corte < len(self.mensajes) and self.mensajes[corte]["role"] != "user":
            corte += 1
        self.mensajes = self.mensajes[corte:]

    # ------------------------------------------------------------------ cerebros: Gemini (principal) y Groq (respaldo)
    def _a_gemini(self):
        """Conversación (formato OpenAI) -> contents de Gemini. Las llamadas que hizo Gemini se devuelven con sus
        partes originales (llevan la thoughtSignature obligatoria); las que hizo Groq llevan la firma comodín."""
        contents, nombres = [], {}
        for m in self.mensajes:
            if m["role"] == "user":
                contents.append({"role": "user", "parts": [{"text": m["content"] or "(vacío)"}]})
            elif m["role"] == "assistant":
                for c in m.get("tool_calls") or []:
                    nombres[c["id"]] = c["function"]["name"]
                if m.get("_gemini_parts"):
                    partes = m["_gemini_parts"]
                else:
                    partes = [{"text": m["content"]}] if m.get("content") else []
                    for c in m.get("tool_calls") or []:
                        try:
                            args = json.loads(c["function"]["arguments"] or "{}")
                        except json.JSONDecodeError:
                            args = {}
                        partes.append({"functionCall": {"name": c["function"]["name"], "args": args},
                                       "thoughtSignature": FIRMA_COMODIN})
                if partes:
                    contents.append({"role": "model", "parts": partes})
            elif m["role"] == "tool":
                try:
                    resp = json.loads(m["content"])
                except json.JSONDecodeError:
                    resp = {"texto": m["content"]}
                parte = {"functionResponse": {"name": nombres.get(m["tool_call_id"], "herramienta"),
                                              "response": resp if isinstance(resp, dict) else {"resultado": resp}}}
                if not m["tool_call_id"].startswith("loc_"):
                    parte["functionResponse"]["id"] = m["tool_call_id"]
                if contents and contents[-1]["role"] == "user" and "functionResponse" in contents[-1]["parts"][0]:
                    contents[-1]["parts"].append(parte)          # varias respuestas seguidas van juntas
                else:
                    contents.append({"role": "user", "parts": [parte]})
        return contents

    def _gemini_una_vez(self):
        """-> (texto, [(id, nombre, args_json)], partes_crudas). Lanza _ErrorCerebro con .reintentable / .espera."""
        import requests
        from tools import gemini as GM
        cuerpo = {"systemInstruction": {"parts": [{"text": self._sistema()}]},
                  "contents": self._a_gemini(),
                  "tools": [{"functionDeclarations": [h["function"] for h in HERRAMIENTAS]}],
                  "generationConfig": {"temperature": 0.4, "maxOutputTokens": 16384}}
        try:
            r = requests.post(f"{GM.BASE}/v1beta/models/{GM._modelo()}:generateContent",
                              headers={"x-goog-api-key": GM._clave()}, json=cuerpo, timeout=180)
        except requests.RequestException as e:
            raise _ErrorCerebro(f"sin conexión ({e.__class__.__name__})", True, 5) from None
        if r.status_code != 200:
            try:
                err = r.json().get("error", {})
            except ValueError:
                err = {}
            msg = str(err.get("message") or r.text)[:220]
            if r.status_code == 429:
                diario = "perday" in r.text.lower().replace("_", "").replace(" ", "")
                espera = 20.0
                for det in err.get("details") or []:
                    m = re.match(r"([\d.]+)s", str(det.get("retryDelay", "")))
                    if m:
                        espera = float(m.group(1))
                if diario:
                    raise _ErrorCerebro("se acabó la cuota GRATIS DE HOY de Gemini (se renueva a medianoche, hora "
                                        "del Pacífico)", False)
                raise _ErrorCerebro(f"límite por minuto de Gemini ({msg[:120]})", True, min(60.0, espera + 1))
            if r.status_code in (500, 502, 503, 504):
                raise _ErrorCerebro(f"Gemini está saturado ({r.status_code})", True, 8)
            raise _ErrorCerebro(f"Gemini rechazó el pedido ({r.status_code}: {msg})", False)
        d = r.json()
        self.modelo_real = d.get("modelVersion") or GM._modelo()
        cand = (d.get("candidates") or [{}])[0]
        partes = (cand.get("content") or {}).get("parts") or []
        if not partes:
            fin = cand.get("finishReason") or (d.get("promptFeedback") or {}).get("blockReason") or "sin respuesta"
            raise _ErrorCerebro(f"Gemini no respondió ({fin})", fin in ("MALFORMED_FUNCTION_CALL", "OTHER",
                                                                         "sin respuesta"), 2)
        texto = "".join(p.get("text", "") for p in partes if not p.get("thought")).strip()
        llamadas = []
        for p in partes:
            fc = p.get("functionCall")
            if fc:
                llamadas.append((fc.get("id") or f"loc_{len(self.mensajes)}_{len(llamadas)}", fc["name"],
                                 _json(fc.get("args") or {})))
        return texto, llamadas, partes

    def _groq_una_vez(self):
        if not self.cliente:
            raise _ErrorCerebro("no hay GROQ_API_KEY", False)
        limpios = [{k: v for k, v in m.items() if not k.startswith("_")} for m in self.mensajes]
        try:
            r = self.cliente.chat.completions.create(
                model=self.modelo, messages=[{"role": "system", "content": self._sistema()}] + limpios,
                tools=HERRAMIENTAS, tool_choice="auto", temperature=0.4, max_tokens=4096, reasoning_effort="medium")
        except Exception as e:  # noqa: BLE001
            txt = str(e).lower()
            if "tokens per minute" in txt or "request too large" in txt:
                raise _ErrorCerebro("el pedido es más grande que lo que tu cuenta de Groq deja mandar por minuto "
                                    "(8.000 tokens)", False) from None
            if "per day" in txt:
                raise _ErrorCerebro("se acabaron las peticiones de hoy en Groq", False) from None
            if "rate" in txt or "429" in txt or "503" in txt or "tool_use_failed" in txt or "timeout" in txt:
                raise _ErrorCerebro(f"Groq ocupado ({str(e)[:100]})", True, 5) from None
            raise _ErrorCerebro(f"Groq falló ({e.__class__.__name__}: {str(e)[:160]})", False) from None
        msg = r.choices[0].message
        self.modelo_real = self.modelo
        llamadas = [(c.id, c.function.name, c.function.arguments or "{}") for c in (msg.tool_calls or [])]
        return (msg.content or "").strip(), llamadas, None

    def _llamar(self):
        """Gemini con reintentos y espera; si sigue fallando, Groq; si ambos fallan, RuntimeError claro."""
        errores = []
        for nombre, funcion, intentos in (("Gemini", self._gemini_una_vez, ESPERAS_GEMINI),
                                          ("Groq", self._groq_una_vez, ESPERAS_GROQ)):
            if nombre == "Gemini":
                from tools import gemini as GM
                if not GM.disponible():
                    errores.append("Gemini: no hay GEMINI_API_KEY en el .env")
                    continue
            for i, espera_base in enumerate(intentos):
                try:
                    out = funcion()
                    if self.cerebro != nombre:
                        _log(f"cerebro: {nombre} ({self.modelo_real})")
                    self.cerebro = nombre
                    if errores:
                        self._avisos_cerebro.append(f"{'; '.join(errores)} → seguí con {nombre}")
                    return out
                except _ErrorCerebro as e:
                    _log(f"{nombre} intento {i + 1}: {e}")
                    if not e.reintentable or i == len(intentos) - 1:
                        errores.append(f"{nombre}: {e}")
                        break
                    espera = max(espera_base, e.espera or 0)
                    self._estado(f"{nombre} está ocupado; reintento en {espera:.0f} s…")
                    time.sleep(espera)
        raise RuntimeError("ni Gemini ni Groq me respondieron. " + " | ".join(errores))

    def responder(self, texto, archivos=()):
        self._turno, self._video_turno, self._avisos_cerebro = [], None, []
        nuevos = [str(Path(a).resolve()) for a in (archivos or []) if Path(a).is_file()]
        for a in nuevos:
            if a not in self.adjuntos:
                self.adjuntos.append(a)
        contenido = texto or "(sin texto)"
        if nuevos:
            contenido += "\n\n[Archivos que adjuntó ahora: " + "; ".join(nuevos) + "]"
        self.mensajes.append({"role": "user", "content": contenido})
        final = ""
        try:
            for _ronda in range(MAX_RONDAS):
                texto_ia, llamadas, partes = self._llamar()
                if not llamadas:
                    final = texto_ia
                    self.mensajes.append({"role": "assistant", "content": final})
                    break
                m = {"role": "assistant", "content": texto_ia, "tool_calls": [
                    {"id": cid, "type": "function", "function": {"name": n, "arguments": a}}
                    for cid, n, a in llamadas]}
                if partes is not None:
                    m["_gemini_parts"] = partes
                self.mensajes.append(m)
                for cid, n, a in llamadas:
                    self._estado(f"Luna: {n.replace('_', ' ')}…")
                    res = self.ejecutar(n, a)
                    txt = _json(res)
                    if len(txt) > MAX_RESULTADO:
                        txt = _json({"ok": res["ok"], "recortado": txt[:MAX_RESULTADO]})
                    self.mensajes.append({"role": "tool", "tool_call_id": cid, "content": txt})
            else:
                final = ("Me enredé haciendo demasiados pasos y paré para no dañar nada. Dime qué parte quieres "
                         "que haga primero.")
                self.mensajes.append({"role": "assistant", "content": final})
        except RuntimeError as e:
            hechos = [n for n, ok, _e in self._turno if ok]
            final = (f"No pude terminar: {e}." +
                     (f" Alcancé a hacer: {', '.join(n.replace('_', ' ') for n in hechos)} (quedó guardado en el "
                      f"proyecto)." if hechos else " No cambié nada.") + " Inténtalo de nuevo en un rato.")
            # que la conversación no quede con llamadas sin respuesta
            while self.mensajes and self.mensajes[-1]["role"] == "assistant" and self.mensajes[-1].get("tool_calls"):
                self.mensajes.pop()
        self._recortar_memoria()
        fallos = self._fallos_sin_resolver()
        if self._avisos_cerebro and not final.startswith("No pude terminar"):
            final += "\n\n(Nota: " + self._avisos_cerebro[0] + ".)"
        if fallos:
            final = (final + "\n\n⚠️ Lo que no salió:\n" +
                     "\n".join(f"• {n.replace('_', ' ')}: {e}" for n, e in fallos)).strip()
        opciones = []
        if self._video_turno and self._video_turno.endswith("preview.mp4"):
            opciones = [{"texto": "✅ Me gusta, haz el render final", "valor": "Me gusta, haz el render final",
                         "accion": None},
                        {"texto": "↩️ Deshacer el último cambio", "valor": "Deshaz el último cambio", "accion": None}]
        return {"texto": final or "Listo.", "video": self._video_turno, "opciones": opciones, "fallos": fallos,
                "cerebro": self.cerebro, "modelo": self.modelo_real}

    def _fallos_sin_resolver(self):
        """Errores del turno que no se arreglaron después con la misma herramienta."""
        pendientes = {}
        for nombre, ok, err in self._turno:
            if ok:
                pendientes.pop(nombre, None)
            else:
                pendientes[nombre] = err
        return list(pendientes.items())


# ---------------------------------------------------------------------------------------- análisis local
def _ffmpeg():
    from tools.editor_libre import FFMPEG
    return FFMPEG


def _escenas(ruta, umbral=0.32):
    """Segundos donde cambia el plano (ffmpeg, a baja resolución)."""
    r = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(ruta), "-an", "-vf",
                        f"fps=8,scale=160:-2,select='gt(scene,{umbral})',showinfo", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=900)
    ts = [round(float(m), 2) for m in re.findall(r"pts_time:([\d.]+)", r.stderr)]
    out = []
    for t in ts:
        if not out or t - out[-1] > 0.4:
            out.append(t)
    return out


def _picos_audio(ruta, n=12):
    """Los momentos más fuertes del audio (golpes, gritos): [{segundo, db}]."""
    import numpy as np
    sr = 8000
    r = subprocess.run([_ffmpeg(), "-v", "error", "-i", str(ruta), "-vn", "-ac", "1", "-ar", str(sr), "-t", "3600",
                        "-f", "s16le", "-"], capture_output=True, timeout=900)
    a = np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0
    paso = sr // 4
    k = len(a) // paso
    if k < 8:
        return []
    db = 20 * np.log10(np.sqrt((a[: k * paso].reshape(k, paso) ** 2).mean(axis=1)) + 1e-6)
    umbral = float(np.median(db)) + 6
    cand = [i for i in range(1, k - 1) if db[i] > umbral and db[i] >= db[i - 1] and db[i] >= db[i + 1]]
    cand.sort(key=lambda i: -db[i])
    elegidos = []
    for i in cand:
        if all(abs(i - j) > 8 for j in elegidos):          # separados al menos 2 s
            elegidos.append(i)
        if len(elegidos) >= n:
            break
    return [{"segundo": round(i * 0.25, 2), "db": round(float(db[i]), 1)} for i in sorted(elegidos)]


def _pico_db(ruta):
    r = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(ruta), "-vn", "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=600)
    m = re.search(r"max_volume:\s*(-?[\d.]+) dB", r.stderr)
    return float(m.group(1)) if m else None


def _frases(palabras, max_pal=3):
    """Agrupa palabras [{w, t0, t1}] en frases: corta por puntuación, pausas > 0.5 s o max_pal palabras."""
    frases, act = [], []
    for p in palabras:
        if act and (len(act) >= max_pal or p["t0"] - act[-1]["t1"] > 0.5):
            frases.append(act)
            act = []
        act.append(p)
        if re.search(r"[.!?…,;:]$", p["w"]) and len(act) >= max(1, max_pal // 2):
            frases.append(act)
            act = []
    if act:
        frases.append(act)
    return [{"texto": " ".join(x["w"] for x in f).strip(), "t0": f[0]["t0"], "t1": f[-1]["t1"]} for f in frases]


def _log(texto):
    try:
        with open(RAIZ / "luna_editor.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + texto + "\n")
    except OSError:
        pass
