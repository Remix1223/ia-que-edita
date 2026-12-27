"""
MÚSICA DESDE UN LINK DE YOUTUBE: baja SOLO el audio de ESE video (nunca la playlist) a musica/.

    from tools import musica_youtube as MY
    url = MY.buscar_link("hazlo con esta https://www.youtube.com/watch?v=40tAl1zM5JM&list=RD…&start_radio=1")
    ruta = MY.bajar_audio(url)            # musica/<título> [40tAl1zM5JM].mp3   (si ya estaba, no se vuelve a bajar)
    ruta = MY.bajar_mejor_parte(url)      # un mix de 1 h: en musica/ queda solo su mejor trozo de 4 min
    MY.datos(url)                         # título, canal, duración y lo más repetido, SIN descargar nada

Usa el mismo yt-dlp que clipping/ (con sus intentos por cliente, Deno y cookies del navegador).
"""
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CARPETA = RAIZ / "musica"
ID = r"[A-Za-z0-9_-]{11}"
PATRONES = (rf"(?:youtube\.com|music\.youtube\.com)/watch\?(?:[^\s#]*&)?v=({ID})",
            rf"youtu\.be/({ID})", rf"youtube\.com/(?:shorts|embed|live)/({ID})")


def buscar_link(texto):
    """-> URL limpia de UN video (sin &list=, &start_radio=, &t=…) o None."""
    for p in PATRONES:
        m = re.search(p, texto or "")
        if m:
            return f"https://www.youtube.com/watch?v={m.group(1)}"
    return None


def _id(url):
    m = re.search(rf"v=({ID})", url)
    return m.group(1) if m else None


def ya_bajada(url, carpeta=None):
    carpeta = carpeta or CARPETA
    vid = _id(url)
    if not vid or not carpeta.is_dir():
        return None
    return next((p for e in ("mp3", "m4a") for p in carpeta.glob(f"*[[]{vid}[]].{e}")), None)


def bajar_audio(url, progreso=None, timeout=900, carpeta=None, mp3=True):
    """-> Path del mp3 en musica/ (o en `carpeta`; mp3=False deja el m4a original, sin
    esperar la conversión). Lanza RuntimeError con un mensaje claro si no se pudo."""
    url = buscar_link(url) or url
    carpeta = carpeta or CARPETA
    hecho = ya_bajada(url) or ya_bajada(url, carpeta)
    if hecho:
        return hecho
    from clipping import descargas as D
    carpeta.mkdir(parents=True, exist_ok=True)
    if progreso:
        progreso("Bajando el audio de YouTube…")
    convertir = ["-x", "--audio-format", "mp3" if mp3 else "m4a", "--audio-quality", "2"]
    errores = []
    for cliente, nav in D._intentos(url):
        args = [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist", "--no-color",
                "-f", "bestaudio[ext=m4a]/bestaudio/best", *convertir,
                "--remote-components", "ejs:github", "--restrict-filenames", "--no-overwrites",
                "-o", str(carpeta / "%(title).60s [%(id)s].%(ext)s")]
        if D.deno():
            args += ["--js-runtimes", f"deno:{D.deno()}"]
        if D.ffmpeg_bueno():
            args += ["--ffmpeg-location", D.ffmpeg_bueno()]
        if cliente:
            args += ["--extractor-args", "youtube:player_client=" + ",".join(cliente)]
        if nav:
            args += ["--cookies-from-browser", nav]
        try:
            r = subprocess.run(args + [url], capture_output=True, text=True, encoding="utf-8", errors="ignore",
                               timeout=timeout)
        except subprocess.TimeoutExpired:
            errores.append("la descarga tardó demasiado")
            continue
        hecho = ya_bajada(url, carpeta)
        if r.returncode == 0 and hecho:
            return hecho
        errores.append(D.limpiar_error(r.stderr or "yt-dlp falló"))
        if D._sin_red(errores[-1]):
            break
    raise RuntimeError("no pude bajar el audio de YouTube: " + D.mensaje_error(D._elegir_error(errores)))


# ----------------------------------------------------------------------------- datos sin descargar y mixes largos
LARGO_MIX = 600                         # de aquí para arriba es un mix: se usa solo su mejor trozo
MAX_MIX = 3900                          # hasta ~1 h
CARPETA_MIX = RAIZ / "edicion_cache" / "mixes"
_DATOS = {}


