"""
EDITOR POR PALABRAS: le dices a Luna lo que quieres cambiar y lo hace sobre tu video, paso a paso, con deshacer.

    «quita los primeros 5 segundos»            «deja solo del 0:10 al 0:40»        «quita del 1:00 al 1:15»
    «más rápido» / «x2» / «cámara lenta del 5 al 8»                                «al revés»
    «en blanco y negro» / «sepia» / «más brillo» / «más saturado» / «look de cine» / «vintage»
    «ponle el texto "EL CAMPEÓN" al final arriba»                                  «ponle subtítulos»
    «ponle música Hora Cero de Myke Towers» / «baja la música» / «sin sonido» / «sube el volumen»
    «hazlo vertical para TikTok» / «horizontal» / «cuadrado»                      «gíralo» / «modo espejo»
    «zoom del 3 al 6» / «congela en el segundo 12» / «fundido al empezar y al final»
    «estabilízalo» / «limpia el audio» / «quita los silencios» / «comprímelo» / «hazme un GIF del 2 al 5»
    «sácale el audio en mp3» / «captura del segundo 8» / «únelo con este otro video» / «ponle mi logo»
    «pon esta imagen en el segundo 20 con una transición» (pantalla completa / encima / en la esquina / pausando)
    «mete este video en el 0:30» / «ponle un destello en el 8» / «una sacudida en el 12» / «glitch en el 5»
    «deshacer» / «rehacer» / «vuelve al original»

Con IA (Groq/Gemini) entiende cualquier forma de decirlo; sin IA entiende las frases típicas de arriba.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

TRABAJO = Path(tempfile.gettempdir()) / "luna_asistente" / "libre"
CARPETA_FUENTES = Path(__file__).resolve().parent / "fuentes"


def _n(x) -> str:
    x = unicodedata.normalize("NFD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9:.,\"' ]", " ", x)).strip()


# ----------------------------------------------------------------------------
# utilidades
# ----------------------------------------------------------------------------

def info(ruta) -> dict:
    """{dur, w, h, fps, audio}"""
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(ruta)], capture_output=True, text=True,
                       encoding="utf-8", errors="ignore")
    t = r.stderr
    d = {"dur": 0.0, "w": 0, "h": 0, "fps": 30.0, "audio": " Audio:" in t}
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", t)
    if m:
        d["dur"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", t)
    if m:
        d["w"], d["h"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"([\d.]+) fps", t)
    if m:
        try:
            d["fps"] = min(60.0, max(10.0, float(m.group(1))))
        except ValueError:
            pass
    rot = re.search(r"rotate\s*:\s*(-?\d+)|rotation of (-?[\d.]+)", t)
    if rot and abs(int(float(rot.group(1) or rot.group(2)))) in (90, 270):
        d["w"], d["h"] = d["h"], d["w"]
    return d


def _correr(args, timeout=1800):
    r = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y"] + [str(a) for a in args],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: " + (r.stderr.strip().splitlines() or ["error"])[-1][:200])


EXT_IMG = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
EXT_VID = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")
VIDEO_OUT = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
AUDIO_OUT = ["-c:a", "aac", "-b:a", "192k"]


def _audio_o_silencio(ruta, args_entrada):
    """Si el video no tiene sonido, se le pone un silencio (así concat/amix nunca fallan)."""
    if info(ruta)["audio"]:
        return args_entrada, "0:a"
    return args_entrada + ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"], "1:a"


def _atempo(v):
    """atempo solo acepta 0.5-2: se encadena."""
    v = max(0.1, min(8.0, v))
    partes = []
    while v > 2.0:
        partes.append("atempo=2.0")
        v /= 2.0
    while v < 0.5:
        partes.append("atempo=0.5")
        v /= 0.5
    partes.append(f"atempo={v:.4f}")
    return ",".join(partes)


def _por_tramo(src, dst, inicio, fin, vf, af="anull"):
    """Aplica un filtro SOLO entre inicio y fin (antes y después queda igual)."""
    d = info(src)
    inicio = max(0.0, float(inicio or 0.0))
    fin = min(d["dur"], float(fin) if fin is not None else d["dur"])
    if fin - inicio < 0.05:
        raise RuntimeError("ese tramo es demasiado corto")
    entrada, a = _audio_o_silencio(src, ["-i", src])
    tramos = []                                   # (t0, t1, con_filtro)
    if inicio > 0.05:
        tramos.append((0.0, inicio, False))
    tramos.append((inicio, fin, True))
    if fin < d["dur"] - 0.05:
        tramos.append((fin, None, False))
    k = len(tramos)
    cad = (f"[0:v]split={k}" + "".join(f"[s{i}]" for i in range(k)) + ";"
           f"[{a}]asplit={k}" + "".join(f"[t{i}]" for i in range(k)) + ";")
    for i, (t0, t1, fx) in enumerate(tramos):
        rv = f"trim={t0:.3f}" + (f":{t1:.3f}" if t1 is not None else "")
        ra = f"atrim={t0:.3f}" + (f":{t1:.3f}" if t1 is not None else "")
        cad += (f"[s{i}]{rv},setpts=PTS-STARTPTS" + (f",{vf}" if fx else "") + f"[v{i}];"
                f"[t{i}]{ra},asetpts=PTS-STARTPTS" + (f",{af}" if fx else "") + f"[a{i}];")
    cad += "".join(f"[v{i}][a{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=1[vo][ao]"
    _correr(entrada + ["-filter_complex", cad, "-map", "[vo]", "-map", "[ao]"] + VIDEO_OUT + AUDIO_OUT + [dst])


def _texto_png(texto, ancho_video, tam="mediano", color="blanco", fuente="anton", sombra=True, contorno=14):
    from tools import tipografias as F
    colores = {"blanco": (255, 255, 255), "amarillo": (255, 230, 40), "rojo": (240, 40, 40), "negro": (15, 15, 15),
               "azul": (60, 140, 255), "verde": (70, 230, 110), "naranja": (255, 140, 30), "rosa": (255, 90, 190),
               "dorado": (240, 190, 80), "morado": (170, 90, 255), "celeste": (70, 215, 255)}
    rgb = colores.get(_n(color), (255, 255, 255))
    frac = {"chico": 0.045, "pequeno": 0.045, "mediano": 0.075, "grande": 0.11, "gigante": 0.16}.get(_n(tam), 0.075)
    clave = fuente if fuente in F.CATALOGO else "anton"
    if _n(tam) == "gigante":                                  # gigante de verdad: ~85 % del ancho
        from tools.texto_animado import tam_px
        size = tam_px(texto, ancho_video, "gigante", clave)
    else:
        size = max(18, int(ancho_video * frac))
    f = F._cargar_clave(clave, size)
    lineas, act = [], ""
    for p in texto.split():                                   # que nunca se salga del video
        prueba = (act + " " + p).strip()
        if act and f.getlength(prueba) > ancho_video * 0.88:
            lineas.append(act)
            act = p
        else:
            act = prueba
    lineas.append(act)
    borde = max(2, size // contorno)
    alto_l = int(size * 1.18)
    w = int(max(f.getlength(li) for li in lineas)) + borde * 4 + 20
    h = alto_l * len(lineas) + borde * 4 + 20
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, li in enumerate(lineas):
        x = (w - f.getlength(li)) / 2
        y = 10 + i * alto_l
        d.text((x, y), li, font=f, fill=rgb + (255,), stroke_width=borde, stroke_fill=(0, 0, 0, 255))
    if sombra:
        s = img.getchannel("A").filter(ImageFilter.GaussianBlur(size * 0.08))
        fondo = Image.new("RGBA", img.size, (0, 0, 0, 0))
        fondo.putalpha(s.point(lambda v: int(v * 0.6)))
        fondo.alpha_composite(img)
        img = fondo
    return img


# ----------------------------------------------------------------------------
# operaciones (cada una: src -> dst)
# ----------------------------------------------------------------------------

def op_recortar(src, dst, inicio=0.0, fin=None):
    d = info(src)
    inicio = max(0.0, float(inicio or 0))
    fin = min(d["dur"], float(fin)) if fin is not None else d["dur"]
    if fin - inicio < 0.3:
        raise RuntimeError("quedaría casi vacío")
    _correr(["-ss", f"{inicio:.3f}", "-i", src, "-t", f"{fin - inicio:.3f}"] + VIDEO_OUT + AUDIO_OUT + [dst])
    return f"me quedé con {inicio:.1f}–{fin:.1f} s ({fin - inicio:.1f} s)"


def op_quitar(src, dst, inicio, fin):
    d = info(src)
    inicio, fin = max(0.0, float(inicio)), min(d["dur"], float(fin))
    if fin - inicio >= d["dur"] - 0.3:
        raise RuntimeError("quitaría todo el video")
    entrada, a = _audio_o_silencio(src, ["-i", src])
    if inicio <= 0.05:
        return op_recortar(src, dst, fin, None).replace("me quedé con", "quité el principio; queda")
    if fin >= d["dur"] - 0.05:
        return op_recortar(src, dst, 0, inicio).replace("me quedé con", "quité el final; queda")
    cad = (f"[0:v]split[x][y];[{a}]asplit[p][q];"
           f"[x]trim=0:{inicio:.3f},setpts=PTS-STARTPTS[v0];[p]atrim=0:{inicio:.3f},asetpts=PTS-STARTPTS[a0];"
           f"[y]trim={fin:.3f},setpts=PTS-STARTPTS[v1];[q]atrim={fin:.3f},asetpts=PTS-STARTPTS[a1];"
           f"[v0][a0][v1][a1]concat=n=2:v=1:a=1[vo][ao]")
    _correr(entrada + ["-filter_complex", cad, "-map", "[vo]", "-map", "[ao]"] + VIDEO_OUT + AUDIO_OUT + [dst])
    return f"quité del {inicio:.1f} al {fin:.1f} s"


def op_velocidad(src, dst, factor=1.5, inicio=None, fin=None):
    factor = max(0.1, min(8.0, float(factor)))
    vf, af = f"setpts=PTS/{factor:.4f}", _atempo(factor)
    if inicio is None and fin is None:
        entrada, a = _audio_o_silencio(src, ["-i", src])
        _correr(entrada + ["-filter_complex", f"[0:v]{vf}[vo];[{a}]{af}[ao]", "-map", "[vo]", "-map", "[ao]"]
                + VIDEO_OUT + AUDIO_OUT + [dst])
        return f"velocidad ×{factor:g}"
    _por_tramo(src, dst, inicio, fin, vf, af)
    return f"velocidad ×{factor:g} del {float(inicio or 0):.1f} al {float(fin) if fin is not None else 0:.1f} s"


def op_invertir(src, dst):
    if info(src)["dur"] > 90:
        raise RuntimeError("al revés solo puedo con videos de hasta 90 s (recórtalo primero)")
    entrada, a = _audio_o_silencio(src, ["-i", src])
    _correr(entrada + ["-filter_complex", f"[0:v]reverse[vo];[{a}]areverse[ao]", "-map", "[vo]", "-map", "[ao]"]
            + VIDEO_OUT + AUDIO_OUT + [dst])
    return "video al revés"


def op_volumen(src, dst, factor=1.0):
    factor = max(0.0, min(5.0, float(factor)))
    if factor == 0:
        _correr(["-i", src, "-an", "-c:v", "copy", dst])
        return "sin sonido"
    _correr(["-i", src, "-c:v", "copy", "-af", f"volume={factor:.2f}"] + AUDIO_OUT + [dst])
    return f"volumen ×{factor:g}"


def _energia(ruta, paso=0.5):
    """Volumen de la canción cada `paso` segundos (para encontrar la parte más fuerte / el coro)."""
    import numpy as np
    r = subprocess.run([FFMPEG, "-v", "error", "-i", str(ruta), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                       capture_output=True, timeout=300)
    a = np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0
    n = int(8000 * paso)
    k = len(a) // n
    if k < 4:
        return None
    return np.sqrt((a[: k * n].reshape(k, n) ** 2).mean(axis=1) + 1e-9)


def mejor_parte(ruta, largo, parte="coro"):
    """Segundo de la canción donde empieza la parte pedida, para un video de `largo` segundos.
    coro / fuerte: el tramo con más energía (casi siempre el coro o el drop), empezando justo en un golpe.
    inicio: 0 · final: los últimos `largo` segundos."""
    import numpy as np
    d = info(ruta)["dur"]
    parte = (parte or "coro").lower()
    if parte in ("inicio", "principio") or d <= largo + 1:
        return 0.0
    if parte == "final":
        return max(0.0, d - largo)
    e = _energia(ruta)
    if e is None:
        return 0.0
    paso = 0.5
    v = max(2, int(min(largo, 30) / paso))                 # el pedazo que se va a escuchar
    if len(e) <= v:
        return 0.0
    prom = np.convolve(e, np.ones(v) / v, mode="valid")
    lim = int(len(prom) * 0.92)                            # que no sea el final apagándose
    ini = int(np.argmax(prom[:max(1, lim)]))
    # retroceder hasta el golpe donde arranca esa parte (subida de volumen más fuerte cerca)
    sube = np.diff(e, prepend=e[0])
    ventana = sube[max(0, ini - 8): ini + 3]
    if len(ventana):
        ini = max(0, ini - 8) + int(np.argmax(ventana))
    return round(ini * paso, 2)


_LLM_JSON = None          # la IA de la sesión (para deducir el estilo de una canción en «música parecida a …»)


def op_musica(src, dst, cancion=None, ruta=None, volumen=0.8, original=0.35, desde=None, parte=None,
              parecida=False, modo=None):
    from tools import musica as MU
    modo = modo if modo in MU.MODOS_AUDIO else None
    nota = ""
    if not ruta:
        avisos = []
        if not parecida:                                       # ¿la tienes en tu PC?
            from tools import modo_amv as MV
            ruta, _desc, avisos = MV.resolver_musica(cancion or "", None, info(src)["dur"] + 2)
        if not ruta and cancion:                               # no: música PARECIDA (libre o hecha por Luna)
            ruta, desc_p = MU.parecida(cancion, info(src)["dur"] + 4, llm_json=_LLM_JSON, modo=modo)
            if ruta:
                nota, modo = f" — parecida a «{cancion}»: {desc_p}", None
        if not ruta:
            raise RuntimeError(" ".join(avisos) or "no encontré esa música ni supe su estilo. Mándamela con 📎 o "
                                                   "ponla en tu carpeta musica/.")
    if modo:
        ruta = MU.modificar(ruta, modo)
        nota += {"slowed": " (slowed + reverb)", "spedup": " (sped up)", "reverb": " (con reverb)"}[modo]
    d = info(src)
    vol_m, vol_o = max(0.0, float(volumen)), max(0.0, float(original))
    ss = 0.0
    if desde is not None:
        ss = max(0.0, float(_seg(desde) if isinstance(desde, str) else desde))
    elif parte:
        try:
            ss = mejor_parte(ruta, d["dur"], parte)
        except Exception:  # noqa: BLE001
            ss = 0.0
    entra = ",afade=t=in:d=0.4" if ss > 0 else ""
    if d["audio"] and vol_o > 0:
        cad = (f"[1:a]volume={vol_m:.2f}{entra},afade=t=out:st={max(0.0, d['dur'] - 1.5):.2f}:d=1.5[m];"
               f"[0:a]volume={vol_o:.2f}[o];[o][m]amix=inputs=2:duration=first:normalize=0[ao]")
    else:
        cad = f"[1:a]volume={vol_m:.2f}{entra},afade=t=out:st={max(0.0, d['dur'] - 1.5):.2f}:d=1.5[ao]"
    _correr(["-i", src, "-ss", f"{ss:.2f}", "-stream_loop", "-1", "-i", ruta, "-filter_complex", cad,
             "-map", "0:v", "-map", "[ao]", "-t", f"{d['dur']:.3f}", "-c:v", "copy"] + AUDIO_OUT + [dst])
    desde_txt = f" desde el {int(ss // 60)}:{int(ss % 60):02d}" if ss > 0 else ""
    nombre = "música" if nota.startswith(" — parecida") else f"música «{Path(ruta).stem}»"
    return (f"{nombre}{desde_txt}{nota}" +
            ("" if vol_o > 0 and d["audio"] else " (sin el sonido original)"))


def op_texto(src, dst, texto, inicio=0.0, fin=None, posicion="abajo", tamano="mediano", color="blanco",
             fuente="anton"):
    d = info(src)
    img = _texto_png(str(texto), d["w"], tamano, color, fuente)
    png = TRABAJO / f"texto_{os.getpid()}.png"
    TRABAJO.mkdir(parents=True, exist_ok=True)
    img.save(png)
    y = {"arriba": "H*0.08", "centro": "(H-h)/2", "medio": "(H-h)/2", "abajo": "H*0.80-h/2"}.get(_n(posicion),
                                                                                              "H*0.80-h/2")
    inicio = max(0.0, float(inicio or 0))
    fin = float(fin) if fin is not None else d["dur"]
    _correr(["-i", src, "-i", png, "-filter_complex",
             f"[0:v][1:v]overlay=x=(W-w)/2:y={y}:enable='between(t,{inicio:.3f},{fin:.3f})'[vo]",
             "-map", "[vo]", "-map", "0:a?"] + VIDEO_OUT + ["-c:a", "copy", dst])
    return f"texto «{texto}» ({posicion}, {inicio:.1f}–{fin:.1f} s)"


def op_subtitulos(src, dst, estilo="amarillo"):
    from tools import editor_video as ED
    pals = ED.transcribir(src)
    if not pals:
        raise RuntimeError("no escuché a nadie hablar en el video")
    d = info(src)
    grupos, g = [], []
    for p in pals:
        if g and (len(g) >= 4 or p["t0"] - g[-1]["t1"] > 0.6):
            grupos.append(g)
            g = []
        g.append(p)
    if g:
        grupos.append(g)

    def tc(s):
        h, r = divmod(max(0.0, s), 3600)
        m, s2 = divmod(r, 60)
        return f"{int(h)}:{int(m):02d}:{s2:05.2f}"
    color = {"amarillo": "&H0028E6FF", "blanco": "&H00FFFFFF"}.get(estilo, "&H0028E6FF")
    tam = max(28, int(d["w"] * 0.065))
    ass = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {d['w']}", f"PlayResY: {d['h']}", "",
           "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
           "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
           "MarginR, MarginV, Encoding",
           f"Style: S,Anton,{tam},{color},&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,1,0,1,{max(2, tam // 12)},2,2,40,40,"
           f"{int(d['h'] * 0.18)},1", "", "[Events]",
           "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for g in grupos:
        txt = " ".join(p["w"] for p in g).upper().replace("{", "").replace("}", "")
        ass.append(f"Dialogue: 0,{tc(g[0]['t0'])},{tc(g[-1]['t1'] + 0.15)},S,,0,0,0,,{txt}")
    carpeta = Path(tempfile.mkdtemp(prefix="luna_subs_"))
    (carpeta / "s.ass").write_text("\n".join(ass), encoding="utf-8")
    fdir = carpeta / "fuentes"
    fdir.mkdir()
    if (CARPETA_FUENTES / "Anton-Regular.ttf").exists():
        shutil.copy(CARPETA_FUENTES / "Anton-Regular.ttf", fdir)
    # rutas relativas dentro de la carpeta de trabajo: así no hay problemas con «C:\» en Windows
    r = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-i", str(Path(src).resolve()), "-vf",
                        "ass=s.ass:fontsdir=fuentes"] + VIDEO_OUT + ["-c:a", "copy", str(Path(dst).resolve())],
                       cwd=carpeta, capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=1800)
    shutil.rmtree(carpeta, ignore_errors=True)
    if r.returncode != 0:
        raise RuntimeError("no pude poner los subtítulos: " + r.stderr[-150:])
    return f"subtítulos ({len(grupos)} frases)"


def filtro_encuadre(W, H, relleno, entrada, salida, tag="e"):
    """Trozo de filter_complex que mete [entrada] en un cuadro W×H -> [salida].
    relleno: desenfoque (fondo borroso) | recorte (llena cortando bordes) | negro (barras)."""
    if relleno == "recorte":
        return f"[{entrada}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[{salida}]"
    if relleno == "negro":
        return (f"[{entrada}]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1[{salida}]")
    # el fondo borroso se hace a 1/4 de tamaño y se agranda: se ve igual y es mucho más rápido
    w4, h4 = max(2, W // 8 * 2), max(2, H // 8 * 2)
    blur = max(2, int(6 * min(W, H) / 1080))
    return (f"[{entrada}]split[{tag}a][{tag}b];[{tag}a]scale={w4}:{h4}:force_original_aspect_ratio=increase,"
            f"crop={w4}:{h4},boxblur={blur}:2,eq=brightness=-0.08,scale={W}:{H}[{tag}f];"
            f"[{tag}b]scale={W}:{H}:force_original_aspect_ratio=decrease[{tag}c];"
            f"[{tag}f][{tag}c]overlay=(W-w)/2:(H-h)/2,setsar=1[{salida}]")


def op_formato(src, dst, tipo="vertical", relleno="desenfoque"):
    W, H = {"vertical": (1080, 1920), "horizontal": (1920, 1080), "cuadrado": (1080, 1080)}.get(tipo, (1080, 1920))
    cad = filtro_encuadre(W, H, relleno, "0:v", "vo")
    _correr(["-i", src, "-filter_complex", cad, "-map", "[vo]", "-map", "0:a?"] + VIDEO_OUT + ["-c:a", "copy", dst])
    return f"formato {tipo} ({W}×{H}, {relleno})"


FILTROS = {
    "bn": "hue=s=0,eq=contrast=1.1",
    "sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131",
    "calido": "colorbalance=rs=0.08:gs=0.02:bs=-0.08:rm=0.06:bm=-0.05,eq=saturation=1.1",
    "frio": "colorbalance=rs=-0.06:bs=0.10:rm=-0.04:bm=0.08",
    "cine": "eq=contrast=1.12:saturation=0.92,colorbalance=rs=-0.06:gs=0.01:bs=0.09:rh=0.08:bh=-0.08",
    "vivo": "eq=saturation=1.45:contrast=1.08",
    "oscuro": "eq=contrast=1.16:saturation=0.85:brightness=-0.05",
    "vintage": "curves=preset=vintage,eq=saturation=0.85",
    "anime": "eq=contrast=1.08:saturation=1.35,unsharp=5:5:0.6",
    "nitido": "unsharp=5:5:1.0",
    "desenfoque": "boxblur=6:1",
    # color de cada estilo con LUT 3D (tools/luts.py): la cadena se arma al usarla (crea el .cube)
    "lut_amv": "", "lut_cinematico": "", "lut_viaje": "", "lut_vlog": "",
}


def op_filtro(src, dst, nombre="cine", inicio=None, fin=None):
    vf = FILTROS.get(nombre)
    if nombre.startswith("lut_") and nombre in FILTROS:
        from tools import luts
        vf = luts.filtro(nombre[4:])
    if not vf:
        raise RuntimeError(f"no conozco el filtro «{nombre}»")
    if inicio is not None or fin is not None:
        _por_tramo(src, dst, inicio, fin, vf)
    else:
        _correr(["-i", src, "-vf", vf, "-map", "0:v", "-map", "0:a?"] + VIDEO_OUT + ["-c:a", "copy", dst])
    return f"filtro {nombre}"


def op_ajuste_color(src, dst, brillo=0.0, contraste=1.0, saturacion=1.0):
    vf = (f"eq=brightness={max(-0.5, min(0.5, float(brillo))):.3f}:contrast={max(0.3, min(2.5, float(contraste))):.3f}:"
          f"saturation={max(0.0, min(3.0, float(saturacion))):.3f}")
    _correr(["-i", src, "-vf", vf, "-map", "0:v", "-map", "0:a?"] + VIDEO_OUT + ["-c:a", "copy", dst])
    return f"color (brillo {float(brillo):+.2f}, contraste ×{float(contraste):g}, saturación ×{float(saturacion):g})"


def op_zoom(src, dst, factor=1.3, inicio=None, fin=None):
    d = info(src)
    f = max(1.05, min(3.0, float(factor)))
    w, h = int(d["w"] / f) // 2 * 2, int(d["h"] / f) // 2 * 2
    vf = f"crop={w}:{h}:(iw-{w})/2:(ih-{h})/2,scale={d['w']}:{d['h']},setsar=1"
    if inicio is None and fin is None:
        _correr(["-i", src, "-vf", vf, "-map", "0:v", "-map", "0:a?"] + VIDEO_OUT + ["-c:a", "copy", dst])
    else:
        _por_tramo(src, dst, inicio, fin, vf)
    return f"zoom ×{f:g}"


def op_congelar(src, dst, t=0.0, duracion=1.5):
    d = info(src)
    t = max(0.0, min(d["dur"] - 0.05, float(t)))
    dur = max(0.2, min(10.0, float(duracion)))
    entrada, a = _audio_o_silencio(src, ["-i", src])
    cad = (f"[0:v]split[x][y];[{a}]asplit[p][q];"
           f"[x]trim=0:{t:.3f},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={dur:.3f}[v0];"
           f"[p]atrim=0:{t:.3f},asetpts=PTS-STARTPTS,apad=pad_dur={dur:.3f}[a0];"
           f"[y]trim={t:.3f},setpts=PTS-STARTPTS[v1];[q]atrim={t:.3f},asetpts=PTS-STARTPTS[a1];"
           f"[v0][a0][v1][a1]concat=n=2:v=1:a=1[vo][ao]")
    if t < 0.05:
        cad = (f"[0:v]tpad=start_mode=clone:start_duration={dur:.3f}[vo];[{a}]adelay={int(dur * 1000)}:all=1[ao]")
    _correr(entrada + ["-filter_complex", cad, "-map", "[vo]", "-map", "[ao]"] + VIDEO_OUT + AUDIO_OUT + [dst])
    return f"imagen congelada {dur:g} s en el segundo {t:.1f}"


def op_fundido(src, dst, entrada=1.0, salida=1.0):
    d = info(src)
    vf, af = [], []
    if float(entrada) > 0:
        vf.append(f"fade=t=in:st=0:d={float(entrada):.2f}")
        af.append(f"afade=t=in:st=0:d={float(entrada):.2f}")
    if float(salida) > 0:
        st = max(0.0, d["dur"] - float(salida))
        vf.append(f"fade=t=out:st={st:.2f}:d={float(salida):.2f}")
        af.append(f"afade=t=out:st={st:.2f}:d={float(salida):.2f}")
    args = ["-i", src, "-vf", ",".join(vf) or "null"]
    if d["audio"]:
        args += ["-af", ",".join(af) or "anull"] + AUDIO_OUT
    _correr(args + VIDEO_OUT + [dst])
    return "fundido " + " y ".join(x for x, v in (("al empezar", entrada), ("al final", salida)) if float(v) > 0)


def op_unir(src, dst, otros=()):
    otros = [o for o in (otros or []) if o and os.path.exists(o)]
    if not otros:
        raise RuntimeError("mándame con 📎 el otro video que quieres unir")
    d = info(src)
    W, H = d["w"] // 2 * 2, d["h"] // 2 * 2
    todos = [src] + list(otros)
    args, cad = [], ""
    for i, v in enumerate(todos):
        args += ["-i", v]
    k = len(todos)
    sil = []
    for i, v in enumerate(todos):
        cad += (f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,"
                f"setsar=1,fps=30[v{i}];")
        if info(v)["audio"]:
            cad += f"[{i}:a]aresample=44100,aformat=channel_layouts=stereo[a{i}];"
        else:
            sil.append(i)
            cad += f"anullsrc=r=44100:cl=stereo,atrim=0:{info(v)['dur']:.3f}[a{i}];"
    cad += "".join(f"[v{i}][a{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=1[vo][ao]"
    _correr(args + ["-filter_complex", cad, "-map", "[vo]", "-map", "[ao]"] + VIDEO_OUT + AUDIO_OUT + [dst])
    return f"uní {k} videos"


def op_girar(src, dst, angulo=90, espejo=False):
    ang = int(float(angulo or 0)) % 360
    vf = {90: "transpose=1", 180: "transpose=1,transpose=1", 270: "transpose=2"}.get(ang, "")
    if espejo:
        vf = (vf + "," if vf else "") + "hflip"
    if not vf:
        raise RuntimeError("¿cuánto lo giro? (90, 180 o 270 grados, o espejo)")
    _correr(["-i", src, "-vf", vf, "-map", "0:v", "-map", "0:a?"] + VIDEO_OUT + ["-c:a", "copy", dst])
    return ("espejo" if espejo and not ang else f"girado {ang}°" + (" y en espejo" if espejo else ""))


def op_estabilizar(src, dst):
    d = info(src)
    _correr(["-i", src, "-vf", f"deshake=rx=32:ry=32,crop=iw*0.94:ih*0.94,scale={d['w'] // 2 * 2}:{d['h'] // 2 * 2},setsar=1",
             "-map", "0:v", "-map", "0:a?"] + VIDEO_OUT + ["-c:a", "copy", dst])
    return "video estabilizado (menos temblor)"


def op_limpiar_audio(src, dst):
    if not info(src)["audio"]:
        raise RuntimeError("ese video no tiene sonido")
    _correr(["-i", src, "-c:v", "copy", "-af", "highpass=f=80,afftdn=nf=-25,loudnorm=I=-16:TP=-1.5:LRA=11"]
            + AUDIO_OUT + [dst])
    return "audio limpio (sin ruido de fondo y con volumen parejo)"


def op_quitar_silencios(src, dst, minimo=0.6):
    if not info(src)["audio"]:
        raise RuntimeError("ese video no tiene sonido")
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", src, "-af", f"silencedetect=noise=-32dB:d={float(minimo):.2f}",
                        "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="ignore")
    ini = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    fin = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    d = info(src)["dur"]
    sil = [(a + 0.12, b - 0.12) for a, b in zip(ini, fin + [d] * (len(ini) - len(fin))) if b - a > 0.3]
    if not sil:
        raise RuntimeError("no encontré silencios largos")
    keep, t = [], 0.0
    for a, b in sil:
        if a - t > 0.1:
            keep.append((t, a))
        t = b
    if d - t > 0.1:
        keep.append((t, d))
    sel = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in keep)
    _correr(["-i", src, "-vf", f"select='{sel}',setpts=N/FRAME_RATE/TB", "-af", f"aselect='{sel}',asetpts=N/SR/TB"]
            + VIDEO_OUT + AUDIO_OUT + [dst])
    quitado = d - sum(b - a for a, b in keep)
    return f"quité {len(sil)} silencios ({quitado:.1f} s)"


def op_comprimir(src, dst, calidad="media"):
    crf = {"alta": 23, "media": 27, "baja": 31}.get(calidad, 27)
    d = info(src)
    escala = "scale='if(gt(iw,ih),min(1280,iw),-2)':'if(gt(iw,ih),-2,min(1280,ih))'"
    _correr(["-i", src, "-vf", escala, "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", dst])
    antes, despues = os.path.getsize(src) / 1e6, os.path.getsize(dst) / 1e6
    del d
    return f"comprimido: {antes:.1f} MB → {despues:.1f} MB"


def op_logo(src, dst, imagen, posicion="arriba derecha", tamano=0.16):
    if not imagen or not os.path.exists(imagen):
        raise RuntimeError("mándame con 📎 la imagen de tu logo")
    x = "W-w-W*0.04" if "derecha" in posicion else ("(W-w)/2" if "centro" in posicion else "W*0.04")
    y = "H-h-H*0.04" if "abajo" in posicion else "H*0.04"
    ancho = max(40, int(info(src)["w"] * max(0.05, min(0.5, float(tamano)))))
    _correr(["-i", src, "-i", imagen, "-filter_complex",
             f"[1:v]scale={ancho}:-1,format=rgba,colorchannelmixer=aa=0.9[lg];[0:v][lg]overlay=x={x}:y={y}[vo]",
             "-map", "[vo]", "-map", "0:a?"] + VIDEO_OUT + ["-c:a", "copy", dst])
    return f"logo ({posicion})"


# --- las que crean OTRO archivo (no cambian el video) ---

def ex_audio(src, carpeta):
    dst = Path(carpeta) / (Path(src).stem + ".mp3")
    _correr(["-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", "256k", dst])
    return str(dst), "el audio en MP3"


def ex_gif(src, carpeta, inicio=0.0, fin=None):
    d = info(src)
    inicio = max(0.0, float(inicio or 0))
    fin = min(d["dur"], float(fin) if fin is not None else inicio + 4)
    dst = Path(carpeta) / (Path(src).stem + ".gif")
    _correr(["-ss", f"{inicio:.3f}", "-t", f"{fin - inicio:.3f}", "-i", src, "-vf",
             "fps=15,scale=480:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse", dst])
    return str(dst), f"GIF del {inicio:.1f} al {fin:.1f} s"


def ex_captura(src, carpeta, t=0.0):
    dst = Path(carpeta) / (Path(src).stem + f"_{float(t):.1f}s.png")
    _correr(["-ss", f"{float(t):.3f}", "-i", src, "-frames:v", "1", dst])
    return str(dst), f"captura del segundo {float(t):.1f}"


def ex_dividir(src, carpeta, partes=None, cada=None):
    d = info(src)["dur"]
    if cada:
        cortes = [i * float(cada) for i in range(int(d // float(cada)) + 1) if i * float(cada) < d - 0.5]
    else:
        n = max(2, min(20, int(partes or 2)))
        cortes = [d * i / n for i in range(n)]
    rutas = []
    for i, a in enumerate(cortes):
        b = cortes[i + 1] if i + 1 < len(cortes) else d
        dst = Path(carpeta) / f"{Path(src).stem}_parte{i + 1}.mp4"
        _correr(["-ss", f"{a:.3f}", "-i", src, "-t", f"{b - a:.3f}"] + VIDEO_OUT + AUDIO_OUT + [dst])
        rutas.append(str(dst))
    return rutas[0], f"{len(rutas)} partes:\n" + "\n".join(rutas)


COLORES_RGB = {"blanco": (255, 255, 255), "amarillo": (255, 221, 0), "rojo": (235, 40, 40), "azul": (40, 140, 255),
               "verde": (40, 210, 90), "naranja": (255, 140, 0), "rosa": (255, 90, 170), "dorado": (240, 190, 60),
               "morado": (160, 80, 255), "negro": (20, 20, 20), "celeste": (60, 210, 255)}


def op_seguir(src, dst, modo="persona"):
    """Vertical 9:16 que sigue a la persona (cambia a quien habla) o a la acción, en vez de fondo borroso."""
    from tools import reencuadre as RE
    r, desc = RE.reencuadrar(src, dst, modo=modo if modo in ("persona", "accion", "auto") else "auto")
    if str(r) == str(src):
        raise RuntimeError("el video ya es vertical")
    return f"lo pasé a vertical siguiendo {'a la persona' if modo == 'persona' else 'la acción'} ({desc})"


def op_texto_sigue(src, dst, texto, inicio=0.0, fin=None, persona=0, color="amarillo"):
    """Un texto (un nombre, «YO», una flecha) pegado encima de la persona que se mueve con ella."""
    from tools import reencuadre as RE
    rgb = COLORES_RGB.get(str(color), (255, 221, 0))
    RE.texto_que_sigue(src, dst, str(texto)[:40], inicio=float(inicio or 0), fin=fin, persona=int(persona or 0),
                       color=rgb)
    return f"puse «{texto}» encima de la persona y la sigue"


def op_muletillas(src, dst):
    """Quita los «eh», «este», «o sea», las palabras repetidas y los silencios largos."""
    from tools import limpieza as LZ
    r, inf = LZ.limpiar(src, dst)
    if str(r) != str(dst):
        raise RuntimeError(inf.get("aviso") or "no encontré nada que quitar")
    return (f"quité {inf['muletillas']} muletillas/repeticiones y {inf['silencios']} silencios "
            f"({inf['segundos']:.1f} s menos)" + (f" · {inf['aviso']}" if inf.get("aviso") else ""))


def op_imagen(src, dst, imagen, t=0.0, duracion=3.0, modo="auto", transicion="auto", posicion="arriba derecha",
              tamano=None):
    """Imagen en el segundo t (pantalla completa, encima, esquina o pausando el video), con transición."""
    from tools import insertar as INS
    return INS.imagen(src, dst, imagen, t, duracion, modo, transicion, posicion, tamano)


def op_video_en(src, dst, video, t=0.0, duracion=None, modo="auto", transicion="auto", posicion="abajo derecha",
                sonido="auto", desde=0.0):
    """Otro video metido en el segundo t (por defecto pausa el tuyo y lo mete en medio)."""
    from tools import insertar as INS
    return INS.video(src, dst, video, t, duracion, modo, transicion, posicion, sonido, None, desde)


def op_efecto(src, dst, t=0.0, tipo="destello", duracion=None):
    """Golpe visual / transición en un momento: destello, sacudida, zoom de golpe, glitch, desenfoque, negro."""
    from tools import insertar as INS
    return INS.efecto(src, dst, t, tipo, duracion)


OPS = {
    "imagen": op_imagen, "video_en": op_video_en, "efecto": op_efecto,
    "seguir": op_seguir, "texto_sigue": op_texto_sigue, "muletillas": op_muletillas,
    "recortar": op_recortar, "quitar": op_quitar, "velocidad": op_velocidad, "invertir": op_invertir,
    "volumen": op_volumen, "musica": op_musica, "texto": op_texto, "subtitulos": op_subtitulos,
    "formato": op_formato, "filtro": op_filtro, "color": op_ajuste_color, "zoom": op_zoom, "congelar": op_congelar,
    "fundido": op_fundido, "unir": op_unir, "girar": op_girar, "estabilizar": op_estabilizar,
    "limpiar_audio": op_limpiar_audio, "quitar_silencios": op_quitar_silencios, "comprimir": op_comprimir,
    "logo": op_logo,
}
EXTRAS = {"extraer_audio": ex_audio, "gif": ex_gif, "captura": ex_captura, "dividir": ex_dividir}
CONTROL = ("deshacer", "rehacer", "original")

DESCRIPCION_OPS = """recortar{inicio,fin} = quedarse SOLO con ese tramo | quitar{inicio,fin} = borrar ese tramo |
velocidad{factor, inicio?, fin?} (0.5 = cámara lenta, 2 = doble) | invertir{} | volumen{factor} (0 = sin sonido) |
musica{cancion: "título artista", volumen 0-1, original 0-1, desde? (segundo de la CANCIÓN donde empieza),
parte?: coro|inicio|final (coro = la parte más fuerte/famosa), parecida? true si pide música PARECIDA a esa canción
(no la canción), modo?: slowed|spedup|reverb (música lenta con eco / acelerada / con eco)} | texto{texto, inicio?, fin?, posicion: arriba|centro|abajo,
tamano: chico|mediano|grande|gigante, color, fuente: anton|bebas|cinzel|cormorant|playfair|luckiest|tiltneon|lobster} |
subtitulos{} | formato{tipo: vertical|horizontal|cuadrado, relleno: desenfoque|recorte|negro} |
filtro{nombre: bn|sepia|calido|frio|cine|vivo|oscuro|vintage|anime|nitido|desenfoque, inicio?, fin?} |
color{brillo -0.5..0.5, contraste 0.3..2.5, saturacion 0..3} | zoom{factor, inicio?, fin?} | congelar{t, duracion} |
fundido{entrada s, salida s} | unir{} (con los videos que mandó) | girar{angulo 90|180|270, espejo bool} |
estabilizar{} | limpiar_audio{} | quitar_silencios{} | comprimir{calidad: alta|media|baja} | logo{posicion} |
seguir{modo: persona|accion} (vertical que sigue a la persona / a quien habla, sin fondo borroso) |
texto_sigue{texto, inicio?, fin?, persona: 0 izquierda|1 la siguiente, color} (texto pegado encima de la persona) |
muletillas{} (quita «eh», «este», repeticiones y silencios) |
imagen{t, duracion? (3), modo: auto|completa|encima|esquina|intercalar, transicion: auto|fundido|deslizar|zoom|destello|
barrido|circulo|pixeles|ninguna, posicion? (para esquina: "arriba derecha"…), cual? (1 = la primera imagen que mandó,
2 = la segunda…), archivo? (nombre de una imagen de sus carpetas)} = poner una IMAGEN en ese segundo
(completa = tapa la pantalla; encima = recuadro al centro; esquina = chiquita; intercalar = pausa el video, entra la
imagen y luego sigue) |
video_en{t, duracion?, desde? (segundo del otro video donde empieza), modo: auto|completa|encima|esquina|intercalar,
transicion, sonido: auto|mezclar|solo|sin, cual?, archivo?} = meter OTRO video en ese segundo (auto = intercalar) |
efecto{t, tipo: destello|sacudida|zoom_golpe|glitch|desenfoque|negro} = golpe o transición en ese segundo |
extraer_audio{} | gif{inicio, fin} | captura{t} | dividir{partes? | cada? segundos} | deshacer{} | rehacer{} | original{}"""

PROMPT = """Eres el motor de edición de Luna. Conviertes lo que pide el usuario en pasos de edición sobre SU video.
Operaciones (los tiempos SIEMPRE en segundos del video ACTUAL; «1:20» = 80):
""" + DESCRIPCION_OPS + """
Duración del video actual: {dur} s. Formato: {w}x{h}. ¿Tiene sonido?: {audio}.
Archivos que mandó (en orden): {adjuntos}
Si pide algo sin decir CÓMO (qué transición, dónde), elige tú lo que se vea mejor: modo "auto" y transicion "auto".
Si manda varias imágenes, un paso «imagen» por cada una con su «cual». Haz TODO lo que pide, en el orden que lo dice.
Responde SOLO JSON: {{"pasos": [{{"op": "...", ...parámetros}}], "respuesta": "frase corta en español de lo que vas a hacer"}}
Si no es una orden de edición, responde {{"pasos": [], "respuesta": "..."}}. No inventes canciones ni archivos."""


# ----------------------------------------------------------------------------
# entender la orden (sin IA: frases típicas)
# ----------------------------------------------------------------------------

def _seg(s):
    """«1:20» -> 80 ; «12» -> 12 ; «12.5» -> 12.5"""
    s = str(s).replace(",", ".")
    if ":" in s:
        p = s.split(":")
        try:
            return sum(float(x) * 60 ** i for i, x in enumerate(reversed(p)))
        except ValueError:
            return None
    try:
        return float(s)
    except ValueError:
        return None


T = r"(\d{1,2}:\d{2}(?::\d{2})?|\d+(?:[.,]\d+)?)"
RANGO = re.compile(r"(?:del?|desde(?: el)?)\s*(?:segundo|minuto|seg|s)?\s*" + T + r"\s*(?:s|seg|segundos)?\s*"
                   r"(?:al?|hasta(?: el)?|-)\s*(?:segundo|minuto|seg|s)?\s*" + T)


def _rango(x):
    m = RANGO.search(x)
    if not m:
        return None, None
    a, b = _seg(m.group(1)), _seg(m.group(2))
    if "minuto" in x[max(0, m.start() - 10):m.end()] and ":" not in m.group(0):
        a, b = a * 60, b * 60
    return (a, b) if a is not None and b is not None and b > a else (None, None)


def _num_cerca(x, despues_de):
    m = re.search(despues_de + r"\D{0,25}?" + T, x)
    return _seg(m.group(1)) if m else None


def entender_sin_ia(texto, dur):
    """-> lista de pasos [{op, ...}] con las frases más típicas."""
    x = _n(texto)
    pasos = []
    ini, fin = _rango(x)
    if re.search(r"\b(deshace|deshaz|deshacer|undo|regresa como estaba|como estaba antes)\b", x):
        return [{"op": "deshacer"}]
    if re.search(r"\b(rehace|rehaz|rehacer|redo)\b", x):
        return [{"op": "rehacer"}]
    if re.search(r"\b(vuelve|volver|regresa|regresar) al original\b|\bcomo el original\b|\bempezar de cero\b", x):
        return [{"op": "original"}]
    # recortes
    m = re.search(r"\b(quita|quitale|corta|cortale|borra|elimina|saca)\w*\s+(?:los\s+|el\s+)?primer[oa]s?\s+" + T, x)
    if m:
        pasos.append({"op": "recortar", "inicio": _seg(m.group(2)), "fin": None})
    m = re.search(r"\b(quita|quitale|corta|cortale|borra|elimina|saca)\w*\s+(?:los\s+|el\s+)?ultim[oa]s?\s+" + T, x)
    if m:
        pasos.append({"op": "recortar", "inicio": 0, "fin": max(0.5, dur - _seg(m.group(2)))})
    if ini is not None and not any(k in x for k in ("lent", "rapid", "zoom", "gif", "texto", "filtro", "blanco y negro",
                                                    "sepia", "acelera")):
        if re.search(r"\b(quita|quitale|borra|elimina|saca)\b", x):
            pasos.append({"op": "quitar", "inicio": ini, "fin": fin})
        elif re.search(r"\b(deja|dejame|solo|recorta|corta|cortalo|quedate|clip|recortalo)\b", x):
            pasos.append({"op": "recortar", "inicio": ini, "fin": fin})
    m = re.search(r"\b(?:que dure|dejalo en|hazlo de|maximo)\s+" + T + r"\s*(s\b|seg|segundos|min)", x)
    if m and not pasos:
        v = _seg(m.group(1)) * (60 if m.group(2).startswith("min") else 1)
        pasos.append({"op": "recortar", "inicio": 0, "fin": v})
    # velocidad
    mv = None if "zoom" in x and "velocidad" not in x and "rapid" not in x else re.search(r"\bx\s?(\d+(?:[.,]\d+)?)\b|\b(\d+(?:[.,]\d+)?)\s?x\b", x)
    musica_mod = bool(re.search(r"\b(musica|cancion|tema|rola|song)\b", x)) and \
        bool(re.search(r"slowed|sped ?up|nightcore|reverb|(?<!camara )\b(lenta|acelerada|ralentizada)\b", x))
    if not musica_mod and ("camara lenta" in x or "mas lento" in x or "slow" in x or "relentiza" in x
                           or "ralentiza" in x):
        f = 0.5
        if mv:
            f = 1 / max(1.0, _seg(mv.group(1) or mv.group(2)))
        pasos.append({"op": "velocidad", "factor": f, "inicio": ini, "fin": fin})
    elif not musica_mod and ("mas rapido" in x or "acelera" in x or "rapido" in x.split() or (mv and "zoom" not in x)):
        f = _seg(mv.group(1) or mv.group(2)) if mv else 1.5
        pasos.append({"op": "velocidad", "factor": f, "inicio": ini, "fin": fin})
    if re.search(r"\bal reves\b|\breversa\b|\breverse\b|\bhacia atras\b", x):
        pasos.append({"op": "invertir"})
    # color
    for k, v in (("blanco y negro", "bn"), ("byn", "bn"), ("sepia", "sepia"), ("calido", "calido"),
                 ("frio", "frio"), ("vintage", "vintage"), ("retro", "vintage"), ("look de cine", "cine"),
                 ("cinematografico", "cine"), ("mas oscuro", "oscuro"), ("colores vivos", "vivo"),
                 ("mas colorido", "vivo"), ("estilo anime", "anime"), ("mas nitido", "nitido"),
                 ("desenfoca", "desenfoque"), ("borroso", "desenfoque")):
        if k in x:
            pasos.append({"op": "filtro", "nombre": v, "inicio": ini if k != "mas oscuro" else None,
                          "fin": fin if k != "mas oscuro" else None})
            break
    if "mas brillo" in x or "mas claro" in x or "mas brillante" in x or "aclara" in x:
        pasos.append({"op": "color", "brillo": 0.08, "contraste": 1.0, "saturacion": 1.0})
    if "mas contraste" in x:
        pasos.append({"op": "color", "brillo": 0, "contraste": 1.25, "saturacion": 1.0})
    if "mas saturado" in x or "mas saturacion" in x:
        pasos.append({"op": "color", "brillo": 0, "contraste": 1.0, "saturacion": 1.4})
    if "menos saturado" in x or "menos color" in x:
        pasos.append({"op": "color", "brillo": 0, "contraste": 1.0, "saturacion": 0.6})
    # audio
    if re.search(r"\b(sin sonido|sin audio|quita(le)? el (sonido|audio)|silencia|mute)\b", x):
        pasos.append({"op": "volumen", "factor": 0})
    elif re.search(r"\bsube (el )?(volumen|sonido|audio)|mas volumen|mas fuerte\b", x):
        pasos.append({"op": "volumen", "factor": 1.6})
    elif re.search(r"\bbaja (el )?(volumen|sonido|audio)|menos volumen|mas bajito\b", x):
        pasos.append({"op": "volumen", "factor": 0.55})
    mm = re.search(r"\b(?:ponle|pon|agrega|anade|mete|usa|con|quiero|busca|buscame|buscale|dame)\s+"
                   r"(?:la\s+|una\s+|de fondo\s+)?(?:musica|cancion|tema|rola)"
                   r"(?:\s+de fondo)?\s*(?:de\s+|que se llama\s+)?(.*)$", x)
    if mm:
        c = mm.group(1).strip(" .\"'")
        c = re.split(r"\b(y luego|y despues|y ponle|y hazlo|,)\b", c)[0].strip()
        pm = {"op": "musica", "original": 0.0 if "sin el audio" in x or "solo la musica" in x else 0.35}
        md = re.search(r"(?:desde|a partir de|empezando en|que empiece en)\s*(?:el|la)?\s*(minuto|segundo|min|seg)?\s*"
                       + T + r"\s*(minutos?|segundos?|min|seg|s)?", c)
        if md:
            v = _seg(md.group(2))
            if ((md.group(1) or "").startswith("min") or (md.group(3) or "").startswith("min")) and ":" not in md.group(2):
                v *= 60
            pm["desde"] = v
            c = (c[:md.start()] + c[md.end():]).strip()
        mp = re.search(r"(?:solo |solamente |nada mas |usa |con |en )?(?:el |la )?(coro|estribillo|drop|"
                       r"parte (?:mas )?(?:fuerte|buena|prendida|movida|famosa|conocida)|"
                       r"final de la cancion|el final|principio de la cancion|el principio)", c)
        if mp and "desde" not in pm:
            w = mp.group(1)
            pm["parte"] = "final" if "final" in w else ("inicio" if "principio" in w else "coro")
            c = (c[:mp.start()] + c[mp.end():]).strip()
        from tools import musica as MU
        modo = MU.modo_de_texto(c)
        if modo:
            pm["modo"] = modo
            c = re.sub(r"\b(?:en (?:version )?)?(?:slowed(?: \+? ?(?:and )?reverb)?|sped ?up|speed ?up|nightcore|"
                       r"con reverb|con eco|reverb|(?:mas )?lenta|acelerada|ralentizada)\b", " ", c).strip()
        mpar = re.match(r"\s*(?:algo |una |un )?(?:parecid[ao]s?|similar(?:es)?|al estilo de|estilo de|"
                        r"del estilo de|tipo|como)\s+(?:a\s+)?(?:la\s+de\s+|la\s+cancion\s+|el\s+tema\s+)?(.*)$", c)
        if mpar:
            pm["parecida"], c = True, mpar.group(1)
        c = re.sub(r"\s+(?:de la cancion|del tema)\s*$|^\s*(?:de|la)\s+", "", c).strip(" ,.")
        pm["cancion"] = c
        pasos.append(pm)
    if re.search(r"limpia(r)? el audio|quita(r|le)? el ruido|sin ruido|mejora(r)? el audio", x):
        pasos.append({"op": "limpiar_audio"})
    if re.search(r"(quita|corta|elimina)(le|r)? (los )?silencios|sin silencios", x):
        pasos.append({"op": "quitar_silencios"})
    # texto y subtítulos
    mt = re.search(r"(?:texto|titulo|escribe|pon(?:le)? que diga|que diga)\s*:?\s*[\"']([^\"']{1,80})[\"']", texto, re.I) \
        or re.search(r"(?:texto|titulo|escribe|que diga)\s*:?\s*[«“]([^»”]{1,80})[»”]", texto, re.I) \
        or re.search(r"(?:pon(?:le)? el texto|escribe|que diga)\s+(.{1,60}?)(?:\s+(?:al|en el|arriba|abajo|en)\b|$)",
                     texto, re.I)
    if not mt and re.search(r"encima de|arriba de|que (lo |la |le )?sig", x):
        mt = re.search(r"(?:pon(?:le|er)?|escribe|agrega(?:le)?)\s*(?:el texto|el nombre)?\s*[\"'«“]([^\"'»”]{1,40})[\"'»”]",
                       texto, re.I)
    sigue = mt and re.search(r"encima de|arriba de|sobre (la|el|su) (persona|chic|cabeza|personaje|hombre|mujer|"
                             r"nino|nina)|que (lo |la |le )?sig", x)
    if sigue and "subtitul" not in x:
        col = next((k for k in COLORES_RGB if k in x), "amarillo")
        per = 1 if re.search(r"\b(derecha|segund[ao]|otr[ao]) (persona|chic|personaje)?", x) else 0
        pasos.append({"op": "texto_sigue", "texto": mt.group(1).strip(), "inicio": ini if ini is not None else 0.0,
                      "fin": fin, "persona": per, "color": col})
        mt = None
    if re.search(r"(quita|corta|elimina)\w* (las |los )?(muletillas|eh+s?\b|este+s?\b|repeticiones)|sin muletillas", x):
        pasos.append({"op": "muletillas"})
    if mt and "subtitul" not in x:
        t0, t1 = (ini, fin) if ini is not None else (0.0, None)
        if "al final" in x:
            t0, t1 = max(0.0, dur - 3.0), None
        elif "al principio" in x or "al inicio" in x or "al empezar" in x:
            t0, t1 = 0.0, min(dur, 3.0)
        pos = "arriba" if "arriba" in x else ("centro" if "centro" in x or "en medio" in x else "abajo")
        tam = next((k for k in ("gigante", "grande", "chico", "pequeno") if k in x), "grande")
        col = next((k for k in ("amarillo", "rojo", "negro", "azul", "verde", "naranja", "rosa", "dorado", "morado")
                    if k in x), "blanco")
        pasos.append({"op": "texto", "texto": mt.group(1).strip(), "inicio": t0, "fin": t1, "posicion": pos,
                      "tamano": tam, "color": col})
    if "subtitul" in x and not re.search(r"\b(sin|quita)\w* (los )?subtitul", x):
        pasos.append({"op": "subtitulos"})
    # formato
    if re.search(r"\bvertical\b|tiktok|reels?\b|shorts?\b|(?<![\d:])9:16(?![\d:])", x) and \
            re.search(r"sig(a|ue|uiendo)|persona|quien habla|el que habla|la accion", x):
        pasos.append({"op": "seguir", "modo": "accion" if "accion" in x else "persona"})
    elif re.search(r"\bvertical\b|tiktok|reels?\b|shorts?\b|(?<![\d:])9:16(?![\d:])", x):
        pasos.append({"op": "formato", "tipo": "vertical",
                      "relleno": "recorte" if "recorta" in x or "sin bordes" in x or "pantalla completa" in x
                      else "desenfoque"})
    elif re.search(r"\bhorizontal\b|youtube|(?<![\d:])16:9(?![\d:])|apaisado", x):
        pasos.append({"op": "formato", "tipo": "horizontal", "relleno": "desenfoque"})
    elif re.search(r"\bcuadrado\b|(?<![\d:])1:1(?![\d:])", x):
        pasos.append({"op": "formato", "tipo": "cuadrado", "relleno": "desenfoque"})
    # imagen
    if re.search(r"\bgira|\brota|\bvoltea", x):
        ang = 180 if "180" in x or "de cabeza" in x else (270 if "izquierda" in x or "270" in x else 90)
        pasos.append({"op": "girar", "angulo": ang, "espejo": False})
    if "espejo" in x:
        pasos.append({"op": "girar", "angulo": 0, "espejo": True})
    if re.search(r"\bzoom\b|acerca(le)?\b|\bmas cerca\b", x) and "gif" not in x:
        mz = re.search(r"zoom\s*(?:de\s*)?(?:x\s?(\d(?:[.,]\d)?)|(\d(?:[.,]\d)?)\s?x\b)", x)
        fz = _seg(mz.group(1) or mz.group(2)) if mz else None
        pasos.append({"op": "zoom", "factor": fz if fz and 1 < fz < 4 else 1.3, "inicio": ini, "fin": fin})
    if "congela" in x or "freeze" in x:
        t = _num_cerca(x, r"(?:congela|freeze)") or 0.0
        pasos.append({"op": "congelar", "t": t, "duracion": 1.5})
    if "fundido" in x or "fade" in x or "desvanec" in x:
        e = 0.0 if ("al final" in x and "empez" not in x and "inicio" not in x and "principio" not in x) else 1.0
        s = 0.0 if (("al empezar" in x or "al inicio" in x or "al principio" in x) and "final" not in x) else 1.0
        pasos.append({"op": "fundido", "entrada": e, "salida": s})
    if "estabiliza" in x or "temblor" in x or "tiembla" in x:
        pasos.append({"op": "estabilizar"})
    if "comprim" in x or "mas ligero" in x or "pese menos" in x or "menos peso" in x:
        pasos.append({"op": "comprimir", "calidad": "media"})
    if re.search(r"\bune(lo)?\b|\bunir\b|\bjunta(lo)?\b|\bjuntar\b|\bpega(lo)? con\b", x):
        pasos.append({"op": "unir"})
    if re.search(r"\blogo\b|marca de agua", x):
        pos = ("abajo " if "abajo" in x else "arriba ") + ("izquierda" if "izquierda" in x else "derecha")
        pasos.append({"op": "logo", "posicion": pos})
    # otros archivos
    if re.search(r"\bmp3\b|extrae(r)? el audio|saca(le|r)? el audio|solo el audio", x):
        pasos.append({"op": "extraer_audio"})
    if re.search(r"\bgif\b", x):
        pasos.append({"op": "gif", "inicio": ini if ini is not None else 0.0, "fin": fin})
    if re.search(r"\bcaptura\b|screenshot|foto del", x):
        pasos.append({"op": "captura", "t": _num_cerca(x, r"(?:captura|screenshot|foto)") or 0.0})
    if re.search(r"\bdivide(lo)?\b|\bpartes\b|separa(lo)? en", x):
        mp = re.search(r"(\d+)\s*partes", x)
        mc = re.search(r"cada\s*" + T, x)
        pasos.append({"op": "dividir", "partes": int(mp.group(1)) if mp else None,
                      "cada": _seg(mc.group(1)) if mc else None})
    ins = _insercion(x, dur, ini, fin)
    if ins:          # lo demás que «sonó» parecido (zoom, fundido, foto del…, sin sonido) era parte de esta orden
        quitar = {"zoom", "fundido", "captura", "congelar", "recortar", "quitar", "filtro"}
        if ins[0]["op"] == "video_en" and ins[0].get("sonido") == "sin":
            quitar.add("volumen")
        if "logo" not in x:
            quitar.add("logo")
        if ins[0]["op"] == "efecto":
            quitar.discard("filtro")
        pasos = [p for p in pasos if p["op"] not in quitar] + ins
    return pasos


PALABRAS_T = {"fundido": r"fundid|desvanec|\bfade\b", "deslizar": r"desliz|slide|de lado|de costado",
              "zoom": r"\bzoom\b|acercamiento", "destello": r"destello|flash|blanco", "barrido": r"barrido|wipe",
              "circulo": r"circul", "pixeles": r"pixel", "ninguna": r"sin transicion|corte seco|de golpe y ya"}
EFECTO_P = {"destello": r"destello|flash", "sacudida": r"sacudid|temblor|que tiemble|shake",
            "zoom_golpe": r"zoom de golpe|golpe de zoom|zoom rapido|zoom fuerte", "glitch": r"glitch|falla|interferencia",
            "negro": r"a negro|fundido a negro|pantalla negra", "desenfoque": r"desenfoque rapido|borroso un momento"}


def _momentos(x):
    """Todos los segundos que se nombran: «en el segundo 20», «al 1:15», «a los 30 segundos», «en el minuto 2»."""
    out = []
    for m in re.finditer(r"(?:en el|en|al|a los|desde el|cuando (?:va|vaya) en el|para el)\s*"
                         r"(segundo|minuto|seg|s)?\s*" + T + r"\s*(segundos|seg|s|minutos?|min)?\b", x):
        v = _seg(m.group(2))
        if v is None:
            continue
        if (m.group(1) or "").startswith("min") or (m.group(3) or "").startswith("min"):
            if ":" not in m.group(2):
                v *= 60
        elif not m.group(1) and not m.group(3) and ":" not in m.group(2) and v > 600:
            continue
        out.append((m.start(), v))
    return out


def _insercion(x, dur, ini, fin):
    """«pon esta imagen en el segundo 20 con transición», «mete este video en el 0:30», «un destello en el 8»."""
    es_img = re.search(r"\b(imagen|imagenes|foto|fotos|meme|png|jpg|sticker|dibujo)\b", x)
    es_vid = (not es_img and re.search(r"\b(pon|ponle|mete|metele|agrega|agregale|inserta|insertale|anade)\w*\b", x)
              and re.search(r"\b(este|esta|otro|el otro|ese|mi otro)\s+(video|clip)\b|\bel clip\b", x))
    ts = [v for _, v in _momentos(x)]
    if ini is not None:
        ts = [ini] + [v for v in ts if abs(v - ini) > 0.01 and (fin is None or abs(v - fin) > 0.01)]
    if not ts:
        if "al final" in x:
            ts = [max(0.0, dur - 3.0)]
        elif re.search(r"al (principio|inicio|empezar|comenzar)", x):
            ts = [0.0]
    trans = next((k for k, r in PALABRAS_T.items() if re.search(r, x)), "auto")
    if es_img or es_vid:
        if not ts and not re.search(r"\b(pon|ponle|mete|metele|agrega|inserta)\w*\b", x):
            return []
        ts = ts or [0.0]
        if re.search(r"esquina", x):
            modo = "esquina"
        elif re.search(r"pantalla completa|toda la pantalla|que tape|completa", x):
            modo = "completa"
        elif re.search(r"pausa|pausando|deten|detenga|para el video|intercal|entre (las )?(partes|escenas)|"
                       r"se corte el video|corta el video", x):
            modo = "intercalar"
        elif re.search(r"encima|al centro|en el centro|recuadro|cuadrito|ventanita", x):
            modo = "encima"
        else:
            modo = "auto"
        pos = ("abajo " if "abajo" in x else "arriba ") + ("izquierda" if "izquierda" in x else "derecha")
        md = re.search(r"(?:por|durante|que dure|dure)\s*" + T + r"\s*(?:s\b|seg|segundos)", x)
        D = _seg(md.group(1)) if md else (fin - ini if ini is not None and fin is not None and fin > ini else None)
        pasos = []
        for i, t in enumerate(ts):
            p = {"op": "imagen" if es_img else "video_en", "t": t, "modo": modo, "transicion": trans,
                 "posicion": pos}
            if D:
                p["duracion"] = D
            if len(ts) > 1:
                p["cual"] = i + 1
            if es_vid:
                if re.search(r"sin (su )?(sonido|audio)", x):
                    p["sonido"] = "sin"
                elif re.search(r"con (su )?(sonido|audio)|que se escuche", x):
                    p["sonido"] = "solo"
            pasos.append(p)
        return pasos
    menciones = sorted((m.start(), k) for k, r in EFECTO_P.items() for m in re.finditer(r, x))
    if not menciones and re.search(r"\btransicion\b", x):
        generico = "destello" if trans in ("auto", "destello", "ninguna") else (
            "zoom_golpe" if trans == "zoom" else "negro" if trans == "fundido" else "destello")
        menciones = [(re.search(r"\btransicion\b", x).start(), generico)]
    if not (menciones and ts and re.search(r"\b(pon|ponle|mete|metele|agrega|agregale|haz|hazle|que haga|anade)\w*\b", x)):
        return []
    pasos = []
    for pos_t, t in (_momentos(x) or [(len(x), v) for v in ts]):
        antes = [k for p, k in menciones if p < pos_t]          # el efecto que dijo justo antes de ese momento
        pasos.append({"op": "efecto", "t": t, "tipo": antes[-1] if antes else menciones[0][1]})
    return pasos


def parece_orden(texto) -> bool:
    """¿Es una orden de edición concreta (y no "edítame un AMV")?"""
    try:
        return bool(entender_sin_ia(texto, 60.0))
    except Exception:  # noqa: BLE001
        return False


# ----------------------------------------------------------------------------
# la sesión de edición (versiones + deshacer)
# ----------------------------------------------------------------------------

class Sesion:
    def __init__(self, ruta):
        self.original = str(ruta)
        self.versiones = [str(ruta)]
        self.i = 0
        self.historial = []                 # lo que se hizo en cada versión
        self.extras = []                    # archivos aparte (mp3, gif…)
        self.carpeta = TRABAJO / re.sub(r"[^\w-]", "_", Path(ruta).stem)[:40]
        self.carpeta.mkdir(parents=True, exist_ok=True)

    @property
    def actual(self):
        return self.versiones[self.i]

    def _nueva(self):
        self._n = getattr(self, "_n", 0) + 1
        base = re.sub(r"[^\w-]", "_", Path(self.original).stem)[:30]
        return str(self.carpeta / f"{base}_{self._n:03d}.mp4")

    def _guardar_recursos(self, adjuntos):
        if not hasattr(self, "recursos"):
            self.recursos = []
        for a in adjuntos or ():
            a = str(a)
            if a and a not in self.recursos and a not in (self.original, self.actual) and os.path.exists(a):
                self.recursos.append(a)

    def _lista(self, ext):
        return [a for a in getattr(self, "recursos", []) if a.lower().endswith(ext)]

    def _resolver(self, p, ext, carpetas):
        """La imagen o el video que se pide: por número («cual»), por nombre («archivo») o el último que mandó."""
        lista = self._lista(ext)
        nombre = p.pop("archivo", None)
        cual = p.pop("cual", None)
        if nombre:
            n = _n(Path(str(nombre)).stem)
            for a in lista:
                if n and n in _n(Path(a).stem):
                    return a
            for c in carpetas:
                try:
                    for f in sorted(Path(c).glob("*")):
                        if f.suffix.lower() in ext and n and n in _n(f.stem):
                            return str(f)
                except OSError:
                    pass
        if cual is not None:
            try:
                k = int(float(cual)) - 1
                if 0 <= k < len(lista):
                    return lista[k]
            except (TypeError, ValueError):
                pass
        return lista[-1] if lista else None

    def entender(self, texto, llm_json=None, adjuntos=()):
        """-> (pasos, respuesta_de_la_ia)"""
        self._guardar_recursos(adjuntos)
        global _LLM_JSON
        _LLM_JSON = llm_json
        d = info(self.actual)
        pasos = entender_sin_ia(texto, d["dur"])
        if llm_json is not None and (not pasos or len(_n(texto).split()) >= 8):
            try:
                sistema = (PROMPT.replace("{dur}", str(round(d["dur"], 1))).replace("{w}", str(d["w"]))
                           .replace("{h}", str(d["h"])).replace("{audio}", "sí" if d["audio"] else "no")
                           .replace("{adjuntos}", self._describir_recursos())
                           .replace("{{", "{").replace("}}", "}"))
                r = llm_json(sistema, texto, 900) or {}
                lista = [p for p in (r.get("pasos") or []) if isinstance(p, dict) and
                         (p.get("op") in OPS or p.get("op") in EXTRAS or p.get("op") in CONTROL)]
                if lista or not pasos:
                    return lista, str(r.get("respuesta") or "")
            except Exception:  # noqa: BLE001
                pass
        return pasos, ""

    def _describir_recursos(self):
        im = self._lista(EXT_IMG)
        vi = self._lista(EXT_VID)
        partes = [f"imagen {i}: {Path(a).name}" for i, a in enumerate(im, 1)]
        partes += [f"video {i}: {Path(a).name}" for i, a in enumerate(vi, 1)]
        return ", ".join(partes) or "ninguno"

    def aplicar(self, pasos, adjuntos=(), progreso=None):
        """Hace los pasos uno tras otro. -> (hechos [str], errores [str], archivos_extra [ruta])"""
        hechos, errores, extra = [], [], []
        src = self.actual
        cambio = False
        hechos_orden = []
        for p in pasos:
            p = dict(p)
            op = p.pop("op")
            for k in ("inicio", "fin", "t", "duracion", "factor", "entrada", "salida", "cada", "desde"):
                if isinstance(p.get(k), str):          # la IA a veces manda «1:20» o «2x»
                    p[k] = _seg(p[k].lower().replace("x", "").replace("s", "").strip())
            if op in CONTROL and cambio:
                self.versiones = self.versiones[: self.i + 1] + [src]
                self.i = len(self.versiones) - 1
                cambio = False
            if op == "deshacer":
                if self.i > 0:
                    self.i -= 1
                    hechos.append("deshice el último cambio")
                else:
                    errores.append("no hay nada que deshacer")
                src = self.actual
                continue
            if op == "rehacer":
                if self.i < len(self.versiones) - 1:
                    self.i += 1
                    hechos.append("rehice el cambio")
                else:
                    errores.append("no hay nada que rehacer")
                src = self.actual
                continue
            if op == "original":
                self.i = 0
                hechos.append("volví al video original")
                src = self.actual
                continue
            if progreso:
                progreso(f"Haciendo: {op.replace('_', ' ')}…")
            try:
                if op in EXTRAS:
                    p = {k: v for k, v in p.items() if v is not None}
                    ruta, que = EXTRAS[op](src, self.carpeta, **p)
                    extra.append(ruta)
                    self.extras.append(ruta)
                    hechos.append(que)
                    continue
                fn = OPS[op]
                p = {k: v for k, v in p.items() if v is not None or k in ("fin",)}
                if op == "unir":
                    p["otros"] = [a for a in adjuntos if str(a).lower().endswith((".mp4", ".mov", ".mkv", ".avi",
                                                                                    ".webm", ".m4v"))]
                if op in ("imagen", "video_en"):
                    self._guardar_recursos(adjuntos)
                    from tools import biblioteca as BIB
                    if op == "imagen":
                        if isinstance(p.get("imagen"), (int, float)) or str(p.get("imagen", "")).isdigit():
                            p["cual"] = p.pop("imagen")
                        p["imagen"] = self._resolver(p, EXT_IMG, (BIB.CARPETA_IMAGENES, BIB.CARPETA_GIFS,
                                                                  BIB.CARPETA_PERSONAJES))
                    else:
                        if isinstance(p.get("video"), (int, float)) or str(p.get("video", "")).isdigit():
                            p["cual"] = p.pop("video")
                        p["video"] = self._resolver(p, EXT_VID, (BIB.CARPETA_MINIVIDEOS, BIB.CARPETA_VIDEOS))
                if op == "logo":
                    p["imagen"] = next((a for a in adjuntos if str(a).lower().endswith((".png", ".jpg", ".jpeg",
                                                                                         ".webp"))), None)
                if op == "musica":
                    aud = next((a for a in adjuntos if str(a).lower().endswith((".mp3", ".wav", ".m4a", ".ogg",
                                                                                 ".flac"))), None)
                    if aud:
                        p["ruta"] = aud
                import inspect
                validos = set(inspect.signature(fn).parameters) - {"src", "dst"}
                p = {k: v for k, v in p.items() if k in validos}
                dst = self._nueva()
                que = fn(src, dst, **p)
                src = dst
                cambio = True
                hechos.append(que)
                hechos_orden.append(que)
            except Exception as e:  # noqa: BLE001
                errores.append(f"{op.replace('_', ' ')}: {e}")
        if cambio:                  # toda la orden = UNA versión (así «deshacer» la quita entera)
            self.versiones = self.versiones[: self.i + 1] + [src]
            self.i = len(self.versiones) - 1
            self.historial = self.historial[: self.i - 1] + [", ".join(hechos_orden)]
        return hechos, errores, extra


AYUDA = ("🛠️ Dime con tus palabras qué le cambio al video, por ejemplo:\n"
         "• «quita los primeros 5 segundos» · «deja solo del 0:10 al 0:40» · «quita del 1:00 al 1:15»\n"
         "• «cámara lenta del 5 al 8» · «x2» · «al revés» · «congela en el segundo 12» · «zoom del 3 al 6»\n"
         "• «en blanco y negro» · «look de cine» · «más brillo» · «más saturado» · «vintage»\n"
         "• «ponle el texto \"EL CAMPEÓN\" al final arriba» · «ponle subtítulos»\n"
         "• «ponle música Hora Cero de Myke Towers» · «…solo el coro» · «…desde el minuto 1:10» · «sin sonido»\n"
         "  (la busco en tu carpeta musica/, en Descargas y en Música; o mándamela con 📎)\n"
         "• «limpia el audio» · «quita los silencios»\n"
         "• «hazlo vertical para TikTok» · «gíralo» · «estabilízalo» · «fundido al empezar y al final»\n"
         "• «únelo con este» (mándame el otro con 📎) · «ponle mi logo» (con 📎) · «comprímelo»\n"
         "• «hazme un GIF del 2 al 5» · «sácale el audio en mp3» · «captura del segundo 8» · «divídelo en 3 partes»\n"
         "• «pon esta imagen en el segundo 20 con transición» (con 📎) · «en la esquina» · «pausando el video»\n"
         "• «mete este video en el 0:30» (con 📎) · «ponle un destello en el segundo 8» · «una sacudida en el 12»\n"
         "• «deshacer» · «rehacer» · «vuelve al original»\n"
         "Puedes pedir varias cosas a la vez: «quita los primeros 3 segundos, ponlo en blanco y negro y ponle música».")
