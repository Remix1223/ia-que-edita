"""
PROYECTO CON LÍNEA DE TIEMPO: el video se describe en un proyecto.json y NADA se quema hasta el render.

    from tools.proyecto import Proyecto
    p = Proyecto.nuevo("mi_edit", formato="vertical")
    c = p.agregar_clip("videos/pelea.mp4", desde=12, hasta=20)
    p.agregar_texto("EL CAMPEÓN", en=1.0, dur=2.5, posicion="arriba")
    p.poner_musica("musica/beat.mp3", volumen=0.6)
    p.agregar_efecto("destello", en=4.0)
    p.quitar_tramo(2.0, 3.5)            # borra ese tramo y corre todo lo de después (como un editor de verdad)
    p.deshacer()

Pistas:
    video     secuencia de clips (en orden); cada uno puede llevar una transición hacia el siguiente
    texto     textos encima, con su segundo de inicio y duración en la línea de tiempo
    musica    canciones / beats, con volumen, fundidos y «bajar con voz»
    efectos   golpes visuales (destello, sacudida, zoom…) y filtros de color por tramo
    stickers  imágenes / GIFs encima
    subtitulos  palabras o frases con su tiempo (los genera la herramienta subtitulos)

Todos los tiempos de texto/música/efectos/stickers/subtítulos son segundos de la LÍNEA DE TIEMPO (del video final).
Cualquier cambio inválido lanza ErrorEdicion con un mensaje claro en español; el proyecto queda como estaba.
"""
import copy
import json
import re
import time
import unicodedata
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_PROYECTOS = RAIZ / "proyectos"

VERSION = 1
FORMATOS = {"vertical": (1080, 1920), "horizontal": (1920, 1080), "cuadrado": (1080, 1080)}
RELLENOS = ("desenfoque", "recorte", "negro", "seguir")   # seguir = recorte que sigue cara/acción
POSICIONES = ("arriba", "centro", "abajo")
TAMANOS = ("chico", "mediano", "grande", "gigante")
ANIMACIONES_TEXTO = ("fundido", "ninguna", "neon", "parpadeo", "pop", "glitch_fuentes", "glitch_color")
ESTILOS_TEXTO = ("normal", "neon", "clave")
EMOCIONES = ("fuerte", "solemne", "poetica")
# golpes visuales (dibujados por el motor) + filtros de color de editor_libre.FILTROS
GOLPES = ("destello", "sacudida", "zoom_golpe", "zoom", "glitch", "desenfoque", "negro", "vineta", "motion_blur", "fundido_negro")
# nombre en español -> transición de ffmpeg (xfade)
TRANSICIONES = {"fundido": "fade", "negro": "fadeblack", "blanco": "fadewhite", "disolver": "dissolve",
                "deslizar": "slideleft", "deslizar_derecha": "slideright", "deslizar_arriba": "slideup",
                "barrido": "wipeleft", "zoom": "zoomin", "circulo": "circleopen", "pixeles": "pixelize",
                "desenfoque": "hblur", "radial": "radial"}
MAX_HISTORIAL = 60
EXT_VIDEO = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")
EXT_IMAGEN = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
EXT_AUDIO = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus")


class ErrorEdicion(Exception):
    """Un cambio que no se puede hacer. El mensaje es para el usuario (español, concreto)."""


def _slug(nombre):
    x = unicodedata.normalize("NFD", str(nombre or "")).encode("ascii", "ignore").decode().lower()
    x = re.sub(r"[^a-z0-9]+", "_", x).strip("_")
    return x[:60] or time.strftime("proyecto_%Y%m%d_%H%M%S")


def _id(prefijo):
    return f"{prefijo}{uuid.uuid4().hex[:6]}"


def _num(valor, nombre, minimo=None, maximo=None):
    try:
        v = float(valor)
    except (TypeError, ValueError):
        raise ErrorEdicion(f"«{nombre}» tiene que ser un número (llegó {valor!r})") from None
    if v != v:                                       # NaN
        raise ErrorEdicion(f"«{nombre}» no es un número válido")
    if minimo is not None and v < minimo:
        raise ErrorEdicion(f"«{nombre}» no puede ser menor que {minimo:g} (llegó {v:g})")
    if maximo is not None and v > maximo:
        raise ErrorEdicion(f"«{nombre}» no puede ser mayor que {maximo:g} (llegó {v:g})")
    return v


def info_medio(ruta) -> dict:
    """{dur, w, h, fps, audio} de un video/imagen/audio. Lanza ErrorEdicion si no se puede leer."""
    from tools import editor_libre as EL
    p = Path(ruta)
    if not p.is_file():
        raise ErrorEdicion(f"no encuentro el archivo «{ruta}»")
    d = EL.info(str(p))
    if p.suffix.lower() in EXT_AUDIO:
        if d["dur"] <= 0:
            raise ErrorEdicion(f"no pude leer el audio «{p.name}»")
        return d
    if p.suffix.lower() in EXT_IMAGEN:
        if not d["w"]:
            raise ErrorEdicion(f"no pude leer la imagen «{p.name}»")
        return d
    if d["dur"] <= 0 or not d["w"]:
        raise ErrorEdicion(f"no pude leer el video «{p.name}» (¿está dañado o no es un video?)")
    return d


