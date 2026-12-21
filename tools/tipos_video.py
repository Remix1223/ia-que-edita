"""
Tipos de video y la RECETA de edición de cada uno.

Luna ya sabía: gameplay, anime, película, charla, meme, deporte. Aquí se agregan:
  podcast · tutorial · vlog · receta · producto · viaje · concierto · evento · educativo

    from tools import tipos_video as TV
    tipo = TV.clasificar(palabras, n_personas=2, pantalla=False, tipo_ia="charla")   # -> "podcast"
    lista = TV.disenos_de("receta")                     # los diseños que mejor le van
    TV.poner_textos("in.mp4", "out.mp4", [(2.0, 6.0, "PASO 1 · Mezcla")])

Cada diseño puede traer, además de las opciones normales del editor:
  reencuadre="persona"|"accion"   vertical que sigue a la persona / a lo que se mueve (tools/reencuadre.py)
  limpiar=True                    quita muletillas («eh», «este», repeticiones) y deja el audio parejo y sin ruido
  pasos=True                      pasos numerados en pantalla (recetas, tutoriales)
  audio_original=True             sin música encima (conciertos: el sonido ES el video)
"""
import re
import subprocess
from pathlib import Path

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

TIPOS_NUEVOS = ("podcast", "tutorial", "vlog", "receta", "producto", "viaje", "concierto", "evento", "educativo")
NOMBRES = {"podcast": "podcast / entrevista", "tutorial": "tutorial", "vlog": "vlog", "receta": "receta",
           "producto": "producto / anuncio", "viaje": "viaje", "concierto": "concierto / en vivo",
           "evento": "evento (boda, cumpleaños, fiesta)", "educativo": "video educativo",
           "charla": "persona hablando", "gameplay": "gameplay", "anime": "anime", "pelicula": "película",
           "meme": "meme", "deporte": "deporte", "otro": "video"}

# palabras que se dicen en cada tipo (sin tildes)
PISTAS = {
    "receta": ("ingrediente", "ingredientes", "taza", "tazas", "cucharada", "cucharadita", "horno", "hornear",
               "mezcla", "mezclar", "batir", "harina", "azucar", "mantequilla", "huevo", "huevos", "receta",
               "gramos", "minutos", "cocinar", "sarten", "hervir", "sal", "pimienta", "masa", "galletas"),
    "tutorial": ("click", "clic", "pantalla", "configuracion", "instalar", "descargar", "boton", "menu",
                 "seleccionar", "selecciona", "abrir", "abre", "carpeta", "archivo", "tutorial", "paso",
                 "ajustes", "opcion", "programa", "aplicacion", "app", "atajo", "teclado"),
    "producto": ("precio", "compra", "comprar", "oferta", "descuento", "envio", "link", "tienda", "producto",
                 "calidad", "garantia", "pedido", "disponible", "cupon", "pesos", "dolares", "promocion", "marca"),
    "viaje": ("viaje", "viajar", "playa", "hotel", "vuelo", "aeropuerto", "ciudad", "pais", "turismo",
              "montana", "isla", "maleta", "visitar", "conocer", "tour", "lugar"),
    "educativo": ("aprender", "sabias", "ciencia", "historia", "explicar", "explico", "significa", "teoria",
                  "estudio", "datos", "dato", "universo", "cerebro", "porque", "razon", "efecto", "fenomeno",
                  "psicologia", "economia"),
    "vlog": ("hoy", "chicos", "vamos", "dia", "rutina", "acompananme", "vlog", "manana", "llegamos", "casa"),
    "evento": ("boda", "novia", "novio", "cumpleanos", "quince", "fiesta", "graduacion", "aniversario",
               "felicidades", "brindis", "pastel"),
    "concierto": ("concierto", "escenario", "publico", "cantante", "banda", "show", "vivo", "gira"),
    "podcast": ("podcast", "invitado", "episodio", "entrevista", "bienvenidos", "conversacion"),
}


def _n(t):
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFD", str(t).lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9ñ ]", " ", t)


def puntos(palabras):
    """Cuántas pistas de cada tipo aparecen en lo que se dice. -> {tipo: puntos}"""
    texto = " " + " ".join(_n(p.get("w", "")) for p in (palabras or [])) + " "
    res = {}
    for tipo, claves in PISTAS.items():
        res[tipo] = sum(texto.count(f" {k} ") for k in claves)
    return res


