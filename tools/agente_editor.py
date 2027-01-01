"""
AGENTE EDITOR (ahorra peticiones): Luna edita con MUY pocas llamadas a la IA, para vivir de las cuotas gratis.

    from tools.agente_editor import AgenteEditor
    ag = AgenteEditor(on_estado=print)
    r = ag.responder("hazme un edit épico de esto", ["C:/videos/pelea.mp4"])
    # r = {"texto", "voz", "video", "opciones", "fallos", "peticiones": [(modelo, ok, detalle)]}

Cuántas peticiones gasta:
- Edit nuevo: analizar el video (1, con video; se guarda en caché) + PLAN COMPLETO en JSON (1) + revisar el preview
  y corregirlo (1, con video). El código ejecuta el plan con las herramientas h_* (sin IA por herramienta).
- Corrección puntual («ponlo rojo», «muévelo al 5»): 1 petición con un prompt mínimo.
- Render final, deshacer, ver preview, guardar estilo: 0 peticiones (los entiende el código).
Los modelos rotan (tools/cerebro.py) y cada petición se cuenta (tools/cuotas.py).

Reglas que el código garantiza:
- Cada herramienta devuelve {"ok": true, ...} o {"ok": false, "error": "..."}; lo que falla se le dice al usuario.
- La IA escribe su plan ANTES de ejecutarlo; el resultado real lo agrega la app (nunca un «listo» inventado).
- El video que se enseña sale SOLO de un preview/render que de verdad se generó en este turno.
"""
import hashlib
import json
import os
import re
import subprocess
import time
import traceback
import unicodedata
from pathlib import Path

from tools import cerebro as CB
from tools import memoria as MEM
from tools import prompt_luna as PL
from tools.flujo_ejemplo import FlujoEjemplo
from tools.flujo_explicativo import FlujoExplicativo, pide as _pide_explicativo
from tools.flujo_fotos import FlujoFotos
from tools.flujo_inicio import FlujoInicio
from tools.flujo_inicio import leer as _leer_alcance
from tools.proyecto import (CARPETA_PROYECTOS, EXT_AUDIO, EXT_IMAGEN, EXT_VIDEO, FORMATOS, POSICIONES,
                            RELLENOS, TAMANOS, TRANSICIONES, ErrorEdicion, Proyecto, _slug, info_medio)

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_ESTILOS = RAIZ / "estilos"
CARPETA_SALIDA = RAIZ / "videos_generados"
CARPETA_MAPAS = CARPETA_PROYECTOS / "_mapas"
MAX_CHARS_MAPA = 4200           # el mapa del video que ve la IA (para caber en 8.000 tokens/min de Groq)
FUENTES = ["anton", "bebas", "blackops", "luckiest", "pathway", "oswald", "tiltneon", "neonderthaw", "cormorant",
           "playfair", "abril", "dmserif", "marcellus", "cinzel", "lobster", "pacifico", "courier", "nunito",
           "archivoblack", "poppins_xb", "poppins_b"]
COLORES = ["blanco", "amarillo", "rojo", "negro", "azul", "verde", "naranja", "rosa", "dorado", "morado"]
GENEROS = ["phonk", "trap", "electro", "dembow", "bachata", "lofi"]
ALIAS_EFECTO = {"zoom_punch": "zoom_golpe", "shake": "sacudida", "flash": "destello", "vignette": "vineta",
                "viñeta": "vineta", "blur": "desenfoque", "blanco_y_negro": "bn", "motionblur": "motion_blur"}
ALIAS_TRANSICION = {"corte": "ninguna", "flash": "blanco", "blur": "desenfoque", "fade": "fundido",
                    "slide": "deslizar"}
EFECTOS_TXT = ("golpes: zoom_punch, shake, flash, glitch, negro, motion_blur, desenfoque, vineta, zoom; "
               "color: bn, sepia, calido, frio, cine, vivo, oscuro, vintage, anime, nitido")

CONTRATO_PLAN = f"""
TU TAREA: devolver el EDIT COMPLETO en UN solo JSON. La app lo ejecuta, hace el preview y le cuenta al usuario
lo que de verdad se hizo (tú no escribes ese resumen).
No puedes pedir nada más después: decide todo ahora con el mapa del video.
JSON (omite lo que no uses):
{{ "pregunta": "UNA pregunta solo si algo ambiguo cambia mucho el resultado (si no, vacío); igual armas tu opción",
 "formato": "{'|'.join(FORMATOS)}", "relleno": "{'|'.join(RELLENOS)}",
 "clips": [{{"archivo": 1, "desde": seg, "hasta": seg, "velocidad": 1}}],
 "transiciones": [{{"despues_de_clip": 0, "tipo": "{'|'.join(['corte'] + list(TRANSICIONES))}", "dur": 0.4}}],
 "textos": [{{"texto": "...", "clip": 0, "en": seg, "dur": seg, "posicion": "{'|'.join(POSICIONES)}",
   "tamano": "{'|'.join(TAMANOS)}", "color": "{'|'.join(COLORES)}", "fuente": "{'|'.join(FUENTES)}",
   "estilo": "normal|neon|clave", "emocion": "fuerte|solemne|poetica", "detras": false}}],
 "efectos": [{{"tipo": "...", "clip": 0, "en": seg, "dur": seg, "intensidad": 1}}],
 "camara_lenta": [{{"clip": 0, "en": seg, "dur": seg, "factor": 0.5}}],
 "rafaga_drop": {{"dur": 1.2, "cada": 0.15}} o null,
 "golpes_al_ritmo": {{"zoom": true, "sacudida": true, "beats": "compas|todos|drops|ninguno"}} o null,
 "final": {{"palabra": "HISTORIA", "color": "rojo", "dur": 2}} o null,
 "musica": {{"genero": "{'|'.join(GENEROS)}" o "consulta": "canción artista" o "archivo": "nombre",
   "volumen": 0.6, "ducking": true, "drop_en_clip": 0}} o null,
 "subtitulos": {{"modo": "dialogo|letra", "palabras_por_frase": 1, "posicion": "abajo", "tamano": "grande",
   "color": "blanco", "fuente": "anton"}} o null}}
REGLAS:
- clips: tramos del video ORIGINAL (archivo = número de la lista de videos; desde/hasta en segundos del original),
  en el orden en que salen. Usa los momentos y escenas del mapa; evita las partes aburridas y las pantallas negras.
  Respeta el ritmo de corte del estilo (en AMV/épico: muchos tramos cortos, no un solo clip largo).
- relleno "seguir": vertical que recorta siguiendo la cara o la acción (mejor que "recorte" al centro para
  peleas, deportes y gameplay); "desenfoque": el video completo con fondo borroso (estilo cinemático).
- estilo "neon": letras con brillo que se encienden parpadeando (mejor en amarillo, naranja, rojo o blanco).
- estilo "clave": 1-3 palabras GIGANTES con entrada «pop»; la fuente sale de "emocion" (fuerte = bloque grueso,
  solemne = serif clásica, poetica = caligráfica). No pongas "fuente" si usas "emocion".
- "detras": true = texto GIGANTE de 1-2 palabras DETRÁS de la persona (la app la recorta cuadro a cuadro), con
  glitch de color. Solo personas reales (en anime no). Títulos de lugar ("TOKYO") con fuente serif (playfair).
- Los textos salen del VIDEO (el lugar, la acción, lo que dicen), nunca de las palabras del pedido
  («SFX», «vlog», «AMV», «estilo» no son textos para poner en pantalla).
- textos/efectos/camara_lenta: "clip" = índice del clip (0 = el primero) y "en" = segundos DESDE EL INICIO DE ESE
  CLIP. Efectos disponibles: {EFECTOS_TXT}.
- drop_en_clip: el drop de la canción cae al empezar ese clip (para el momento más fuerte).
- rafaga_drop: en el drop, ráfaga de cortes rapidísimos con los golpes más fuertes y flash en el primero
  (estilo AMV/épico). La app busca sola los golpes; solo dices cuánto dura y cada cuánto corta.
- final: fundido a negro y UNA palabra que resume el edit, parpadeando entre fuentes (estilo cinemático).
- golpes_al_ritmo: la app pone zoom punch en cada golpe del video y en el ritmo, y sacudida en los más fuertes
  (no hace falta que pongas esos efectos a mano en "efectos").
- subtitulos: SOLO si el usuario los pide o si es alguien hablando (vlog, charla, diálogo importante).
  "letra" = la letra de la canción palabra por palabra, animada (neón/bloque alternando), sincronizada con la voz.
  Solo con una canción real con voz (la app comprueba que se oiga voz; los géneros generados son instrumentales).
- Música: usa "consulta" SOLO si el usuario nombró una canción concreta (si no está en su PC, la app lo dirá).
  Si no nombró ninguna, usa "genero" (se genera sin derechos de autor). NUNCA inventes una consulta genérica.
"""

SISTEMA_CORRECCION = f"""Eres Luna, editora de video. El usuario pide un CAMBIO PUNTUAL sobre un proyecto que ya existe.
Cambia SOLO lo que pide y nada más. Tamaños de menor a mayor: {', '.join(TAMANOS)} (si ya está en el máximo, dilo).
Colores: {', '.join(COLORES)}. Fuentes: {', '.join(FUENTES)}. Posiciones: {', '.join(POSICIONES)}.
Efectos: {EFECTOS_TXT}. Transiciones: corte, {', '.join(TRANSICIONES)}. Géneros: {', '.join(GENEROS)}.
Responde SOLO JSON:
{{"ops": [ ... ], "respuesta": "SOLO si ops = []: por qué no cambias nada o la respuesta a su duda"}}
(La app le cuenta al usuario lo que de verdad se cambió: no lo describas tú.)
ops posibles (tiempos en segundos de la LÍNEA DE TIEMPO, la que muestra el proyecto):
 {{"op": "editar", "id": "...", "campos": {{"color": "rojo", "tamano": "gigante", "en": 5, "dur": 2, "texto": "..."}}}}
 {{"op": "quitar", "id": "..."}}
 {{"op": "texto", "texto": "...", "inicio": s, "fin": s, "posicion": "...", "tamano": "...", "color": "...", "fuente": "...", "estilo": "normal|neon|clave", "emocion": "fuerte|solemne|poetica"}}
 {{"op": "efecto", "tipo": "...", "inicio": s, "dur": s, "intensidad": 1}}
 {{"op": "transicion", "en": s, "tipo": "...", "dur": 0.4}}
 {{"op": "cortar", "modo": "quitar|quedarse", "inicio": s, "fin": s}}
 {{"op": "velocidad", "inicio": s, "fin": s, "factor": 0.5}}
 {{"op": "rafaga", "en": s o null (= el drop), "dur": 1.2, "cada": 0.15}}
 {{"op": "golpes_al_ritmo", "zoom": true, "sacudida": true, "beats": "compas|todos|drops|ninguno"}}
 {{"op": "final", "palabra": "...", "color": "rojo", "dur": 2}}
 {{"op": "musica", "consulta": "canción artista" | "genero": "..." | "archivo": "...", "volumen": 0.6}} o {{"op": "musica", "quitar": true}}
 {{"op": "subtitulos", "modo": "dialogo|letra", "palabras_por_frase": 1, "color": "...", "fuente": "...", "tamano": "..."}}
 {{"op": "formato", "formato": "...", "relleno": "..."}}
 {{"op": "rehacer_todo"}}  (SOLO si pide un edit totalmente distinto: otro estilo, otra idea)
Si no es un cambio de edición, ops = [] y respondes en "respuesta"."""

SISTEMA_REVISION = f"""Eres Luna revisando TU PROPIO preview como una editora exigente. Mira y escucha el video.
Busca fallos concretos con su segundo: texto que tapa caras o no se lee, planos aburridos o repetidos, pantallas
negras, cortes fuera de ritmo, efectos exagerados, gancho débil en los primeros 2 s, final sin cierre.
La apertura con paneles verticales que entran uno a uno sobre NEGRO (estilo viaje) es a propósito: no es una
pantalla negra ni bandas mal puestas.
Los textos marcados «DETRÁS de la persona» van entre el fondo y la persona A PROPÓSITO (la persona los tapa
en parte, como en los vlogs): no los muevas ni digas que tapan la cara.
OJO: el video original puede traer textos o subtítulos QUEMADOS en la imagen. Esos NO son elementos del proyecto
y no se pueden quitar: solo corrige elementos que estén en la lista del proyecto (con su id y su texto exacto).
La RÁFAGA de cortes rapidísimos (~0,15 s) en el drop/clímax es a propósito (estilo AMV): no la quites ni la cambies.
Corrige SOLO lo importante (máximo 5 ops) con las mismas ops del editor:
 {{"op": "editar", "id": "...", "campos": {{...}}}}, {{"op": "quitar", "id": "..."}}, {{"op": "efecto", "tipo": "...", "inicio": s, "dur": s}},
 cortar {{modo, inicio, fin}},
 velocidad {{inicio, fin, factor}}, transicion {{en, tipo, dur}}.
Efectos: {EFECTOS_TXT}. Tiempos en segundos de la línea de tiempo.
Responde SOLO JSON: {{"nota": 1-10, "resumen": "una frase honesta", "problemas": [{{"segundo": s, "detalle": "..."}}],
 "ops": [...]}}. Si está bien, ops = [] y no inventes fallos."""


def _json(x):
    return json.dumps(x, ensure_ascii=False, default=str)


def _mmss(t):
    t = max(0.0, float(t))
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _n(x):
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", x)).strip()