class Proyecto:
    def __init__(self, datos, carpeta):
        self.d = datos
        self.carpeta = Path(carpeta)
        self._historial = []                         # [(descripcion, copia_de_d)] para deshacer
        self._cargar_historial()

    # ------------------------------------------------------------------ crear / guardar
    @classmethod
    def nuevo(cls, nombre=None, formato="vertical", relleno="desenfoque", fps=30, carpeta_base=None):
        if formato not in FORMATOS:
            raise ErrorEdicion(f"formato «{formato}» no existe; usa: {', '.join(FORMATOS)}")
        if relleno not in RELLENOS:
            raise ErrorEdicion(f"relleno «{relleno}» no existe; usa: {', '.join(RELLENOS)}")
        slug = _slug(nombre)
        base = Path(carpeta_base) if carpeta_base else CARPETA_PROYECTOS
        carpeta = base / slug
        n = 2
        while (carpeta / "proyecto.json").exists():
            carpeta = base / f"{slug}_{n}"
            n += 1
        carpeta.mkdir(parents=True, exist_ok=True)
        datos = {"version": VERSION, "nombre": nombre or slug, "creado": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "formato": formato, "relleno": relleno, "fps": int(fps), "medios": {},
                 "pistas": {"video": [], "texto": [], "musica": [], "efectos": [], "stickers": [],
                            "subtitulos": [], "sfx": [], "graficos": []},
                 "estilo_subtitulos": {}}
        p = cls(datos, carpeta)
        p.guardar()
        return p

    @classmethod
    def cargar(cls, ruta_o_nombre):
        r = Path(ruta_o_nombre)
        if r.is_dir():
            r = r / "proyecto.json"
        elif not r.suffix:
            r = CARPETA_PROYECTOS / _slug(ruta_o_nombre) / "proyecto.json"
        if not r.is_file():
            raise ErrorEdicion(f"no existe el proyecto «{ruta_o_nombre}»")
        datos = json.loads(r.read_text(encoding="utf-8"))
        for k in ("video", "texto", "musica", "efectos", "stickers", "subtitulos", "sfx", "graficos"):
            datos.setdefault("pistas", {}).setdefault(k, [])
        return cls(datos, r.parent)

    @property
    def ruta(self):
        return self.carpeta / "proyecto.json"

    def guardar(self):
        tmp = self.ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.ruta)
        (self.carpeta / "historial.json").write_text(
            json.dumps([{"cambio": c, "datos": d} for c, d in self._historial], ensure_ascii=False),
            encoding="utf-8")

    def _cargar_historial(self):
        h = self.carpeta / "historial.json"
        if h.is_file():
            try:
                self._historial = [(x["cambio"], x["datos"]) for x in json.loads(h.read_text(encoding="utf-8"))]
            except Exception:  # noqa: BLE001  (historial dañado: se empieza de cero, el proyecto sigue intacto)
                self._historial = []

    # ------------------------------------------------------------------ cambios con deshacer
    def _cambiar(self, descripcion, funcion):
        """Aplica `funcion` sobre una copia; si falla, el proyecto queda igual. Si sale bien, guarda y anota."""
        antes = copy.deepcopy(self.d)
        try:
            resultado = funcion()
            self._validar()
        except Exception:
            self.d = antes
            raise
        self._historial.append((descripcion, antes))
        self._historial = self._historial[-MAX_HISTORIAL:]
        self.guardar()
        return resultado

    def deshacer(self) -> str:
        if not self._historial:
            raise ErrorEdicion("no hay nada que deshacer")
        descripcion, antes = self._historial.pop()
        if self.d.get("registro"):                    # lo que se hizo y falló no se olvida al deshacer
            antes["registro"] = self.d["registro"]
        self.d = antes
        self.guardar()
        return descripcion

    def cambios(self):
        return [c for c, _ in self._historial]

    # ------------------------------------------------------------------ consultas
    @property
    def pistas(self):
        return self.d["pistas"]

    def tamano(self, escala=1.0):
        W, H = FORMATOS[self.d["formato"]]
        return max(2, int(W * escala) // 2 * 2), max(2, int(H * escala) // 2 * 2)

    @staticmethod
    def largo_clip(c):
        return (c["hasta"] - c["desde"]) / c.get("velocidad", 1.0)

    def posiciones(self):
        """[(clip, inicio, fin)] en la línea de tiempo. Una transición superpone el final de un clip con el siguiente."""
        out, t = [], 0.0
        clips = self.pistas["video"]
        for i, c in enumerate(clips):
            largo = self.largo_clip(c)
            out.append((c, t, t + largo))
            tr = c.get("transicion")
            t += largo - (tr["dur"] if tr and i < len(clips) - 1 else 0.0)
        return out

    def duracion(self) -> float:
        pos = self.posiciones()
        return pos[-1][2] if pos else 0.0

    def buscar(self, id_):
        for pista, items in self.pistas.items():
            for i, it in enumerate(items):
                if it.get("id") == id_:
                    return pista, i, it
        raise ErrorEdicion(f"no hay ningún elemento con id «{id_}» en el proyecto")

    def linea_a_fuente(self, t):
        """Segundo de la línea de tiempo -> (clip, segundo en su video original) o (None, None)."""
        for c, a, b in self.posiciones():
            if a - 1e-6 <= t <= b + 1e-6:
                return c, c["desde"] + (t - a) * c.get("velocidad", 1.0)
        return None, None

    def fuente_a_linea(self, medio_id, t_src):
        """Segundo del video original -> lista de segundos en la línea de tiempo donde se ve (puede ser 0, 1 o más)."""
        out = []
        for c, a, _b in self.posiciones():
            if c["medio"] == medio_id and c["desde"] - 1e-6 <= t_src <= c["hasta"] + 1e-6:
                out.append(a + (t_src - c["desde"]) / c.get("velocidad", 1.0))
        return out

    def resumen(self, detalle=False) -> str:
        """Descripción corta del proyecto para la IA (qué hay y dónde). detalle=True agrega estilos de texto."""
        W, H = self.tamano()
        lineas = [f"Proyecto «{self.d['nombre']}» · {self.d['formato']} {W}x{H} · relleno {self.d['relleno']} · "
                  f"duración {self.duracion():.1f} s"]
        for c, a, b in self.posiciones():
            m = self.d["medios"].get(c["medio"], {})
            extra = []
            if c.get("velocidad", 1.0) != 1.0:
                extra.append(f"velocidad x{c['velocidad']:g}")
            if c.get("volumen", 1.0) != 1.0:
                extra.append(f"volumen {c['volumen']:g}")
            if c.get("transicion"):
                extra.append(f"transición {c['transicion']['tipo']} {c['transicion']['dur']:g}s →")
            lineas.append(f"  video {c['id']}: {a:.1f}-{b:.1f}s ← «{Path(m.get('ruta', '?')).name}» "
                          f"del {c['desde']:.1f} al {c['hasta']:.1f}s" + (f" ({', '.join(extra)})" if extra else ""))
        for t in self.pistas["texto"]:
            lineas.append(f"  texto {t['id']}: «{t['texto']}» {t['en']:.1f}-{t['en'] + t['dur']:.1f}s {t['posicion']}"
                          + (" · DETRÁS de la persona" if t.get("detras") else "")
                          + (f" · tamaño {t['tamano']} · color {t['color']} · fuente {t['fuente']}" if detalle else ""))
        for m in self.pistas["musica"]:
            lineas.append(f"  música {m['id']}: «{Path(m['ruta']).name}» {m['en']:.1f}-{m['en'] + m['dur']:.1f}s "
                          f"vol {m['volumen']:g}" + (" (baja con voz)" if m.get("bajar_con_voz") else ""))
        for e in self.pistas["efectos"]:
            lineas.append(f"  efecto {e['id']}: {e['tipo']} {e['en']:.1f}-{e['en'] + e['dur']:.1f}s"
                          + (f" · intensidad {e.get('intensidad', 1):g}" if detalle else ""))
        for s in self.pistas["stickers"]:
            lineas.append(f"  sticker {s['id']}: «{Path(s['ruta']).name}» {s['en']:.1f}-{s['en'] + s['dur']:.1f}s")
        if self.pistas["subtitulos"]:
            lineas.append(f"  subtítulos: {len(self.pistas['subtitulos'])} frases")
        if len(lineas) == 1:
            lineas.append("  (vacío: todavía no hay clips)")
        return "\n".join(lineas)

    # ------------------------------------------------------------------ validación
    def _validar(self):
        total = self.duracion()
        clips = self.pistas["video"]
        for i, c in enumerate(clips):
            m = self.d["medios"].get(c["medio"])
            if not m:
                raise ErrorEdicion(f"el clip {c['id']} usa un medio que no existe")
            if not (0 <= c["desde"] < c["hasta"] <= m["dur"] + 0.05):
                raise ErrorEdicion(f"el clip {c['id']} va del {c['desde']:.2f} al {c['hasta']:.2f}s, pero el video "
                                   f"«{Path(m['ruta']).name}» dura {m['dur']:.2f}s")
            if self.largo_clip(c) < 0.1:
                raise ErrorEdicion(f"el clip {c['id']} quedaría demasiado corto")
            tr = c.get("transicion")
            if tr and i < len(clips) - 1:
                limite = min(self.largo_clip(c), self.largo_clip(clips[i + 1])) - 0.05
                if tr["dur"] > limite:
                    raise ErrorEdicion(f"la transición de {tr['dur']:g}s es más larga que los clips que une "
                                       f"(máximo {max(0.0, limite):.2f}s)")
        for pista in ("texto", "efectos", "stickers", "musica", "subtitulos"):
            for it in self.pistas[pista]:
                if it["dur"] <= 0.02:
                    raise ErrorEdicion(f"{pista} {it.get('id', '')} quedaría sin duración")
                if clips and it["en"] >= total - 0.02:
                    raise ErrorEdicion(f"{pista} {it.get('id', '')} empieza en {it['en']:.2f}s, pero el video "
                                       f"dura {total:.2f}s")

    def _tramo(self, en, dur, nombre="elemento"):
        """Normaliza (en, dur) dentro del video. dur None = hasta el final."""
        total = self.duracion()
        if total <= 0:
            raise ErrorEdicion("primero hay que poner al menos un video en la línea de tiempo")
        en = _num(en, "en", 0)
        if en >= total - 0.05:
            raise ErrorEdicion(f"el {nombre} empieza en {en:.2f}s, pero el video dura {total:.2f}s")
        dur = (total - en) if dur is None else _num(dur, "dur", 0.05)
        return en, min(dur, total - en)

    # ------------------------------------------------------------------ medios y clips
    def registrar_medio(self, ruta) -> str:
        ruta = str(Path(ruta).resolve())
        for mid, m in self.d["medios"].items():
            if m["ruta"] == ruta:
                return mid
        inf = info_medio(ruta)
        mid = _id("m")
        self.d["medios"][mid] = {"ruta": ruta, "dur": round(inf["dur"], 3), "w": inf["w"], "h": inf["h"],
                                 "fps": inf["fps"], "audio": inf["audio"]}
        return mid

    def agregar_clip(self, ruta, desde=0.0, hasta=None, posicion=None, velocidad=1.0, volumen=1.0) -> str:
        """Pone un tramo de un video en la pista de video. posicion = índice (None = al final)."""
        if Path(ruta).suffix.lower() not in EXT_VIDEO:
            raise ErrorEdicion(f"«{Path(ruta).name}» no es un video")

        def f():
            mid = self.registrar_medio(ruta)
            dur = self.d["medios"][mid]["dur"]
            a = _num(desde, "desde", 0, dur)
            b = dur if hasta is None else _num(hasta, "hasta", 0, dur + 0.05)
            if b - a < 0.1:
                raise ErrorEdicion(f"el tramo del {a:.2f} al {b:.2f}s es demasiado corto")
            c = {"id": _id("c"), "medio": mid, "desde": round(a, 3), "hasta": round(min(b, dur), 3),
                 "velocidad": _num(velocidad, "velocidad", 0.1, 8), "volumen": _num(volumen, "volumen", 0, 4)}
            clips = self.pistas["video"]
            i = len(clips) if posicion is None else int(max(0, min(len(clips), int(posicion))))
            clips.insert(i, c)
            return c["id"]
        return self._cambiar(f"agregar clip de «{Path(ruta).name}»", f)

    def _poner(self, ruta):
        """Un video entero al final de la pista, dentro de un cambio ya abierto (las escenas que dibuja Luna)."""
        mid = self.registrar_medio(ruta)
        c = {"id": _id("c"), "medio": mid, "desde": 0.0, "hasta": round(self.d["medios"][mid]["dur"], 3), "velocidad": 1.0, "volumen": 1.0}
        self.pistas["video"].append(c)
        return c["id"]

    def editar(self, id_, **campos):
        """Cambia campos de un elemento (ej. editar('t1', texto='HOLA', en=3))."""
        def f():
            pista, _i, it = self.buscar(id_)
            for k, v in campos.items():
                if k in ("id", "medio"):
                    raise ErrorEdicion(f"no se puede cambiar «{k}»")
                if k not in it and k not in ("transicion", "animacion", "x", "y", "volumen", "velocidad",
                                             "bajar_con_voz", "intensidad", "color", "fuente", "tamano", "estilo", "emocion"):
                    raise ErrorEdicion(f"el elemento {id_} ({pista}) no tiene el campo «{k}»")
                if k in ("en", "dur", "desde", "hasta", "volumen", "velocidad", "intensidad", "fade_in", "fade_out"):
                    v = _num(v, k, 0)
                it[k] = v
            if pista == "texto":
                self._validar_texto(it)
        return self._cambiar(f"editar {id_}", f)

    def quitar(self, id_):
        def f():
            pista, i, _it = self.buscar(id_)
            self.pistas[pista].pop(i)
            return pista
        return self._cambiar(f"quitar {id_}", f)

    def mover_clip(self, id_, posicion):
        def f():
            pista, i, it = self.buscar(id_)
            if pista != "video":
                raise ErrorEdicion(f"{id_} no es un clip de video (para mover textos/efectos cambia su «en»)")
            clips = self.pistas["video"]
            clips.pop(i)
            clips.insert(int(max(0, min(len(clips), int(posicion)))), it)
        return self._cambiar(f"mover clip {id_}", f)

    def dividir(self, t) -> tuple:
        """Parte el clip que está en el segundo t de la línea de tiempo en dos. -> (id_izq, id_der)"""
        def f():
            t_ = _num(t, "t", 0)
            for i, (c, a, b) in enumerate(self.posiciones()):
                if a + 0.05 < t_ < b - 0.05:
                    corte = c["desde"] + (t_ - a) * c.get("velocidad", 1.0)
                    der = dict(c, id=_id("c"), desde=round(corte, 3))
                    c["hasta"] = round(corte, 3)
                    der_tr = c.pop("transicion", None)
                    if der_tr:
                        der["transicion"] = der_tr
                    self.pistas["video"].insert(i + 1, der)
                    return c["id"], der["id"]
            raise ErrorEdicion(f"en el segundo {t_:.2f} no hay un clip que se pueda partir")
        return self._cambiar(f"dividir en {t}", f)

    def quitar_tramo(self, inicio, fin):
        """Borra [inicio, fin] de la línea de tiempo y corre lo que viene después (ripple), como un editor de verdad.
        Textos/efectos/stickers/subtítulos dentro del tramo se quitan; los de después se adelantan."""
        def f():
            a = _num(inicio, "inicio", 0)
            b = _num(fin, "fin", 0)
            total = self.duracion()
            b = min(b, total)
            if b - a < 0.05:
                raise ErrorEdicion(f"el tramo del {a:.2f} al {b:.2f}s no se puede quitar (¿está fuera del video, "
                                   f"que dura {total:.2f}s?)")
            if a <= 0.01 and b >= total - 0.01:
                raise ErrorEdicion("eso borraría el video entero")
            nuevos = []
            for c, s, e in self.posiciones():
                vel = c.get("velocidad", 1.0)
                if e <= a + 1e-6 or s >= b - 1e-6:           # no toca el tramo
                    nuevos.append(c)
                    continue
                tr = c.pop("transicion", None)
                zona_tr = e - (tr["dur"] if tr else 0.0)     # desde aquí el clip se mezcla con el siguiente
                if s < a - 0.05:                             # queda un pedazo antes (conserva el id)
                    nuevos.append(dict(c, hasta=round(c["desde"] + (a - s) * vel, 3)))
                if e > b + 0.05:                             # queda un pedazo después
                    despues = dict(c, id=_id("c") if s < a - 0.05 else c["id"],
                                   desde=round(c["desde"] + (b - s) * vel, 3))
                    if tr and b <= zona_tr:                  # el corte no tocó la transición: se queda
                        despues["transicion"] = tr
                    nuevos.append(despues)
            self.pistas["video"] = [n for n in nuevos if n["hasta"] - n["desde"] >= 0.1]
            # lo que viene después se corre lo que de verdad se acortó el video (si se perdió una
            # transición, el video se acorta un poco menos que b - a)
            corrido = total - self.duracion()
            for pista in ("texto", "efectos", "stickers", "subtitulos", "sfx", "graficos"):
                quedan = []
                for it in self.pistas[pista]:
                    i0, i1 = it["en"], it["en"] + it["dur"]
                    if i1 <= a:
                        quedan.append(it)
                    elif i0 >= b:
                        quedan.append(dict(it, en=round(i0 - corrido, 3)))
                    elif i0 < a and i1 > b:                  # lo abarca: se acorta
                        quedan.append(dict(it, dur=round(it["dur"] - corrido, 3)))
                    elif i0 < a:                             # termina dentro: se corta en a
                        quedan.append(dict(it, dur=round(a - i0, 3)))
                    elif i1 > b:                             # empieza dentro: arranca en a
                        quedan.append(dict(it, en=round(a, 3), dur=round(i1 - b, 3)))
                self.pistas[pista] = [q for q in quedan if q["dur"] > 0.05]
            nuevo_total = self.duracion()
            for m in self.pistas["musica"]:                  # la música sigue sonando corrida, sin cortes raros
                if m["en"] >= b:
                    m["en"] = round(m["en"] - corrido, 3)
                m["dur"] = round(min(m["dur"], nuevo_total - m["en"]), 3)
            self.pistas["musica"] = [m for m in self.pistas["musica"] if m["dur"] > 0.05]
        return self._cambiar(f"quitar del {inicio} al {fin}", f)

    def reemplazar_tramo(self, inicio, fin, tramos, volumen=0.3) -> list:
        """Cambia lo que se ve en [inicio, fin] de la línea de tiempo por otros tramos de video (ráfaga de cortes),
        SIN mover nada más: textos, efectos y música se quedan donde estaban. tramos = [(ruta, desde, hasta)] cuya
        duración sumada es fin - inicio. -> ids de los clips nuevos."""
        def f():
            a, b = _num(inicio, "inicio", 0), _num(fin, "fin", 0)
            total = self.duracion()
            if b > total + 1e-3 or b - a < 0.1:
                raise ErrorEdicion(f"el tramo {a:.2f}-{b:.2f}s no está dentro del video ({total:.2f}s)")
            antes, despues = [], []
            for c, s, e in self.posiciones():
                vel = c.get("velocidad", 1.0)
                if e <= a + 1e-6:
                    antes.append(c)
                    continue
                if s >= b - 1e-6:
                    despues.append(c)
                    continue
                tr = c.pop("transicion", None)
                # los restos de menos de 0,12 s se descartan (un clip de 0,05 s no se ve y no pasa la validación)
                if s < a - 0.12:
                    antes.append(dict(c, hasta=round(c["desde"] + (a - s) * vel, 3)))
                if e > b + 0.12:
                    d = dict(c, id=_id("c"), desde=round(c["desde"] + (b - s) * vel, 3))
                    if tr and e - b > tr.get("dur", 0) + 0.3:     # un resto corto no aguanta la transición
                        d["transicion"] = tr
                    despues.append(d)
            if antes and antes[-1].get("transicion"):        # el corte a la ráfaga es seco
                antes[-1] = {k: v for k, v in antes[-1].items() if k != "transicion"}
            nuevos = []
            for ruta, d0, d1 in tramos:
                mid = self.registrar_medio(ruta)
                dur_m = self.d["medios"][mid]["dur"]
                d0, d1 = max(0.0, float(d0)), min(dur_m, float(d1))
                if d1 - d0 < 0.03:
                    raise ErrorEdicion(f"el tramo {d0:.2f}-{d1:.2f}s de «{Path(ruta).name}» es demasiado corto")
                nuevos.append({"id": _id("c"), "medio": mid, "desde": round(d0, 3), "hasta": round(d1, 3),
                               "velocidad": 1.0, "volumen": volumen})
            self.pistas["video"] = [c for c in antes if self.largo_clip(c) >= 0.1] + nuevos + \
                [c for c in despues if self.largo_clip(c) >= 0.1]
            corrido = self.duracion() - total                # si se perdió alguna transición
            if abs(corrido) > 0.005:
                for pista in ("texto", "efectos", "stickers", "subtitulos", "musica", "sfx", "graficos"):
                    for it in self.pistas[pista]:
                        if it["en"] >= b - 1e-6:
                            it["en"] = round(it["en"] + corrido, 3)
            return [c["id"] for c in nuevos]
        return self._cambiar(f"ráfaga del {inicio} al {fin}", f)

    def recortar(self, inicio, fin):
        """Se queda SOLO con [inicio, fin] de la línea de tiempo."""
        total = self.duracion()
        a, b = _num(inicio, "inicio", 0), min(_num(fin, "fin", 0), total)
        if b - a < 0.1:
            raise ErrorEdicion(f"el tramo del {a:.2f} al {b:.2f}s es demasiado corto (el video dura {total:.2f}s)")
        if b < total - 0.05:
            self.quitar_tramo(b, total)
        if a > 0.05:
            self.quitar_tramo(0, a)
        return "recortar"

    def transicion(self, clip_id, tipo="fundido", dur=0.5):
        """Transición entre `clip_id` y el clip que le sigue. tipo 'ninguna' la quita."""
        def f():
            pista, i, c = self.buscar(clip_id)
            if pista != "video":
                raise ErrorEdicion(f"{clip_id} no es un clip de video")
            if i >= len(self.pistas["video"]) - 1:
                raise ErrorEdicion("ese es el último clip: no hay un clip después para hacer la transición")
            if tipo in ("ninguna", "corte", None):
                c.pop("transicion", None)
                return
            if tipo not in TRANSICIONES:
                raise ErrorEdicion(f"no conozco la transición «{tipo}»; hay: {', '.join(TRANSICIONES)}")
            c["transicion"] = {"tipo": tipo, "dur": _num(dur, "dur", 0.1, 3)}
        return self._cambiar(f"transición {tipo} después de {clip_id}", f)

    # ------------------------------------------------------------------ texto, música, efectos, stickers
    def _validar_texto(self, t):
        if not str(t.get("texto", "")).strip():
            raise ErrorEdicion("el texto está vacío")
        if t["posicion"] not in POSICIONES:
            raise ErrorEdicion(f"posición «{t['posicion']}» no existe; usa: {', '.join(POSICIONES)}")
        if t["tamano"] not in TAMANOS:
            raise ErrorEdicion(f"tamaño «{t['tamano']}» no existe; usa: {', '.join(TAMANOS)}")
        if t.get("animacion", "fundido") not in ANIMACIONES_TEXTO:
            raise ErrorEdicion(f"animación «{t['animacion']}» no existe; usa: {', '.join(ANIMACIONES_TEXTO)}")
        if t.get("emocion") is not None and t["emocion"] not in EMOCIONES:
            raise ErrorEdicion(f"emoción «{t['emocion']}» no existe; usa: {', '.join(EMOCIONES)}")
        if t.get("estilo", "normal") not in ESTILOS_TEXTO:
            raise ErrorEdicion(f"estilo «{t['estilo']}» no existe; usa: {', '.join(ESTILOS_TEXTO)}")

    def agregar_texto(self, texto, en=0.0, dur=2.5, posicion="centro", tamano="grande", color="blanco",
                      fuente="anton", animacion="fundido", estilo="normal", emocion=None, detras=False) -> str:
        def f():
            a, d = self._tramo(en, dur, "texto")
            t = {"id": _id("t"), "texto": str(texto).strip(), "en": round(a, 3), "dur": round(d, 3),
                 "posicion": posicion, "tamano": tamano, "color": color, "fuente": fuente,
                 "animacion": animacion if animacion in ANIMACIONES_TEXTO else "fundido",
                 "estilo": estilo if estilo in ESTILOS_TEXTO else "normal"}
            if detras:
                t["detras"] = True                          # entre el fondo y la persona (recorte por cuadro)
            if t["estilo"] == "neon" and t["animacion"] == "fundido":
                t["animacion"] = "neon"                     # el neón entra parpadeando, como uno de verdad
            if t["estilo"] == "clave":
                if t["animacion"] == "fundido":
                    t["animacion"] = "pop"
                if emocion in EMOCIONES:
                    t["emocion"] = emocion
            self._validar_texto(t)
            self.pistas["texto"].append(t)
            return t["id"]
        return self._cambiar(f"texto «{texto}»", f)

    def poner_musica(self, ruta, en=0.0, dur=None, desde=0.0, volumen=0.7, fade_in=0.5, fade_out=1.5,
                     bajar_con_voz=True, reemplazar=True) -> str:
        """Pone una canción/beat. reemplazar=True quita la música que hubiera antes."""
        if Path(ruta).suffix.lower() not in EXT_AUDIO + EXT_VIDEO:
            raise ErrorEdicion(f"«{Path(ruta).name}» no es un archivo de audio")

        def f():
            inf = info_medio(ruta)
            a, d = self._tramo(en, dur, "música")
            ini = _num(desde, "desde", 0)
            if ini >= inf["dur"] - 0.5:
                raise ErrorEdicion(f"la canción dura {inf['dur']:.1f}s: no puede empezar en el {ini:.1f}")
            d = min(d, inf["dur"] - ini)
            m = {"id": _id("a"), "ruta": str(Path(ruta).resolve()), "en": round(a, 3), "dur": round(d, 3),
                 "desde": round(ini, 3), "volumen": _num(volumen, "volumen", 0, 2),
                 "fade_in": _num(fade_in, "fade_in", 0, 10), "fade_out": _num(fade_out, "fade_out", 0, 10),
                 "bajar_con_voz": bool(bajar_con_voz)}
            if reemplazar:
                self.pistas["musica"] = []
            self.pistas["musica"].append(m)
            return m["id"]
        return self._cambiar(f"música «{Path(ruta).name}»", f)

    def agregar_efecto(self, tipo, en=0.0, dur=None, intensidad=1.0) -> str:
        from tools.editor_libre import FILTROS
        if tipo not in GOLPES and tipo not in FILTROS:
            raise ErrorEdicion(f"no conozco el efecto «{tipo}»; hay golpes: {', '.join(GOLPES)} y filtros: "
                               f"{', '.join(FILTROS)}")
        por_defecto = {"destello": 0.35, "sacudida": 0.5, "zoom_golpe": 0.45, "glitch": 0.4, "negro": 0.5,
                       "motion_blur": 0.4, "fundido_negro": 1.5}
        if dur is None:
            dur = por_defecto.get(tipo, 2.0 if tipo in GOLPES else None)

        def f():
            a, d = self._tramo(en, dur, "efecto")
            e = {"id": _id("e"), "tipo": tipo, "en": round(a, 3), "dur": round(d, 3),
                 "intensidad": _num(intensidad, "intensidad", 0.1, 3)}
            self.pistas["efectos"].append(e)
            return e["id"]
        return self._cambiar(f"efecto {tipo} en {en}", f)

    def agregar_efectos(self, lista, desc="efectos") -> list:
        """Varios efectos de una vez (un solo «deshacer»). lista = [{"tipo", "en", "dur", "intensidad"}]."""
        def f():
            ids = []
            for x in lista:
                if x["tipo"] not in GOLPES:
                    raise ErrorEdicion(f"no conozco el golpe «{x['tipo']}»")
                a, d = self._tramo(x["en"], x["dur"], "efecto")
                e = {"id": _id("e"), "tipo": x["tipo"], "en": round(a, 3), "dur": round(d, 3),
                     "intensidad": _num(x.get("intensidad", 1.0), "intensidad", 0.1, 3)}
                if x.get("grupo"):
                    e["grupo"] = x["grupo"]
                self.pistas["efectos"].append(e)
                ids.append(e["id"])
            return ids
        return self._cambiar(desc, f)

    def poner_sfx(self, eventos, reemplazar=True) -> int:
        """eventos [{"nombre", "en", "volumen"}]: efectos de sonido (whoosh, click…). reemplazar quita los de antes."""
        from tools import sfx as SFX

        def f():
            total = self.duracion()
            lista = [] if reemplazar else list(self.pistas.get("sfx") or [])
            for e in eventos:
                if e["nombre"] not in SFX.NOMBRES or not 0 <= float(e["en"]) < total:
                    continue
                lista.append({"id": _id("x"), "nombre": e["nombre"], "en": round(float(e["en"]), 3),
                              "dur": round(min(SFX.duracion(e["nombre"]), total - float(e["en"])), 3),
                              "volumen": round(float(e.get("volumen", 1.0)), 2), "por": e.get("por", "")})
            self.pistas["sfx"] = sorted(lista, key=lambda x: x["en"])
            return len(self.pistas["sfx"])
        return self._cambiar(f"{len(eventos)} efectos de sonido", f)

    def agregar_sticker(self, ruta, en=0.0, dur=2.0, x=0.8, y=0.2, escala=0.3) -> str:
        """x, y = centro del sticker en fracción del cuadro (0-1). escala = ancho relativo al video."""
        if Path(ruta).suffix.lower() not in EXT_IMAGEN:
            raise ErrorEdicion(f"«{Path(ruta).name}» no es una imagen o GIF")

        def f():
            info_medio(ruta)
            a, d = self._tramo(en, dur, "sticker")
            s = {"id": _id("s"), "ruta": str(Path(ruta).resolve()), "en": round(a, 3), "dur": round(d, 3),
                 "x": _num(x, "x", 0, 1), "y": _num(y, "y", 0, 1), "escala": _num(escala, "escala", 0.03, 1)}
            self.pistas["stickers"].append(s)
            return s["id"]
        return self._cambiar(f"sticker «{Path(ruta).name}»", f)

    def velocidad_tramo(self, inicio, fin, factor):
        """Cámara lenta (factor < 1) o rápida (> 1) SOLO en [inicio, fin] de la línea de tiempo.
        Parte los clips en esos bordes y cambia la velocidad del pedazo del medio; lo de después se corre."""
        a, b = _num(inicio, "inicio", 0), _num(fin, "fin", 0)
        f = _num(factor, "factor", 0.1, 8)
        total = self.duracion()
        b = min(b, total)
        if b - a < 0.1:
            raise ErrorEdicion(f"el tramo del {a:.2f} al {b:.2f}s es demasiado corto (el video dura {total:.2f}s)")

        def hacer():
            ids = []
            for corte in (a, b):
                for c, s, e in self.posiciones():
                    if s + 0.05 < corte < e - 0.05:
                        vel = c.get("velocidad", 1.0)
                        punto = round(c["desde"] + (corte - s) * vel, 3)
                        der = dict(c, id=_id("c"), desde=punto)
                        c["hasta"] = punto
                        tr = c.pop("transicion", None)
                        if tr:
                            der["transicion"] = tr
                        self.pistas["video"].insert(self.pistas["video"].index(c) + 1, der)
                        break
            for c, s, e in self.posiciones():
                if s >= a - 0.06 and e <= b + 0.06:
                    c["velocidad"] = round(c.get("velocidad", 1.0) * f, 4)
                    ids.append(c["id"])
            if not ids:
                raise ErrorEdicion(f"no encontré video entre el {a:.2f} y el {b:.2f}s")
            corrido = (b - a) / f - (b - a)          # cuánto se alarga (+) o acorta (-) el tramo
            for pista in ("texto", "efectos", "stickers", "subtitulos", "sfx", "graficos"):
                for it in self.pistas[pista]:
                    if it["en"] >= b - 0.01:
                        it["en"] = round(it["en"] + corrido, 3)
            nuevo_total = self.duracion()
            for m in self.pistas["musica"]:
                m["dur"] = round(min(m["dur"] if corrido <= 0 else m["dur"] + corrido, nuevo_total - m["en"]), 3)
            return ids
        return self._cambiar(f"velocidad x{f:g} del {a:g} al {b:g}", hacer)

    def poner_subtitulos(self, frases, estilo=None):
        """Reemplaza la pista de subtítulos. frases = [{"texto", "en", "dur"}] en segundos de la línea de tiempo."""
        def f():
            total = self.duracion()
            lista = []
            for fr in frases:
                en, dur = float(fr["en"]), float(fr["dur"])
                if en >= total - 0.05 or dur <= 0.05 or not str(fr["texto"]).strip():
                    continue
                lista.append({"id": _id("u"), "texto": str(fr["texto"]).strip(), "en": round(en, 3),
                              "dur": round(min(dur, total - en), 3)})
            if not lista:
                raise ErrorEdicion("no quedó ninguna frase dentro del video para subtitular")
            self.pistas["subtitulos"] = lista
            if estilo:
                est = dict(self.d.get("estilo_subtitulos") or {})
                if estilo.get("color") and not estilo.get("colores"):
                    est.pop("colores", None)                  # pidió un color: ya no alternan
                est.update({k: v for k, v in estilo.items() if v})
                if "animado" in estilo and not estilo["animado"]:
                    est.pop("animado", None)
                if est.get("posicion", "abajo") not in POSICIONES:
                    raise ErrorEdicion(f"posición «{est['posicion']}» no existe; usa: {', '.join(POSICIONES)}")
                if est.get("tamano", "mediano") not in TAMANOS:
                    raise ErrorEdicion(f"tamaño «{est['tamano']}» no existe; usa: {', '.join(TAMANOS)}")
                self.d["estilo_subtitulos"] = est
            return len(lista)
        return self._cambiar("subtítulos", f)

    def cambiar_formato(self, formato=None, relleno=None):
        def f():
            if formato is not None:
                if formato not in FORMATOS:
                    raise ErrorEdicion(f"formato «{formato}» no existe; usa: {', '.join(FORMATOS)}")
                self.d["formato"] = formato
            if relleno is not None:
                if relleno not in RELLENOS:
                    raise ErrorEdicion(f"relleno «{relleno}» no existe; usa: {', '.join(RELLENOS)}")
                self.d["relleno"] = relleno
        return self._cambiar(f"formato {formato or ''} {relleno or ''}".strip(), f)