def datos(url, espera=12.0):
    """Los datos de un video SIN descargar nada: {"titulo", "canal", "artista", "dur", "heatmap"} o None."""
    vid = _id(buscar_link(url) or url)
    if vid in _DATOS:
        return _DATOS[vid]
    import threading
    out = {}

    def pedir():
        from clipping import descargas as D
        for cliente, nav in D._intentos("https://www.youtube.com/"):
            if nav:                                  # solo datos públicos: no hacen falta las cookies
                break
            try:
                with D._yt().YoutubeDL(dict(D._base(cliente, None), skip_download=True)) as y:
                    i = y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False, process=False)
            except Exception:  # noqa: BLE001
                continue
            if i and i.get("title"):
                out.update(titulo=i["title"], canal=i.get("channel") or i.get("uploader") or "", dur=i.get("duration"),
                           artista=i.get("artist") or ", ".join(i.get("artists") or []),
                           heatmap=i.get("heatmap") or [])
                if out["heatmap"]:
                    break
    h = threading.Thread(target=pedir, daemon=True)
    h.start()
    h.join(espera)
    if out:
        _DATOS[vid] = dict(out)
    return dict(out) or None


_COMPLETO = {}


def _se_oye(url, cabeceras=None):
    """¿YouTube deja leer ese audio? (a veces da la URL y luego responde 403). Pide un trocito, no la canción."""
    import requests
    try:
        with requests.get(url, headers={**(cabeceras or {}), "Range": "bytes=0-1023"}, stream=True, timeout=8) as r:
            return r.status_code in (200, 206)
    except requests.RequestException:
        return False


def completo(url, espera=30.0, de_nuevo=False):
    """Todo de UN video sin descargarlo: {"anio", "stream", "vence", "titulo", "canal", "dur", "heatmap"} o None.
    stream = la URL del audio para escucharlo en el programa (dura unas horas)."""
    import threading
    import time
    vid = _id(url) or (url if re.fullmatch(ID, str(url)) else None)
    hecho = _COMPLETO.get(vid)
    if hecho and hecho["vence"] > time.time() + 300 and not de_nuevo:
        return hecho
    out = {}

    def pedir():
        from clipping import descargas as D
        vias = sorted(D._intentos("https://www.youtube.com/"), key=lambda v: "visionos" not in (v[0] or ()))   # la que deja oír
        for cliente, nav in vias:
            if nav or out.get("tarde"):                  # solo datos públicos: no hacen falta las cookies
                break
            try:
                with D._yt().YoutubeDL(dict(D._base(cliente, None), skip_download=True, socket_timeout=10,
                                            format="bestaudio[ext=m4a][protocol=https]/bestaudio[protocol=https]/bestaudio/best")) as y:
                    i = y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
            except Exception as e:  # noqa: BLE001
                if D._sin_red(e):
                    break
                continue
            if i and i.get("url"):
                f = str(i.get("release_year") or i.get("release_date") or i.get("upload_date") or "")[:4]
                sube = str(i.get("upload_date") or "")[:4]
                anios = [int(x) for x in (f, sube) if x.isdigit()]
                v = re.search(r"[?&/]expire[=/](\d+)", i["url"])
                out.update(anio=min(anios) if anios else None, stream=i["url"], titulo=i.get("title") or "",
                           vence=int(v.group(1)) if v else time.time() + 3600, canal=i.get("channel") or i.get("uploader") or "",
                           artista=i.get("artist") or ", ".join(i.get("artists") or []), dur=i.get("duration"),
                           heatmap=i.get("heatmap") or [])
                if _se_oye(i["url"]):
                    break                                # si no se deja oír, se prueba con otro cliente de YouTube
                out["stream"] = None
    h = threading.Thread(target=pedir, daemon=True)
    h.start()
    h.join(espera)
    out["tarde"] = h.is_alive()
    if not out.get("titulo"):
        return None
    _COMPLETO[vid] = dict(out)
    _DATOS.setdefault(vid, {k: out[k] for k in ("titulo", "canal", "artista", "dur", "heatmap")})
    return _COMPLETO[vid]