def es_pantalla(ruta, muestras=6):
    """¿Es una grabación de pantalla (tutorial de PC/celular)? Mucho color plano, bordes rectos y poco movimiento."""
    try:
        import cv2
        import numpy as np
        p = subprocess.run([FFMPEG, "-v", "error", "-i", str(ruta), "-vf", "fps=1/2,scale=320:-2", "-frames:v",
                            str(muestras), "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, timeout=120)
        datos = p.stdout
        if not datos:
            return False
        r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(ruta)], capture_output=True, timeout=30).stderr.decode(errors="ignore")
        m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", r)
        w0, h0 = (int(m[1]), int(m[2])) if m else (16, 9)
        h = max(2, int(round(320 * h0 / w0 / 2)) * 2)
        n = len(datos) // (320 * h)
        votos = 0
        for i in range(n):
            g = np.frombuffer(datos[i * 320 * h:(i + 1) * 320 * h], np.uint8).reshape(h, 320)
            plano = float((np.abs(np.diff(g.astype(np.int16), axis=1)) < 4).mean())       # zonas de un solo color
            bordes = cv2.Canny(g, 60, 160)
            lineas = cv2.HoughLinesP(bordes, 1, np.pi / 2, 60, minLineLength=60, maxLineGap=2)
            rectas = 0 if lineas is None else len(lineas)
            if plano >= 0.92 or (plano >= 0.86 and rectas >= 5):
                votos += 1
        return n > 0 and votos >= max(2, n * 0.6)
    except Exception:  # noqa: BLE001
        return False


def clasificar(palabras=None, n_personas=0, pantalla=False, hay_voz=None, tipo_ia=None, duracion=0.0):
    """
    El tipo más probable. Respeta lo que ya vio la IA si es de los tipos «fuertes» (gameplay, anime, película,
    deporte, meme) y si la IA ya dijo uno de los nuevos. Si dijo «charla» u «otro», afina con lo que se dice.
    """
    if tipo_ia in TIPOS_NUEVOS or tipo_ia in ("gameplay", "anime", "pelicula", "deporte", "meme"):
        return tipo_ia
    pt = puntos(palabras)
    hablado = (bool(palabras) and len(palabras) >= 20) or bool(hay_voz)
    if pantalla and (pt["tutorial"] >= 1 or hablado):
        return "tutorial"
    if pt["receta"] >= 4:
        return "receta"
    if n_personas >= 2 and hablado:
        return "podcast"
    mejor = max(pt, key=pt.get) if pt else None
    if mejor and pt[mejor] >= 3 and mejor not in ("vlog", "podcast"):
        return mejor
    if pt.get("podcast", 0) >= 2:
        return "podcast"
    if hablado and pt.get("vlog", 0) >= 3:
        return "vlog"
    if pantalla:
        return "tutorial"
    if tipo_ia == "charla" or hablado:
        return "charla"
    return tipo_ia or "otro"


# ----------------------------------------------------------------------------
# Recetas: los diseños de cada tipo
# ----------------------------------------------------------------------------

def _d(id_, nombre, emoji, texto, genero="dj", **op):
    op.setdefault("stickers", False)
    return dict(id=id_, nombre=nombre, emoji=emoji, texto=texto, genero=genero, opciones=op)