class AgenteEditor(FlujoEjemplo, FlujoInicio, FlujoFotos, FlujoExplicativo):
    def __init__(self, cliente=None, prompt_sistema=None, on_estado=None, **_):
        # cliente/prompt_sistema se aceptan por compatibilidad: el cerebro es tools/cerebro.py y el prompt se
        # arma por partes con tools/prompt_luna.py
        self.on_estado = on_estado
        self.proyecto = None
        self.adjuntos = []            # archivos que mandó el usuario en esta sesión
        self._sin_musica = False      # pidió este edit sin música
        self._pendiente = None        # pregunta de estilo esperando respuesta: {"videos", "pedido", "propuesta"}
        self._opciones = []           # botones extra de este turno
        self._rec = None              # recomendador de música del video actual (tools/recomendar_musica.py)
        self._canciones = {}          # id -> canción que ya se enseñó en esta sesión (sus botones siguen valiendo)
        self._tres = []               # las recomendadas de este turno (salen como tarjeta)
        self._tres_ultimas = []       # las últimas 3 que se enseñaron («usa la 2»)
        self._fichas = {}             # ruta del mp3 -> {"titulo", "artista", "genero", "por_que"} (para responder)
        self._por_editar = []         # videos sobre los que solo preguntó: el próximo pedido los edita
        self._ultimas_opciones = []   # botones del último turno: una pregunta no te los quita
        self._espera_cancion = False  # tocó «Otra (dime cuál)»: el próximo mensaje es el nombre
        self.mapas = {}               # ruta -> mapa del video (analizar_video)
        self._estilo_turno = None     # estilo del último plan (amv, vlog…): decide qué plantilla aplica el código
        self._turno = []              # [(herramienta, ok, error)] del turno actual
        self._video_turno = None
        self.peticiones = []          # [(modelo, ok, detalle)] peticiones a la IA de este turno
        self.cerebro = None           # quién respondió la última vez (p. ej. «Gemini Flash-Lite (gemini-3.5-flash-lite)»)
        self.revision = None
        self.notas = []               # avisos de este turno que no son fallos («generé phonk porque…»)
        self._hechos = []             # [(herramienta, args, resultado)] lo que DE VERDAD se ejecutó este turno
        self._inicio_revision = None  # desde qué índice de _hechos son correcciones de la autorrevisión
        self._pedido = ""
        self._respuesta_local = ""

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
    @staticmethod
    def _archivo_mapa(ruta):
        st = os.stat(ruta)
        return CARPETA_MAPAS / (hashlib.sha1(f"{ruta}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:14] + ".json")

    def mapa_guardado(self, ruta):
        """El análisis que ya se hizo de ese video, o None. Solo lee: no gasta peticiones."""
        try:
            return _arreglar_tiempos(json.loads(self._archivo_mapa(ruta).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return None

    def h_analizar_video(self, archivo):
        ruta = self._resolver(archivo, EXT_VIDEO, "video")
        CARPETA_MAPAS.mkdir(parents=True, exist_ok=True)
        cache = self._archivo_mapa(ruta)
        if cache.is_file():
            mapa = _arreglar_tiempos(json.loads(cache.read_text(encoding="utf-8")))
        else:
            mapa = _arreglar_tiempos(self._mapa(ruta))
            if not mapa.get("avisos"):            # un análisis incompleto (p. ej. Gemini saturado) no se guarda:
                cache.write_text(_json(mapa), encoding="utf-8")   # la próxima vez se vuelve a intentar
        # qué juego es (con lo que ya hay: análisis, nombre, resumen, lo que dice): 0 peticiones
        from tools import gameplay as GP
        mapa["juego_detectado"] = j = GP.detectar_juego(mapa, Path(ruta).stem)
        if j["juego"] not in ("otro", "ninguno"):
            mapa["juego"] = j["juego"]                  # lo usa prompt_luna para mandar la subsección del juego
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
        # 1) un modelo Gemini mira y escucha el video completo (1 petición; Flash -> Flash-Lite si no hay cuota)
        from tools import gemini as GM
        hay_voz = inf["audio"]
        d = _analisis_en_cache(ruta)
        if d is None and GM.disponible():
            self._estado("Luna está mirando tu video…")
            try:
                if dur <= GM.PARTE_SEG * 1.25:
                    d, quien = CB.pedir_json("Eres editor de video. Responde SOLO JSON.", GM.PROMPT_VIDEO, 4000,
                                             ruta, self._estado, self.peticiones)
                    mapa["visto_por"] = quien
                else:                                    # videos de más de 25 min: por partes (con Gemini Flash)
                    d = GM.analizar_video(ruta, self._estado)
                    mapa["visto_por"] = "Gemini (por partes)"
            except CB.SinCuota as e:
                mapa["avisos"].append(f"ningún modelo que ve video tiene cuota ahora: {str(e)[:200]}")
            except Exception as e:  # noqa: BLE001
                mapa["avisos"].append(f"no pude ver el video: {str(e)[:160]}")
        elif d is None:
            mapa["avisos"].append("no hay GEMINI_API_KEY: no sé qué pasa en la imagen, solo audio y escenas")
        if d:
            hay_voz = d.get("hay_voz", hay_voz) is not False and inf["audio"]
            mapa.update({k: d.get(k) for k in ("tipo", "juego", "ambiente", "resumen", "hay_voz", "idioma",
                                               "mejor_gancho", "titulo", "musica_sugerida")})
            mapa["momentos"] = [{"inicio": round(float(m.get("inicio", 0)), 1),
                                 "fin": round(float(m.get("fin", 0)), 1), "que_pasa": m.get("que_pasa"),
                                 "intensidad": m.get("intensidad"), "tipo": m.get("tipo"),
                                 "emocion": m.get("emocion")} for m in (d.get("momentos") or [])][:30]
            mapa["aburrido"] = d.get("aburrido") or []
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

    def _es_anime(self, en=None):
        """¿El video (en ese segundo de la línea de tiempo, o cualquiera del proyecto) es anime/dibujo?"""
        p = self._p()
        rutas = [m["ruta"] for m in p.d["medios"].values()]
        if en is not None:
            c, _t = p.linea_a_fuente(float(en))
            if c is not None:
                rutas = [p.d["medios"][c["medio"]]["ruta"]]
        for r in rutas:
            mapa = self.mapas.get(r) or _analisis_en_cache(r) or {}
            if _n(mapa.get("tipo")) == "anime":
                return True
        return False

    def h_agregar_texto(self, texto=None, inicio=None, fin=None, id=None, detras=None, **est):  # noqa: A002
        p = self._p()
        if detras and self._es_anime(inicio):
            self.notas.append("En anime no pongo el texto detrás del personaje (el recorte automático solo funciona "
                              "bien con personas reales): lo dejé delante.")
            detras = None
        est = {k: v for k, v in est.items() if v is not None and k in ("posicion", "tamano", "color", "fuente",
                                                                        "animacion", "estilo", "emocion")}
        if id:
            campos = dict(est)
            if texto is not None:
                campos["texto"] = texto
            _pista, _i, t = p.buscar(id)
            if inicio is not None:
                campos["en"] = float(inicio)
            if fin is not None:
                campos["dur"] = float(fin) - float(campos.get("en", t["en"]))
            antes = dict(t)
            p.editar(id, **campos)
            despues = p.buscar(id)[2]
            return {"id": id, "texto": despues, "cambios": _diferencias(antes, despues)}
        if not texto:
            raise ErrorEdicion("falta el texto")
        ini = float(inicio or 0.0)
        dur = (float(fin) - ini) if fin is not None else max(1.5, 0.35 * len(str(texto).split()) + 1.0)
        if dur <= 0:
            raise ErrorEdicion(f"fin ({fin}) tiene que ser mayor que inicio ({ini})")
        defecto = {"posicion": "centro", "tamano": "grande", "color": "blanco", "fuente": "anton",
                   "animacion": "fundido"}
        if est.get("estilo") == "neon":
            defecto.update(fuente="tiltneon", color="amarillo", animacion="neon")
        elif est.get("estilo") == "clave":                     # la fuente y el color salen de la emoción
            from tools.texto_animado import COLOR_EMOCION, FUENTE_EMOCION
            emo = est.get("emocion") if est.get("emocion") in FUENTE_EMOCION else "fuerte"
            defecto.update(fuente=FUENTE_EMOCION[emo], color=COLOR_EMOCION[emo], tamano="gigante", animacion="pop",
                           emocion=emo)
        defecto.update(est)
        if detras:
            defecto.update(detras=True)
            if "animacion" not in est:
                defecto["animacion"] = "glitch_color"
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
        estilo_extra = {"animado": None}
        if modo == "letra":
            if not p.pistas["musica"]:
                raise ErrorEdicion("no hay música puesta: primero usa poner_musica")
            m = p.pistas["musica"][0]
            from tools import letra
            if letra.es_beat_generado(m["ruta"]):
                raise ErrorEdicion("la música es un beat instrumental generado por mí: no tiene letra que poner. "
                                   "Si quieres letra, pon una canción con voz (archivo en tu PC)")
            # solo el tramo de la canción que suena en el video (más rápido); en la PC, sin gastar peticiones
            # se escucha desde 2 s antes: una palabra pegada al borde del tramo (el «GOLD!» del clímax) no se pierde
            previo = min(2.0, m["desde"])
            titulo = re.sub(r"\s*\[[A-Za-z0-9_-]{11}\]$", "", Path(m["ruta"]).stem)       # sin el [id] de YouTube
            pistas = [w for w in re.split(r"[^A-Za-z]+", titulo) if len(w) >= 3]
            r = letra.palabras(m["ruta"], idioma, self._estado, desde=m["desde"] - previo, dur=m["dur"] + previo,
                               pistas=pistas)
            if not r["hay_voz"]:
                raise ErrorEdicion(f"no le puse letra: la canción no tiene voz clara ({r['motivo']})")
            ws = [w for w in r["palabras"] if w["t0"] >= m["desde"] - 0.15]
            for w in ws:
                w["t0"] = max(w["t0"], m["desde"])
            for i, w in enumerate(ws):                 # palabra por palabra, hasta que empieza la siguiente
                en = m["en"] + (w["t0"] - m["desde"])
                sig = (m["en"] + ws[i + 1]["t0"] - m["desde"]) if i + 1 < len(ws) else en + 1.2
                dur = max(0.18, min(sig - en, (w["t1"] - w["t0"]) + 0.35, 1.2))
                if m["en"] <= en < m["en"] + m["dur"]:
                    frases.append({"texto": w["w"], "en": en, "dur": dur})
            estilo_extra = {"animado": "letra", "posicion": est.get("posicion") or "centro"}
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
                        frases.append({"texto": f["texto"], "en": en, "dur": _dur_frase(f["texto"], dur)})
        if not frases:
            raise ErrorEdicion("no se entendió ninguna palabra en lo que queda del video" +
                               (f" ({'; '.join(avisos)})" if avisos else ""))
        frases.sort(key=lambda x: x["en"])
        estilo = {k: est.get(k) for k in ("posicion", "tamano", "color", "fuente")}
        estilo.update(estilo_extra)
        total = p.poner_subtitulos(frases, estilo)
        r = {"frases": total, "primeras": [f"{_mmss(f['en'])} {f['texto']}" for f in frases[:8]]}
        if avisos:
            r["avisos"] = avisos
        return r

    def h_poner_musica(self, archivo=None, consulta=None, genero=None, inicio=0.0, desde=None, volumen=0.6,
                       ducking=True, alinear_drop_a_segundo=None, quitar=False, evitar=()):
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
            descripcion = _nombre_cancion(ruta)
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
        tramo = None
        if desde is None and not letra_es_generado(ruta):
            # canción real: el mejor tramo para la duración del edit (normalmente el estribillo) y su clímax
            try:
                from tools import cancion as CN
                self._estado("Buscando el estribillo y el clímax de la canción…")
                tramo = CN.mejor_tramo(ruta, max(4.0, p.duracion() - en), evitar=evitar)
            except Exception as e:  # noqa: BLE001
                _log(f"mejor_tramo falló: {e}")
                tramo = None
            if evitar and not tramo:
                raise ErrorEdicion("esta canción no tiene otra parte tan clara; dime tú desde qué segundo la uso")
            if tramo:
                ini_cancion = tramo["desde"]
                if alinear_drop_a_segundo is not None:      # el clímax cae justo en el segundo pedido
                    ini_cancion = tramo["climax"] - (float(alinear_drop_a_segundo) - en)
                    if ini_cancion < 0:
                        en, ini_cancion = en - ini_cancion, 0.0
                    alinear_drop_a_segundo = None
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
        if tramo and m["desde"] <= tramo["climax"] < m["desde"] + m["dur"]:
            m["climax"] = tramo["climax"]                  # segundo DE LA CANCIÓN (la ráfaga va ahí)
            m["tramo_que"] = tramo["etiqueta"]
        m.update(self._fichas.get(str(ruta)) or {})         # título, artista, género: para responder tus preguntas
        if ritmo:
            m["bpm"] = round(ritmo["bpm"], 1)
        p.guardar()
        r = {"id": mid, "cancion": descripcion, "en": m["en"], "desde_cancion": round(m["desde"], 2),
             "dur": m["dur"]}
        if tramo:
            r.update(tramo_desde=round(m["desde"], 2), tramo_hasta=round(m["desde"] + m["dur"], 2),
                     tramo_que=tramo["etiqueta"],
                     climax_en_linea=round(tramo["climax"] - m["desde"] + m["en"], 2) if m.get("climax") else None)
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

    def _ritmo_linea(self):
        """Beats y drops de la música EN SEGUNDOS DE LA LÍNEA DE TIEMPO. -> (beats, drops, bpm) o ([], [], None)."""
        p = self._p()
        if not p.pistas["musica"]:
            return [], [], None
        m = p.pistas["musica"][0]
        from tools import modo_amv as AMV
        r = AMV.analizar_ritmo(m["ruta"])
        if not r:
            return [], [], None
        off = m["en"] - m["desde"]
        dentro = lambda t: m["en"] <= t < m["en"] + m["dur"]            # noqa: E731
        beats = [round(float(b) + off, 3) for b in r["beats"] if dentro(float(b) + off)]
        drops = [round(float(r["beats"][i]) + off, 3) for i in r["caidas"] if dentro(float(r["beats"][i]) + off)]
        if m.get("climax") is not None and dentro(m["climax"] + off):   # el clímax de la canción va primero
            c = round(m["climax"] + off, 3)
            drops = [c] + [d for d in drops if abs(d - c) > 1.0]
        self._unos = [round(float(b) + off, 3) for b in r["beats"][int(r.get("compas0", 0))::4] if dentro(float(b) + off)]
        return beats, drops, r.get("bpm")

    def h_rafaga(self, en=None, dur=1.2, cada=0.15, flash=True):
        """Ráfaga de cortes rapidísimos (cada ~0,15 s) con los momentos más fuertes de los videos, desde el drop
        (o desde «en»), con flash blanco en el primer golpe. No mueve nada más del edit."""
        p = self._p()
        total = p.duracion()
        nota = None
        if en is None:
            _b, drops, _bpm = self._ritmo_linea()
            if drops:
                en = drops[0]
            elif getattr(self, "_unos", None):          # música pareja, sin drop: en un «uno» de compás al ~40 %
                en = min(self._unos, key=lambda u: abs(u - total * 0.4))
                nota = (f"la música no tiene un drop claro, así que la puse en el compás del segundo {en:.1f}")
            else:
                raise ErrorEdicion("no hay música con ritmo para encontrar el drop; dime en qué segundo pongo la ráfaga")
        a = float(en)
        dur = max(0.3, min(float(dur or 1.2), 3.0, total - a))
        cada = max(0.1, min(float(cada or 0.15), 0.5))
        n = max(2, int(round(dur / cada)))
        cada = dur / n
        # momentos fuertes de todos los videos del proyecto, sin repetir lo que ya se ve alrededor del drop
        candidatos = []
        for mid, med in p.d["medios"].items():
            if not med["ruta"].lower().endswith(EXT_VIDEO):
                continue
            # nada que ya se vea en el edit (antes solo se evitaba lo de alrededor del drop: se repetían planos)
            usados = [(c["desde"] - 0.3, c["hasta"] + 0.3) for c, s0, e0 in p.posiciones() if c["medio"] == mid]
            cl = getattr(self, "_climax_amv", None)
            if cl and cl["ruta"] == med["ruta"]:
                usados.append((cl["momento"] - 0.8, cl["momento"] + 0.8))      # el mejor va después, no en la ráfaga
            for x in self._golpes(med["ruta"], n=n * 3, min_sep=0.6, evitar=usados, min_mov=0.5):
                v = self._visto(med["ruta"], x["t"])
                if v is not None and v["malo"]:
                    continue                                    # Gemini lo vio borroso / con texto: fuera
                candidatos.append((x["fuerza"], med["ruta"], x["t"]))
        if len(candidatos) < 2:
            raise ErrorEdicion("no encontré suficientes momentos fuertes en el video para la ráfaga")
        candidatos.sort(key=lambda x: -x[0])
        elegidos = candidatos[:n]
        while len(elegidos) < n:                                 # pocos momentos: se repiten
            elegidos += candidatos[: n - len(elegidos)]
        # el más fuerte primero (es el golpe del drop, con flash) y el resto en orden del video
        primero, resto = elegidos[0], sorted(elegidos[1:], key=lambda x: (x[1], x[2]))
        tramos = [(r, max(0.0, t - cada * 0.35), max(0.0, t - cada * 0.35) + cada) for _f, r, t in [primero] + resto]
        ids = p.reemplazar_tramo(a, a + dur, tramos)
        for c in p.pistas["video"]:                          # marcados: la revisión no puede deshacer la ráfaga
            if c["id"] in ids:
                c["grupo"] = "rafaga"
        p.guardar()
        if flash:
            p.agregar_efecto("destello", round(a, 3), 0.12, 1.0)
        climax = self._poner_climax(a + dur)
        out = {"en": round(a, 2), "dur": round(dur, 2), "cortes": len(ids), "cada": round(cada, 3), "climax": climax,
               "momentos": [f"{Path(r).name} {_mmss(t)}" for _f, r, t in [primero] + resto]}
        if nota:
            out["aviso"] = nota
        return out

    def h_golpes_al_ritmo(self, zoom=True, sacudida=True, beats="compas", desde=0.0, hasta=None, max_por_segundo=1.5):
        """Zoom punch en cada golpe del video y en el ritmo de la música, y sacudida en los golpes más fuertes.
        beats: "compas" (el uno de cada compás), "todos", "drops" o "ninguno". Todo sale del análisis del audio,
        en la PC. Reemplaza los golpes automáticos anteriores (no los que pusiste a mano)."""
        from tools import golpes
        p = self._p()
        total = p.duracion()
        hasta = total if hasta is None else min(total, float(hasta))
        desde = max(0.0, float(desde or 0.0))
        # 1) golpes del VIDEO (impactos de su audio) llevados a la línea de tiempo
        hits = []
        for c, s0, e0 in p.posiciones():
            med = p.d["medios"][c["medio"]]
            if not med.get("audio") or e0 - s0 < 0.25:
                continue
            vel = c.get("velocidad", 1.0)
            for x in golpes.impactos(med["ruta"]):
                if c["desde"] + 0.03 <= x["t"] <= c["hasta"] - 0.03:
                    t = s0 + (x["t"] - c["desde"]) / vel
                    if desde <= t < hasta and x["fuerza"] >= 2.5:
                        hits.append((round(t, 3), x["fuerza"]))
        # el más fuerte gana si dos golpes están pegados; y no más de max_por_segundo
        hits.sort(key=lambda h: -h[1])
        elegidos = []
        sep = max(0.35, 1.0 / max(0.2, float(max_por_segundo)))
        for t, f in hits:
            if all(abs(t - u) >= sep for u, _f in elegidos):
                elegidos.append((t, f))
        elegidos.sort()
        # 2) el RITMO de la música
        bts, drops, _bpm = self._ritmo_linea()
        unos = getattr(self, "_unos", [])
        ritmo = {"compas": unos, "todos": bts, "drops": drops, "ninguno": []}.get(beats, unos)
        ritmo = [b for b in ritmo if desde <= b < hasta and all(abs(b - t) >= 0.3 for t, _f in elegidos)]
        efs = []
        fuertes = sorted(f for _t, f in elegidos)
        corte_fuerte = fuertes[int(len(fuertes) * 0.66)] if fuertes else 99
        for t, f in elegidos:
            if zoom:
                efs.append({"tipo": "zoom_golpe", "en": t, "dur": 0.25, "intensidad": 1.0, "grupo": "auto"})
            if sacudida and f >= corte_fuerte:
                efs.append({"tipo": "sacudida", "en": t, "dur": 0.3, "intensidad": 0.9, "grupo": "auto"})
        for b in ritmo:
            if zoom:
                efs.append({"tipo": "zoom_golpe", "en": b, "dur": 0.2, "intensidad": 0.55, "grupo": "auto"})
        if not efs:
            raise ErrorEdicion("no encontré golpes en el video ni ritmo en la música en ese tramo")
        negro = min([e["en"] for e in p.pistas["efectos"] if e["tipo"] == "fundido_negro"] + [total])
        efs = [e for e in efs if e["en"] + 0.05 < negro]          # nada de golpes sobre el fundido a negro
        for e in list(p.pistas["efectos"]):                    # rehacer: fuera los automáticos de antes
            if e.get("grupo") == "auto" and desde <= e["en"] < hasta:
                p.pistas["efectos"].remove(e)
        p.agregar_efectos(efs, "golpes al ritmo")
        est = p.d.get("estilo_subtitulos") or {}
        if est.get("animado") == "letra":                       # la palabra que cae en un golpe se agranda y vibra
            est["golpes"] = [t for t, _f in elegidos] + list(drops)
            p.d["estilo_subtitulos"] = est
            p.guardar()
        return {"golpes_video": len(elegidos), "en_ritmo": len(ritmo),
                "zooms": sum(1 for e in efs if e["tipo"] == "zoom_golpe"),
                "sacudidas": sum(1 for e in efs if e["tipo"] == "sacudida"),
                "segundos_golpes": [t for t, _f in elegidos][:20]}

    def h_bajar_musica(self, url, titulo=None, canal=None, dur=None):
        """Baja el audio de un link de YouTube a musica/ (solo ese video; de un mix largo, su mejor trozo)."""
        from tools import musica_youtube as MY
        ya = MY.ya_bajada(MY.buscar_link(url) or url)
        try:
            ruta = MY.bajar_mejor_parte(url, self._estado, dur)
        except RuntimeError as e:
            raise ErrorEdicion(str(e)) from e
        return {"ruta": str(ruta), "nombre": Path(ruta).stem, "ya_estaba": bool(ya), "titulo": titulo,
                "canal": canal}

    def h_buscar_musica(self, consulta):
        """Busca una canción en YouTube por nombre (sin descargar) y elige la mejor versión."""
        from tools import musica_youtube as MY
        self._estado(f"Buscando «{consulta}» en YouTube…")
        try:
            rs = MY.buscar(consulta, 8) if MY.es_variante(consulta) else MY.buscar(f"{consulta} official audio")
        except RuntimeError as e:
            raise ErrorEdicion(str(e)) from e
        if not rs:
            raise ErrorEdicion(f"YouTube no encontró nada para «{consulta}»")
        e = MY.elegir(rs, consulta)
        if not e["elegida"]:
            malas = ", ".join(f"«{_corto(t, 40)}» ({m})" for t, m in e["descartadas"][:3])
            raise ErrorEdicion(f"para «{consulta}» solo encontré versiones que no sirven: {malas}. "
                               "Pásame el link de la versión que quieres")
        return {"consulta": consulta, **e}

    def h_acomodar_textos(self):
        """Mueve cada texto (arriba/centro/abajo) a donde no tape las caras que se ven debajo (anime o personas)."""
        from tools import caras as CA
        p = self._p()
        movidos = []
        for t in p.pistas["texto"]:
            if t.get("grupo") in ("final", "hora", "titulo") or t.get("detras"):   # el de detrás se cruza con la persona a propósito
                continue
            self._estado(f"Mirando que «{t['texto'][:20]}» no tape caras…")
            pos, _n_caras = CA.posicion_libre(p, t)
            if pos != t.get("posicion"):
                movidos.append({"texto": t["texto"], "de": t.get("posicion"), "a": pos})
                t["posicion"] = pos
        if movidos:
            p.guardar()
        return {"movidos": movidos}

    def h_final(self, palabra, color="rojo", dur=2.0, fuente=None, animacion="glitch_fuentes"):
        """Cierre: fundido a negro en los últimos «dur» segundos y una palabra que parpadea cambiando de fuente
        (glitch) hasta quedarse fija. La música baja con el fundido."""
        p = self._p()
        palabra = str(palabra or "").strip()
        if not palabra:
            raise ErrorEdicion("falta la palabra del final (p. ej. «HISTORIA»)")
        total = p.duracion()
        # la palabra final se ve al menos 2 s (entra cuando la imagen ya casi está en negro)
        dur = max(2.6, min(max(float(dur or 2.6), 2.6), 4.5, total * 0.5))
        a = round(total - dur, 3)
        for e in list(p.pistas["efectos"]):                # un solo final: se reemplaza el anterior
            if e.get("grupo") == "final":
                p.pistas["efectos"].remove(e)
        for x in list(p.pistas["texto"]):
            if x.get("grupo") == "final":
                p.pistas["texto"].remove(x)
        p.agregar_efectos([{"tipo": "fundido_negro", "en": a, "dur": dur, "grupo": "final"}], "final: fundido")
        entra = round(a + min(0.8, dur * 0.45) * 0.6, 3)  # la palabra aparece cuando ya casi es negro
        limpio = animacion == "fundido"                 # «good night» del vlog: minúsculas, sin glitch
        tid = p.agregar_texto(palabra if limpio else palabra.upper(), en=entra, dur=round(total - entra, 3),
                              posicion="centro", tamano="grande" if limpio else "gigante",
                              color=color if color in COLORES else "rojo",
                              fuente=fuente if fuente in FUENTES else "anton",
                              animacion="fundido" if limpio else "glitch_fuentes")
        p.buscar(tid)[2]["grupo"] = "final"
        for t in list(p.pistas["texto"]):                  # el final va limpio: los textos que seguían, terminan antes
            if t.get("grupo") != "final" and t["en"] + t["dur"] > entra:
                if t["en"] >= entra - 0.4:
                    p.pistas["texto"].remove(t)
                else:
                    t["dur"] = round(entra - t["en"], 3)
        for m in p.pistas["musica"]:
            m["fade_out"] = round(max(m.get("fade_out", 0), dur), 3)
        p.guardar()
        return {"palabra": palabra if limpio else palabra.upper(), "desde": a, "dur": dur, "color": color,
                "animacion": "fundido" if limpio else "glitch_fuentes"}

    def h_sfx(self, modo="auto", volumen=1.0):
        """Un efecto de sonido en cada corte, texto y acción (estilo E). Hechos por código: sin derechos."""
        p = self._p()
        if modo in ("quitar", "ninguno"):
            p.poner_sfx([])
            return {"total": 0, "quitados": True}
        total = p.duracion()
        ev = []                                         # (segundo, nombre, prioridad, por)
        pos = p.posiciones()
        for i, (c, x, _y) in enumerate(pos[1:], 1):
            if c.get("grupo") == "rafaga" and pos[i - 1][0].get("grupo") == "rafaga":
                continue                                # la ráfaga entera lleva un solo golpe (abajo)
            ev.append((max(0.0, x - 0.12), "swish" if i % 2 else "whoosh", 2, "corte"))
        for t in p.pistas["texto"]:
            if t.get("grupo") == "final":
                continue
            nombre = "glitch" if t.get("animacion") in ("glitch_color", "glitch_fuentes") else (
                "obturador" if t.get("fuente") in ("playfair", "cormorant", "dmserif", "cinzel", "marcellus")
                else ("pop" if t.get("tamano") in ("grande", "gigante") else "click"))
            ev.append((t["en"], nombre, 3, "texto"))
        for e in p.pistas["efectos"]:
            if e.get("grupo") == "auto":                # los golpes al ritmo son muchos: no llevan SFX cada uno
                continue
            nombre = {"destello": "obturador", "zoom_golpe": "golpe", "sacudida": "golpe", "glitch": "glitch",
                      "fundido_negro": None}.get(e["tipo"], None)
            if nombre:
                ev.append((e["en"], nombre, 4, "accion"))
        for g_ in p.pistas.get("graficos") or []:
            nombre = {"junto": "pop", "contador": "pop", "logo": "pop", "titulo": "swish", "inserto": "whoosh"}.get(g_["tipo"], "whoosh")
            if g_["tipo"] == "inserto" and _n(g_.get("clave", "")).startswith(("explo", "bomba", "rayo", "trueno")):
                nombre = "impacto"
            ev.append((max(0.0, g_["en"] - 0.08), nombre, 4, "texto"))
            if g_["tipo"] == "contador":                  # cuando el número llega
                ev.append((g_["en"] + min(1.13, g_["dur"] * 0.6), "ding", 4, "texto"))
        raf = [x for c, x, _y in pos if c.get("grupo") == "rafaga"]
        if raf:
            ev.append((min(raf), "golpe", 5, "accion"))
        fin = [t for t in p.pistas["texto"] if t.get("grupo") == "final"]
        if fin:
            ev.append((fin[0]["en"] + 0.2, "ding", 5, "final"))
        ev.sort(key=lambda e: (-e[2], e[0]))
        elegidos = []
        for t, nombre, _pr, por in ev:                  # dos sonidos casi a la vez se pisan: gana el más importante
            if t < total - 0.05 and all(abs(t - u) >= 0.14 for u, _n2, _p in elegidos):
                elegidos.append((t, nombre, por))
        elegidos = self._ej_sonidos(sorted(elegidos), total)       # con un ejemplo: tantos como en él
        n = p.poner_sfx([{"nombre": nm, "en": t, "volumen": volumen, "por": por} for t, nm, por in elegidos])
        cuenta = {}
        for _t, _nm, por in elegidos:
            cuenta[por] = cuenta.get(por, 0) + 1
        return {"total": n, "cortes": cuenta.get("corte", 0), "textos": cuenta.get("texto", 0),
                "acciones": cuenta.get("accion", 0), "final": cuenta.get("final", 0),
                "sonidos": sorted({nm for _t, nm, _p in elegidos})}

    def _poner_horas(self):
        """La hora de grabación, chiquita arriba, al entrar cada escena -> (cuántas, la última)."""
        p = self._p()
        # hora en pantalla (la de grabación del video, si el archivo la trae): chiquita arriba al entrar cada escena
        horas, ultima = 0, None
        for c, x, y in p.posiciones():
            if y - x < 1.0 or c.get("grupo") == "rafaga":
                continue
            hora = _hora_grabacion(p.d["medios"][c["medio"]]["ruta"], c["desde"])
            if not hora:
                continue
            p.agregar_texto(hora, en=round(x + 0.1, 3), dur=round(min(2.0, y - x - 0.15), 3), posicion="arriba",
                            tamano="chico", color="blanco", fuente="nunito", animacion="fundido")
            p.pistas["texto"][-1]["grupo"] = "hora"
            horas += 1
            ultima = hora
        return horas, ultima

    def h_plantilla_vlog(self):
        """Reglas fijas de plantillas/vlog_sfx.json sobre lo que armó el plan: texto grande DETRÁS de la persona con
        glitch de color, títulos de lugar en serif (también detrás), hora en pantalla, flashes en algunos cortes,
        cierre «good night» y un SFX en cada corte, texto y acción."""
        p = self._p()
        hecho = {"detras": [], "anime": False, "hora": None, "flashes": 0}
        anime = self._es_anime()
        hecho["anime"] = anime
        serif = ("playfair", "cormorant", "dmserif", "cinzel", "marcellus", "abril")
        for t in p.pistas["texto"]:
            if t.get("grupo") == "final":
                continue
            grande = t.get("tamano") in ("grande", "gigante") or t.get("estilo") == "clave"
            if not grande or len(str(t["texto"]).split()) > 3:
                continue                                 # frases largas: van delante, para leerse
            lugar = t.get("fuente") in serif
            t.update(tamano="gigante", color="blanco", fuente="playfair" if lugar else "anton",
                     animacion="glitch_color", estilo="normal")
            t.pop("emocion", None)
            if not anime:
                t["detras"] = True
            hecho["detras"].append(t["texto"])
        hecho["horas"], hora = self._poner_horas()
        if hora:
            hecho["hora"] = hora
        # flash en uno de cada 4 cortes (en la referencia: los cambios fuertes)
        cortes = [x for c, x, _y in p.posiciones()[1:] if c.get("grupo") != "rafaga"]
        flashes = [{"tipo": "destello", "en": round(max(0.0, x - 0.05), 3), "dur": 0.22, "intensidad": 0.8,
                    "grupo": "vlog"} for x in cortes[3::4]]
        if flashes:
            p.agregar_efectos(flashes, "flashes del vlog")
        hecho["flashes"] = len(flashes)
        p.guardar()
        if not any(t.get("grupo") == "final" for t in p.pistas["texto"]):
            self.ejecutar("final", {"palabra": "good night", "color": "blanco", "fuente": "playfair",
                                    "animacion": "fundido"})
        self.ejecutar("sfx", {})
        return hecho

    def _apertura_paneles(self):
        """Apertura: paneles verticales que entran uno a uno, con el clímax de la canción al abrirse a pantalla
        completa. -> (segundos que dura, {"paneles", "apertura"})."""
        from tools import apertura as AP
        p = self._p()
        W, H = p.tamano(1.0)
        fps = p.d.get("fps", 30)
        hecho = {}
        pos = p.posiciones()
        momentos = [(p.d["medios"][c["medio"]]["ruta"], c["desde"] + min(0.3, (c["hasta"] - c["desde"]) / 3))
                    for c, _x, _y in pos]
        if len(momentos) < 7:
            extra = []
            for c, _x, _y in pos:
                largo = c["hasta"] - c["desde"]
                extra += [(p.d["medios"][c["medio"]]["ruta"], c["desde"] + largo * f) for f in (0.55, 0.85)
                          if largo > 1.5]
            momentos += extra
        momentos = momentos[:7]
        if len(momentos) >= 3:
            ruta = AP.paneles(momentos, W, H, p.carpeta / "cache", fps=fps)
            d = AP.duracion(len(momentos))

            def meter():
                mid = p.registrar_medio(str(ruta))
                p.pistas["video"].insert(0, {"id": _id_corto("c"), "medio": mid, "desde": 0.0,
                                             "hasta": round(p.d["medios"][mid]["dur"], 3), "velocidad": 1.0,
                                             "volumen": 0.0, "grupo": "apertura"})
                for pista in ("texto", "efectos", "stickers", "subtitulos", "sfx", "musica"):
                    for it in p.pistas[pista]:
                        it["en"] = round(it["en"] + d, 3)
            p._cambiar("apertura con paneles", meter)
            hecho["paneles"] = len(momentos)
            hecho["apertura"] = d
            # la canción: su clímax cae justo cuando se abre a pantalla completa
            if p.pistas["musica"]:
                m = p.pistas["musica"][0]
                self.ejecutar("poner_musica", {"archivo": m["ruta"], "volumen": m.get("volumen", 0.6),
                                               "alinear_drop_a_segundo": d})
        else:
            d = 0.0
            self.notas.append("No hice la apertura de paneles: hacen falta al menos 3 momentos distintos.")
        return d, hecho

    def h_plantilla_viaje(self, titulo=None):
        """Reglas fijas de plantillas/viaje_cinematico.json sobre lo que armó el plan: apertura con paneles verticales
        que entran uno a uno, flash y título serif dorado a pantalla completa (con el clímax de la canción ahí),
        rampas de velocidad, cortes al beat, color cálido, flashes y final con el título."""
        p = self._p()
        hecho = {}
        # 1) rampas: el final de 1 de cada 3 clips se acelera x2 justo antes del corte («fiuu» al siguiente)
        rampas = 0
        for c, x, y in list(p.posiciones())[1::3]:
            if y - x >= 1.4 and c.get("velocidad", 1.0) == 1.0:
                try:
                    p.velocidad_tramo(round(y - 0.5, 3), round(y - 0.02, 3), 2.0)
                    rampas += 1
                except ErrorEdicion:
                    pass
        hecho["rampas"] = rampas
        # 2) apertura con paneles
        d, hecho_ap = self._apertura_paneles()
        hecho.update(hecho_ap)
        # 3) cortes al beat: cada corte se adelanta al golpe de la música más cercano (como mucho 0,45 s)
        beats, _drops, _bpm = self._ritmo_linea()
        al_beat = 0
        if beats:
            # tomas = trozos seguidos del mismo video (una rampa parte el clip en dos, pero es la misma toma)
            vids = p.pistas["video"]
            tomas, k = [], 1 if vids and vids[0].get("grupo") == "apertura" else 0
            while k < len(vids):
                j = k
                while (j + 1 < len(vids) and vids[j + 1]["medio"] == vids[j]["medio"]
                       and abs(vids[j + 1]["desde"] - vids[j]["hasta"]) < 0.02):
                    j += 1
                tomas.append((k, j))
                k = j + 1
            for k, j in tomas[:-1]:                     # el último corte (el final) no se toca
                pos_ = p.posiciones()
                x, y = pos_[k][1], pos_[j][2]
                previos = [b for b in beats if x + 0.35 <= b <= y - 0.02 and y - b <= 0.45]
                if not previos:
                    continue
                recorte = y - previos[-1]
                base = next((i for i in range(k, j + 1) if vids[i].get("velocidad", 1.0) == 1.0), None)
                if base is None or (vids[base]["hasta"] - vids[base]["desde"]) - recorte < 0.3:
                    continue
                vids[base]["hasta"] = round(vids[base]["hasta"] - recorte, 3)
                for i in range(base + 1, j + 1):        # la rampa sigue pegada a su toma
                    vids[i]["desde"] = round(vids[i]["desde"] - recorte, 3)
                    vids[i]["hasta"] = round(vids[i]["hasta"] - recorte, 3)
                al_beat += 1
            p.guardar()
        hecho["al_beat"] = al_beat
        total = p.duracion()
        # 4) color cálido (como la referencia: atardeceres, R-B +17) desde que se abre a pantalla completa
        eid = p.agregar_efecto("lut_viaje", en=round(d, 3), dur=round(total - d, 3))
        p.buscar(eid)[2]["grupo"] = "viaje"
        # 5) flash al abrirse y en 1 de cada 4 cortes
        cortes = [x for c, x, _y in p.posiciones()[2:]]
        flashes = [{"tipo": "destello", "en": round(max(0.0, d - 0.08), 3), "dur": 0.35, "intensidad": 1.0,
                    "grupo": "viaje"}] if d else []
        flashes += [{"tipo": "destello", "en": round(max(0.0, x - 0.05), 3), "dur": 0.22, "intensidad": 0.7,
                     "grupo": "viaje"} for x in cortes[3::4]]
        if flashes:
            p.agregar_efectos(flashes, "flashes del viaje")
        hecho["flashes"] = len(flashes)
        # 6) título serif dorado a pantalla completa + «CINEMATIC» chiquito debajo
        titulo = (str(titulo or "").strip() or next((t["texto"] for t in p.pistas["texto"]
                                                    if len(str(t["texto"]).split()) <= 2 and t.get("grupo") != "final"),
                                                   None) or "Moments")
        titulo = titulo[:1].upper() + titulo[1:].lower() if titulo.isupper() else titulo
        for t in list(p.pistas["texto"]):                  # el título reemplaza al texto del plan con esas palabras
            if t["texto"].lower() == titulo.lower() and t.get("grupo") != "final":
                p.pistas["texto"].remove(t)
        dur_t = round(min(2.8, max(1.6, total - d - 3.5)), 3)
        a = p.agregar_texto(titulo, en=round(d + 0.05, 3), dur=dur_t, posicion="centro", tamano="gigante",
                            color="dorado", fuente="playfair", animacion="fundido")
        b = p.agregar_texto("CINEMATIC", en=round(d + 0.25, 3), dur=round(dur_t - 0.2, 3), posicion="centro",
                            tamano="chico", color="dorado", fuente="cinzel", animacion="fundido")
        for tid, grupo, y in ((a, "titulo", 0.42), (b, "titulo", 0.42 + 0.075)):
            t = p.buscar(tid)[2]
            t["grupo"], t["y"] = grupo, y
        fin_titulo = d + 0.05 + dur_t
        for t in list(p.pistas["texto"]):                  # lo del plan que se encima con el título, espera
            if t.get("grupo") is None and t["en"] < fin_titulo and t["en"] + t["dur"] > d:
                if fin_titulo + 0.2 + t["dur"] <= total - 2.8:
                    t["en"] = round(fin_titulo + 0.2, 3)
                else:
                    p.pistas["texto"].remove(t)
        p.guardar()
        hecho["titulo"] = titulo
        # 7) final con el título; 8) un whoosh en cada corte (más de la mitad de los cortes de la referencia lo lleva)
        self.ejecutar("final", {"palabra": titulo, "color": "dorado", "fuente": "playfair", "animacion": "fundido"})
        self.ejecutar("sfx", {"volumen": 0.8})
        return hecho

    def _palabras_habla(self, ruta):
        """Lo que dice la persona, con tiempos del video original. Groq Whisper (con caché) o, si no, Whisper local."""
        from tools import editor_video as ED
        try:
            ws = ED.transcribir(ruta, self._estado)
            if ws:
                return ws
        except Exception as e:  # noqa: BLE001
            _log(f"transcribir (Groq) falló: {e}")
        from tools import letra
        return letra.palabras(ruta, None, self._estado).get("palabras") or []

    def _palabras_linea(self):
        """Palabras dichas, en segundos de la LÍNEA DE TIEMPO (con la velocidad de cada clip)."""
        p = self._p()
        cache, out = {}, []
        for c, x, _y in p.posiciones():
            m = p.d["medios"][c["medio"]]
            if not m.get("audio") or c.get("grupo") == "apertura":
                continue
            if m["ruta"] not in cache:
                cache[m["ruta"]] = self._palabras_habla(m["ruta"])
            vel = c.get("velocidad", 1.0)
            for w in cache[m["ruta"]]:
                if c["desde"] <= w["t0"] < c["hasta"] - 0.05:
                    out.append({"w": w["w"], "t0": round(x + (w["t0"] - c["desde"]) / vel, 3),
                                "t1": round(x + (min(w["t1"], c["hasta"]) - c["desde"]) / vel, 3)})
        return sorted(out, key=lambda w: w["t0"])

    def h_quitar_silencios(self, minimo=0.5):
        """Quita silencios (> minimo s), muletillas («eh», «este…») y palabras repetidas («que que») de los clips."""
        from tools import limpieza as LZ
        p = self._p()
        quitar = []
        sil_cache, pal_cache = {}, {}
        for c, x, _y in p.posiciones():
            m = p.d["medios"][c["medio"]]
            if not m.get("audio"):
                continue
            r = m["ruta"]
            if r not in sil_cache:
                sil_cache[r] = LZ.silencios(r, minimo=float(minimo))[0]
                pal_cache[r] = LZ.cortes_muletillas(self._palabras_habla(r))
            vel = c.get("velocidad", 1.0)
            for a, b, que in [(a, b, "silencio") for a, b in sil_cache[r]] + [(a, b, "muletilla") for a, b in pal_cache[r]]:
                a, b = max(a, c["desde"]), min(b, c["hasta"])
                if b - a >= 0.12:
                    quitar.append((round(x + (a - c["desde"]) / vel, 3), round(x + (b - c["desde"]) / vel, 3), que))
        quitar.sort()
        antes = p.duracion()
        hechos = {"silencio": 0, "muletilla": 0}
        for a, b, que in reversed(quitar):                  # de atrás para adelante: los segundos de antes no cambian
            if b - a < 0.12 or p.duracion() - (b - a) < 1.0:
                continue
            try:
                p.quitar_tramo(a, b)
                hechos[que] += 1
            except ErrorEdicion:
                continue
        return {"silencios": hechos["silencio"], "muletillas": hechos["muletilla"],
                "segundos": round(antes - p.duracion(), 1), "duracion_total": round(p.duracion(), 2)}

    def h_cortes_amv(self, ritmo=None):
        """Plantilla AMV (plantillas/amv.json, medida de tu AMV de Ippo): rehace la pista de video con planos cortos
        de los momentos más fuertes, cada corte en un beat o medio beat de TU canción y con las duraciones de plano
        de la referencia. Se queda el largo total (los textos del plan no se corren)."""
        pl = _plantilla("amv")
        p = self._p()
        beats, _drops, bpm = self._ritmo_linea()
        if len(beats) < 8:
            raise ErrorEdicion("la canción no tiene un ritmo claro que pueda seguir: sin beats no puedo cortar como "
                               "tu AMV (pásame otra canción)")
        rej = sorted({round(b, 3) for b in beats} | {round((x + y) / 2, 3) for x, y in zip(beats, beats[1:])})
        reg = pl["reglas"]["cortes"]
        patron = [float(x) for x in reg["tomas_seg"] if float(x) >= 0.3] or [0.83]
        mn, mx = float(reg["min_seg"]), float(reg["max_seg"])
        ult_max = float(pl["reglas"]["final"]["ultimo_plano_max_seg"])
        total = p.duracion()
        lento = total * 0.85                    # la referencia se calma al final (planos largos del ganador)
        if ritmo is None:                       # lo que elegiste antes (muy rápido / muy lento / A-B)
            from tools import preferencias as PF
            ritmo = PF.de("amv")["ritmo"]
        ritmo = max(0.6, min(1.8, float(ritmo)))
        self._ritmo_amv = ritmo
        ref_med = float(pl["medido"]["tomas"]["mediana"]) * ritmo

        def armar(escala):
            bordes, i = [0.0], 0
            while total - bordes[-1] > ult_max:
                prev = bordes[-1]
                obj = patron[i % len(patron)] * escala
                i += 1
                if prev >= lento:
                    obj = min(ult_max, max(obj * 1.5, 1.2))
                cands = [g for g in rej if prev + mn <= g <= min(prev + mx, total - mn)]
                t = min(cands, key=lambda g: abs(g - (prev + obj))) if cands else prev + obj
                if t >= total - mn:
                    break
                bordes.append(round(t, 3))
            bordes.append(round(total, 3))
            return bordes, _mediana([y - x for x, y in zip(bordes, bordes[1:])])   # todo el edit, como la referencia
        # comparar con la referencia ANTES de cortar: la rejilla de otra canción estira o acorta los planos (y a
        # saltos de medio beat), así que se prueban escalas del patrón y se queda la que más se parece a tu AMV
        # en plano mediano y en cortes por segundo
        ref_cps = float(pl["medido"]["cortes"]["por_segundo"]) / ritmo
        mejor = None
        for k in range(51):
            esc = 0.5 + k * 0.02
            b_, med_ = armar(esc)
            cps_ = (len(b_) - 2) / max(0.1, total)
            err = abs(med_ - ref_med) / ref_med + 0.5 * abs(cps_ - ref_cps) / ref_cps + 0.02 * abs(esc - 1.0)
            if mejor is None or err < mejor[0]:
                mejor = (err, esc, b_, med_)
        _err, escala, bordes, mediana = mejor
        n = len(bordes) - 1
        # momentos fuertes; los que caen en los tramos que eligió la IA pesan más (la IA elige momentos)
        elegidos_ia = {}
        for c, _s, _e in p.posiciones():
            elegidos_ia.setdefault(p.d["medios"][c["medio"]]["ruta"], []).append((c["desde"], c["hasta"]))
        cands = []
        for med in p.d["medios"].values():
            if not med["ruta"].lower().endswith(EXT_VIDEO):
                continue
            for x in self._golpes(med["ruta"], n=n * 2, min_sep=0.9, min_mov=0.3):
                extra = 1.5 if any(a0 - 0.5 <= x["t"] <= b0 + 0.5 for a0, b0 in elegidos_ia.get(med["ruta"], [])) else 1.0
                cands.append((x["fuerza"] * extra, med["ruta"], float(x["t"]), float(med["dur"])))
        if len(cands) < 3:
            raise ErrorEdicion("no encontré suficientes momentos fuertes en el video para los planos cortos")
        # REGLA FIJA: antes de usar un momento, se MIRA (Gemini puntúa una hoja de miniaturas en 1 petición)
        cands = self._mirar_candidatos(cands, n)
        eleg = cands[:n]
        while len(eleg) < n:                                  # pocos momentos buenos: se repiten
            eleg += cands[: n - len(eleg)]
        mejor = max(eleg, key=lambda x: x[0])
        eleg.sort(key=lambda x: (x[1], x[2]))                 # en el orden de la pelea
        # el mejor plano va en el clímax: lo pone la ráfaga, en el golpe justo DESPUÉS de ella (_poner_climax)
        self._climax_amv = {"nota": round(mejor[0], 3), "ruta": mejor[1], "momento": mejor[2]}
        tramos = []
        for k, (x0, x1) in enumerate(zip(bordes, bordes[1:])):
            _f, ruta, t, dur_m = eleg[k]
            d = x1 - x0
            desde = max(0.0, min(t - min(0.25, d * 0.3), dur_m - d - 0.05))     # el golpe cae justo después del corte
            tramos.append((ruta, round(desde, 3), round(desde + d, 3), t))

        def poner():
            nuevos = []
            for ruta, x0, x1, t in tramos:
                nuevos.append({"id": _id_corto("c"), "medio": p.registrar_medio(ruta), "desde": x0, "hasta": x1,
                               "velocidad": 1.0, "volumen": 0.3, "momento": round(t, 3)})
            p.pistas["video"][:] = nuevos
        p._cambiar("cortes al beat (plantilla AMV)", poner)
        internos = bordes[1:-1]
        en_beat = sum(any(abs(b - g) <= 0.02 for g in rej) for b in internos)
        return {"planos": n, "bpm": round(bpm or 0, 1), "en_beat": round(en_beat / max(1, len(internos)), 2),
                "mediana": round(mediana, 2), "escala": round(escala, 2),
                "vistos": getattr(self, "_seleccion", None),
                "cortes_por_segundo": round(len(internos) / max(0.1, total), 2)}

    def _mirar_candidatos(self, cands, n):
        """cands [(fuerza, ruta, t, dur)] -> los mismos con la nota de verlos, sin los que no sirven (negros,
        borrosos, créditos, logos, texto, transiciones), de mejor a peor. 1 petición a Gemini por edit (se guarda:
        si se rehacen los cortes, no se vuelve a pedir)."""
        from tools import motor_render as MR
        from tools import seleccion as SEL
        cands = sorted(cands, key=lambda x: -x[0])[:min(SEL.MAX_HOJA, max(n + 12, int(n * 1.4)))]
        cache = self._cache_vistos()
        faltan = [c for c in cands if (c[1], round(c[2], 1)) not in cache]
        if faltan:
            liviana = {}
            for med in self._p().d["medios"].values():
                try:
                    liviana[med["ruta"]] = MR._proxy(med)["ruta"]          # miniaturas de la copia 720p
                except Exception:  # noqa: BLE001
                    liviana[med["ruta"]] = med["ruta"]
            self._estado("Luna está mirando los mejores momentos…")

            def pedir(sistema, usuario, max_tokens, imagen=None):
                return self._ia_imagen(sistema, usuario, max_tokens, imagen)
            hoja = (self.proyecto.carpeta / "candidatos.jpg") if self.proyecto is not None else None
            r = SEL.puntuar([{"ruta": liviana.get(c[1], c[1]), "t": c[2], "fuerza": c[0], "k": i}
                             for i, c in enumerate(faltan)], pedir, "AMV de anime", guardar_hoja=hoja)
            for it in r["items"]:
                c = faltan[it["k"]]
                cache[(c[1], round(c[2], 1))] = it
            self._seleccion = SEL.resumen(r)
            self._guardar_vistos()
        out = []
        for c in cands:
            it = cache.get((c[1], round(c[2], 1)))
            if it is None or it["malo"]:
                continue
            out.append((it["nota"], c[1], c[2], c[3]))
        if len(out) < max(3, n // 3):                 # casi todo malo: mejor algo que nada (y se avisa)
            self.notas.append("casi todos los momentos fuertes del video salieron borrosos o con texto: usé los "
                              "menos malos")
            return sorted(cands, key=lambda x: -x[0])
        return sorted(out, key=lambda x: -x[0])

    def _cache_vistos(self):
        """Lo que se vio (Gemini + PC) de cada momento: en memoria y guardado en el proyecto, para que los botones
        sigan funcionando si cierras la app (sin volver a pedirle a Gemini)."""
        cache = getattr(self, "_vistos", None)
        if cache is None:
            cache = self._vistos = {}
        if not cache and self.proyecto is not None:
            for ruta, t, it in self.proyecto.d.get("vistos") or []:
                cache[(ruta, t)] = it
        return cache

    def _guardar_vistos(self):
        if self.proyecto is not None:
            self.proyecto.d["vistos"] = [[r, t, {k: v for k, v in it.items() if k in ("nota", "malo", "estetica",
                                                                                         "accion")}]
                                         for (r, t), it in self._vistos.items()]
            self.proyecto.guardar()

    def _visto(self, ruta, t, tol=0.6):
        """Lo que se vio de ese momento (nota, malo) o None si no se miró."""
        cache = self._cache_vistos()
        mejor = None
        for (r, tt), it in cache.items():
            if r == ruta and abs(tt - t) <= tol and (mejor is None or abs(tt - t) < abs(mejor[0] - t)):
                mejor = (tt, it)
        return mejor[1] if mejor else None

    def _poner_climax(self, t_fin_rafaga):
        """REGLA FIJA: el plano más fuerte (el de mejor nota al verlo) es el golpe que cae justo después de la
        ráfaga del drop. Si ya estaba en otro lado del edit, intercambian lugar (cada plano conserva su largo, y así
        los cortes siguen en el beat). -> segundo del clímax o None."""
        cl = getattr(self, "_climax_amv", None)
        if not cl:
            return None
        p = self._p()
        pos = [(c, s0, e0) for c, s0, e0 in p.posiciones()]
        destino = next(((c, s0, e0) for c, s0, e0 in pos if c.get("grupo") != "rafaga"
                        and abs(s0 - t_fin_rafaga) <= 0.06), None)
        if destino is None:
            return None
        mid = p.registrar_medio(cl["ruta"])

        def colocar(c, ruta_mid, momento):
            largo = (c["hasta"] - c["desde"]) / (c.get("velocidad") or 1.0)
            dur_m = float(p.d["medios"][ruta_mid].get("dur") or 1e9)
            d0 = max(0.0, min(momento - min(0.25, largo * 0.3), dur_m - largo - 0.05))
            c.update(medio=ruta_mid, desde=round(d0, 3), hasta=round(d0 + largo, 3), velocidad=1.0,
                     momento=round(momento, 3))
        c_dest = destino[0]
        viejo = (c_dest["medio"], c_dest.get("momento", c_dest["desde"] + 0.25))
        tenia = next((c for c, _s, _e in pos if c is not c_dest and c["medio"] == mid and c.get("grupo") != "rafaga"
                      and abs(c.get("momento", -99) - cl["momento"]) < 0.3), None)
        colocar(c_dest, mid, cl["momento"])
        c_dest["grupo_climax"] = True
        if tenia is not None:                       # intercambian: el otro plano se queda con el momento de antes
            colocar(tenia, viejo[0], viejo[1])
        p.guardar()
        return round(destino[1], 2)

    def _ia_imagen(self, sistema, usuario, max_tokens, imagen):
        d, quien = CB.pedir_json(sistema, usuario, max_tokens, None, self._estado, self.peticiones, imagen=imagen)
        self.cerebro = quien
        _log(f"IA {quien} (imagen): {_json(d)[:600]}")
        return d

    def _lenta_en_su_plano(self, t, factor=0.5):
        """AMV: cámara lenta DENTRO del plano que está en t, sin cambiar su largo en la línea de tiempo (si el video
        se alargara, todos los cortes de después dejarían de caer en el beat)."""
        p = self._p()
        try:
            factor = max(0.25, min(1.0, float(factor or 0.5)))
        except (TypeError, ValueError):
            factor = 0.5
        for c, a, b in p.posiciones():
            if a - 1e-6 <= t < b and c.get("grupo") != "rafaga":
                largo = b - a
                c["velocidad"] = factor
                c["hasta"] = round(c["desde"] + largo * factor, 3)
                p.guardar()
                self._turno.append(("camara_lenta", True, None))
                self._hechos.append(("camara_lenta", {"inicio": round(a, 2), "fin": round(b, 2), "factor": factor},
                                     {"ok": True}))
                return True
        return False

    def _puntos_fuertes(self):
        """Segundos de la línea de tiempo donde una transición TIENE SENTIDO: el drop / clímax de la canción, los
        cambios de sección (frase de 8 compases donde la energía sube o baja fuerte) y los golpes del video."""
        p = self._p()
        puntos = []
        beats, drops, _bpm = self._ritmo_linea()
        puntos += [("drop", d) for d in drops]
        if p.pistas["musica"] and beats:
            from tools import modo_amv as AMV
            m = p.pistas["musica"][0]
            r = AMV.analizar_ritmo(m["ruta"])
            off = m["en"] - m["desde"]
            b, en = [float(x) for x in r["beats"]], [float(x) for x in r["energia"]]
            c0 = int(r.get("compas0", 0))
            for i in range(c0 + 32, len(b) - 16, 32):            # cada 8 compases
                antes, despues = sum(en[i - 16:i]) / 16, sum(en[i:i + 16]) / 16
                t = round(b[i] + off, 3)
                if m["en"] <= t < m["en"] + m["dur"] and max(antes, despues) / max(1e-6, min(antes, despues)) >= 1.25:
                    puntos.append(("sección", t))
        # golpes FUERTES (la sacudida va solo en los más fuertes; el zoom punch está en casi todos)
        puntos += [("golpe", e["en"]) for e in p.pistas["efectos"] if e["tipo"] in ("sacudida", "destello")]
        return sorted(puntos, key=lambda x: x[1])

    def _transiciones_con_sentido(self, tol=0.2):
        """REGLA FIJA (edits): transición SOLO en un golpe, el drop o un cambio de sección. Las demás se vuelven
        corte seco SIN mover nada (el clip siguiente empieza un poco después en su video: el largo total, la música
        y los textos quedan donde estaban)."""
        p = self._p()
        pos = p.posiciones()
        total = sum(1 for c, _s, _e in pos[:-1] if c.get("transicion"))
        if not total:
            return
        puntos = self._puntos_fuertes()
        quitadas, quedan = 0, []
        for k, (c, _s0, e0) in enumerate(pos[:-1]):
            tr = c.get("transicion")
            if not tr:
                continue
            d = float(tr["dur"])
            motivo = next((n for n, t in puntos if e0 - d - tol <= t <= e0 + tol), None)
            if motivo:
                quedan.append(motivo)
                continue
            sig = pos[k + 1][0]
            v_sig, v_c = float(sig.get("velocidad") or 1.0), float(c.get("velocidad") or 1.0)
            if (sig["hasta"] - sig["desde"]) / v_sig - d >= 0.3:
                sig["desde"] = round(sig["desde"] + d * v_sig, 3)       # el siguiente empieza un poco después
            elif (c["hasta"] - c["desde"]) / v_c - d >= 0.3:
                c["hasta"] = round(c["hasta"] - d * v_c, 3)             # o este termina un poco antes
            else:
                quedan.append("planos muy cortos para quitarla")
                continue
            c.pop("transicion")
            quitadas += 1
        p.guardar()
        self._hechos.append(("transiciones_con_sentido", {}, {"ok": True, "total": total, "quitadas": quitadas,
                                                                "quedan": quedan}))

    def _curva_energia(self, paso=0.5):
        """Energía del edit en el tiempo (0-1): cortes por segundo + golpes visuales + energía de la música,
        suavizada ~2 s. -> {"t": [...], "e": [...], "climax": seg, "objetivo": seg del momento más fuerte, ...}"""
        import numpy as np
        p = self._p()
        total = p.duracion()
        ts = np.arange(0, total, paso)
        if len(ts) < 6:
            return None
        cortes = np.array([s0 for c, s0, _e in p.posiciones()[1:] if c.get("grupo") != "rampa_b"])
        golpes = np.array([e["en"] for e in p.pistas["efectos"]
                           if e["tipo"] in ("zoom_golpe", "sacudida", "destello", "glitch", "motion_blur")])
        def dens(xs, ancho=1.0):
            return np.array([((xs >= t - ancho) & (xs < t + ancho)).sum() / (2 * ancho) for t in ts]) if len(xs) \
                else np.zeros(len(ts))
        mus = np.zeros(len(ts))
        if p.pistas["musica"]:
            from tools import modo_amv as AMV
            m = p.pistas["musica"][0]
            r = AMV.analizar_ritmo(m["ruta"])
            off = m["en"] - m["desde"]
            bt = np.array([float(x) + off for x in r["beats"]])
            en = np.array([float(x) for x in r["energia"]])
            if len(bt) > 1:
                mus = np.interp(ts, bt, en)
                mus[(ts < m["en"]) | (ts > m["en"] + m["dur"])] = 0
        # el fundido final apaga la imagen: ahí la energía baja
        for e in p.pistas["efectos"]:
            if e["tipo"] == "fundido_negro":
                mus[ts >= e["en"]] *= 0.3

        def norm(x):
            return x / x.max() if x.max() > 0 else x
        e = 0.4 * norm(dens(cortes)) + 0.25 * norm(dens(golpes)) + 0.35 * norm(mus)
        k = max(1, int(round(2.0 / paso)))
        e = np.convolve(e, np.ones(k) / k, mode="same")
        climax = float(ts[int(np.argmax(e))])
        _b, drops, _bpm = self._ritmo_linea()
        cl = next((c for c, s0, _e in p.posiciones() if c.get("grupo_climax")), None)
        obj = drops[0] if drops else None
        return {"t": ts, "e": e, "climax": round(climax, 2), "objetivo": obj, "total": total,
                "plano_fuerte": next((round(s0, 2) for c, s0, _e in p.posiciones() if c is cl), None)}

    def _medir_energia(self, tol=1.8):
        """Las 3 partes de la regla: sube -> clímax en el momento más fuerte -> cierra."""
        cv = self._curva_energia()
        if cv is None:
            return None
        t, e, cl, total = cv["t"], cv["e"], cv["climax"], cv["total"]
        tercio = e[t < min(cl, total) * 0.35]
        antes = e[(t >= cl * 0.6) & (t < cl)]
        cierre = e[t >= total * 0.88]
        pico = float(e.max()) or 1.0
        r = {"climax": cl, "objetivo": cv["objetivo"], "plano_fuerte": cv["plano_fuerte"],
             "sube": bool(len(tercio) and len(antes) and tercio.mean() < antes.mean() * 0.95),
             "en_su_lugar": cv["objetivo"] is None or abs(cl - cv["objetivo"]) <= tol,
             "cierra": bool(len(cierre) and cierre.mean() < pico * 0.7),
             "inicio": round(float(tercio.mean()) / pico, 2) if len(tercio) else None,
             "final": round(float(cierre.mean()) / pico, 2) if len(cierre) else None}
        r["cumple"] = r["sube"] and r["en_su_lugar"] and r["cierra"]
        return r

    def _regla_energia(self):
        """REGLA FIJA (edits): curva de energía subida -> clímax -> cierre, con el clímax en el momento más fuerte.
        Se mide; solo si algo no cumple se corrige (y se vuelve a medir)."""
        p = self._p()
        antes = self._medir_energia()
        if antes is None:
            return
        arreglos = []
        if not antes["en_su_lugar"] and antes["objetivo"] is not None:
            # el pico cae lejos del momento más fuerte: menos golpes visuales lejos de él, uno fuerte en él
            obj = antes["objetivo"]
            lejos = [e for e in p.pistas["efectos"] if e["tipo"] in ("zoom_golpe", "sacudida")
                     and e.get("grupo") == "auto" and abs(e["en"] - antes["climax"]) < 2.0 and abs(e["en"] - obj) > 2.0]
            for e in lejos[::2]:
                p.pistas["efectos"].remove(e)
            p.agregar_efecto("sacudida", round(obj, 3), 0.5, 1.2)
            arreglos.append("moví la fuerza al momento más fuerte")
        if not antes["sube"]:
            # el comienzo está tan cargado como el clímax: la mitad de los golpes del primer tercio fuera
            tope = antes["climax"] * 0.35
            ini = [e for e in p.pistas["efectos"] if e["tipo"] in ("zoom_golpe", "sacudida") and e["en"] < tope
                   and e.get("grupo") == "auto"]
            for e in ini[1::2]:
                p.pistas["efectos"].remove(e)
            if ini:
                arreglos.append("aflojé el comienzo para que suba")
        if not antes["cierra"]:
            total = p.duracion()
            fin = [e for e in p.pistas["efectos"] if e["tipo"] in ("zoom_golpe", "sacudida", "glitch")
                   and e["en"] >= total * 0.88]
            for e in fin:
                p.pistas["efectos"].remove(e)
            if fin:
                arreglos.append("calmé el cierre")
        if arreglos:
            p.guardar()
        despues = self._medir_energia() if arreglos else antes
        self._hechos.append(("curva_energia", {}, {"ok": True, "antes": antes, "despues": despues,
                                                    "arreglos": arreglos}))

    # ================================================================== EDITAR CONMIGO (0 peticiones)
    TEXTOS_ESTILO = [
        ("impacto", {"fuente": "anton", "animacion": "pop", "estilo": "normal"}),
        ("neón", {"fuente": "tiltneon", "animacion": "neon", "estilo": "neon"}),
        ("elegante", {"fuente": "playfair", "animacion": "fundido", "estilo": "normal"}),
        ("glitch", {"fuente": "blackops", "animacion": "glitch_fuentes", "estilo": "normal"}),
        ("cómic", {"fuente": "luckiest", "animacion": "pop", "estilo": "normal"}),
    ]
    COLORES_LOOK = {"mas vivos": ("sat", 1.25), "mas apagados": ("sat", 0.78), "mas calidos": ("calido", 15.0),
                    "mas frios": ("calido", -15.0)}
    BOTONES_PREVIEW = [("⚡ Muy rápido", "Muy rápido"), ("🐢 Muy lento", "Muy lento"),
                       ("😴 Momentos aburridos", "Momentos aburridos"), ("🔤 Texto feo", "Texto feo"),
                       ("🎨 Colores", "Colores"), ("🎵 Otra música", "Cambia la canción del edit"),
                       ("❤️ Me gusta", "Me gusta, haz el render final")]

    def _estilo_proyecto(self):
        """El estilo del proyecto actual (amv, cinematico, viaje, vlog, motion...) o None."""
        p = self.proyecto
        if p is None:
            return None
        if p.d.get("estilo_luna"):
            return p.d["estilo_luna"]
        return getattr(self, "_estilo_turno", None)

    def _planos(self):
        """Los planos que se le enseñan al usuario (sin los cortes de la ráfaga ni la 2.ª mitad de una rampa)."""
        out = []
        for c, s0, e0 in self._p().posiciones():
            if c.get("grupo") in ("rafaga", "rampa_b"):
                continue
            out.append((c, s0, e0))
        return out

    def _momentos(self, maximo=40):
        """Miniatura numerada de cada plano elegido -> [{"n", "png", "t", "id"}] (para quitar o cambiar)."""
        from concurrent.futures import ThreadPoolExecutor
        from tools import seleccion as SEL
        p = self._p()
        carpeta = p.carpeta / "momentos"
        carpeta.mkdir(exist_ok=True)
        planos = self._planos()[:maximo]

        def una(x):
            k, (c, s0, _e0) = x
            med = p.d["medios"].get(c["medio"]) or {}
            if not str(med.get("ruta", "")).lower().endswith(EXT_VIDEO):
                return None
            t = float(c.get("momento", (c["desde"] + c["hasta"]) / 2))
            clave = hashlib.md5(f"{med['ruta']}|{t:.2f}".encode()).hexdigest()[:10]
            png = carpeta / f"{clave}.jpg"
            if not png.is_file():
                im = SEL._miniatura(med["ruta"], t)
                if im is None:
                    return None
                im.save(png, quality=85)
            return {"n": k + 1, "png": str(png), "t": round(s0, 2), "id": c["id"]}
        with ThreadPoolExecutor(4) as ex:
            out = [m for m in ex.map(una, enumerate(planos)) if m]
        p.d["momentos"] = [{"n": m["n"], "id": m["id"]} for m in out]
        p.guardar()
        return out

    def _clip_de_momento(self, n):
        for m in self._p().d.get("momentos") or []:
            if m["n"] == n:
                try:
                    return self._p().buscar(m["id"])[2]
                except ErrorEdicion:
                    return None
        return None

    def _otro_momento(self, c, evitar=()):
        """Un momento bueno que NO esté ya en el edit, para el mismo largo de plano. -> (ruta, t) o None."""
        p = self._p()
        usados = [(p.d["medios"][x["medio"]]["ruta"], x.get("momento", x["desde"])) for x in p.pistas["video"]]
        malos = set(p.d.get("momentos_quitados") or [])

        def libre(ruta, t):
            return all(not (r == ruta and abs(u - t) < 1.2) for r, u in usados + list(evitar)) and \
                f"{ruta}|{round(t, 1)}" not in malos and self._permitido(ruta, t)
        vistos = sorted(((it["nota"], r, t) for (r, t), it in self._cache_vistos().items()
                         if not it["malo"]), reverse=True)
        for _nota, r, t in vistos:
            if libre(r, t):
                return r, t
        for med in p.d["medios"].values():
            if med["ruta"].lower().endswith(EXT_VIDEO):
                for x in self._golpes(med["ruta"], n=60, min_sep=0.9, min_mov=0.3):
                    if libre(med["ruta"], x["t"]):
                        return med["ruta"], x["t"]
        return None

    def _reemplazar_plano(self, c, ruta, t):
        """Otro momento en el MISMO plano (mismo largo: los cortes siguen en el beat)."""
        p = self._p()
        largo = p.largo_clip(c)
        mid = p.registrar_medio(ruta)
        dur_m = float(p.d["medios"][mid].get("dur") or 1e9)
        d0 = max(0.0, min(t - min(0.25, largo * 0.3), dur_m - largo - 0.05))

        def f():
            c.update(medio=mid, desde=round(d0, 3), hasta=round(d0 + largo, 3), velocidad=1.0, momento=round(t, 3))
            if c.get("grupo") == "rampa_a":
                c.pop("grupo")
            return c["id"]
        p._cambiar("cambiar un momento", f)

    def _accion_momento(self, n, quitar):
        p = self._p()
        c = self._clip_de_momento(n)
        if c is None:
            return f"No encuentro el momento {n} (mira los números de las miniaturas)."
        med_ruta = p.d["medios"][c["medio"]]["ruta"]
        t_viejo = c.get("momento", c["desde"])
        if quitar:
            p.d.setdefault("momentos_quitados", []).append(f"{med_ruta}|{round(t_viejo, 1)}")
        al_beat = self._estilo_proyecto() in ("amv", "ejemplo") and p.pistas["musica"]
        if quitar and not al_beat:
            r = self.ejecutar("quitar_elemento", {"id": c["id"]})
            if not r["ok"]:
                return f"No pude quitar el momento {n}."
        else:
            # en el AMV quitar = poner otro bueno en su lugar (si se borrara, todos los cortes dejarían el beat)
            otro = self._otro_momento(c, evitar=[(med_ruta, t_viejo)])
            if otro is None:
                return "No me quedan momentos buenos sin usar en tu video para cambiarlo."
            self._reemplazar_plano(c, *otro)
            # si era la 1.ª mitad de una rampa, la 2.ª mitad se va con ella
            sig = next((x for x in p.pistas["video"] if x.get("grupo") == "rampa_b" and x.get("id") != c["id"]
                        and p.pistas["video"].index(x) == p.pistas["video"].index(c) + 1), None)
            if sig is not None:
                self._reemplazar_plano(sig, otro[0], otro[1] + p.largo_clip(c))
                sig.pop("grupo", None)
        r = self.ejecutar("preview", {})
        hecho = "Lo quité" if quitar and not al_beat else "Puse otro momento en su lugar"
        return f"{hecho} (momento {n})." + ("" if r["ok"] else " Pero el preview no salió.")

    def _rehacer_amv(self, ritmo):
        """Rehace los cortes del AMV con otro ritmo y todo lo que depende de ellos (ráfaga, clímax, rampas, golpes,
        transiciones, energía). Los textos, la letra y el color se quedan. 0 peticiones."""
        p = self._p()
        lut = next((dict(e) for e in p.pistas["efectos"] if e["tipo"].startswith("lut_")), None)
        r = self.ejecutar("cortes_amv", {"ritmo": ritmo})
        if not r["ok"]:
            return False
        p.pistas["efectos"][:] = [e for e in p.pistas["efectos"]          # el flash de la ráfaga anterior
                                  if not (e["tipo"] == "destello" and e["dur"] <= 0.15)]
        self.ejecutar("rafaga", {})
        self._rampas()
        self.ejecutar("golpes_al_ritmo", {"zoom": True, "sacudida": True, "beats": "compas"})
        self._regla_energia()
        if lut and not any(e["tipo"] == lut["tipo"] for e in p.pistas["efectos"]):
            p.pistas["efectos"].append(lut)
            p.guardar()
        return True

    def _ritmo(self, mas_lento):
        """«Muy rápido» -> planos más largos; «muy lento» -> más cortos. Se guarda para la próxima vez."""
        from tools import preferencias as PF
        estilo = self._estilo_proyecto() or "general"
        if estilo == "ejemplo":
            return self._ritmo_ejemplo(mas_lento)
        factor = 1.25 if mas_lento else 0.8
        nuevo = PF.ajustar(estilo, "ritmo", factor)
        p = self._p()
        if estilo == "amv" and p.pistas["musica"]:
            ok = self._rehacer_amv(nuevo)
            if ok:
                self.ejecutar("preview", {})
            que = "más calmado (planos más largos)" if mas_lento else "más rápido (planos más cortos)"
            return (f"Lo hice {que}; los cortes siguen en el beat. Lo recuerdo para tus próximos AMV."
                    if ok else "No pude rehacer los cortes.")
        pedido = ("el ritmo está muy rápido: haz los planos más largos y con menos cortes" if mas_lento else
                  "el ritmo está muy lento: haz los planos más cortos, con más cortes y más energía")
        respuesta, _r = self._corregir(pedido)
        return respuesta or "Cambié el ritmo. Lo recuerdo para la próxima vez."

    def _aburridos(self, fraccion=0.25):
        """Los planos con peor nota (al verlos) se cambian por los mejores momentos que no se usaron."""
        p = self._p()
        estilo = self._estilo_proyecto()
        if not (estilo == "amv" and p.pistas["musica"]):
            respuesta, _r = self._corregir("hay momentos aburridos: cambia los planos más quietos y flojos por "
                                           "momentos con más acción del video")
            return respuesta or "Cambié los momentos más flojos."
        planos = [c for c, _s, _e in self._planos() if not c.get("grupo_climax") and c.get("grupo") != "final"]

        def nota(c):
            v = self._visto(p.d["medios"][c["medio"]]["ruta"], c.get("momento", c["desde"]))
            return (v or {}).get("nota", 0.5)
        flojos = sorted(planos, key=nota)[:max(1, int(len(planos) * fraccion))]
        cambiados = 0
        for c in flojos:
            otro = self._otro_momento(c)
            if otro is None:
                break
            ruta_v = p.d["medios"][c["medio"]]["ruta"]
            p.d.setdefault("momentos_quitados", []).append(f"{ruta_v}|{round(c.get('momento', c['desde']), 1)}")
            self._reemplazar_plano(c, *otro)
            cambiados += 1
        if not cambiados:
            return "No me quedan momentos mejores sin usar en tu video."
        self.ejecutar("preview", {})
        return f"Cambié los {cambiados} planos más flojos por los mejores momentos que no había usado."

    def _texto_feo(self):
        from tools import preferencias as PF
        p = self._p()
        textos = [t for t in p.pistas["texto"] if t.get("grupo") in (None, "final")]
        if not textos:
            return "Este edit no tiene textos propios (la letra o los subtítulos se cambian aparte: dímelo)."
        estilo = self._estilo_proyecto() or "general"
        nombres = [n for n, _x in self.TEXTOS_ESTILO]
        actual = PF.de(estilo)["texto"]
        k = (nombres.index(actual) + 1) % len(nombres) if actual in nombres else 0
        nombre, campos = self.TEXTOS_ESTILO[k]

        def f():
            for t in textos:
                t.update(campos)
            return len(textos)
        p._cambiar(f"texto estilo {nombre}", f)
        PF.poner(estilo, "texto", nombre)
        self.ejecutar("preview", {})
        return (f"Puse los textos en estilo «{nombre}». Si tampoco te gusta, vuelve a tocar «Texto feo» y pruebo "
                f"otro; el que dejes es el que usaré la próxima vez.")

    def _colores(self, look=None):
        from tools import preferencias as PF
        if look is None:
            self._opciones = [{"texto": t, "valor": f"Colores {v}", "accion": None} for t, v in
                              (("🌈 Más vivos", "más vivos"), ("🌫️ Más apagados", "más apagados"),
                               ("☀️ Más cálidos", "más cálidos"), ("❄️ Más fríos", "más fríos"))]
            return "¿Cómo los quieres?"
        p = self._p()
        estilo = self._estilo_proyecto() or "general"
        ef = next((e for e in p.pistas["efectos"] if e["tipo"].startswith("lut_")), None)
        if ef is None:                       # videos sin LUT de estilo: la del vlog (suave), solo para corregir
            eid = p.agregar_efecto("lut_vlog", 0.0, round(p.duracion(), 3))
            ef = p.buscar(eid)[2]
        clave, x = self.COLORES_LOOK[look]
        if clave == "sat":
            ef["sat"] = round(max(0.5, min(1.6, float(ef.get("sat", 1.0)) * x)), 2)
            PF.ajustar(estilo, "sat", factor=x)
        else:
            ef["calido"] = round(max(-60, min(60, float(ef.get("calido", 0.0)) + x)), 1)
            PF.ajustar(estilo, "calido", suma=x)
        p.guardar()
        self.ejecutar("preview", {})
        return f"Listo: colores {look.replace('mas', 'más').replace('calidos', 'cálidos').replace('frios', 'fríos')}. Lo recuerdo para la próxima vez."

    def _otra_musica(self, genero=None):
        mapa = next(iter(self.mapas.values()), {}) if self.mapas else {}
        if not mapa:                                 # proyecto reabierto: el análisis está guardado (0 peticiones)
            v = next((m["ruta"] for m in self._p().d["medios"].values() if m["ruta"].lower().endswith(EXT_VIDEO)), None)
            if v:
                r = self.ejecutar("analizar_video", {"archivo": v})
                mapa = r if r["ok"] else {}
        return self._recomendar_tres(mapa, genero)

    # ------------------------------------------------------------------ música: recomendaciones por secciones
    def _recomendar_tres(self, mapa=None, genero=None, otras=False):
        """Canciones actuales comprobadas en YouTube (sin bajar nada), por secciones: para tu video, phonk y reggaetón;
        o 3 de un género («Bachata»). mapa = video nuevo; None = el mismo video. otras = 3 más de lo que se veía."""
        from tools import recomendar_musica as RM
        nuevo = mapa is not None and (self._rec is None or self._rec.mapa is not mapa)
        if nuevo or self._rec is None:
            self._rec = RM.Recomendador()
        rec = self._rec
        rec.on_estado, rec.registro = self._estado, self.peticiones
        estilo = (self._pendiente or {}).get("estilo") or self._estilo_proyecto()
        estilo = estilo if estilo in PALABRAS_ESTILO else (self._pendiente or {}).get("propuesta")
        rec.estilo = estilo or rec.estilo
        try:
            if nuevo or not rec.lotes:
                rec.nuevo(mapa or {}, estilo, clasicos=RM.pide_clasicos((self._pendiente or {}).get("pedido")))
            if genero:
                self._tres = rec.de(genero)
            elif otras and self._tres_ultimas:
                self._tres = rec.otras(tuple(s["clave"] for s in self._tres_ultimas))
            else:
                self._tres = rec.secciones()
        except RuntimeError as e:                    # YouTube no responde: no se enseña nada sin comprobar
            self._tres = []
            self.notas.append(f"no pude comprobar canciones: {str(e)[:200]}")
        for c, motivo in rec.descartadas:
            _log(f"música descartada: {c['titulo']} - {c['artista']} ({motivo})")
        rec.descartadas = []
        if rec.sin_ia:
            _log(f"música sin IA: {rec.sin_ia}")
            self.notas.append("la IA no estaba disponible para la música: elegí de lo que más suena ahora en YouTube")
        n = 0
        for sec in self._tres:                       # numeradas de corrido: «usa la 5»
            for c in sec["canciones"]:
                n += 1
                c["n"] = n
                self._canciones[c["id"]] = c
        self._opciones += self._botones_musica()
        if not self._tres:
            return "No encontré canciones comprobadas ahora mismo. Dime una (nombre o link de YouTube) o sigue sin música."
        from tools import musica_youtube as MY
        MY.precargar([c["id"] for c in self._tres[0]["canciones"]])
        self._tres_ultimas = list(self._tres)
        que = f"Esto es lo que hay de {genero} para tu video" if genero else "Otras para tu video" if otras else \
            "Esta música actual le va a tu video"
        return f"{que}. Dale a ▶️ para oírla aquí mismo y a ✅ para usarla.\n¿Quieres otro estilo?"

    @staticmethod
    def _botones_musica():
        return [{"texto": t, "valor": v, "accion": None} for t, v in
                (("🥁 Dembow", "Algo de dembow"), ("🪩 Funk brasileño", "Algo de funk brasileño"), ("🌹 Bachata", "Algo de bachata"),
                 ("🔥 Trap", "Algo de trap"), ("🎛️ Electrónica", "Algo de electrónica"), ("✍️ Otra (dime cuál)", "Otra canción, dime cuál"),
                 ("🎲 Otras canciones", "Otras 3 canciones"), ("🔇 Sin música", "Sin música"))]

    def _cancion_elegida(self, texto):
        """«Usar la recomendada <id>» (botón) o «usa la 2» / «la segunda» (escrito) -> la canción, o None."""
        m = re.search(r"recomendada ([A-Za-z0-9_-]{11})\s*$", texto or "")
        if m:
            return self._canciones.get(m.group(1))
        m = re.match(r"^(?:usa|usar|quiero|ponle|pon|con)?\s*(?:la )?(?:cancion |numero |opcion )?"
                     r"([1-9]|primera|segunda|tercera)$", _n(texto))
        if m and self._tres_ultimas and (self._pendiente or {}).get("paso", "musica") == "musica":
            i = {"primera": 1, "segunda": 2, "tercera": 3}.get(m.group(1)) or int(m.group(1))
            return next((c for sec in self._tres_ultimas for c in sec["canciones"] if c["n"] == i), None)
        return None

    def escuchar(self, id_, de_nuevo=False):
        """▶️ Escuchar una recomendada: la URL del audio para oírla en el programa, desde el estribillo. No descarga
        nada (0 peticiones). «stream» = None si YouTube no lo da (queda el link para abrirla allí)."""
        from tools import musica_youtube as MY
        c = self._canciones.get(id_)
        if c is None:
            raise ErrorEdicion("ya no tengo esa canción a mano; pídeme otras")
        d = MY.completo(id_, de_nuevo=de_nuevo) or {}
        if d and not d.get("stream") and not de_nuevo:
            d = MY.completo(id_, de_nuevo=True) or {}
        seg = MY.mejor_segundo(c["url"], c.get("dur"))[0] if d else int(float(c.get("dur") or 0) * 0.3)
        return {"id": id_, "stream": d.get("stream"), "segundo": seg, "url": f"{c['url']}&t={seg}s",
                "titulo": c["titulo"], "artista": c["artista"]}

    def _bajar_para_edit(self, url, titulo=None, canal=None, ficha=None, dur=None):
        """Baja la canción a musica/, la deja como LA canción del edit y la guarda en tus preferencias."""
        from tools import musica_youtube as MY
        from tools import preferencias as PF
        url = MY.buscar_link(url) or url
        if not ficha:
            d = MY.datos(url) or {}                       # título y artista de verdad (para recordarla y responder)
            ficha = {"id": MY._id(url), "titulo": titulo or d.get("titulo"),
                     "artista": d.get("artista") or canal or d.get("canal") or ""}
            dur = dur or d.get("dur")
        r = self.ejecutar("bajar_musica", {"url": url, "titulo": titulo, "canal": canal, "dur": dur or ficha.get("dur")})
        if not r["ok"]:
            return False
        ficha = dict(ficha, titulo=ficha.get("titulo") or _nombre_cancion(r["ruta"]))
        self._fichas[r["ruta"]] = {k: ficha[k] for k in ("titulo", "artista", "genero", "por_que") if ficha.get(k)}
        self.adjuntos = [a for a in self.adjuntos if a != r["ruta"]] + [r["ruta"]]
        PF.musica_elegida(ficha)
        return True

    def _id_cancion_proyecto(self):
        pista = self.proyecto.pistas["musica"] if self.proyecto is not None else []
        m = re.search(r"\[([A-Za-z0-9_-]{11})\]\.\w+$", str(pista[0]["ruta"])) if pista else None
        return m.group(1) if m else None

    def _quitar_musica(self):
        if not self._p().pistas["musica"]:
            return "Este edit ya no tiene música."
        self.ejecutar("poner_musica", {"quitar": True})
        self.adjuntos = [a for a in self.adjuntos if not a.lower().endswith(EXT_AUDIO)]
        self.ejecutar("preview", {})
        return ""

    def _version_b(self):
        """2.ª versión corta para elegir (A/B): la B va en la dirección que más eliges (o la contraria a la A si
        nunca elegiste). Se arma en una copia del proyecto; 0 peticiones."""
        import shutil
        from tools import preferencias as PF
        from tools.proyecto import Proyecto
        a = self._p()
        if self._estilo_proyecto() != "amv" or not a.pistas["musica"] or a.duracion() > 40 or \
                (a.d.get("alcance") or {}).get("que") == "completo":
            return None
        pref = PF.de("amv")
        rapida = pref["ab"].get("rapida", 0) >= pref["ab"].get("calmada", 0)
        ritmo_b = round(pref["ritmo"] * (0.78 if rapida else 1.3), 3)
        carpeta_b = a.carpeta.with_name(a.carpeta.name + "_B")
        shutil.rmtree(carpeta_b, ignore_errors=True)
        shutil.copytree(a.carpeta, carpeta_b, ignore=shutil.ignore_patterns("*.mp4", "momentos"))
        b = Proyecto.cargar(carpeta_b)
        self.proyecto, guardado_turno = b, self._video_turno
        n_hechos, n_turno = len(self._hechos), len(self._turno)     # lo de la B no va en el resumen de la A
        try:
            self._estado("Luna está armando la versión B…")
            if not self._rehacer_amv(ritmo_b):
                return None
            r = self.ejecutar("preview", {})
            ruta_b = self._video_turno if r["ok"] else None
        finally:
            self.proyecto, self._video_turno = a, guardado_turno
            fallos_b = [(n, ok, e) for n, ok, e in self._turno[n_turno:] if not ok]
            del self._hechos[n_hechos:], self._turno[n_turno:]
            for n, _ok, e in fallos_b:
                self.notas.append(f"en la versión B no salió «{n.replace('_', ' ')}»: {e}")
        if not ruta_b:
            return None
        self._ab = {"b": str(carpeta_b), "video_b": ruta_b, "tipo_b": "rapida" if rapida else "calmada",
                    "ritmo_b": ritmo_b}
        a.d["ab"] = self._ab
        a.guardar()
        return self._ab

    def _elegir_ab(self, letra):
        from tools import preferencias as PF
        from tools.proyecto import Proyecto
        ab = getattr(self, "_ab", None) or self._p().d.get("ab")
        if not ab:
            return "No tengo dos versiones para elegir ahora."
        self._p().d.pop("ab", None)
        self._p().guardar()
        tipo_a = "calmada" if ab["tipo_b"] == "rapida" else "rapida"
        if letra == "b":
            self.proyecto = Proyecto.cargar(ab["b"])
            self.proyecto.d["estilo_luna"] = "amv"
            self.proyecto.guardar()
            PF.poner("amv", "ritmo", ab["ritmo_b"])
            PF.contar("amv", "ab", ab["tipo_b"])
            self._video_turno = ab["video_b"]
            elegida = "la B"
        else:
            PF.contar("amv", "ab", tipo_a)
            self._video_turno = str(self._p().carpeta / "preview.mp4")
            elegida = "la A"
        self._ab = None
        return f"Me quedo con {elegida}; seguimos con esa (y lo tengo en cuenta para la próxima)."

    def _color_estilo(self):
        """REGLA FIJA (edits): el color es la LUT del estilo + nitidez suave, en todo el video (una sola vez)."""
        p = self._p()
        tipo = "lut_" + self._estilo_turno
        # un solo color: los filtros de color del plan (anime, vivo, cine…) se pisaban con la LUT
        from tools.editor_libre import FILTROS
        from tools.proyecto import GOLPES
        p.pistas["efectos"][:] = [e for e in p.pistas["efectos"] if e["tipo"] in GOLPES or e["tipo"] not in FILTROS
                                  or e["tipo"] == tipo]
        if not any(e["tipo"] == tipo for e in p.pistas["efectos"]):
            from tools import preferencias as PF
            pref = PF.de(self._estilo_turno)
            eid = p.agregar_efecto(tipo, 0.0, round(p.duracion(), 3))
            ef = p.buscar(eid)[2]
            if abs(pref["sat"] - 1) >= 0.05 or abs(pref["calido"]) >= 3:
                ef["sat"], ef["calido"] = pref["sat"], pref["calido"]
                p.guardar()
        else:
            p.guardar()

    def _medir_color(self):
        """Mide el color del preview y lo compara con el MEDIDO de tu referencia; si se aleja (saturación o
        calidez), corrige la LUT (fuerza / corrimiento cálido) y rehace el preview UNA vez. Solo toca lo que no
        cumple."""
        from tools import luts
        estilo = self._estilo_turno
        if estilo not in PLANTILLA_COLOR or self.proyecto is None:
            return
        p = self._p()
        ef = next((e for e in p.pistas["efectos"] if e["tipo"] == "lut_" + estilo), None)
        objetivo = _plantilla(PLANTILLA_COLOR[estilo])["medido"].get("color")
        ruta = Path(self._video_turno) if self._video_turno else p.carpeta / "preview.mp4"
        if ef is None or not objetivo or not ruta.is_file():
            return
        from tools import preferencias as PF
        pref = PF.de(estilo)                  # lo que TÚ elegiste en «Colores» manda sobre la referencia
        objetivo = dict(objetivo, saturacion=objetivo["saturacion"] * pref["sat"],
                        calido=objetivo["calido"] + pref["calido"])
        antes = luts.medir(ruta)
        ok, motivos = luts.cumple(antes, objetivo)
        res = {"ok": True, "medido": antes, "referencia": objetivo, "cumple": ok, "corregido": False}
        medido = antes
        for _vuelta in range(2):                      # como mucho 2 correcciones (cada una rehace el preview)
            if res["cumple"]:
                break
            nuevo = luts.corregir(float(ef.get("sat", 1.0)), float(ef.get("calido", 0.0)), medido, objetivo)
            if not nuevo:
                break
            ef["sat"], ef["calido"] = nuevo
            p.guardar()
            if not self.ejecutar("preview", {})["ok"]:
                break
            ruta = Path(self._video_turno) if self._video_turno else p.carpeta / "preview.mp4"
            medido = res["medido"] = luts.medir(ruta)
            res["cumple"] = luts.cumple(medido, objetivo)[0]
            res.update(corregido=True, antes=antes, motivos=motivos)
        self._hechos.append(("color_estilo", {"estilo": estilo}, res))

    RAMPA_LENTO, RAMPA_RAPIDO = 0.45, 1.7

    def _rampas(self, maximo=3, min_largo=0.8, separacion=3.0):
        """REGLA FIJA (edits): rampas de velocidad en los planos más fuertes: LENTO antes del golpe y RÁPIDO después.
        El plano conserva su largo en la línea de tiempo (los cortes siguen en el beat): se parte en 2 trozos del
        mismo momento del video (grupo rampa_a / rampa_b). -> lista de segundos donde quedó cada golpe."""
        p = self._p()
        total = p.duracion()
        beats, _d, _b = self._ritmo_linea()
        rej = sorted({round(b, 3) for b in beats} | {round((x + y) / 2, 3) for x, y in zip(beats, beats[1:])})
        pos = p.posiciones()
        cands = []
        for k, (c, s0, e0) in enumerate(pos):
            if c.get("grupo") in ("rafaga", "rampa_a", "rampa_b", "final") or (c.get("velocidad") or 1) != 1:
                continue
            if e0 - s0 < min_largo or e0 > total * 0.88 or "momento" not in c:
                continue
            v = self._visto(p.d["medios"][c["medio"]]["ruta"], c["momento"])
            nota = (v or {}).get("nota", 0.5) + (0.5 if c.get("grupo_climax") else 0)
            cands.append((nota, k, c, s0, e0))
        hechos = []
        for nota, k, c, s0, e0 in sorted(cands, key=lambda x: -x[0]):
            if len(hechos) >= maximo:
                break
            if any(abs(s0 - h) < separacion for h in hechos):
                continue
            largo = e0 - s0
            # el golpe (paso de lento a rápido) en un beat o medio beat dentro del plano si se puede
            dentro = [g for g in rej if s0 + largo * 0.4 <= g <= s0 + largo * 0.7]
            la = (min(dentro, key=lambda g: abs(g - (s0 + largo * 0.55))) - s0) if dentro else largo * 0.55
            lb = largo - la
            m = float(c["momento"])
            dur_m = float(p.d["medios"][c["medio"]].get("dur") or 1e9)
            a0 = m - la * self.RAMPA_LENTO
            b1 = m + lb * self.RAMPA_RAPIDO
            if a0 < 0 or b1 > dur_m - 0.05:
                continue
            i = p.pistas["video"].index(c)
            parte_a = dict(c, desde=round(a0, 3), hasta=round(m, 3), velocidad=self.RAMPA_LENTO, grupo="rampa_a")
            parte_b = dict(c, id=_id_corto("c"), desde=round(m, 3), hasta=round(b1, 3), velocidad=self.RAMPA_RAPIDO,
                           grupo="rampa_b")
            parte_b.pop("transicion", None)
            parte_a.pop("transicion", None)
            if c.get("transicion"):
                parte_b["transicion"] = c["transicion"]
            p.pistas["video"][i:i + 1] = [parte_a, parte_b]
            hechos.append(round(s0 + la, 2))
        if hechos:
            p.guardar()
        return sorted(hechos)

    def _medir_edit(self):
        """Cortes/seg y plano mediano del edit (sin la ráfaga), para comparar con la plantilla."""
        p = self._p()
        pos = p.posiciones()
        # una rampa de velocidad son 2 trozos del MISMO plano (lento + rápido): cuenta como un plano y sin corte
        tomas, cortes = [], 0
        for k, (c, s, e) in enumerate(pos):
            if c.get("grupo") == "rafaga":
                continue
            if c.get("grupo") == "rampa_b" and tomas:
                tomas[-1] += e - s
                continue
            if e - s > 0.05:
                tomas.append(e - s)
            cortes += k > 0
        return {"cortes_por_segundo": round(cortes / max(0.1, p.duracion()), 2),
                "mediana": round(_mediana(tomas), 2) if tomas else None}

    def h_plantilla_amv(self):
        """Lo que falta de la plantilla AMV después del plan: letra de la canción gigante palabra por palabra,
        ráfaga en el drop, golpes al ritmo, color vivo, y comparar el resultado con la referencia (y corregir)."""
        pl = _plantilla("amv")
        p = self._p()
        hecho = {}
        hechos_turno = {n for n, ok, _e in self._turno if ok}
        completo = (p.d.get("alcance") or {}).get("que") == "completo"          # el video entero: ni se corta ni se reordena
        if not completo and not any(c.get("grupo") == "rafaga" for c in p.pistas["video"]):
            hecho["rafaga"] = self.ejecutar("rafaga", {})["ok"]
        if "golpes_al_ritmo" not in hechos_turno:
            hecho["golpes"] = self.ejecutar("golpes_al_ritmo", {"zoom": True, "sacudida": True, "beats": "compas"})["ok"]
        if not p.pistas["subtitulos"]:
            tx = pl["reglas"]["texto"]
            r = self.ejecutar("subtitulos", {"modo": "letra", "palabras_por_frase": 1, "tamano": tx["tamano"],
                                             "posicion": tx["posicion"], "color": tx["colores"][0]})
            palabras = [re.sub(r"\W", "", str(x.get("texto") or "")) for x in p.pistas["subtitulos"]]
            if r["ok"] and sum(len(w) <= 1 for w in palabras) > 0.2 * len(palabras):
                # phonk, montagem, slowed…: la voz va tan deformada que solo se oyen letras sueltas («A», «M»)
                p.pistas["subtitulos"][:] = []
                p.guardar()
                self._hechos[:] = [h for h in self._hechos if h[0] != "subtitulos"]
                self.notas.append("no puse la letra: en esta canción la voz va deformada y no se entiende lo que dice")
                r = {"ok": False}
            hecho["letra"] = r["ok"]
            if r["ok"]:
                p.d.setdefault("estilo_subtitulos", {})["todo_gigante"] = True     # como tu AMV: cada palabra enorme                       # las palabras que eligió la IA mandan: ahí no va la letra
                plan = [(t["en"], t["en"] + t["dur"]) for t in p.pistas["texto"] if t.get("grupo") is None]
                fin = min([t["en"] for t in p.pistas["texto"] if t.get("grupo") == "final"] or [p.duracion()])
                p.pistas["subtitulos"][:] = [x for x in p.pistas["subtitulos"] if x["en"] < fin - 0.1 and not any(
                    x["en"] < b and x["en"] + x["dur"] > a for a, b in plan)]
                p.guardar()
        if not any(e["tipo"] == pl["reglas"]["color"] for e in p.pistas["efectos"]):
            p.agregar_efecto(pl["reglas"]["color"], 0.0, round(p.duracion(), 3))
        # comparar con la referencia y corregir si se aleja mucho
        ref = pl["medido"]["secciones"]["intro"]["cortes_por_segundo"]
        ref_med = pl["medido"]["tomas"]["mediana"] * getattr(self, "_ritmo_amv", 1.0)    # (tu ritmo elegido)
        med = self._medir_edit()
        tol = pl["reglas"]["tolerancia"]
        corregido = False
        if not completo and med["mediana"] and abs(med["mediana"] - ref_med) / ref_med > tol["mediana_toma"] * 1.6:
            corregido = self.ejecutar("cortes_amv", {})["ok"]
            med = self._medir_edit()
        hecho["rampas"] = self._rampas()
        return {"medido": med, "referencia": {"cortes_por_segundo": ref, "mediana": ref_med},
                "corregido": corregido, **hecho}

    def h_plantilla_cinematico(self):
        """Plantilla cinemática (plantillas/cinematico.json, medida de tu edit de Rango): color apagado, palabras clave
        gigantes de colores, destellos en el drop y antes del final, y comparar el plano mediano con la referencia."""
        pl = _plantilla("cinematico")
        p = self._p()
        total = p.duracion()
        if not any(e["tipo"] == pl["reglas"]["color"] for e in p.pistas["efectos"]):
            p.agregar_efecto(pl["reglas"]["color"], 0.0, round(total, 3))
        colores = pl["reglas"]["palabras_clave"]["colores"]
        claves = [t for t in p.pistas["texto"] if t.get("grupo") is None and not t.get("detras")]
        fin_ = min([t["en"] for t in p.pistas["texto"] if t.get("grupo") == "final"] or [total])
        if not claves:              # la IA no dio palabras: las frases cortas del propio diálogo, gigantes
            cortas = [x for x in p.pistas["subtitulos"]
                      if 1 <= len(re.findall(r"\w+", x["texto"])) <= 3 and x["en"] + 1.0 < fin_]
            elegidas = []
            for x in sorted(cortas, key=lambda x: x["en"]):
                if all(abs(x["en"] - y["en"]) > 6.0 for y in elegidas):
                    elegidas.append(x)
            for k, x in enumerate(elegidas[:4]):
                tid = p.agregar_texto(x["texto"].strip().upper() if k % 2 == 0 else x["texto"].strip(),
                                      en=round(x["en"], 3), dur=round(max(1.2, min(2.5, x["dur"] + 0.6)), 3),
                                      posicion="centro", tamano="gigante", color=colores[k % len(colores)])
                claves.append(p.buscar(tid)[2])
        for k, t in enumerate(claves[: pl["reglas"]["palabras_clave"]["max"]]):
            t["tamano"] = "gigante"
            if t.get("color") in (None, "blanco"):
                t["color"] = colores[k % len(colores)]
        p.guardar()
        destellos = []
        _b, drops, _bpm = self._ritmo_linea()
        fin = min([e["en"] for e in p.pistas["efectos"] if e.get("grupo") == "final"] or [total])
        for t in ([drops[0]] if drops and drops[0] < fin - 2 else []) + ([fin - 0.15] if fin < total else []):
            if not any(e["tipo"] == "destello" and abs(e["en"] - t) < 0.5 for e in p.pistas["efectos"]):
                p.agregar_efecto("destello", round(max(0.0, t), 3), 0.12, 1.0)
                destellos.append(round(t, 2))
        med = self._medir_edit()
        return {"medido": med, "referencia": {"mediana": pl["medido"]["tomas"]["mediana"]},
                "destellos": destellos, "palabras": len(claves)}

    def h_plantilla_motion(self):
        """Reglas fijas de plantillas/motion_youtuber.json: sin silencios ni trabas, y de lo que DICE la persona
        salen los motion graphics (Remotion): palabras clave con icono a pantalla completa, números gigantes, listas
        en ramas y palabras junto a la persona; con un SFX en cada gráfico."""
        from tools import motion as MO
        p = self._p()
        r = self.ejecutar("quitar_silencios", {})
        palabras = self._palabras_linea()
        if len(palabras) < 4:
            raise ErrorEdicion("no entendí casi nada de lo que dice la persona: sin eso no puedo sacar los gráficos")
        from tools import apoyo as AP
        reglas = _plantilla("motion_youtuber")["reglas"]
        pide = _n(self._pedido)
        mios = [a for a in self.adjuntos if a not in {m["ruta"] for m in p.d["medios"].values()} and not a.lower().endswith(EXT_AUDIO)]
        self._estado("Buscando imágenes de apoyo para lo que dices…")
        esc = MO.escenas(palabras, p.duracion(), fraccion=reglas["fraccion_graficos"],
                         apoyo=None if re.search(r"\bsin (insertos|imagenes|apoyo)\b", pide) else lambda w: AP.buscar(w, mios))

        def poner():
            p.pistas["graficos"] = [{"id": _id_corto("g"), "en": e["t0"], "dur": round(e["t1"] - e["t0"], 3),
                                     **{k: v for k, v in e.items() if k not in ("t0", "t1")}} for e in esc]
        p._cambiar("motion graphics", poner)
        # textos «gigantes» del plan que caen en un gráfico de pantalla completa: sobran (el gráfico ya lo dice)
        for t in list(p.pistas["texto"]):
            if t.get("grupo") is None and any(g["en"] - 0.2 < t["en"] < g["en"] + g["dur"] and g["tipo"] != "junto"
                                              for g in p.pistas["graficos"]):
                p.pistas["texto"].remove(t)
        p.guardar()
        subs = 0
        if not re.search(r"\bsin (subtitulos|letras?|texto)\b", pide):
            con_texto = [(e["t0"], e["t1"]) for e in esc if e["tipo"] in ("tarjeta", "numero", "lista")]
            con_texto += [(e["t0"], e["t0"] + 0.25) for e in esc if e["tipo"] == "titulo"]        # solo tapa su palabra: lo que sigue se lee
            frases = []
            for i, w in enumerate(palabras):                  # una palabra a la vez; donde un gráfico ya la escribe, no
                sig = palabras[i + 1]["t0"] if i + 1 < len(palabras) else w["t1"] + 0.4
                texto = str(w["w"]).strip(" .,;:¿?¡!«»\"").upper()
                if texto and not any(a - 0.05 <= w["t0"] < b for a, b in con_texto):
                    tope = min([a for a, _b in con_texto if a > w["t0"]] or [1e9])
                    frases.append({"texto": texto, "en": w["t0"], "dur": max(0.12, min(sig, w["t1"] + 0.45, tope) - w["t0"])})
            if frases:
                subs = p.poner_subtitulos(frases, reglas["subtitulos"])
        self.ejecutar("sfx", {"volumen": 0.85})
        tipos = {}
        for e in esc:
            tipos[e["tipo"]] = tipos.get(e["tipo"], 0) + 1
        pantalla = sum(e["t1"] - e["t0"] for e in esc if e["tipo"] in ("tarjeta", "numero", "lista", "inserto"))
        return {"graficos": len(esc), "tipos": tipos, "subtitulos": subs,
                "insertos": [f"«{e['clave']}»" + (" (tuyo)" if e["de"] == "tuyo" else "") for e in esc if e["tipo"] == "inserto"], "pantalla": round(100 * pantalla / max(0.1, p.duracion())),
                "iconos": sorted({e["icono"] for e in esc if e.get("icono")} |
                                 {i["icono"] for e in esc for i in e.get("items") or [] if i.get("icono")}),
                "silencios": r.get("silencios", 0) if r["ok"] else 0, "muletillas": r.get("muletillas", 0) if r["ok"] else 0}

    def h_efecto(self, tipo, inicio, dur=None, intensidad=1.0):
        t = ALIAS_EFECTO.get(str(tipo).lower(), str(tipo).lower())
        if t in ("slow_mo", "camara_lenta"):
            raise ErrorEdicion("para cámara lenta usa la herramienta velocidad (factor 0.5)")
        if t == "motion_blur" and dur is not None and float(dur) > 0.5:
            dur = 0.4                     # es un efecto de transición: 6 s de desenfoque borran la acción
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
        campos = dict(campos)                               # la IA a veces dice inicio/fin en vez de en/dur
        ini, fin = campos.pop("inicio", None), campos.pop("fin", None)
        if ini is not None:
            campos.setdefault("en", ini)
        if fin is not None:
            campos.setdefault("dur", max(0.1, float(fin) - float(campos.get("en", self._p().buscar(id)[2].get("en", 0)))))
        p = self._p()
        if isinstance(campos.get("posicion"), str) and campos["posicion"] not in POSICIONES:
            x = _n(campos["posicion"])                  # «centro-abajo», «parte de arriba»… -> la que más se parece
            campos = dict(campos, posicion="abajo" if "abajo" in x else "arriba" if "arriba" in x else "centro")
        antes = dict(p.buscar(id)[2])
        p.editar(id, **campos)
        despues = p.buscar(id)[2]
        return {"elemento": despues, "cambios": _diferencias(antes, despues), "duracion_total": round(p.duracion(), 2)}

    def h_quitar_elemento(self, id):  # noqa: A002
        _pista, _i, el = self._p().buscar(id)
        que = _que_es(_pista, el)
        return {"quitado": id, "pista": self._p().quitar(id), "que": que}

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
    def ejecutar(self, nombre, args):
        """-> dict resultado ({"ok": ...}). Nunca lanza. args = dict."""
        f = getattr(self, f"h_{nombre}", None)
        if f is None:
            res = {"ok": False, "error": f"la herramienta «{nombre}» no existe"}
        else:
            try:
                if not isinstance(args, dict):
                    raise ErrorEdicion("los parámetros tienen que ser un objeto")
                out = f(**{k: v for k, v in args.items() if v is not None})
                res = {"ok": True, **(out if isinstance(out, dict) else {"resultado": out})}
            except TypeError as e:
                res = {"ok": False, "error": f"parámetros incorrectos: {e}"}
            except ErrorEdicion as e:
                res = {"ok": False, "error": str(e)}
            except CB.SinCuota:
                raise
            except MEM.PocaMemoria as e:           # aviso claro ANTES de empezar, en vez de fallar a la mitad
                res = {"ok": False, "error": f"⚠️ poca memoria: {e}"}
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "error": f"falló por dentro ({e.__class__.__name__}: {str(e)[:200]})"}
                _log(f"{nombre} {args}\n{traceback.format_exc()}")
        self._turno.append((nombre, res["ok"], res.get("error")))
        if res["ok"]:
            self._hechos.append((nombre, dict(args), res))
        _log(f"herramienta {nombre} {_json(args)[:300]} -> {'ok' if res['ok'] else res.get('error')}")
        return res

    # ------------------------------------------------------------------ IA (cada llamada se cuenta)
    def _ia(self, sistema, usuario, max_tokens, video=None):
        d, quien = CB.pedir_json(sistema, usuario, max_tokens, video, self._estado, self.peticiones)
        self.cerebro = quien
        _log(f"IA {quien}: {_json(d)[:600]}")
        return d

    def _mapa_prompt(self, ruta, mapa):
        """El mapa del video recortado para que quepa (momentos, escenas, picos, frases)."""
        m = {k: mapa.get(k) for k in ("duracion", "orientacion", "tipo", "juego", "ambiente", "resumen", "hay_voz",
                                      "mejor_gancho") if mapa.get(k) not in (None, "")}
        m["momentos"] = [{"de": x["inicio"], "a": x["fin"], "que": x.get("que_pasa"), "intensidad": x.get("intensidad"),
                          "tipo": x.get("tipo")}
                         for x in sorted(mapa.get("momentos") or [], key=lambda x: -(x.get("intensidad") or 0))][:12]
        m["aburrido_o_negro"] = (mapa.get("aburrido") or [])[:10]
        m["cambios_de_escena"] = (mapa.get("cambios_de_escena") or [])[:40]
        m["picos_de_volumen"] = [p["segundo"] for p in (mapa.get("picos_de_volumen") or [])][:12]
        m["frases"] = [f"{f['inicio']}-{f['fin']}: {f['texto']}" for f in (mapa.get("frases") or [])]
        if mapa.get("avisos"):
            m["avisos"] = mapa["avisos"]
        txt = _json(m)
        while len(txt) > MAX_CHARS_MAPA and (m["frases"] or m["cambios_de_escena"]):
            if m["frases"]:
                m["frases"] = m["frases"][:max(0, len(m["frases"]) * 2 // 3)]
            else:
                m["cambios_de_escena"] = m["cambios_de_escena"][: len(m["cambios_de_escena"]) // 2]
            txt = _json(m)
        return txt

    # ------------------------------------------------------------------ flujo de un pedido
    def responder(self, texto, archivos=()):
        from tools import preguntas as PR
        from tools import ejemplo as EJ
        con_ejemplo = EJ.pide(texto, bool(EJ.links(texto)) or any(str(a).lower().endswith(EXT_VIDEO) for a in archivos or []))
        if not self._espera_letrero() and not _pide_explicativo(texto) and not self._espera_tema() and PR.es_pregunta(texto, solo_con_signo=self._espera_cancion) and not self._es_boton(_n(texto)) and not (
                con_ejemplo and (archivos or EJ.links(texto))):
            r = PR.Respondedor(self).responder(texto, archivos)        # una pregunta NUNCA cambia el proyecto
            if r is not None:
                return r
        self._turno, self._video_turno, self.peticiones = [], None, []
        self.revision, self.notas, self._pedido = None, [], texto
        self._hechos, self._inicio_revision, self._opciones = [], None, []
        self._tres = []
        self._imagen_turno = self._cartas = None
        nuevos = [str(Path(a).resolve()) for a in (archivos or []) if Path(a).is_file()]
        for a in nuevos:                                         # tu canción es material; un video puede ser el ejemplo
            if a.lower().endswith(EXT_AUDIO):
                self.adjuntos = [k for k in self.adjuntos if k != a] + [a]
        try:
            r = self._turno_explica(texto, nuevos) or self._turno_fotos(texto, nuevos) or self._turno_ejemplo(texto, nuevos)     # «edita el mío como este»
        except CB.SinCuota as e:
            r = CB.mensaje_sin_cuota(e), ""
        except ErrorEdicion as e:
            r = f"No pude: {e}", ""
        if r is not None:
            return self._componer(*r)
        videos_nuevos = [a for a in nuevos if a.lower().endswith(EXT_VIDEO)] or self._por_editar
        self._por_editar = []
        for a in nuevos:
            if a not in self.adjuntos:
                self.adjuntos.append(a)
        x = _n(texto)
        respuesta, pregunta = "", ""
        if not re.search(r"\bme quedo con\b", x):        # la versión B solo vale justo después de armarla
            self._ab = None
            if self.proyecto is not None and self.proyecto.d.pop("ab", None):
                self.proyecto.guardar()
        try:
            # canción desde un link de YouTube: se baja SOLO el audio de ese video a musica/ y se usa
            from tools import musica_youtube as MY
            from tools import recomendar_musica as RM
            link = MY.buscar_link(texto)
            cancion_nueva = any(a.lower().endswith(EXT_AUDIO) for a in nuevos)
            if videos_nuevos and not cancion_nueva and self.proyecto is not None:
                # video nuevo: la canción del edit ANTERIOR no se vuelve a usar sola
                self.adjuntos = [a for a in self.adjuntos if not a.lower().endswith(EXT_AUDIO)]
            duda_cancion = None                   # pregunta con opciones si no está segura de cuál es
            espera, self._espera_cancion = self._espera_cancion, False
            elegida = self._cancion_elegida(texto) if not videos_nuevos else None
            otras3 = bool(re.match(r"^\W*(dame |quiero )?otras (3|tres)\b", x))
            sin_musica = bool(re.search(r"\bsin (musica|cancion)\b", x))
            otra = bool(re.match(r"^\W*(prefiero |quiero )?otra( cancion| musica)?( dime cual)?\W*$", x))
            # antes de editar (qué parte, cuánto dura…): «usa el final de la pelea» no es una canción
            en_pasos = bool(self._pendiente) and self._pendiente.get("paso", "musica") != "musica" and not videos_nuevos
            habla_del_video = en_pasos and (self._pendiente["paso"] == "parte" or bool(_leer_alcance(texto)))
            genero = RM.genero_pedido(texto) if not (videos_nuevos or elegida or link or cancion_nueva) else None
            if genero and not (self._pendiente or self.proyecto is not None):
                genero = None
            dicha = None
            if cancion_nueva:
                link = elegida = None                 # mandaste tu propio audio: se usa ese y no se baja nada
            elif genero:
                self._espera_cancion = False
            elif link:
                cancion_nueva = self._bajar_para_edit(link) or cancion_nueva
            elif elegida:
                cancion_nueva = self._bajar_para_edit(elegida["url"], elegida["titulo"], elegida["artista"], elegida)
            elif not (otras3 or sin_musica or otra or habla_del_video):
                dicha = _pedido_cancion(texto) or (texto.strip() if espera and not nuevos and not _estilo_solo(x)
                                                   and not self._es_boton(x) and len(x.split()) <= 12 else None)
                if dicha:
                    cancion_nueva, duda_cancion = self._cancion_por_nombre(dicha)
            pidio_cancion = bool(link or elegida or dicha)
            if cancion_nueva:
                self._sin_musica = False
            estilo = _estilo_pedido(texto) if not (elegida or dicha and espera) else None
            tiene_cancion = any(x_.lower().endswith(EXT_AUDIO) for x_ in self.adjuntos)
            if videos_nuevos:
                # Luna mira el video y pregunta, de una en una, lo que no hayas dicho: qué edito, cuánto dura, estilo, música
                self._rec, self._tres_ultimas = None, []
                respuesta, pregunta = self._empezar(texto, videos_nuevos, estilo, duda_cancion, sin_musica)
            elif en_pasos:
                self._pendiente["sin_musica"] = (sin_musica or self._pendiente["sin_musica"]) and not cancion_nueva
                if duda_cancion:
                    self._pendiente["duda"] = duda_cancion
                    self._opciones = []
                respuesta, pregunta = self._paso("" if (elegida or dicha or link or sin_musica and len(x.split()) <= 4) else texto, x, estilo, genero)
            elif otra and (self._pendiente or self.proyecto is not None):
                self._espera_cancion = True
                pregunta = ("Dime otro género (salsa, rock, hardstyle…), una canción con su artista, o pega el link "
                            "de YouTube.")
            elif genero:
                pregunta = self._recomendar_tres(genero=genero) if self._rec else self._otra_musica(genero)
            elif otras3 and (self._pendiente or self.proyecto is not None):
                pregunta = self._recomendar_tres(otras=True) if self._rec else self._otra_musica()
            elif self._pendiente and not videos_nuevos and (duda_cancion or pidio_cancion and not cancion_nueva):
                self._espera_cancion = True
                pregunta = duda_cancion or "Esa no la pude conseguir. Dime otra, pega el link o elige una de la tarjeta."
            elif self._pendiente and self._pendiente.get("fotos") and not videos_nuevos:
                respuesta, pregunta = self._fotos_musica_lista(texto, sin_musica)
            elif self._pendiente and self._pendiente.get("explica") and not videos_nuevos:
                respuesta, pregunta = self._explica_lista(texto, sin_musica)
            elif self._pendiente and not videos_nuevos and estilo and not (cancion_nueva or tiene_cancion or sin_musica
                                                                          or self._pendiente["sin_musica"]):
                self._pendiente["estilo"] = estilo          # cambió el estilo: falta la canción
                self._tres = list(self._tres_ultimas)
                self._opciones = self._botones_musica()
                pregunta = f"Vale, en {_sin_emoji(estilo)}. ¿Con cuál de estas canciones?"
            elif self._pendiente and not videos_nuevos and not (cancion_nueva or tiene_cancion or sin_musica
                                                                or self._pendiente["sin_musica"]):
                self._pendiente["pedido"] += f" — {texto}"        # un detalle más del pedido: aún falta la canción
                self._tres = list(self._tres_ultimas)
                self._opciones = self._botones_musica()
                pregunta = "Anotado. ¿Qué canción uso: una de estas, otra que me digas, o sin música?"
            elif self._pendiente and not videos_nuevos:
                pend, self._pendiente = self._pendiente, None
                est = estilo or pend.get("estilo") or pend["propuesta"]
                self._sin_musica = (sin_musica or pend["sin_musica"]) and not cancion_nueva
                # la canción no va en el pedido (su título puede parecer un estilo: «Epic», «Viaje»…)
                extra = "" if elegida or dicha or link else f" — {texto}"
                pedido = f"{pend['pedido']}{extra} ({PALABRAS_ESTILO[est]})"
                self._pedido = pedido
                if pend.get("ejemplo") and not _estilo_solo(x):
                    respuesta, pregunta = self._planificar_ejemplo(pend["pedido"], pend["videos"], pend["ejemplo"])
                else:
                    self._alcance = self._alcance_de(dict(pend, estilo=est))
                    respuesta, pregunta = self._planificar(pedido, pend["videos"], est)
            elif duda_cancion:
                pregunta = duda_cancion
            elif self.proyecto is not None and not videos_nuevos and pidio_cancion and not cancion_nueva:
                respuesta = "No pude conseguir esa canción; dejé la que había."
            elif self.proyecto is not None and not videos_nuevos and sin_musica and len(x.split()) <= 5:
                respuesta = self._quitar_musica()
            elif self.proyecto is not None and not videos_nuevos and cancion_nueva and \
                    (elegida or dicha and espera or len(re.sub(r"https?://\S+", "", texto).split()) <= 8):
                respuesta = self._cambiar_cancion()           # «usa esta canción» sobre el edit que ya hay
            elif self.proyecto is not None and not videos_nuevos and self._local(x):
                respuesta = self._respuesta_local
            elif videos_nuevos or self.proyecto is None:
                self._sin_musica = sin_musica
                respuesta, pregunta = self._planificar(texto, videos_nuevos or self._videos())
            else:
                respuesta, rehacer = self._corregir(texto)
                if rehacer:
                    respuesta, pregunta = self._planificar(texto, self._videos())
        except CB.SinCuota as e:
            respuesta = CB.mensaje_sin_cuota(e)
        except ErrorEdicion as e:
            respuesta = f"No pude: {e}"
        return self._componer(respuesta, pregunta)

    def _cancion_por_nombre(self, consulta):
        """-> (bajada: bool, pregunta o None). Busca en YouTube; si está segura la baja; si no, pregunta."""
        r = self.ejecutar("buscar_musica", {"consulta": consulta})
        if not r["ok"]:
            return False, None                              # el error va en «lo que no salió», dicho claro
        from tools import musica_youtube as MY
        e = r["elegida"]
        # la que dijo se usa sin preguntar; solo se pregunta si lo que hay en YouTube casi no se parece
        if r["segura"] or MY._cubre(consulta, f"{e['titulo']} {e['canal']}") >= 0.6:
            return self._bajar_para_edit(e["url"], e["titulo"], e["canal"], dur=e["dur"]), None
        self._opciones = [{"texto": f"🎵 {_corto(o['titulo'], 38)} · {_corto(o['canal'], 20)} ({MY.mmss(o['dur'])})",
                           "valor": f"Usa {o['url']}", "accion": None} for o in r["opciones"]]
        return False, (f"No estoy segura de cuál es «{consulta}». Encontré estas en YouTube: ¿cuál uso?")

    def _grupo(self, id_):
        try:
            return self.proyecto.buscar(id_)[2].get("grupo")
        except (ErrorEdicion, AttributeError):
            return None

    def _es_rafaga(self, id_):
        return self._grupo(id_) == "rafaga"

    def _otra_parte(self):
        """«Usa otra parte de la canción»: el siguiente mejor clímax de la MISMA canción. 0 peticiones."""
        pista = self._p().pistas["musica"]
        if not pista:
            return "Este edit no tiene música."
        vieja = dict(pista[0])
        usados = list(vieja.get("climax_usados") or []) + ([vieja["climax"]] if vieja.get("climax") else [])
        self._fichas.setdefault(vieja["ruta"], {k: vieja[k] for k in ("titulo", "artista", "genero", "por_que")
                                                if vieja.get(k)})
        n = len(self._p()._historial)
        self._cambiar_cancion(vieja["ruta"], usados)
        if not self._p().pistas["musica"]:               # no hay otra parte: se deja la que estaba
            while len(self._p()._historial) > n:
                self._p().deshacer()
            return "Dejé la parte que ya tenía."
        self._p().pistas["musica"][0]["climax_usados"] = usados
        self._p().guardar()
        return ""

    def _cambiar_cancion(self, cancion=None, evitar=()):
        """Nueva canción para el edit que ya existe: se cambia la música (mejor tramo + clímax), se rehacen los
        golpes al ritmo y se arma el preview. 0 peticiones a la IA."""
        p = self._p()
        if p.d.get("fotos"):
            return self._fotos_otra_cancion(cancion, evitar)
        if p.d.get("explica"):
            return self._explica_otra_cancion(cancion, evitar=evitar)
        cancion = cancion or next((x for x in reversed(self.adjuntos) if x.lower().endswith(EXT_AUDIO)), None)
        if not cancion:
            return "No encontré la canción."
        from tools import preferencias as PF
        vieja = self._id_cancion_proyecto()
        if vieja and f"[{vieja}]" not in cancion:
            PF.musica_gusto(vieja, -1)                       # la cambiaste: no se vuelve a recomendar pronto
        vol = p.pistas["musica"][0]["volumen"] if p.pistas["musica"] else 0.8
        if p.pistas["musica"]:
            self.ejecutar("poner_musica", {"quitar": True})
        args = {"archivo": cancion, "volumen": vol, "evitar": list(evitar) or None}
        rafaga = [a for c, a, _b in p.posiciones() if c.get("grupo") == "rafaga"]
        if rafaga:                                  # el clímax de la canción nueva cae en la ráfaga que ya hay
            args["alinear_drop_a_segundo"] = round(min(rafaga), 3)
        r = self.ejecutar("poner_musica", args)
        if r["ok"] and (p.d.get("estilo_subtitulos") or {}).get("animado") == "letra":
            self.ejecutar("subtitulos", {"modo": "letra"})          # la letra de la canción nueva
        if r["ok"] and any(e.get("grupo") == "auto" for e in p.pistas["efectos"]):
            self.ejecutar("golpes_al_ritmo", {})
        if r["ok"] and self._estilo_proyecto() == "ejemplo" and self._ej_modo == "cortes" \
                and p.d["ejemplo"]["ejemplo"]["ritmo"]["al_beat"]:
            self._ej_recortar(1.0)                               # los cortes, al beat de la canción nueva
        if r["ok"]:
            self.ejecutar("preview", {})
        return ""

    def _videos(self):
        vids = [a for a in self.adjuntos if a.lower().endswith(EXT_VIDEO)]
        if not vids:
            raise ErrorEdicion("mándame el video que quieres editar (con el clip 📎)")
        return vids[-3:]

    # ---- 0 peticiones: lo que el código entiende solo
    LOCAL = [
        (r"\b(quita|quitale|saca|elimina|borra) (el )?momento \d+\b", "quitar_momento"),
        (r"\bcambia (el )?momento \d+\b", "cambiar_momento"),
        (r"\bme quedo con (la )?(version )?[ab]\b", "ab"),
        (r"^\W*muy rapido\W*$", "mas_lento"),
        (r"^\W*muy lento\W*$", "mas_rapido"),
        (r"^\W*momentos aburridos\W*$", "aburridos"),
        (r"^\W*texto feo\W*$", "texto_feo"),
        (r"^\W*colores( mas (vivos|apagados|calidos|frios))?\W*$", "colores"),
        (r"^\W*cambia la cancion del edit\W*$", "otra_musica"),
        (r"^\W*(usa|usar|pon|prueba( con)?) otra parte( de la (cancion|musica))?\W*$", "otra_parte"),
        (r"\b(render final|haz el render|renderiza|exporta|me gusta haz|calidad completa|version final)\b", "render"),
        (r"\b(deshaz|deshacer|deshace|vuelve como estaba|como estaba antes)\b", "deshacer"),
        (r"\b(revisa|revisalo|revisate)\b", "revisar"),
        (r"\b(muestrame|ensename|ver el preview|ver preview|como va)\b", "preview"),
        (r"\bguarda(lo)? (el|este|mi)? ?estilo\b", "guardar_estilo"),
    ]

    def _es_boton(self, x):
        return any(re.search(p, x) for p, _a in self.LOCAL)

    def _local(self, x):
        for patron, accion in self.LOCAL:
            if re.search(patron, x):
                break
        else:
            return False
        if accion in ("quitar_momento", "cambiar_momento"):
            n = int(re.search(r"momento (\d+)", x).group(1))
            self._respuesta_local = self._accion_momento(n, quitar=accion == "quitar_momento")
            return True
        if accion == "ab":
            self._respuesta_local = self._elegir_ab(re.search(r"\b([ab])\W*$", x).group(1))
            return True
        if accion in ("mas_lento", "mas_rapido"):
            self._respuesta_local = self._ritmo(mas_lento=accion == "mas_lento")
            return True
        if accion == "aburridos":
            self._respuesta_local = self._aburridos()
            return True
        if accion == "texto_feo":
            self._respuesta_local = self._texto_feo()
            return True
        if accion == "colores":
            m = re.search(r"mas (vivos|apagados|calidos|frios)", x)
            self._respuesta_local = self._colores(f"mas {m.group(1)}" if m else None)
            return True
        if accion == "otra_musica":
            self._respuesta_local = self._otra_musica()
            return True
        if accion == "otra_parte":
            self._respuesta_local = self._otra_parte()
            return True
        if accion == "render":
            from tools import preferencias as PF
            PF.contar(self._estilo_proyecto() or "general", "me_gusta")
            if "gusta" in x:
                PF.musica_gusto(self._id_cancion_proyecto(), 1)
            r = self.ejecutar("render_final", {})
            self._respuesta_local = (f"¡Listo! Lo renderizé en calidad completa ({r['tamano']}, {r['duracion']} s)."
                                     if r["ok"] else "No pude hacer el render final.")
        elif accion == "deshacer":
            r = self.ejecutar("deshacer", {})
            if r["ok"]:
                self.ejecutar("preview", {})
            self._respuesta_local = f"Deshice: {r['deshecho']}." if r["ok"] else "No pude deshacer."
        elif accion == "revisar":
            self._revisar()
            self._respuesta_local = "Me revisé el preview."
        elif accion == "preview":
            r = self.ejecutar("preview", {})
            self._respuesta_local = "Aquí va el preview." if r["ok"] else "No pude armar el preview."
        else:
            m = re.search(r"estilo (?:como |llamado )?(.+)$", x)
            nombre = (m.group(1) if m else "mi estilo").strip() or "mi estilo"
            r = self.ejecutar("guardar_estilo", {"nombre": nombre})
            self._respuesta_local = f"Guardé este estilo como «{nombre}»." if r["ok"] else "No pude guardar el estilo."
        return True

    # ---- edit completo: 1 petición (+ análisis si el video es nuevo, + 1 revisión)
    def _planificar(self, pedido, videos, estilo_elegido=None):
        if self._alcance is None and self.proyecto is not None and self.proyecto.d.get("alcance"):    # «hazlo de otra forma»
            al = dict(self.proyecto.d["alcance"])
            if al.get("dur") and _leer_alcance(pedido).get("dur"):
                al["dur"] = _leer_alcance(pedido)["dur"]
            self._alcance = al if not al.get("tramos") or all(r in videos for r, _a, _b in al["tramos"]) else None
        try:
            return self._planificar_con(pedido, videos, estilo_elegido)
        finally:
            self._alcance = None

    def _planificar_con(self, pedido, videos, estilo_elegido):
        mapas = []
        for v in videos:
            r = self.ejecutar("analizar_video", {"archivo": v})
            if not r["ok"]:
                raise ErrorEdicion(f"no pude analizar «{Path(v).name}»: {r['error']}")
            mapas.append((v, r))
        m0 = mapas[0][1]
        partes = PL.elegir(m0.get("tipo"), m0.get("juego"), m0.get("ambiente"), pedido)
        estilo = ""
        if re.search(r"\b(como (el|la) (anterior|otr[oa]|ultim[oa])|como siempre|mi estilo)\b", _n(pedido)):
            try:
                estilo = "\nESTILO GUARDADO DEL USUARIO (síguelo): " + _json(self.h_cargar_estilo(None)["receta"])
            except ErrorEdicion:
                estilo = ""
        lista = "\n".join(f"{i + 1}. «{Path(v).name}» (DURA {m.get('duracion')} s: ningún «desde»/«hasta» puede pasar "
                          f"de ahí): {self._mapa_prompt(v, m)}" for i, (v, m) in enumerate(mapas))
        usuario = (f"PEDIDO DEL USUARIO: {pedido}\n\nVIDEOS (mapa de cada uno):\n{lista}{estilo}{self._texto_alcance(videos)}\n\n"
                   f"Partes del estilo aplicadas: {', '.join(partes)}. Devuelve el JSON del plan.")
        self._estado("Luna está planeando el edit…")
        plan = self._ia(PL.componer(partes) + "\n" + CONTRATO_PLAN, usuario, 3500)
        self._estilo_turno = estilo_elegido or _estilo_pedido(pedido)
        if self._sin_musica:
            plan["musica"] = plan["rafaga_drop"] = None         # la ráfaga cae en el drop: sin canción no hay
        if self._estilo_turno in ("viaje", "vlog", "motion", "cinematico") and not re.search(r"horizontal|16:9|\byoutube\b|apaisad",
                                                                              _n(pedido)):
            plan["formato"] = "vertical"                     # las plantillas C/D/E son de Reels/TikTok (9:16)
            if self._estilo_turno == "cinematico":     # la referencia: franja central con fondo desenfocado
                plan["relleno"] = "desenfoque"
            elif not re.search(r"desenfoc|borros|fondo", _n(pedido)):          # llenan la pantalla
                plan["relleno"] = "recorte" if self._estilo_turno == "viaje" else "seguir"
            if self._estilo_turno == "cinematico":     # plantilla cinematico.json: planos largos, sin ráfaga
                plan["rafaga_drop"] = None
                plan["golpes_al_ritmo"] = None
                _partir_cine(plan, mapas)              # un plano por frase del diálogo (~3,7 s), no clips de 14 s
                for c in plan.get("clips") or []:
                    try:
                        if float(c["hasta"]) - float(c["desde"]) < 1.4:
                            c["hasta"] = float(c["desde"]) + 1.4
                    except (KeyError, TypeError, ValueError):
                        pass
                if not isinstance(plan.get("subtitulos"), dict) or not plan["subtitulos"].get("modo"):
                    plan["subtitulos"] = dict(_plantilla("cinematico")["reglas"]["subtitulos"], palabras_por_frase=4)
                fin_ = plan.get("final") if isinstance(plan.get("final"), dict) else {}
                plan["final"] = dict(fin_, palabra=fin_.get("palabra") or "HISTORIA", color="rojo",
                                     dur=max(3.0, float(fin_.get("dur") or 3.0)))
            if self._estilo_turno == "motion":
                # los gráficos ya muestran las palabras: sin textos gigantes del plan; los subtítulos los pone plantilla_motion
                plan["textos"] = []
                if (self._alcance or {}).get("que") not in ("mejor", "parte") and not re.search(
                        r"\b(\d+\s*(s|seg|segundos|min|minutos)|corto|resumen|solo lo mejor)\b", _n(pedido)):
                    # la charla entera (el código quita silencios y trabas): recortar a trozos pierde lo que explica
                    plan["clips"] = [{"archivo": i + 1, "desde": 0.0, "hasta": float(m.get("duracion") or 0) or None}
                                     for i, (_v, m) in enumerate(mapas)]
                plan.pop("subtitulos", None)
        self._ajustar_alcance(plan, mapas, estirar=self._estilo_turno in ("amv", "viaje", None))
        self._aplicar_plan(plan, [v for v, _m in mapas])
        if self.proyecto is not None and self._estilo_turno:
            self.proyecto.d["estilo_luna"] = self._estilo_turno        # para los botones de después
            self.proyecto.guardar()
            from tools import preferencias as PF
            if PF.resumen(self._estilo_turno):
                self.notas.append("empecé desde lo que elegiste la otra vez: " + PF.resumen(self._estilo_turno))
        if self.proyecto is not None and self._estilo_turno == "vlog":
            self.ejecutar("plantilla_vlog", {})
        if self.proyecto is not None and self._estilo_turno == "motion":
            self.ejecutar("plantilla_motion", {})
        if self.proyecto is not None and self._estilo_turno == "amv" and self.proyecto.pistas["musica"]:
            self.ejecutar("plantilla_amv", {})
        if self.proyecto is not None and self._estilo_turno == "cinematico":
            self.ejecutar("plantilla_cinematico", {})
        if self.proyecto is not None and self._estilo_turno == "viaje":
            fin_ = plan.get("final") if isinstance(plan.get("final"), dict) else {}
            self.ejecutar("plantilla_viaje", {"titulo": fin_.get("palabra")})
        if self.proyecto is not None and self._estilo_turno in PLANTILLA_COLOR:
            self._transiciones_con_sentido()
            if self.proyecto.pistas["musica"]:
                self._regla_energia()
            self._color_estilo()
        if self.proyecto is not None and self.proyecto.pistas["texto"]:
            self.ejecutar("acomodar_textos", {})
        if any(n == "agregar_clips" and ok for n, ok, _e in self._turno):
            if self.ejecutar("preview", {})["ok"]:
                self._medir_color()
                self._revisar()
                self._ab = None
                try:
                    self._version_b()
                except (ErrorEdicion, MEM.PocaMemoria) as e:
                    self.notas.append(f"no armé la versión B ({e})")
        pregunta = str(plan.get("pregunta") or "")
        if (self._sin_musica or any(x.lower().endswith(EXT_AUDIO) for x in self.adjuntos)) and re.search(r"canci|músic|music|beat|phonk",
                                                                                   pregunta.lower()):
            pregunta = ""                  # ya tiene su canción: la IA no puede preguntar (ni decir que puso otra)
        return "", pregunta

    def _aplicar_plan(self, plan, videos):
        if not isinstance(plan.get("clips"), list) or not plan["clips"]:
            raise ErrorEdicion("la IA no devolvió ningún clip en el plan")
        self.ejecutar("nuevo_proyecto", {"formato": plan.get("formato") if plan.get("formato") in FORMATOS else
                                         "vertical", "relleno": plan.get("relleno") if plan.get("relleno") in
                                         RELLENOS else "desenfoque", "nombre": _nombre_proyecto(videos[0])})
        if self._alcance:
            self.proyecto.d["alcance"] = self._alcance
        completo = (self._alcance or {}).get("que") == "completo"
        clips = []
        for c in plan["clips"]:
            try:
                i = int(c.get("archivo") or 1) - 1
            except (TypeError, ValueError):
                i = 0
            ruta = videos[max(0, min(len(videos) - 1, i))]
            desde, hasta = _ajustar_tramo(ruta, c.get("desde"), c.get("hasta"), self.notas)
            clips.append({"archivo": ruta, "desde": desde, "hasta": hasta, "velocidad": c.get("velocidad") or 1})
        r = self.ejecutar("agregar_clips", {"clips": clips})
        puestos = list(range(len(clips)))          # índice del plan -> índice real en la línea de tiempo
        if not r["ok"]:                     # un tramo malo no tumba todo: se meten los buenos uno a uno
            self._turno.pop()               # (cada clip informa su propio resultado)
            puestos = []
            for c in clips:
                n = len(self.proyecto.pistas["video"])
                puestos.append(n if self.ejecutar("agregar_clips", {"clips": [c]})["ok"] else None)
        if self.proyecto is None or not self.proyecto.pistas["video"]:
            raise ErrorEdicion("no se pudo poner ningún clip del plan")
        pos = self.proyecto.posiciones()
        ids = [c["id"] for c, _a, _b in pos]

        def real(k):
            try:
                k = int(k or 0)
            except (TypeError, ValueError):
                k = 0
            return puestos[k] if 0 <= k < len(puestos) else None

        def t_linea(item, que):
            """(clip, en) del plan -> segundo de la línea de tiempo (None si su clip no se pudo poner)."""
            k = real(item.get("clip", 0))
            if k is None:
                self._turno.append((que, False, f"iba en el clip {item.get('clip')} del plan, que no se pudo poner"))
                return None
            # las transiciones acortan el video después de calcular «pos»: nunca fuera del final
            return round(max(0.0, min(pos[k][1] + float(item.get("en") or 0.0), self.proyecto.duracion() - 0.6)), 3)
        for t in plan.get("transiciones") or []:
            if self._estilo_turno == "amv" and plan.get("musica"):
                break                                   # tu AMV: cortes secos al beat (y la pista se rehace)
            k = real(t.get("despues_de_clip", 0))
            if k is not None and 0 <= k < len(ids) - 1:
                self.ejecutar("transicion", {"id": ids[k], "tipo": t.get("tipo", "fundido"), "dur": t.get("dur", 0.4)})
        mu = plan.get("musica") if not self._sin_musica else None
        # la canción del usuario manda: si mandó un audio, se usa ESE (nunca un beat generado encima)
        cancion = next((x for x in reversed(self.adjuntos) if x.lower().endswith(EXT_AUDIO)), None)
        if cancion and not self._sin_musica:
            mu = dict(mu if isinstance(mu, dict) else {}, archivo=cancion, consulta=None, genero=None)
        elif isinstance(mu, dict) and not (mu.get("archivo") or mu.get("consulta")) and not _pidio_beat(self._pedido):
            # sin canción del usuario: no se pone un beat flojo a escondidas; se le avisa y se le pide una
            self.notas.append("no me pasaste canción, así que no puse música: arrastra tu canción al chat (mp3/wav) "
                              "y armo los cortes en sus beats. Si prefieres un beat generado, dime «usa un beat»")
            mu = None
        if isinstance(mu, dict) and (mu.get("genero") or mu.get("consulta") or mu.get("archivo")):
            args = {k: mu.get(k) for k in ("genero", "consulta", "archivo", "volumen", "ducking")}
            if mu.get("drop_en_clip") is not None:
                args["alinear_drop_a_segundo"] = t_linea({"clip": mu["drop_en_clip"], "en": 0}, "poner_musica")
            r = self.ejecutar("poner_musica", args)
            if not r["ok"] and not args.get("genero") and not _nombro_cancion(self._pedido) and not cancion \
                    and _pidio_beat(self._pedido):
                self._turno.pop()                    # la IA inventó la búsqueda: se usa un género generado
                args.update(consulta=None, archivo=None, genero=_genero_por_defecto(plan, self._pedido))
                if self.ejecutar("poner_musica", args)["ok"]:
                    self.notas.append(f"no encontré «{mu.get('consulta') or mu.get('archivo')}» en tu PC, así que "
                                      f"generé una pista {args['genero']} sin derechos")
        if self._estilo_turno == "amv" and self.proyecto.pistas["musica"] and not completo:
            self.ejecutar("cortes_amv", {})          # los textos del plan siguen en su segundo (pos es el de antes)
        if self._ejemplo is not None and self._ej_modo == "cortes":
            self.ejecutar("cortes_ejemplo", {})
        rf = plan.get("rafaga_drop")
        if isinstance(rf, dict):
            self.ejecutar("rafaga", {"dur": rf.get("dur", 1.2), "cada": rf.get("cada", 0.15), "en": rf.get("en")})
        gr = plan.get("golpes_al_ritmo")
        for t in plan.get("textos") or []:
            ini = t_linea(t, "agregar_texto")
            if ini is None:
                continue
            self.ejecutar("agregar_texto", {"texto": t.get("texto"), "inicio": ini,
                                            "fin": ini + float(t.get("dur") or 2.0),
                                            **{k: t.get(k) for k in ("posicion", "tamano", "color", "fuente",
                                                                     "estilo", "emocion", "detras")}})
        for e in plan.get("efectos") or []:
            ini = t_linea(e, "efecto")
            if ini is None:
                continue
            self.ejecutar("efecto", {"tipo": e.get("tipo"), "inicio": ini, "dur": e.get("dur"),
                                     "intensidad": e.get("intensidad", 1.0)})
        sub = plan.get("subtitulos")
        if isinstance(sub, dict) and sub.get("modo"):
            self.ejecutar("subtitulos", {k: sub.get(k) for k in ("modo", "palabras_por_frase", "posicion", "tamano",
                                                                 "color", "fuente")})
        if isinstance(gr, dict):                     # después de subtítulos (la letra vibra en los golpes)
            self.ejecutar("golpes_al_ritmo", {k: gr.get(k) for k in ("zoom", "sacudida", "beats")})
        # la cámara lenta va al final: alarga el video y corre lo de después
        lentas = [(t_linea(c, "velocidad"), c) for c in plan.get("camara_lenta") or []]
        fin_ = plan.get("final")
        for ini, c in sorted([x for x in lentas if x[0] is not None], key=lambda x: -x[0]):
            if self._estilo_turno == "amv" and self.proyecto.pistas["musica"]:
                self._lenta_en_su_plano(ini, c.get("factor", 0.5))     # sin correr los cortes del beat
                continue
            self.ejecutar("velocidad", {"inicio": ini, "fin": ini + float(c.get("dur") or 1.0),
                                        "factor": c.get("factor", 0.5)})
        if isinstance(fin_, dict) and fin_.get("palabra"):     # el cierre va después de todo (ya con la duración final)
            if self._estilo_turno == "viaje":
                pass                                           # lo pone plantilla_viaje (con el título dorado)
            elif self._estilo_turno == "vlog":                 # plantilla vlog_sfx: «good night» limpio
                self.ejecutar("final", {"palabra": "good night", "color": "blanco", "fuente": "playfair",
                                        "animacion": "fundido", "dur": fin_.get("dur")})
            else:
                self.ejecutar("final", {k: fin_.get(k) for k in ("palabra", "color", "dur")})

    # ---- corrección puntual: 1 petición con prompt mínimo
    def _corregir(self, pedido):
        p = self._p()
        extra = ""
        if re.search(r"cuando (dice|grita|habla)|\"|«|'", pedido):
            frases = []
            for m in self.mapas.values():
                frases += [f"{f['inicio']}-{f['fin']}: {f['texto']}" for f in (m.get("frases") or [])][:60]
            if frases:
                extra = "\nLO QUE DICEN (segundos del video ORIGINAL; el proyecto dice qué tramo del original usa " \
                        "cada clip):\n" + "\n".join(frases)
        usuario = f"PROYECTO ACTUAL:\n{p.resumen(detalle=True)}{extra}\n\nPEDIDO: {pedido}"
        self._estado("Luna está entendiendo el cambio…")
        d = self._ia(SISTEMA_CORRECCION, usuario, 1500)
        ops = d.get("ops") or []
        if any(isinstance(o, dict) and o.get("op") == "rehacer_todo" for o in ops):
            return "", True
        if ops and self._aplicar_ops(ops):          # preview solo si de verdad cambió algo
            self.ejecutar("preview", {})
        elif not ops:
            self.notas.append("no cambié nada del proyecto")
            return str(d.get("respuesta") or ""), False       # sin cambios: es charla, no una promesa
        return "", False

    def _aplicar_ops(self, ops, revision=False):
        """-> cuántas ops salieron bien. revision=True: la autorrevisión no puede borrar textos (confunde los
        textos quemados del video original con los del proyecto) y lo deja como nota."""
        bien = 0
        pone_musica = any(isinstance(o, dict) and (o.get("consulta") or o.get("genero") or o.get("archivo"))
                          for o in ops)
        for o in ops[:12]:
            if not isinstance(o, dict):
                continue
            if "op" not in o and len(o) == 1:          # formatos que a veces devuelve la IA:
                k, v = next(iter(o.items()))
                o = {"op": k, **v} if isinstance(v, dict) else {"op": k, "id": v}   # {"efecto": {...}} / {"quitar": id}
            if "op" not in o and "id" in o and isinstance(o.get("campos"), dict):
                o = {"op": "editar", **o}
            op = str(o.get("op") or "").strip().lower()
            op = {"agregar_texto": "texto", "editar_elemento": "editar", "quitar_elemento": "quitar",
                  "poner_musica": "musica", "transición": "transicion"}.get(op, op)
            a = {k: v for k, v in o.items() if k != "op"}
            antes = len(self._hechos)
            if op == "musica" and a.get("quitar") and pone_musica:
                continue          # «quitar + poner otra»: poner_musica ya reemplaza; si la nueva falla, queda la de antes
            if revision and op == "quitar":
                try:
                    pista, _i, el = self.proyecto.buscar(a.get("id"))
                except (ErrorEdicion, AttributeError):
                    pista, el = None, None
                if pista == "texto":
                    self.notas.append(f"en la revisión pensé en quitar el texto «{el.get('texto')}», pero lo dejé: "
                                      "dímelo tú si sobra")
                    continue
            if revision and op in ("quitar", "editar") and self._grupo(a.get("id")) == "final":
                continue                                   # la palabra final grande y de 2 s+ es regla fija
            if revision and op in ("quitar", "editar") and self._es_rafaga(a.get("id")):
                if not any("ráfaga" in n for n in self.notas):
                    self.notas.append("en la revisión pensé en tocar la ráfaga del clímax, pero la dejé: en el "
                                      "estilo AMV va siempre (dime «quita la ráfaga» si no la quieres)")
                continue
            if op == "editar":
                self.ejecutar("editar_elemento", {"id": a.get("id"), "campos": a.get("campos") or {}})
            elif op == "quitar":
                self.ejecutar("quitar_elemento", {"id": a.get("id")})
            elif op == "texto":
                self.ejecutar("agregar_texto", a)
            elif op == "efecto":
                self.ejecutar("efecto", a)
            elif op == "transicion":
                self.ejecutar("transicion", a)
            elif op == "cortar":
                self.ejecutar("cortar", a)
            elif op == "velocidad":
                self.ejecutar("velocidad", a)
            elif op == "rafaga":
                self.ejecutar("rafaga", a)
            elif op == "golpes_al_ritmo":
                self.ejecutar("golpes_al_ritmo", a)
            elif op == "final":
                self.ejecutar("final", a)
            elif op == "musica":
                self.ejecutar("poner_musica", a)
            elif op == "subtitulos":
                self.ejecutar("subtitulos", a)
            elif op == "formato":
                self.ejecutar("formato", a)
            else:
                self._turno.append((str(op), False, f"la IA pidió una operación que no existe («{op}»)"))
            bien += sum(1 for n2, a2, r2 in self._hechos[antes:] if _cambio_algo(n2, a2, r2))
        return bien

    # ---- revisión del preview: 1 petición con video (solo modelos Gemini)
    def _revisar(self):
        p = self._p()
        ruta = Path(self._video_turno) if self._video_turno else p.carpeta / "preview.mp4"
        local = self._chequeos_locales(ruta)
        self.revision = {"locales": local}
        try:
            d = self._ia(SISTEMA_REVISION, f"PROYECTO (ids y segundos):\n{p.resumen(detalle=True)}\n\nMira el preview.",
                         1500, video=str(ruta))
        except CB.SinCuota as e:
            self.revision["no_hecha"] = f"no pude revisar el preview con mis ojos: {str(e)[:220]}"
            return
        self.revision.update(nota=d.get("nota"), resumen=d.get("resumen"), problemas=d.get("problemas") or [])
        ops = [o for o in (d.get("ops") or []) if isinstance(o, dict)][:5]
        if ops:
            self._inicio_revision = len(self._hechos)
            arregladas = self._aplicar_ops(ops, revision=True)
            self.revision["corregidas"] = arregladas
            if arregladas:
                if p.pistas.get("sfx"):                 # cortes o textos movidos: los SFX vuelven a caer en su sitio
                    self.ejecutar("sfx", {})
                self.ejecutar("preview", {})

    def _chequeos_locales(self, ruta):
        p = self._p()
        out = []
        pico = _pico_db(ruta) if Path(ruta).is_file() else None
        if pico is not None and pico > -1.0:
            out.append(f"el audio llega a {pico:.1f} dB (máximo -1)")
        for t in p.pistas["texto"]:
            n = len(t["texto"].split())
            if t["dur"] < max(0.3 * n, 0.3 if n == 1 else 1.0):
                out.append(f"«{t['texto']}» dura {t['dur']:.1f} s, poco para leerlo")
        return out

    # ---- la respuesta que ve el usuario
    def _componer(self, respuesta, pregunta):
        fallos = self._fallos_sin_resolver()
        lineas = [respuesta.strip()] if respuesta.strip() else []
        corte = self._inicio_revision if self._inicio_revision is not None else len(self._hechos)
        hecho_txt = _describir(self._hechos[:corte], self.proyecto)
        if hecho_txt:
            algo = any(_cambio_algo(n, a, r) for n, a, r in self._hechos[:corte] if n not in NO_SE_DESCRIBEN)
            lineas.append(("Esto es lo que hice:\n" if algo else "") + "\n".join(f"• {x}" for x in hecho_txt))
        hechos = [n for n, ok, _e in self._turno if ok and n not in ("analizar_video", "nuevo_proyecto", "preview",
                                                                       "ver_proyecto")]
        sin_hacer = bool(self._turno and not hechos and fallos and not self._video_turno)
        if self.proyecto is not None and self._video_turno and _es_preview(self._video_turno):
            lineas.append(f"Preview listo: {self.proyecto.duracion():.1f} s.")
        rv = self.revision or {}
        if rv.get("nota") is not None:
            txt = f"Me revisé: {rv['nota']}/10. {rv.get('resumen') or ''}".strip()
            corr = _describir(self._hechos[corte:])
            if corr:
                txt += "\nEn la revisión corregí:\n" + "\n".join(f"• {x}" for x in corr)
            lineas.append(txt)
        elif rv.get("no_hecha"):
            lineas.append("Ojo: " + rv["no_hecha"] + ".")
        if rv.get("locales"):
            lineas.append("Revisión automática: " + "; ".join(rv["locales"]) + ".")
        for n in self.notas:
            lineas.append(f"(Nota: {n}.)")
        if fallos:
            lineas.append(("⚠️ Pero no pude hacerlo (el proyecto quedó como estaba):\n" if sin_hacer else
                           "⚠️ Lo que no salió:\n") + "\n".join(f"• {n.replace('_', ' ')}: {e}" for n, e in fallos))
        if pregunta:
            lineas.append(pregunta)
        hablada = " ".join(x for x in pregunta.split("\n") if not re.match(r"\d+\. ", x))      # las listas se ven, no se leen
        voz = " ".join(x for x in [respuesta, _voz_resumen(self._hechos, fallos), hablada] if x).replace("**", "")
        hechas = list(self.peticiones)
        _log(f"peticiones de este pedido: {[(m, ok) for m, ok, _d in hechas]}")      # «¿cuánta cuota me queda?» la dice
        self._registrar(hecho_txt, fallos)
        opciones = list(self._opciones)
        momentos, video_b = [], None
        if self._video_turno and _es_preview(self._video_turno) and self.proyecto is not None:
            ab = getattr(self, "_ab", None)
            if ab:
                video_b = ab["video_b"]
                que = "más rápida" if ab["tipo_b"] == "rapida" else "más calmada"
                lineas.append(f"Te armé 2 versiones: la A y la B ({que}). ¿Cuál te gusta más?")
            propios = (self._botones_fotos() if self.proyecto.d.get("fotos") else self.BOTONES_EXPLICA if self.proyecto.d.get("explica") else None)
            con_escenas = propios is not None                          # hecho con escenas: sus botones son otros
            fijas = [{"texto": t, "valor": v, "accion": None} for t, v in
                     (propios or self.BOTONES_PREVIEW)]
            fijas.append({"texto": "↩️ Deshacer", "valor": "Deshaz el último cambio", "accion": None})
            ab_ops = ([{"texto": "🅰️ Me quedo con la A", "valor": "Me quedo con la A", "accion": None},
                       {"texto": "🅱️ Me quedo con la B", "valor": "Me quedo con la B", "accion": None}] if ab else [])
            opciones = ab_ops + (opciones if opciones else []) + fijas
            try:
                momentos = [] if con_escenas else self._momentos()
                if momentos:
                    lineas.append("Estos son los momentos que elegí: toca uno para quitarlo o cambiarlo.")
            except Exception as e:  # noqa: BLE001  (las miniaturas no pueden tumbar la respuesta)
                _log(f"miniaturas: {e}")
        self._ultimas_opciones = opciones
        return {"texto": "\n\n".join(lineas), "voz": voz, "video": self._video_turno, "opciones": opciones,
                "fallos": fallos, "peticiones": hechas, "cerebro": self.cerebro, "momentos": momentos or self._cartas or [],
                "antes_de_editar": bool(self._cartas and not momentos),
                "video_b": video_b, "imagen": self._imagen_turno, "canciones": list(self._tres)}

    def _registrar(self, hecho, fallos):
        """Lo que se hizo y lo que falló en este turno, guardado en el proyecto: de ahí salen las respuestas a
        «¿qué falló?», «¿por qué no salió la letra?» o «¿qué cambiaste?»."""
        if self.proyecto is None or not (hecho or fallos):
            return
        rv = self.revision or {}
        d = self.proyecto.d
        d["registro"] = (d.get("registro") or [])[-11:] + [{
            "cuando": time.strftime("%Y-%m-%d %H:%M"), "pedido": self._pedido[:200], "hecho": hecho,
            "fallos": [[n, str(e)[:300]] for n, e in fallos], "notas": list(self.notas),
            "revision": {k: rv[k] for k in ("nota", "resumen", "no_hecha") if rv.get(k) is not None}}]
        self.proyecto.guardar()

    def _fallos_sin_resolver(self):
        """TODOS los errores del turno (sin repetir): en un plan por lotes, que un efecto salga bien no borra que
        otro falló."""
        vistos, out = set(), []
        for nombre, ok, err in self._turno:
            if not ok and (nombre, err) not in vistos:
                vistos.add((nombre, err))
                out.append((nombre, err))
        return out


# ---------------------------------------------------------------------------------------- resumen de lo hecho
# Lo arma el CÓDIGO a partir de lo que de verdad se ejecutó: Luna no puede prometer algo que no hizo.
NO_SE_DESCRIBEN = ("analizar_video", "preview", "buscar_musica", "ver_proyecto", "render_final", "deshacer", "guardar_estilo",
                   "cargar_estilo")


def _s(x):
    try:
        return f"{float(x):.1f}".rstrip("0").rstrip(".") + " s"
    except (TypeError, ValueError):
        return "?"


def _que_es(pista, el):
    if pista == "texto":
        return f"el texto «{el.get('texto')}»"
    if pista == "efectos":
        return f"el efecto {el.get('tipo')} del segundo {_s(el.get('en'))}"
    if pista == "musica":
        return f"la música «{Path(el.get('ruta', '')).name}»"
    if pista == "video":
        return f"el clip {_s(el.get('desde'))}–{_s(el.get('hasta'))} del original"
    return f"{pista} {el.get('id')}"


def _creado_aqui(hechos, id_):
    return any(n in ("agregar_texto", "efecto", "sticker") and isinstance(r, dict) and r.get("id") == id_
               and not a.get("id") for n, a, r in hechos)


def _describir(hechos, p=None):
    """[(herramienta, args, resultado)] -> frases cortas de lo que se hizo de verdad.
    Con p (el proyecto): textos y efectos creados se describen con sus valores FINALES (después de la revisión),
    y los que ya no existen (quitados después) no se describen."""
    out, efectos, trans, tramos = [], [], {}, []

    def actual(r):
        if p is None or not isinstance(r, dict) or not r.get("id"):
            return None
        try:
            return p.buscar(r["id"])[2]
        except ErrorEdicion:
            return False                               # se quitó después
    for nombre, a, r in hechos:
        if nombre in NO_SE_DESCRIBEN:
            continue
        if nombre == "nuevo_proyecto":
            rell = {"seguir": "recorte que sigue la cara o la acción", "recorte": "recorte al centro",
                    "desenfoque": "video completo con fondo desenfocado", "negro": "video completo con bandas negras"}
            out.append(f"Proyecto en formato {r.get('formato')} ({rell.get(r.get('relleno'), r.get('relleno'))}).")
        elif nombre == "agregar_clips":
            if not tramos:
                out.append(None)                   # el lugar de la línea de clips (se llena al final)
            tramos += [f"{_mmss(c.get('desde', 0))}–{_mmss(c.get('hasta', 0))}" for c in a.get("clips") or []]
        elif nombre == "transicion":
            if r.get("tipo") not in (None, "ninguna"):
                trans[r["tipo"]] = trans.get(r["tipo"], 0) + 1
        elif nombre == "poner_musica":
            out[:] = [o for o in out if not (isinstance(o, str) and o.startswith("Música:"))]   # vale la última
            if r.get("quitadas"):
                out.append("Quité la música.")
            elif r.get("cancion"):
                t = f"Música: {r['cancion']}"
                if a.get("alinear_drop_a_segundo") is not None and not r.get("aviso") and not r.get("tramo_que"):
                    t += f", con el drop en el segundo {_s(a['alinear_drop_a_segundo'])}"
                if r.get("tramo_que"):
                    from tools.cancion import mmss
                    t += (f"; usé del {mmss(r['tramo_desde'])} al {mmss(r['tramo_hasta'])}, {r['tramo_que']}"
                          + (f", con el clímax en el segundo {_s(r['climax_en_linea'])} del edit"
                             if r.get("climax_en_linea") is not None else ""))
                if a.get("ducking", True):
                    t += " (baja cuando hablan)"
                out.append(t + "." + (f" Ojo: {r['aviso']}." if r.get("aviso") else ""))
        elif nombre == "agregar_texto":
            if a.get("id"):
                out.append(_frase_cambios(r.get("texto") or {}, r.get("cambios") or {}, a.get("id")))
            else:
                it = actual(r)
                if it is False:
                    continue
                if it:                                  # valores finales
                    a = dict(a, inicio=it["en"], fin=round(it["en"] + it["dur"], 2), texto=it["texto"],
                             **{k: it.get(k) for k in ("tamano", "color", "fuente", "posicion")})
                estilo = ", ".join(str(a[k]) for k in ("tamano", "color", "fuente", "posicion") if a.get(k))
                if a.get("estilo") == "neon":
                    estilo = "neón que se enciende parpadeando" + (", " + estilo if estilo else "")
                elif a.get("estilo") == "clave":
                    estilo = f"palabra clave con entrada pop, emoción {a.get('emocion') or 'fuerte'}"
                out.append(f"Texto «{a.get('texto')}» de {_s(a.get('inicio'))} a {_s(a.get('fin'))}"
                           + (f" ({estilo})" if estilo else "") + ".")
        elif nombre == "efecto":
            it = actual(r)
            if it is False:
                continue
            en = it["en"] if it else a.get("inicio")
            efectos.append(f"{r.get('tipo')} en {_s(en)}" + (f" ({_s(it['dur'])})" if it else ""))
        elif nombre == "camara_lenta":
            out.append(f"Cámara lenta x{float(a.get('factor') or 0.5):g} dentro del plano de {_s(a.get('inicio'))} a "
                       f"{_s(a.get('fin'))} (sin alargar el video: los cortes siguen en el beat).")
        elif nombre == "velocidad":
            f = float(a.get("factor") or 1)
            out.append(f"{'Cámara lenta' if f < 1 else 'Acelerado'} x{f:g} de {_s(a.get('inicio'))} a "
                       f"{_s(a.get('fin'))}; el video ahora dura {_s(r.get('duracion_total'))}.")
        elif nombre == "cortar":
            modo = a.get("modo")
            if modo == "quitar":
                out.append(f"Quité el tramo {_s(a.get('inicio'))}–{_s(a.get('fin'))}; dura {_s(r.get('duracion_total'))}.")
            elif modo == "quedarse":
                out.append(f"Me quedé solo con {_s(a.get('inicio'))}–{_s(a.get('fin'))}.")
            else:
                out.append(f"Dividí el clip en el segundo {_s(a.get('inicio'))}.")
        elif nombre == "subtitulos":
            if a.get("modo") == "letra":
                out.append(f"Letra de la canción palabra por palabra ({r.get('frases')} palabras), sincronizada "
                           "con la voz.")
            else:
                out.append(f"Subtítulos de lo que dicen: {r.get('frases')} frases.")
        elif nombre == "editar_elemento":
            if p is not None and hechos is not None and _creado_aqui(hechos, a.get("id")):
                continue                                # ya sale con su valor final en la línea de cuando se creó
            out.append(_frase_cambios(r.get("elemento") or {}, r.get("cambios") or {}, a.get("id"),
                                      a.get("campos") or {}))
        elif nombre == "quitar_elemento":
            out.append(f"Quité {r.get('que') or a.get('id')}.")
        elif nombre == "formato":
            out.append(f"Formato {r.get('formato')} (relleno {r.get('relleno')}).")
        elif nombre == "sticker":
            out.append(f"Sticker «{Path(str(a.get('archivo'))).name}» en {_s(a.get('inicio'))}.")
        elif nombre == "golpes_al_ritmo":
            partes = []
            if r.get("golpes_video"):
                partes.append(f"zoom punch en {r['golpes_video']} golpes del video")
            if r.get("sacudidas"):
                partes.append(f"sacudida en los {r['sacudidas']} más fuertes")
            if r.get("en_ritmo"):
                partes.append(f"zoom suave en {r['en_ritmo']} tiempos de la música")
            out.append("Golpes al ritmo: " + ", ".join(partes) + ".")
        elif nombre == "final":
            como = "apareciendo suave" if r.get("animacion") == "fundido" else "parpadeando entre fuentes"
            out.append(f"Final: fundido a negro en los últimos {_s(r.get('dur'))} y «{r.get('palabra')}» en "
                       f"{r.get('color')} {como}; el sonido baja junto con la imagen.")
        elif nombre == "sfx" and p is not None and p.d.get("ejemplo"):
            continue                                       # ya va en la línea del ejemplo
        elif nombre == "sfx":
            if r.get("quitados"):
                out.append("Quité los efectos de sonido.")
            else:
                out.append(f"Efectos de sonido (hechos por código, sin derechos): {r.get('total')} en total — "
                           f"{r.get('cortes')} en cortes, {r.get('textos')} en textos, {r.get('acciones')} en acciones"
                           + (", uno en el final" if r.get("final") else "") + f" ({', '.join(r.get('sonidos') or [])}).")
        elif nombre == "quitar_silencios":
            if r.get("segundos"):
                out.append(f"Quité {r.get('silencios')} silencio(s) y {r.get('muletillas')} muletilla(s)/traba(s): "
                           f"{r.get('segundos')} s menos.")
        elif nombre == "cortes_amv":
            out.append(f"Cortes como tu AMV: {r.get('planos')} planos de los momentos más fuertes, "
                       f"{round(100 * (r.get('en_beat') or 0))} % de los cortes en un beat o medio beat de la canción "
                       f"({r.get('bpm')} BPM), plano mediano {r.get('mediana')} s.")
            if r.get("vistos"):
                out.append(f"Antes de elegirlos, {r['vistos']}.")
        elif nombre == "plantilla_amv" and p is not None and (p.d.get("alcance") or {}).get("que") == "completo":
            out.append("El video va completo, sin cortes: solo le puse música, efectos, texto y color.")
        elif nombre == "plantilla_amv":
            m, ref = r.get("medido") or {}, r.get("referencia") or {}
            out.append(f"Comparado con tu AMV: {m.get('cortes_por_segundo')} cortes/s (tu referencia "
                       f"{ref.get('cortes_por_segundo')}), plano mediano {m.get('mediana')} s (referencia "
                       f"{ref.get('mediana')} s)" + (" — lo corregí porque se alejaba" if r.get("corregido") else "")
                       + ".")
            if r.get("rampas"):
                out.append(f"Rampas de velocidad (lento antes del golpe, rápido después) en "
                           f"{', '.join(_s(x) for x in r['rampas'])}, sin mover los cortes del beat.")
        elif nombre == "curva_energia":
            d = r.get("despues") or {}
            partes = [("sube" if d.get("sube") else "NO sube del todo"),
                      (f"clímax en {_s(d.get('climax'))}" + (f" (el momento más fuerte de la canción: {_s(d['objetivo'])})"
                                                           if d.get("objetivo") is not None else "")),
                      ("cierra bajando" if d.get("cierra") else "el cierre NO baja")]
            txt = "Curva de energía: " + " → ".join(partes)
            if r.get("arreglos"):
                txt += " (" + "; ".join(r["arreglos"]) + ")"
            out.append(txt + ".")
        elif nombre == "transiciones_con_sentido":
            q = r.get("quedan") or []
            txt = f"Transiciones solo donde tienen sentido: de {r.get('total')}, "
            txt += (f"dejé {len(q)} (" + ", ".join(sorted(set(q))) + ")" if q else "no dejé ninguna")
            if r.get("quitadas"):
                txt += f" y cambié {r['quitadas']} por corte seco (no caían en un golpe, el drop ni un cambio de sección)"
            out.append(txt + ".")
        elif nombre == "color_estilo":
            m, ref = r.get("medido") or {}, r.get("referencia") or {}
            txt = (f"Color: LUT del estilo {a.get('estilo')} + nitidez suave; saturación {m.get('saturacion')} "
                   f"(tu referencia {ref.get('saturacion')}), calidez {m.get('calido')} (referencia {ref.get('calido')})")
            if r.get("corregido"):
                txt += " — la ajusté porque " + " y ".join(r.get("motivos") or ["se alejaba"]) + " se alejaba"
            if not r.get("cumple"):
                txt += (" (todavía se aleja un poco: no lo llevé más lejos para no dejarlo gris; los textos de "
                        "color también cuentan)")
            out.append(txt + ".")
        elif nombre == "plantilla_cinematico":
            m, ref = r.get("medido") or {}, r.get("referencia") or {}
            out.append(f"Estilo de tu edit de Rango: plano mediano {m.get('mediana')} s (referencia "
                       f"{ref.get('mediana')} s), color de cine apagado"
                       + (f", destellos en {', '.join(f'{d} s' for d in r['destellos'])}" if r.get("destellos") else "")
                       + ".")
        elif nombre == "cortes_ejemplo":
            out[:] = [o for o in out if not (isinstance(o, str) and o.startswith("Cortes como"))]     # vale la última
            out.append(f"Cortes como los del ejemplo: {r['planos']} planos de ~{r['mediana']} s"
                       + (f", el {round(100 * r['en_beat'])} % en el beat de tu canción" if r.get("al_beat") else "") + ".")
        elif nombre == "vestir_ejemplo":
            cosas = [(r.get("textos"), "texto(s)"), (r.get("destello"), "destello(s)"), (r.get("zoom_golpe"), "zoom(s) de golpe"),
                     (r.get("sacudida"), "sacudida(s)"), (r.get("glitch"), "glitch"), (r.get("rampas"), "cámara(s) lenta(s)"),
                     (r.get("transiciones"), "transición(es)"), (r.get("sfx"), "efectos de sonido")]
            cosas = [f"{n} {q}" for n, q in cosas if n]
            if cosas:
                out.append("Del ejemplo copié la forma (no sus imágenes ni sus textos): " + ", ".join(cosas) + ".")
        elif nombre == "como_el_ejemplo":
            corr = r.get("corrigio") or []
            out.append(f"Tu edit medido al lado del ejemplo{' (corregí ' + ' y '.join(corr) + ')' if corr else ''}:\n   "
                       + "\n   ".join(r["lineas"]))
        elif nombre == "plantilla_motion":
            nom = {"tarjeta": "palabra clave a pantalla completa", "numero": "número gigante", "lista": "lista en ramas",
                   "junto": "palabra junto a la persona", "contador": "número que sube", "logo": "logo con rebote",
                   "titulo": "título con la palabra clave", "inserto": "inserto de apoyo"}
            partes = [f"{n} {nom.get(t, t)}" for t, n in (r.get("tipos") or {}).items()]
            out.append(f"Motion graphics (Remotion) sacados de lo que dices: {', '.join(partes)}; tapan ~{r.get('pantalla')} % "
                       f"del video" + (f"; insertos: {', '.join(r['insertos'])}" if r.get("insertos") else "") +
                       (f"; {r['subtitulos']} subtítulos de una palabra en amarillo, verde y celeste" if r.get("subtitulos") else "") + (f"; iconos: {', '.join(r['iconos'])}" if r.get("iconos") else "")
                       + ".")
        elif nombre == "plantilla_viaje":
            if r.get("paneles"):
                out.append(f"Apertura: {r['paneles']} paneles verticales que entran uno a uno ({_s(r.get('apertura'))}) "
                           f"y flash a pantalla completa con «{r.get('titulo')}» en serif dorado; la canción llega a "
                           "su clímax justo ahí.")
            extras = [f"{r['al_beat']} cortes movidos al golpe de la música" if r.get("al_beat") else "",
                      f"{r['rampas']} rampa(s) de velocidad antes del corte" if r.get("rampas") else "",
                      "color cálido", f"{r.get('flashes', 0)} flash(es)"]
            out.append("Estilo viaje: " + ", ".join(e for e in extras if e) + ".")
        elif nombre == "plantilla_vlog":
            det = r.get("detras") or []
            if det and r.get("anime"):
                out.append(f"Textos grandes con glitch de color ({', '.join('«%s»' % x for x in det)}); delante, "
                           "porque en anime no recorto al personaje.")
            elif det:
                out.append(f"Texto DETRÁS de la persona con glitch de color: {', '.join('«%s»' % x for x in det)} "
                           "(si en ese momento no se ve a nadie, va delante).")
            if r.get("horas"):
                out.append(f"Hora de grabación en pantalla al entrar {r['horas']} escena(s) (ej. {r.get('hora')}).")
            if r.get("flashes"):
                out.append(f"Flash blanco en {r['flashes']} cambio(s) de escena.")
        elif nombre == "rafaga":
            out.append(f"Ráfaga de {r.get('cortes')} cortes (uno cada {r.get('cada')} s) con los momentos más fuertes,"
                       f" en {_s(r.get('en'))}" + (" con flash blanco en el primer golpe" if a.get("flash", True) else "")
                       + "." + (f" Ojo: {r['aviso']}." if r.get("aviso") else "")
                       + (f" Justo después, en {_s(r['climax'])}, va el plano más fuerte del video (clímax)."
                          if r.get("climax") is not None else ""))
        elif nombre == "mover_clip":
            out.append("Cambié el orden de los clips.")
        elif nombre == "bajar_musica":
            if r.get("titulo"):
                quien = f" de {r['canal']}" if r.get("canal") else ""
                out.append(f"Encontré «{r['titulo']}»{quien} en YouTube"
                           + (" (ya estaba en musica/)." if r.get("ya_estaba") else " y bajé el audio a musica/."))
            else:
                out.append(f"Bajé el audio de YouTube: «{r.get('nombre')}» (guardado en musica/)."
                           if not r.get("ya_estaba") else f"Usé «{r.get('nombre')}», que ya estaba en musica/.")
        elif nombre == "acomodar_textos":
            nom = {"arriba": "arriba", "abajo": "abajo", "centro": "al centro"}
            for m in r.get("movidos") or []:
                out.append(f"Moví «{m['texto']}» {nom.get(m['a'], m['a'])} para que no tape la cara.")
        else:
            out.append(nombre.replace("_", " ") + ".")
    if tramos:
        out[out.index(None)] = (f"{len(tramos)} clip{'s' if len(tramos) != 1 else ''} del video original: "
                                + ", ".join(tramos) + ".")
    if trans:
        out.append("Transiciones: " + ", ".join(f"{t}" + (f" ×{n}" if n > 1 else "") for t, n in trans.items()) + ".")
    if efectos:
        out.append("Efectos: " + ", ".join(efectos) + ".")
    return out


def _diferencias(antes, despues):
    """{campo: (antes, después)} solo de lo que de verdad cambió."""
    out = {}
    for k in set(antes) | set(despues):
        if k != "id" and antes.get(k) != despues.get(k):
            a, d = antes.get(k), despues.get(k)
            if isinstance(a, float) or isinstance(d, float):
                try:
                    if abs(float(a) - float(d)) < 0.005:
                        continue
                    a, d = round(float(a), 2), round(float(d), 2)
                except (TypeError, ValueError):
                    pass
            out[k] = (a, d)
    return out


def _cambio_algo(nombre, args, res):
    if nombre == "editar_elemento" or (nombre == "agregar_texto" and args.get("id")):
        return bool(res.get("cambios"))
    return True


def _frase_cambios(el, cambios, id_, pedidos=None):
    nom = f"«{el['texto']}»" if el.get("texto") else f"el elemento {id_}"
    if not cambios:
        ya = ", ".join(f"{_campo(k)} {el.get(k, v)}" for k, v in (pedidos or {}).items())
        return f"{nom[0].upper() + nom[1:]} ya estaba así{f' ({ya})' if ya else ''}: no hubo nada que cambiar."
    return f"Cambié {nom}: " + ", ".join(f"{_campo(k)} {a} → {d}" for k, (a, d) in cambios.items()) + "."


def _campo(k):
    return {"tamano": "tamaño", "en": "inicio", "dur": "duración", "posicion": "posición"}.get(k, k)


def _voz_resumen(hechos, fallos):
    """Una frase corta para decir en voz alta, también salida de lo ejecutado."""
    cuenta = {}
    for nombre, a, r in hechos:
        if nombre in ("editar_elemento",) or (nombre == "agregar_texto" and a.get("id")):
            if not r.get("cambios"):
                continue                                   # no cambió nada: no se cuenta como hecho
        if nombre not in NO_SE_DESCRIBEN and nombre != "nuevo_proyecto":
            cuenta[nombre] = cuenta.get(nombre, 0) + 1
    if not cuenta:
        return "No pude hacer el cambio." if fallos else ("No hubo nada que cambiar." if hechos else "")
    partes = []
    nombres = {"agregar_clips": "los clips", "agregar_texto": "textos", "efecto": "efectos",
               "transicion": "transiciones", "poner_musica": "música", "subtitulos": "subtítulos",
               "velocidad": "cámara lenta",
               "editar_elemento": "los cambios que pediste", "quitar_elemento": "lo que pediste quitar",
               "cortar": "los cortes"}
    for k in cuenta:
        if k in nombres and nombres[k] not in partes:
            partes.append(nombres[k])
    if len(partes) > 1:
        partes = [", ".join(partes[:-1]) + " y " + partes[-1]]
    txt = "Listo, puse " + partes[0] + "." if partes else "Listo."
    if fallos:
        txt += f" Hubo {len(fallos)} cosa(s) que no salieron; te las dejé escritas."
    return txt


def _dur_frase(texto, dur):
    """Ni tan corta que no se lea ni congelada en pantalla (Whisper alarga la última palabra antes de un silencio)."""
    return max(0.3, min(float(dur), 0.5 * len(str(texto).split()) + 1.0))


def _nombro_cancion(pedido):
    x = _n(pedido)
    return bool(re.search(r"\b(cancion|tema|rola|song|de [a-z]+ [a-z]+$)\b", x)) or ".mp3" in x or ".m4a" in x


ESTILOS_EDIT = ("amv", "cinematico", "mezcla", "motion", "viaje", "vlog")
PALABRAS_ESTILO = {"amv": "estilo B: AMV épico de alta energía", "cinematico": "estilo A: cinemático emocional",
                   "mezcla": "mezcla como los dos: estilo A en lo hablado y estilo B en la acción",
                   "motion": "estilo C: motion youtuber", "viaje": "estilo D: viaje cinematográfico",
                   "vlog": "estilo E: vlog con SFX"}
NOMBRES_ESTILO = {"amv": "⚡ AMV", "cinematico": "🎬 Cinemático", "mezcla": "🔀 Mezcla de los dos",
                  "motion": "🧩 Motion YouTuber", "viaje": "✈️ Viaje cinematográfico", "vlog": "📹 Vlog con SFX"}
PLANTILLA_ESTILO = {"motion": "motion_youtuber", "viaje": "viaje_cinematico", "vlog": "vlog_sfx"}


def _sin_emoji(estilo):
    return NOMBRES_ESTILO[estilo].split(" ", 1)[1]


def _alternativas(propuesta):
    """El estilo propuesto + 2 parecidos (para los botones)."""
    if propuesta in ("motion", "viaje", "vlog"):
        orden = {"motion": ("vlog", "cinematico"), "viaje": ("vlog", "cinematico"), "vlog": ("viaje", "motion")}
        return [propuesta, *orden[propuesta]]
    return [propuesta] + [e for e in ("amv", "cinematico", "mezcla") if e != propuesta]


PALABRAS_EDICION = ("sfx", "sonido", "referencia", "plantilla", "vlog", "motion", "viaje", "glitch", "detras",
                    "texto", "letra", "subtitul", "efecto", "zoom", "filtro", "color", "brillo", "transicion", "flash",
                    "sacudida", "shake", "velocidad", "lent", "rapid", "clip", "segundo", "final", "titulo",
                    "sticker", "gif", "emoji", "fondo", "voz", "volumen", "neon", "borde", "sombra", "blur",
                    "desenfoque", "glitch", "corte", "rafaga", "mas ", "menos", "grande", "chic", "arriba",
                    "abajo", "centro", "frase", "palabra", "estilo", "formato", "vertical", "horizontal", "marca",
                    "logo", "beat", "musica de la app", "otra")


def _pedido_cancion(texto):
    """«ponle Gold de Spandau Ballet» / «usa la de Sad Sax» / «con la canción X» -> «Gold de Spandau Ballet», o None."""
    if re.search(r"https?://", texto or ""):
        return None
    import unicodedata as _u
    texto = "".join(c for c in _u.normalize("NFD", str(texto or "")) if _u.category(c) != "Mn")   # sin tildes
    trozos = re.split(r"[,.;!?]| y (?:hazlo|haz|que)\b| estilo\b| en (?:estilo|amv|cinem)", texto) if texto else []
    for t in trozos:                                    # «hazlo estilo viaje con Gold de Spandau»: el 2.º trozo
        q = _cancion_en(t)
        if q:
            return q
    return None


def _cancion_en(t):
    pats = (r"\b(?:ponle|ponme|pon|usa|use|mete|metele|agrega|agregale|con)\s+(?:(?:la|el|esta|este)\s+)?"
            r"(?:cancion|rola|tema|musica|song)\s+(?:de\s+|que\s+se\s+llama\s+)?(?P<q>.+)",
            r"\b(?:ponle|pon|usa|mete|metele|agregale)\s+la\s+(?:de|que\s+se\s+llama)\s+(?P<q>.+)",
            r"\b(?:ponle|usa|metele|agregale|con)\s+(?P<q>\S+(?:\s+\S+){0,4}\s+de\s+\S+(?:\s+\S+){0,3})$",
            r"^\s*(?:ponle|usa|metele)\s+(?P<q>\S+(?:\s+\S+){0,5})\s*$")
    for p in pats:
        m = re.search(p, t.strip(), re.I)
        if m:
            q = re.sub(r"\b(porfa|por favor|pls|please)\b", "", m.group("q"), flags=re.I).strip(" «»\"'")
            if q and not any(w in " " + _n(q) + " " for w in PALABRAS_EDICION) and len(q.split()) <= 8:
                return q
    return None


def _arreglar_tiempos(mapa):
    """La IA a veces escribe 3:04 como 304. Si los momentos caen fuera del video y leídos como minutos y segundos sí
    caben, se corrigen todos; lo que ni así quepa, se quita (no existe en el video)."""
    dur = float(mapa.get("duracion") or 0)
    moms = mapa.get("momentos") or []
    if dur <= 0 or not any(float(m["inicio"]) >= dur for m in moms):
        return mapa
    tiempos = [float(m[k]) for m in moms for k in ("inicio", "fin")]

    def bien(t):
        return t // 100 * 60 + t % 100 if t >= 100 else t
    if all(t % 100 < 60 and bien(t) <= dur + 3 for t in tiempos if t >= 100):
        for m in moms:
            m["inicio"], m["fin"] = bien(float(m["inicio"])), min(dur, bien(float(m["fin"])))
        if mapa.get("mejor_gancho") is not None:
            mapa["mejor_gancho"] = bien(float(mapa["mejor_gancho"]))
        mapa["aburrido"] = [[bien(float(a[0])), bien(float(a[1])), *a[2:]] for a in mapa.get("aburrido") or []]
    mapa["momentos"] = [m for m in moms if float(m["inicio"]) < dur]
    if float(mapa.get("mejor_gancho") or 0) >= dur:
        mapa["mejor_gancho"] = 0
    return mapa


def _nombre_cancion(ruta):
    """«Spandau_Ballet_-_Gold_HD_Remastered [ntG50eXbBtc].mp3» -> «Spandau Ballet - Gold HD Remastered»."""
    st = Path(str(ruta)).stem
    m = re.match(r"^(.*?)\s*\[[A-Za-z0-9_-]{11}\]$", st)
    if not m:
        return Path(str(ruta)).name
    return re.sub(r"\s+", " ", m.group(1).replace("_", " ")).strip()


def _corto(t, n=32):
    t = str(t or "")
    return t if len(t) <= n else t[: n - 1] + "…"


def _estilo_solo(x):
    """¿El mensaje es solo un estilo («sí, estilo amv», «cinemático») y no el nombre de una canción?"""
    return bool(re.match(r"^(si )?(estilo \w+|amv|cinematico|mezcla|motion|viaje|vlog)$", x))


def _estilo_pedido(texto):
    """El estilo que el usuario ya dijo en su mensaje (amv / cinematico / mezcla) o None."""
    x = _n(texto)
    if re.search(r"\b(estilo c|motion\s?(youtuber|graphics?)?|youtuber|grafic\w* animad\w*)\b", x):
        return "motion"
    if re.search(r"\b(estilo d|viaje\w*|travel|paseo)\b", x):
        return "viaje"
    if re.search(r"\b(estilo e|vlog\w*|sfx|efectos de sonido)\b", x):
        return "vlog"
    if re.search(r"\b(mezcla|mezclado|como los dos|los dos estilos|ambos)\b", x):
        return "mezcla"
    if re.search(r"\b(amv|epic[oa]s?|hype|energia|energetic[oa]|phonk|estilo b|alta energia|peleas? epic)", x):
        return "amv"
    if re.search(r"\b(cinemat\w*|emocional|triste|frases|estilo a|melancolic\w*|motivacional)", x):
        return "cinematico"
    return None


def _proponer_estilo(mapa):
    """-> (estilo, razón corta) según lo que tiene el video."""
    tipo, amb = _n(mapa.get("tipo")), _n(mapa.get("ambiente"))
    tipos = [_n(m.get("tipo")) for m in mapa.get("momentos") or []]
    accion = sum(t in ("golpe", "kill", "epico", "clutch", "muerte") for t in tipos)
    dialogo = sum(t == "dialogo" for t in tipos) + min(4, len(mapa.get("frases") or []) // 6)
    que = mapa.get("resumen") or ""
    xq = " " + _n(f"{que} {mapa.get('titulo') or ''}") + " "
    if tipo == "vlog" or re.search(r" (vlog|mi dia|rutina|un dia (en|con)) ", xq):
        return "vlog", "Es un vlog del día"
    if tipo == "viaje" or re.search(r" (viaje|ciudad|paisaje|turis\w*|calles?|atardecer|playa) ", xq):
        return "viaje", "Son clips de viaje y de ciudad"
    if tipo in ("charla", "tutorial", "educativo", "podcast") and tipo != "anime":
        return "motion", "Es una persona hablando a cámara"
    if tipo in ("anime", "deporte") and accion >= 2 or "pelea" in _n(que) or accion >= 4:
        if dialogo >= 4 and amb in ("triste", "epico", "misterio"):
            return "mezcla", f"Tiene acción ({accion} momentos fuertes) y también diálogo"
        return "amv", "Es una pelea con mucha acción" if ("pelea" in _n(que) or tipo == "anime") else \
            f"Tiene mucha acción ({accion} momentos fuertes)"
    if tipo in ("pelicula", "serie", "charla") or dialogo >= 4 or amb in ("triste", "calmado"):
        return "cinematico", "Tiene diálogo y es emotivo" if amb in ("triste", "calmado") else "Tiene mucho diálogo"
    if tipo == "gameplay":
        return "amv", "Es gameplay con acción"
    return "amv", "Por lo que vi, le va bien un ritmo con energía"


def letra_es_generado(ruta):
    from tools import letra
    return letra.es_beat_generado(ruta)


def _pidio_beat(pedido):
    """¿El usuario pidió expresamente un beat generado / música sin derechos?"""
    return bool(re.search(r"\b(beat|genera(r|la|lo)? (la )?musica|sin derechos|musica (de )?la app|pista generada)\b",
                          _n(pedido)))


def _genero_por_defecto(plan, pedido):
    x = _n(pedido) + " " + _n(_json(plan.get("musica")))
    for g in GENEROS:
        if g in x:
            return g
    if re.search(r"trist|tranqui|calm|emocion|lento|chill", x):
        return "lofi"
    return "phonk"


def _nombre_proyecto(ruta):
    return Path(ruta).stem[:40] + time.strftime("_%H%M%S")


def _es_preview(ruta):
    """preview.mp4 o preview_2.mp4… (si el reproductor tenía abierto el anterior)."""
    return bool(re.fullmatch(r"preview(_\d+)?\.mp4", Path(str(ruta)).name))


def _ajustar_tramo(ruta, desde, hasta, notas=None):
    """Tiempos de la IA -> dentro de la duración real del video (no se descarta el clip: se corre o se recorta)."""
    try:
        dur = float(info_medio(ruta)["dur"])
        d0 = float(desde if desde is not None else 0.0)
        d1 = float(hasta if hasta is not None else d0 + 3.0)
    except (TypeError, ValueError, KeyError, OSError):
        return desde, hasta
    if d1 <= d0:
        d1 = d0 + 3.0
    largo = min(d1 - d0, dur)
    n0, n1 = d0, d1
    if d0 >= dur - 0.3:                       # el tramo entero cae fuera: se usa el final del video con ese largo
        n0, n1 = max(0.0, dur - largo), dur
    elif d1 > dur:
        n1 = dur
    n0 = max(0.0, n0)
    if (round(n0, 2), round(n1, 2)) != (round(d0, 2), round(d1, 2)) and notas is not None:
        notas.append(f"la IA pidió {d0:.1f}-{d1:.1f}s pero «{Path(ruta).name}» dura {dur:.1f}s: usé {n0:.1f}-{n1:.1f}s")
    return round(n0, 3), round(n1, 3)


# ---------------------------------------------------------------------------------------- análisis local
def _partir_cine(plan, mapas, largo=3.7, maximo=6.0, minimo=1.4):
    """Estilo A (tu edit de Rango: plano mediano 3,7 s, máximo ~11 s): cada clip largo del plan se parte en planos
    que siguen el diálogo (una frase o dos por plano, saltando las pausas). Sin diálogo: trozos de ~3,7 s con un
    salto entre ellos. Los textos/efectos del plan se pasan al plano que tiene su momento del video."""
    clips = plan.get("clips") or []
    nuevos, mapa_idx = [], []                 # mapa_idx[k_viejo] = [(k_nuevo, desde, hasta), ...]
    for c in clips:
        try:
            a0, b0 = float(c["desde"]), float(c["hasta"])
        except (KeyError, TypeError, ValueError):
            mapa_idx.append([(len(nuevos), None, None)])
            nuevos.append(c)
            continue
        try:
            i = int(c.get("archivo") or 1) - 1
        except (TypeError, ValueError):
            i = 0
        m = mapas[max(0, min(len(mapas) - 1, i))][1] if mapas else {}
        dur_v = float(m.get("duracion") or 0)
        if dur_v and b0 > dur_v:                   # la IA pidió tiempos fuera del video: dentro, antes de partir
            largo_c = min(b0 - a0, dur_v)
            a0, b0 = max(0.0, min(a0, dur_v - largo_c)), min(b0, dur_v)
            if b0 - a0 < 1.0:
                a0, b0 = max(0.0, dur_v - largo_c), dur_v
        if b0 - a0 <= maximo:
            mapa_idx.append([(len(nuevos), a0, b0)])
            nuevos.append(c)
            continue
        piezas = []
        for f in m.get("frases") or []:
            if not (a0 <= float(f["inicio"]) < b0 - 0.5):
                continue
            x, y = max(a0, float(f["inicio"]) - 0.2), min(b0, float(f["fin"]) + 0.3)
            if piezas and (x - piezas[-1][1] < 0.4 or piezas[-1][1] - piezas[-1][0] < minimo) and y - piezas[-1][0] <= maximo:
                piezas[-1] = (piezas[-1][0], y)
            else:
                piezas.append((x, y))
        piezas = [(x, y) for x, y in piezas if y - x >= minimo]
        # los tramos sin diálogo (de 2,5 s o más) también son planos: trozos de ~3,7 s con un salto entre ellos
        huecos, t_ = [], a0
        for x, y in piezas + [(b0, b0)]:
            if x - t_ >= 2.5:
                huecos.append((t_, x))
            t_ = max(t_, y)
        for h0, h1 in huecos:
            t = h0 + 0.2
            while t + minimo <= h1:
                piezas.append((t, min(h1, t + largo)))
                t += largo + 0.8
        piezas.sort()
        partes = []
        for x, y in piezas:                        # una frase larguísima: en trozos de hasta «maximo»
            while y - x > maximo + minimo:
                partes.append((x, x + largo))
                x += largo
            partes.append((x, y))
        ya = {(round(float(n_["desde"]), 1), round(float(n_["hasta"]), 1)) for n_ in nuevos if "desde" in n_}
        partes = [(x, y) for x, y in partes if (round(x, 1), round(y, 1)) not in ya]
        if not partes:                             # todo repetido (dos clips de la IA en el mismo tramo): fuera
            mapa_idx.append([(max(0, len(nuevos) - 1), None, None)])
            continue
        mapa_idx.append([(len(nuevos) + k, x, y) for k, (x, y) in enumerate(partes)])
        nuevos += [dict(c, desde=round(x, 2), hasta=round(y, 2)) for x, y in partes]
    if len(nuevos) == len(clips):
        return
    plan["clips"] = nuevos

    def mover(item, campo_clip="clip", con_en=True):
        try:
            k = int(item.get(campo_clip) or 0)
        except (TypeError, ValueError):
            return
        if not 0 <= k < len(mapa_idx):
            return
        piezas_k = mapa_idx[k]
        if len(piezas_k) == 1 or not con_en:
            item[campo_clip] = piezas_k[0][0] if campo_clip == "clip" else piezas_k[-1][0]
            return
        a0 = float(clips[k]["desde"])
        t_src = a0 + float(item.get("en") or 0.0)
        kk, x, y = min(piezas_k, key=lambda p_: 0 if p_[1] <= t_src < p_[2] else min(abs(t_src - p_[1]), abs(t_src - p_[2])))
        item["clip"] = kk
        item["en"] = round(max(0.0, min(t_src, y - 0.3) - x), 2)
    for lista in ("textos", "efectos", "camara_lenta"):
        for it in plan.get(lista) or []:
            if isinstance(it, dict):
                mover(it)
    for it in plan.get("transiciones") or []:
        if isinstance(it, dict):
            mover(it, "despues_de_clip", con_en=False)
    mu = plan.get("musica")
    if isinstance(mu, dict) and mu.get("drop_en_clip") is not None:
        d = {"clip": mu["drop_en_clip"]}
        mover(d, con_en=False)
        mu["drop_en_clip"] = d["clip"]


def _mediana(v):
    v = sorted(v)
    n = len(v)
    return (v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2) if n else 0.0


PLANTILLA_COLOR = {"amv": "amv", "cinematico": "cinematico", "viaje": "viaje_cinematico", "vlog": "vlog_sfx"}


def _plantilla(nombre):
    """plantillas/<nombre>.json (medidas y reglas sacadas de las referencias del usuario)."""
    ruta = RAIZ / "plantillas" / f"{nombre}.json"
    if not ruta.is_file():
        raise ErrorEdicion(f"falta la plantilla {ruta.name}")
    return json.loads(ruta.read_text(encoding="utf-8"))


def _id_corto(prefijo):
    from tools.proyecto import _id
    return _id(prefijo)


def _hora_grabacion(ruta, t_src=0.0):
    """«6:20 PM»: hora en que se grabó ese momento del video (metadato creation_time + t_src), o None."""
    import datetime as _dt
    try:
        r = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(ruta)], capture_output=True, text=True,
                           encoding="utf-8", errors="ignore", timeout=30)
        m = re.search(r"creation_time\s*:\s*(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", r.stderr)
        if not m:
            return None
        utc = _dt.datetime.fromisoformat(m.group(1)).replace(tzinfo=_dt.timezone.utc)
        if utc.year < 2005:                              # 1970/1904: el archivo no trae la hora de verdad
            return None
        h = (utc.astimezone() + _dt.timedelta(seconds=float(t_src or 0)))
        return h.strftime("%I:%M %p").lstrip("0")
    except Exception:  # noqa: BLE001
        return None


def _analisis_en_cache(ruta):
    """Si tools/gemini.py ya analizó este mismo archivo, se reutiliza (0 peticiones)."""
    try:
        from tools import gemini as GM
        st = os.stat(ruta)
        h = hashlib.sha1(f"{os.path.abspath(ruta)}|{st.st_mtime_ns}|{st.st_size}|{GM._modelo()}".encode()).hexdigest()[:14]
        f = GM.CACHE / f"analisis_{h}.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None
    except Exception:  # noqa: BLE001
        return None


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