def anio_de(vid):
    """De qué año es un video (página pública, ~1 s): el de publicación o, si lo dice, el del lanzamiento. O None."""
    import requests
    if (_COMPLETO.get(vid) or {}).get("anio"):
        return _COMPLETO[vid]["anio"]
    try:
        h = requests.get(f"https://www.youtube.com/watch?v={vid}", timeout=10,
                         headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}).text
    except requests.RequestException:
        h = ""
    anios = [int(x) for x in re.findall(r'"(?:publishDate|uploadDate)":"((?:19|20)\d\d)', h)[:2]
             + re.findall(r"Released on: ((?:19|20)\d\d)", h)[:1]]
    return min(anios) if anios else (completo(vid) or {}).get("anio")


def precargar(ids):
    """Deja listo el audio de estas canciones para que ▶️ suene al instante (una a una, sin bajar nada)."""
    import threading
    threading.Thread(target=lambda: [completo(v) for v in ids], daemon=True).start()


def canciones_de_listas(consulta, listas=3, por_lista=40):
    """Las canciones de las primeras listas públicas de YouTube que salen al buscar eso (solo títulos, nada se baja)
    -> [{"id", "titulo", "canal", "dur", "vistas", "url"}], intercaladas. RuntimeError si YouTube no responde."""
    from urllib.parse import quote_plus
    from clipping import descargas as D
    yt = D._yt()

    def plano(url, n):
        errores = []
        for cliente, nav in list(D._intentos("https://www.youtube.com/"))[:3]:
            try:
                with yt.YoutubeDL(dict(D._base(cliente, nav), skip_download=True, extract_flat="in_playlist", playlistend=n,
                                       noplaylist=False, socket_timeout=15)) as y:
                    return [e for e in y.extract_info(url, download=False).get("entries") or [] if e]
            except Exception as e:  # noqa: BLE001
                errores.append(e)
                if D._sin_red(e):
                    break
        raise RuntimeError("YouTube no respondió: " + D.mensaje_error(D._elegir_error(errores)))
    cols = []
    for pl in plano(f"https://www.youtube.com/results?search_query={quote_plus(consulta)}&sp=EgIQAw%3D%3D", listas):
        try:
            cols.append(plano(pl["url"], por_lista))
        except (RuntimeError, KeyError):
            continue
    out, vistos = [], set()
    for k in range(por_lista):
        for col in cols:
            e = col[k] if k < len(col) else None
            if e and e.get("id") and e["id"] not in vistos:
                vistos.add(e["id"])
                out.append({"id": e["id"], "titulo": e.get("title") or "", "dur": e.get("duration"), "vistas": e.get("view_count"),
                            "canal": e.get("channel") or e.get("uploader") or "", "url": f"https://www.youtube.com/watch?v={e['id']}"})
    return out


def quien_es(url):
    """Título y canal de un video, al instante (oEmbed público de YouTube) -> {"titulo", "artista"} o {}."""
    import requests
    try:
        r = requests.get("https://www.youtube.com/oembed", params={"url": buscar_link(url) or url, "format": "json"}, timeout=8)
        d = r.json() if r.ok else {}
    except (requests.RequestException, ValueError):
        return {}
    return {"titulo": d["title"], "artista": re.sub(r" - Topic$|VEVO$", "", d.get("author_name") or "")} if d.get("title") else {}


def mejor_segundo(url, dur=None):
    """Dónde empieza lo bueno, sin bajar la canción -> (segundo, "lo más repetido" | "hacia el estribillo")."""
    d = datos(url) or {}
    dur = float(d.get("dur") or dur or 0)
    # el arranque siempre sale «repetido» (todos empiezan ahí): no cuenta
    puntos = [h for h in d.get("heatmap") or [] if dur * 0.1 < h["start_time"] < dur * 0.9]
    if puntos:
        return max(0, int(max(puntos, key=lambda h: h["value"])["start_time"]) - 2), "lo más repetido"
    return int(dur * 0.3), "hacia el estribillo"