RECETAS = {
    "podcast": [
        _d("podcast", "Podcast pro", "🎙️",
           "Vertical que cambia a la persona que está hablando (como los clips de podcast), subtítulos palabra por "
           "palabra en el centro, quito los «eh» y los silencios y dejo el audio parejo. Sin música encima.",
           genero="ninguna", estilo_subs="color", posicion_subs="centro", zoom="suave", transiciones="ninguna",
           ritmo="normal", emojis=False, memes="ninguna", reencuadre="persona", limpiar=True),
        _d("podcast_memes", "Podcast con memes", "😂",
           "Igual que el pro, pero con memes de reacción y emojis en los momentos graciosos.",
           genero="ninguna", estilo_subs="color", posicion_subs="centro", zoom="fuerte", transiciones="ninguna",
           ritmo="normal", emojis=True, memes="media", stickers=True, reencuadre="persona", limpiar=True),
    ],
    "tutorial": [
        _d("tutorial", "Tutorial claro", "🧑‍🏫",
           "Sigo lo que se mueve en la pantalla (el ratón, la mano), pasos numerados arriba, subtítulos limpios, "
           "quito los «eh» y los silencios. Música suave bajita.",
           genero="lofi", estilo_subs="clasico", zoom="suave", transiciones="ninguna", ritmo="normal",
           emojis=False, memes="ninguna", reencuadre="accion", limpiar=True, pasos=True),
    ],
    "vlog": [
        _d("vlog", "Vlog dinámico", "📹",
           "Cortes rápidos sin silencios, la cámara sigue a la persona, subtítulos de colores, colores cálidos, "
           "memes de reacción y música que le pega.",
           estilo_subs="color", zoom="fuerte", transiciones="flash", ritmo="rapido", filtro="calido",
           emojis=True, stickers=True, reencuadre="persona", limpiar=True),
    ],
    "receta": [
        _d("receta", "Receta paso a paso", "👩‍🍳",
           "Pasos numerados en pantalla («PASO 1 · …»), colores cálidos que dan hambre, subtítulos grandes, "
           "ritmo ágil y memes de reacción en lo rico.",
           estilo_subs="ancho", zoom="suave", transiciones="flash", ritmo="normal", filtro="calido",
           emojis=True, stickers=True, reencuadre="accion", limpiar=True, pasos=True),
    ],
    "producto": [
        _d("producto", "Anuncio que vende", "🛍️",
           "Gancho fuerte al inicio, zooms en el producto, subtítulos de colores, colores vivos, la cámara sigue a "
           "la persona y cierre con llamada a la acción.",
           estilo_subs="color", zoom="fuerte", transiciones="flash", ritmo="rapido", filtro="vivo",
           emojis=True, reencuadre="persona", limpiar=True, cta=True),
    ],
    "viaje": [
        _d("viaje", "Viaje cinemático", "✈️",
           "Look de cine, cortes al ritmo de la música, títulos de los lugares y transiciones suaves.",
           estilo_subs="variado", zoom="suave", transiciones="flash", ritmo="normal", filtro="cine",
           emojis=False, reencuadre="accion", pasos=True),
    ],
    "concierto": [
        _d("concierto", "En vivo", "🎤",
           "El sonido del concierto tal cual (sin música encima), look de cine, la cámara sigue al artista y solo "
           "la mejor parte.",
           genero="ninguna", subtitulos=False, zoom="suave", transiciones="ninguna", ritmo="ninguno",
           filtro="cine", emojis=False, sonidos=False, reencuadre="persona", audio_original=True),
    ],
    "evento": [
        _d("evento", "Recuerdo emotivo", "💐",
           "Colores cálidos, ritmo pausado, transiciones suaves y música emotiva. Para bodas, cumpleaños y fiestas.",
           estilo_subs="variado", zoom="suave", transiciones="ninguna", ritmo="ninguno", filtro="calido",
           emojis=False, sonidos=False, subtitulos=False, reencuadre="persona"),
    ],
    "educativo": [
        _d("educativo", "Explicativo", "🧠",
           "Subtítulos con brillo, ilustraciones de lo que se explica, zoom suave, quito los «eh» y los silencios, "
           "y la cámara sigue a la persona.",
           estilo_subs="neon", zoom="suave", transiciones="ninguna", ritmo="normal", filtro="vivo",
           broll=True, emojis=True, reencuadre="persona", limpiar=True),
    ],
}

# además de su receta, qué diseños de siempre tienen sentido en cada tipo (ids de asistente_edicion.disenos)
EXTRA = {"podcast": ("hype", "frases"), "tutorial": ("cine",), "vlog": ("hype", "meme", "cine"),
         "receta": ("hype", "cine"), "producto": ("hype", "cine"), "viaje": ("mezcla", "amv", "limpio"),
         "concierto": ("mezcla", "limpio"), "evento": ("mezcla", "limpio"), "educativo": ("hype", "cine")}


def disenos_de(tipo):
    return [dict(d, opciones=dict(d["opciones"])) for d in RECETAS.get(tipo, [])]


# ----------------------------------------------------------------------------
# Textos fijos en pantalla (pasos, lugares, llamada a la acción)
# ----------------------------------------------------------------------------