def _mejor_ventana(ruta, largo, heatmap=()):
    """Segundo donde empieza el trozo con más fuerza de un mix (volumen por segundo y, si hay, lo más repetido)."""
    import imageio_ffmpeg
    import numpy as np
    sr = 8000
    p = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(ruta), "-vn", "-ac", "1", "-ar",
                          str(sr), "-f", "s16le", "-"], stdout=subprocess.PIPE)
    vol = []
    while True:                                      # de segundo en segundo: 1 h no llena la memoria
        b = p.stdout.read(sr * 2)
        if len(b) < sr * 2:
            break
        x = np.frombuffer(b, np.int16).astype(np.float32) / 32768
        vol.append(10 * np.log10(float((x ** 2).mean()) + 1e-9))
    p.wait()
    v = np.maximum(np.asarray(vol), -40.0)
    if len(v) <= largo:
        return 0
    z = (v - v.mean()) / (v.std() + 1e-6)
    if heatmap:
        h = np.interp(np.arange(len(v)), [x["start_time"] for x in heatmap], [x["value"] for x in heatmap])
        z = z + 1.5 * (h - h.mean()) / (h.std() + 1e-6)
    cs = np.concatenate([[0.0], np.cumsum(z)])
    nota = (cs[largo:] - cs[:-largo]) / largo
    borde = min(int(len(v) * 0.05), max(0, (len(nota) - 1) // 2))         # ni la intro ni la despedida del mix
    return borde + int(np.argmax(nota[borde:len(nota) - borde]))


def bajar_mejor_parte(url, progreso=None, dur=None, largo=240):
    """Como bajar_audio, pero de un mix largo deja en musica/ solo su mejor trozo:
    «<título> (desde 12m30s) [id].mp3». El mix entero no se guarda."""
    url = buscar_link(url) or url
    hecho = ya_bajada(url)
    if hecho:
        return hecho
    d = datos(url) if not dur or dur > LARGO_MIX else {}
    dur = float((d or {}).get("dur") or dur or 0)
    if dur > MAX_MIX:
        raise RuntimeError(f"ese video dura {dur / 3600:.1f} h; uso mixes de hasta 1 hora")
    if dur <= LARGO_MIX:
        return bajar_audio(url, progreso)
    if progreso:
        progreso(f"Es un mix de {dur / 60:.0f} min: lo bajo y busco su mejor tramo…")
    entera = bajar_audio(url, progreso, carpeta=CARPETA_MIX, mp3=False)
    try:
        import imageio_ffmpeg
        ini = _mejor_ventana(entera, largo, (d or {}).get("heatmap") or ())
        nombre = re.sub(r"\s*\[[^\]]*\]$", "", entera.stem)
        CARPETA.mkdir(parents=True, exist_ok=True)
        destino = CARPETA / f"{nombre} (desde {ini // 60}m{ini % 60:02d}s) [{_id(url)}].mp3"
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-ss", str(ini), "-t", str(largo), "-i",
                        str(entera), "-vn", "-q:a", "2", str(destino)], check=True, capture_output=True, timeout=300)
    except subprocess.SubprocessError as e:
        raise RuntimeError(f"no pude recortar el mix ({e.__class__.__name__})") from e
    finally:
        entera.unlink(missing_ok=True)
    return destino


# ----------------------------------------------------------------------------- buscar por nombre (sin link)
import difflib  # noqa: E402
import unicodedata  # noqa: E402

# versiones que NO se usan salvo que el usuario las pida (se mira el título)
MALAS = ("cover", "live", "en vivo", "en directo", "concierto", "karaoke", "remix", "slowed", "sped up", "speed up",
         "nightcore", "hour", "hours", "hora", "horas", "loop", "8d", "bass boosted", "reverb", "tutorial",
         "reaction", "reaccion", "instrumental", "acapella", "a cappella", "piano version", "guitar", "mashup",
         "extended", "edit audio", "tiktok version", "letra y traduccion")
# si se pide un mix, un remix, un funk, un slowed… esas mismas palabras dejan de ser un defecto
VARIANTE = re.compile(r"\b(mix|megamix|remix|funk|montagem|slowed|sped up|speed up|mashup|enganchad[oa]s?|nightcore|"
                      r"reverb)\b")
DE_VARIANTE = {"remix", "slowed", "sped up", "speed up", "nightcore", "reverb", "mashup", "extended", "bass boosted",
               "edit audio", "tiktok version", "hour", "hours", "hora", "horas"}
VACIAS = {"de", "la", "el", "los", "las", "y", "the", "a", "of", "by", "con", "official", "audio", "song", "cancion"}


def _n(t):
    t = "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", t)


def _tokens(t):
    return [w for w in _n(t).split() if w not in VACIAS and len(w) > 1]


def buscar(consulta, n=5):
    """Busca en YouTube SIN descargar. -> [{"id", "titulo", "canal", "dur", "url"}]. RuntimeError si YouTube falla."""
    from clipping import descargas as D
    yt = D._yt()
    errores = []
    for cliente, nav in D._intentos("https://www.youtube.com/"):
        try:
            o = D._base(cliente, nav)
            o.update(skip_download=True, extract_flat="in_playlist")
            with yt.YoutubeDL(o) as y:
                r = y.extract_info(f"ytsearch{n}:{consulta}", download=False)
            out = []
            for e in r.get("entries") or []:
                if e and e.get("id"):
                    out.append({"id": e["id"], "titulo": e.get("title") or "", "dur": e.get("duration"),
                                "canal": e.get("channel") or e.get("uploader") or "",
                                "url": f"https://www.youtube.com/watch?v={e['id']}"})
            return out
        except Exception as e:  # noqa: BLE001
            errores.append(e)
            if D._sin_red(e):
                break
    raise RuntimeError("YouTube no respondió a la búsqueda: " + D.mensaje_error(D._elegir_error(errores)))


def _cubre(pedido, texto):
    """Qué fracción de las palabras pedidas aparece en el texto (tolera faltas: «spandou» ~ «spandau»)."""
    ps, ws = _tokens(pedido), _n(texto).split()
    if not ps:
        return 0.0
    ok = 0
    for p in ps:
        if p in ws or any(difflib.SequenceMatcher(None, p, w).ratio() >= 0.8 for w in ws if abs(len(w) - len(p)) <= 2):
            ok += 1
    return ok / len(ps)


def es_variante(texto):
    """¿Se pide un mix / remix / funk / slowed / sped up… (y no la grabación original)?"""
    return bool(VARIANTE.search(_n(texto)))


def puntuar(r, pedido, variante=None):
    """-> (puntaje, motivo_descarte o None, cobertura). variante=True acepta remixes, slowed y mixes de hasta ~1 h."""
    t, c = _n(r["titulo"]), _n(r["canal"])
    pide = _n(pedido)
    variante = es_variante(pedido) if variante is None else variante
    for m in MALAS:
        if variante and m in DE_VARIANTE:
            continue
        if re.search(rf"\b{m}\b", t) and not re.search(rf"\b{m}\b", pide):
            return -99, m, 0.0
    d = r.get("dur")
    largas = re.search(r"\b(hora|hour|extended|loop)\b", pide)
    maximo = MAX_MIX if variante else LARGO_MIX
    if d and (d > maximo or d < 60) and not largas:
        return -99, "dura " + (f"{d // 60:.0f} min" if d > maximo else f"{d:.0f} s"), 0.0
    cob = _cubre(pedido, r["titulo"] + " " + r["canal"])
    p = 10 * cob
    if "official audio" in t or "audio oficial" in t:
        p += 3
    elif re.search(r"official (music )?video|video oficial", t):
        p += 2
    if c.endswith(" topic") or "official" in c or "vevo" in c:
        p += 3
    if _cubre(pedido, r["canal"]) > 0:                  # canal del artista
        p += 2
    if "lyrics" in t or "letra" in t:
        p -= 1
    if d and d > LARGO_MIX and not re.search(r"\b(mega)?mix\b", pide):
        p -= 4                                          # la misma canción repetida 1 hora: mejor la normal
    return p, None, cob


def elegir(resultados, pedido):
    """-> {"elegida": r o None, "segura": bool, "opciones": [r...] (2-3 para preguntar), "descartadas": [...]}"""
    puntos = []
    descartadas = []
    for i, r in enumerate(resultados):
        p, malo, cob = puntuar(r, pedido)
        if malo:
            descartadas.append((r["titulo"], malo))
        else:
            puntos.append((p - 0.3 * i, cob, r))          # a igualdad, el que YouTube puso primero
    puntos.sort(key=lambda x: -x[0])
    if not puntos:
        return {"elegida": None, "segura": False, "opciones": [], "descartadas": descartadas}
    mejor_p, cob, mejor = puntos[0]
    segura = cob >= 0.999
    return {"elegida": mejor, "segura": segura, "opciones": [r for _p, _c, r in puntos[:3]],
            "descartadas": descartadas}


def mmss(s):
    s = int(s or 0)
    return f"{s // 60}:{s % 60:02d}"