def poner_textos(src, dst, textos, posicion=0.16, tam="mediano", color="blanco"):
    """textos = [(inicio, fin, "texto")]. Todo en una sola pasada de ffmpeg. -> dst"""
    from tools import editor_libre as EL
    import tempfile
    textos = [t for t in textos if t[2].strip() and t[1] > t[0]]
    if not textos:
        return src
    d = EL.info(src)
    pngs, entradas = [], []
    tmp = Path(tempfile.mkdtemp(prefix="luna_textos_"))
    for k, (a, b, tx) in enumerate(textos):
        img = EL._texto_png(tx, d["w"], tam, color)
        p = tmp / f"t{k}.png"
        img.save(p)
        pngs.append((a, b, p))
        entradas += ["-loop", "1", "-t", f"{b + 0.3:.2f}", "-i", str(p)]     # la imagen dura lo que el texto
    cadena, ult = [], "[0:v]"
    for k, (a, b, _p) in enumerate(pngs):
        sal = f"[v{k}]"
        y = f"H*{posicion:.3f}" if isinstance(posicion, float) else "H-h-H*0.12"
        cadena.append(f"[{k + 1}:v]format=rgba,fade=t=in:st={a:.2f}:d=0.25:alpha=1,"
                      f"fade=t=out:st={max(a, b - 0.25):.2f}:d=0.25:alpha=1[p{k}];"
                      f"{ult}[p{k}]overlay=(W-w)/2:{y}:enable='between(t,{a:.2f},{b:.2f})'{sal}")
        ult = sal
    r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src)] + entradas +
                       ["-filter_complex", ";".join(cadena), "-map", ult, "-map", "0:a?", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "copy",
                        "-t", f"{d['dur']:.3f}", str(dst)],
                       capture_output=True, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="ignore")[-300:])
    return str(dst)


def planear_pasos(palabras, dur, llm_json=None, momentos=None, tipo="receta", max_n=6):
    """
    Pasos numerados: [(inicio, fin, "PASO 1 · MEZCLA LA MANTEQUILLA")]. Con IA lee lo que se dice;
    sin IA usa los momentos que vio Gemini; si no hay nada, ninguno.
    """
    pasos = []
    if llm_json is not None and palabras and len(palabras) >= 15:
        lineas, frase, t0 = [], [], None
        for p in palabras:
            t0 = p["t0"] if t0 is None else t0
            frase.append(p["w"])
            if len(frase) >= 12 or str(p["w"])[-1:] in ".?!":
                lineas.append(f"[{t0:.1f}s] " + " ".join(frase))
                frase, t0 = [], None
        if frase:
            lineas.append(f"[{t0:.1f}s] " + " ".join(frase))
        que = {"receta": "los pasos de la receta", "tutorial": "los pasos del tutorial",
               "viaje": "los LUGARES que se visitan (nombre del lugar)"}.get(tipo, "los pasos")
        sistema = (f"Te paso lo que se dice en un video con el segundo de cada frase. Saca {que}, en orden, "
                   f"máximo {max_n}. Devuelve SOLO JSON: "
                   '{"pasos":[{"t":segundo en que empieza,"texto":"máximo 4 palabras, en español"}]}')
        try:
            r = llm_json(sistema, "\n".join(lineas)[:5000], 600)
            for e in (r or {}).get("pasos", []) if isinstance(r, dict) else []:
                t, tx = float(e["t"]), str(e["texto"]).strip()
                if tx and 0 <= t < dur - 1:
                    pasos.append((t, tx))
        except Exception:  # noqa: BLE001
            pasos = []
    if not pasos and momentos:
        for m in momentos:
            try:
                t, tx = float(m["inicio"]), str(m.get("que_pasa") or "").strip()
            except (KeyError, TypeError, ValueError):
                continue
            if tx and m.get("tipo") != "aburrido" and 0 <= t < dur - 1:
                pasos.append((t, " ".join(tx.split()[:4])))
        pasos.sort()
    pasos = pasos[:max_n]
    out = []
    for k, (t, tx) in enumerate(pasos):
        fin = min(dur, t + 3.2, pasos[k + 1][0] - 0.1 if k + 1 < len(pasos) else dur)
        etiqueta = tx.upper() if tipo == "viaje" else f"PASO {k + 1} · {tx.upper()}"
        if fin - t >= 1.0:
            out.append((t, fin, etiqueta))
    return out
