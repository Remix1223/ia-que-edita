"""
Meter IMÁGENES y VIDEOS en el segundo exacto que digas, con transición, y efectos de transición en un momento.

    from tools import insertar as INS
    INS.imagen("video.mp4", "out.mp4", "foto.png", t=20, duracion=3, modo="completa", transicion="auto")
    INS.video("video.mp4", "out.mp4", "meme.mp4", t=12, modo="intercalar", transicion="deslizar")
    INS.efecto("video.mp4", "out.mp4", t=8, tipo="destello")

Modos (cómo sale la imagen o el video):
    completa    tapa toda la pantalla (el sonido del video sigue). Imagen: fondo desenfocado + zoom lento
    encima      un recuadro grande al centro, con borde blanco
    esquina     chiquito en una esquina (posicion: "arriba derecha", "abajo izquierda", …)
    intercalar  el video se PAUSA: entra la imagen/el clip con transición y después sigue el video
    auto        lo que se vea mejor (imagen -> completa ; video -> intercalar)

Transiciones: auto · fundido · deslizar · zoom · destello · barrido · circulo · pixeles · ninguna
Efectos en un momento: destello · sacudida · zoom_golpe · glitch · desenfoque · negro
"""
import os
import re
import subprocess

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # noqa: BLE001
    FFMPEG = "ffmpeg"

VIDEO_OUT = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
AUDIO_OUT = ["-c:a", "aac", "-b:a", "192k"]
EXT_IMAGEN = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
EXT_VIDEO = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")

# transición pedida -> transición de ffmpeg (xfade) cuando el video se pausa (modo intercalar)
XFADE = {"fundido": "fade", "deslizar": "slideleft", "zoom": "zoomin", "destello": "fadewhite",
         "barrido": "wipeleft", "circulo": "circleopen", "pixeles": "pixelize", "negro": "fadeblack",
         "suave": "smoothleft", "radial": "radial"}
NOMBRE_TRANS = {"fundido": "fundido", "deslizar": "deslizando", "zoom": "con zoom", "destello": "con destello",
                "barrido": "con barrido", "circulo": "en círculo", "pixeles": "con píxeles", "ninguna": "directo"}


# ----------------------------------------------------------------------------- utilidades

def info(ruta) -> dict:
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
            d["fps"] = float(m.group(1))
        except ValueError:
            pass
    rot = re.search(r"rotate\s*:\s*(-?\d+)|rotation of (-?[\d.]+)", t)
    if rot and abs(int(float(rot.group(1) or rot.group(2)))) in (90, 270):
        d["w"], d["h"] = d["h"], d["w"]
    return d


def _correr(args, timeout=3600):
    r = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y"] + [str(a) for a in args],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: " + (r.stderr.strip().splitlines() or ["error"])[-1][:220])


def _medidas(src):
    d = info(src)
    if not d["w"]:
        raise RuntimeError("no pude leer el video")
    W, H = d["w"] // 2 * 2, d["h"] // 2 * 2
    F = int(round(d["fps"])) if 10 <= d["fps"] <= 60 else 30
    return d, W, H, F


def _num(v, defecto):
    try:
        return float(v)
    except (TypeError, ValueError):
        return defecto


def _trans(transicion, modo):
    t = (transicion or "auto").lower()
    t = {"fade": "fundido", "desvanecer": "fundido", "slide": "deslizar", "lado": "deslizar", "flash": "destello",
         "wipe": "barrido", "circular": "circulo", "pixel": "pixeles", "pixelado": "pixeles",
         "sin": "ninguna", "corte": "ninguna", "seco": "ninguna"}.get(t, t)
    if t not in XFADE and t not in ("auto", "ninguna"):
        t = "auto"
    if t == "auto":                      # «lo que se vea mejor»
        t = "zoom" if modo in ("completa", "intercalar") else "zoom"
    return t


def _esquina(posicion, W, H, margen=0.04):
    p = (posicion or "arriba derecha").lower()
    x = f"W-w-{int(W * margen)}" if "derecha" in p else (f"{int(W * margen)}" if "izquierda" in p else "(W-w)/2")
    y = f"H-h-{int(H * margen)}" if "abajo" in p else (f"{int(H * margen)}" if "arriba" in p else "(H-h)/2")
    return x, y


# ----------------------------------------------------------------------------- capa (imagen o clip) ya armada

def _capa_imagen(modo, W, H, F, D, trans, tamano):
    """Filtros para [1:v] (imagen en bucle) -> capa con transparencia, que dura D segundos."""
    td = min(0.45, D / 3)
    n = max(1, int(D * F))
    if modo in ("completa", "intercalar"):
        cad = (f"[1:v]format=rgb24,split=2[ia][ib];"
               f"[ia]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=22:5,"
               f"eq=brightness=-0.12[ibg];"
               f"[ib]scale={W}:{H}:force_original_aspect_ratio=decrease[ifg];"
               f"[ibg][ifg]overlay=(W-w)/2:(H-h)/2,scale={W * 2}:{H * 2},")
        if trans == "zoom" and modo == "completa":        # entra grande y se asienta, luego zoom lento
            n0 = max(1, int(0.5 * F))
            z = f"if(lt(on\\,{n0})\\,1.25-0.25*on/{n0}\\,1+0.08*(on-{n0})/{n})"
        else:                                             # zoom lento (Ken Burns)
            z = f"1+0.08*on/{n}"
        cad += (f"zoompan=z='{z}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={F},"
                f"setsar=1,format=yuva420p")
    else:
        if modo == "encima":
            maxw, maxh = W * (tamano or 0.72), H * 0.62
            borde = max(4, int(min(W, H) * 0.012))
        else:                                             # esquina
            maxw, maxh = W * (tamano or 0.32), H * 0.32
            borde = max(3, int(min(W, H) * 0.008))
        cad = (f"[1:v]format=rgba,scale='trunc(iw*min({maxw:.0f}/iw\\,{maxh:.0f}/ih)/2)*2':-2,"
               f"pad=iw+{2 * borde}:ih+{2 * borde}:{borde}:{borde}:color=white,fps={F},setsar=1")
        if trans == "zoom":                               # «pop»: crece rápido y rebota un poquito
            cad += (",scale=w='trunc(iw*if(lt(t\\,0.22)\\,0.5+2.6*t\\,if(lt(t\\,0.32)\\,1.07-0.7*(t-0.22)\\,1))/2)*2'"
                    ":h=-2:eval=frame")
        cad += ",format=yuva420p"
    if trans != "ninguna":
        cad += f",fade=t=in:st=0:d={td:.2f}:alpha=1"
    cad += f",fade=t=out:st={max(0.0, D - td):.2f}:d={td:.2f}:alpha=1"
    return cad


def _capa_clip(modo, W, H, F, D, trans, tamano, inicio_clip=0.0):
    td = min(0.4, D / 3)
    base = f"[1:v]trim=start={inicio_clip:.3f}:duration={D:.3f},setpts=PTS-STARTPTS,fps={F},"
    if modo in ("completa", "intercalar"):
        cad = (base + f"split=2[ca][cb];[ca]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
               f"boxblur=22:5,eq=brightness=-0.12[cbg];[cb]scale={W}:{H}:force_original_aspect_ratio=decrease[cfg];"
               f"[cbg][cfg]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuva420p")
    else:
        maxw, maxh = (W * (tamano or 0.7), H * 0.6) if modo == "encima" else (W * (tamano or 0.34), H * 0.34)
        borde = max(3, int(min(W, H) * 0.01))
        cad = (base + f"scale='trunc(iw*min({maxw:.0f}/iw\\,{maxh:.0f}/ih)/2)*2':-2,"
               f"pad=iw+{2 * borde}:ih+{2 * borde}:{borde}:{borde}:color=white,setsar=1")
        if trans == "zoom":
            cad += (",scale=w='trunc(iw*if(lt(t\\,0.22)\\,0.5+2.6*t\\,if(lt(t\\,0.32)\\,1.07-0.7*(t-0.22)\\,1))/2)*2'"
                    ":h=-2:eval=frame")
        cad += ",format=yuva420p"
    if trans != "ninguna":
        cad += f",fade=t=in:st=0:d={td:.2f}:alpha=1"
    cad += f",fade=t=out:st={max(0.0, D - td):.2f}:d={td:.2f}:alpha=1"
    return cad


def _encima(src, dst, entrada_extra, capa, modo, W, H, F, T, D, trans, posicion, audio_cad=None):
    """Pone la capa sobre el video entre T y T+D (el video sigue corriendo debajo)."""
    if modo in ("completa", "intercalar"):
        x0, y0 = "0", "0"
    elif modo == "encima":
        x0, y0 = "(W-w)/2", "(H-h)/2"
    else:
        x0, y0 = _esquina(posicion, W, H)
    x = x0
    if trans == "deslizar":                                   # entra desde la derecha
        x = f"({x0})+W*max(0\\,1-(t-{T:.3f})/0.35)"
    cad = capa + f",setpts=PTS-STARTPTS+{T:.3f}/TB[capa];"
    cad += f"[0:v]fps={F},setsar=1[base];"
    cad += (f"[base][capa]overlay=x='{x}':y='{y0}':eof_action=pass:"
            f"enable='between(t\\,{T:.3f}\\,{T + D:.3f})'")
    if trans == "destello":                                   # flash blanco al entrar
        cad += (f"[o1];color=c=white:s={W}x{H}:d=0.35:r={F},format=yuva420p,"
                f"fade=t=out:st=0:d=0.35:alpha=1,setpts=PTS-STARTPTS+{T:.3f}/TB[fl];"
                f"[o1][fl]overlay=eof_action=pass:enable='between(t\\,{T:.3f}\\,{T + 0.35:.3f})'")
    cad += "[vo]"
    args = ["-i", src] + entrada_extra
    mapa = ["-map", "[vo]"]
    if audio_cad:
        cad += ";" + audio_cad
        mapa += ["-map", "[ao]"]
        sal_a = AUDIO_OUT
    else:
        mapa += ["-map", "0:a?"]
        sal_a = ["-c:a", "copy"]
    _correr(args + ["-filter_complex", cad] + mapa + VIDEO_OUT + sal_a + [dst])


def _intercalar(src, dst, entrada_extra, capa, W, H, F, T, D, trans, audio_capa):
    """El video se PAUSA en T: entra la capa (D s) con transición y después sigue el video."""
    d = info(src)
    dur = d["dur"]
    td = min(0.6, D / 3)
    T = max(0.0, min(T, dur))
    if dur - T < td + 0.1:
        T = dur                                    # al final del video
    elif T < td + 0.1:
        T = 0.0                                    # al principio
    tr = XFADE.get(trans, "fade") if trans != "ninguna" else None
    tr_salida = "fade" if trans in ("zoom", "destello", "pixeles", "circulo") else tr
    args = ["-i", src] + entrada_extra
    tiene_a = d["audio"]
    if not tiene_a:
        args += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
    a_main = "[0:a]" if tiene_a else f"[{2 if entrada_extra else 1}:a]"
    norm = f"fps={F},scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p"
    afmt = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo"
    cad = capa + ",format=yuv420p[mid];"           # la capa ya mide W x H en este modo
    partes_v, partes_a = [], []
    if T > td + 0.1:
        cad += f"[0:v]trim=0:{T:.3f},setpts=PTS-STARTPTS,{norm}[va];"
        cad += f"{a_main}atrim=0:{T:.3f},asetpts=PTS-STARTPTS,{afmt}[aa];"
        partes_v.append(("va", T))
        partes_a.append("aa")
    partes_v.append(("mid", D))
    cad += f"{audio_capa},{afmt}[am];"
    partes_a.append("am")
    if dur - T > td + 0.1:
        cad += f"[0:v]trim=start={T:.3f},setpts=PTS-STARTPTS,{norm}[vb];"
        cad += f"{a_main}atrim=start={T:.3f},asetpts=PTS-STARTPTS,{afmt}[ab];"
        partes_v.append(("vb", dur - T))
        partes_a.append("ab")
    # video: xfade en cada unión
    actual, largo = partes_v[0]
    for i, (nombre, dur_p) in enumerate(partes_v[1:], 1):
        sale = f"x{i}"
        t_usar = tr if nombre == "mid" else tr_salida
        if t_usar:
            cad += (f"[{actual}][{nombre}]xfade=transition={t_usar}:duration={td:.3f}:"
                    f"offset={max(0.0, largo - td):.3f}[{sale}];")
            largo = largo + dur_p - td
        else:
            cad += f"[{actual}][{nombre}]concat=n=2:v=1:a=0[{sale}];"
            largo += dur_p
        actual = sale
    cad += f"[{actual}]null[vo];"
    # audio: cruce suave en cada unión (mismo largo que el video)
    a_act = partes_a[0]
    for i, nombre in enumerate(partes_a[1:], 1):
        sale = f"y{i}"
        if tr:
            cad += f"[{a_act}][{nombre}]acrossfade=d={td:.3f}[{sale}];"
        else:
            cad += f"[{a_act}][{nombre}]concat=n=2:v=0:a=1[{sale}];"
        a_act = sale
    cad += f"[{a_act}]anull[ao]"
    _correr(args + ["-filter_complex", cad, "-map", "[vo]", "-map", "[ao]"] + VIDEO_OUT + AUDIO_OUT + [dst])


# ----------------------------------------------------------------------------- lo que usa el editor

def imagen(src, dst, ruta_imagen, t=0.0, duracion=3.0, modo="auto", transicion="auto", posicion="arriba derecha",
           tamano=None):
    if not ruta_imagen or not os.path.exists(ruta_imagen):
        raise RuntimeError("mándame con 📎 la imagen que quieres poner")
    d, W, H, F = _medidas(src)
    modo = (modo or "auto").lower()
    modo = {"auto": "completa", "pantalla completa": "completa", "toda": "completa", "centro": "encima",
            "recuadro": "encima", "pausa": "intercalar", "insertar": "intercalar", "entre": "intercalar"}.get(modo, modo)
    if modo not in ("completa", "encima", "esquina", "intercalar"):
        modo = "completa"
    D = max(0.8, min(30.0, _num(duracion, 3.0)))
    T = max(0.0, min(_num(t, 0.0), d["dur"] if modo == "intercalar" else max(0.0, d["dur"] - 0.3)))
    if modo != "intercalar":
        D = min(D, max(0.8, d["dur"] - T))
    tr = _trans(transicion, modo)
    tam = _num(tamano, None) if tamano is not None else None
    if tam is not None and tam > 1:
        tam = tam / 100.0
    capa = _capa_imagen(modo, W, H, F, D, tr, tam)
    extra = ["-loop", "1", "-framerate", str(F), "-t", f"{D:.3f}", "-i", ruta_imagen]
    if modo == "intercalar":
        _intercalar(src, dst, extra, capa, W, H, F, T, D, tr,
                    f"anullsrc=r=44100:cl=stereo,atrim=0:{D:.3f}")
    else:
        _encima(src, dst, extra, capa, modo, W, H, F, T, D, tr, posicion)
    donde = {"completa": "a pantalla completa", "encima": "encima, al centro", "esquina": f"en la esquina {posicion}",
             "intercalar": "pausando el video"}[modo]
    return f"imagen en el {_mmss(T)} por {D:.1f} s ({donde}, {NOMBRE_TRANS.get(tr, tr)})"


def video(src, dst, ruta_video, t=0.0, duracion=None, modo="auto", transicion="auto", posicion="abajo derecha",
          sonido="auto", tamano=None, desde=0.0):
    if not ruta_video or not os.path.exists(ruta_video):
        raise RuntimeError("mándame con 📎 el video que quieres meter")
    d, W, H, F = _medidas(src)
    dc = info(ruta_video)
    modo = (modo or "auto").lower()
    modo = {"auto": "intercalar", "pantalla completa": "completa", "centro": "encima", "recuadro": "encima",
            "pausa": "intercalar", "insertar": "intercalar", "entre": "intercalar"}.get(modo, modo)
    if modo not in ("completa", "encima", "esquina", "intercalar"):
        modo = "intercalar"
    desde = max(0.0, _num(desde, 0.0))
    D = _num(duracion, None) or (dc["dur"] - desde)
    D = max(0.5, min(D, dc["dur"] - desde, 120.0))
    T = max(0.0, min(_num(t, 0.0), d["dur"] if modo == "intercalar" else max(0.0, d["dur"] - 0.3)))
    if modo != "intercalar":
        D = min(D, max(0.5, d["dur"] - T))
    tr = _trans(transicion, modo)
    tam = _num(tamano, None) if tamano is not None else None
    if tam is not None and tam > 1:
        tam = tam / 100.0
    capa = _capa_clip(modo, W, H, F, D, tr, tam, desde)
    extra = ["-i", ruta_video]
    son = (sonido or "auto").lower()
    if modo == "intercalar":
        a_clip = (f"[1:a]atrim=start={desde:.3f}:duration={D:.3f},asetpts=PTS-STARTPTS" if dc["audio"] and son != "sin"
                  else f"anullsrc=r=44100:cl=stereo,atrim=0:{D:.3f}")
        _intercalar(src, dst, extra, capa, W, H, F, T, D, tr, a_clip)
    else:
        audio_cad = None
        if dc["audio"] and son != "sin" and d["audio"]:
            if son == "auto":
                son = "solo" if modo == "completa" else "mezclar"
            ms = int(T * 1000)
            principal = (f"[0:a]volume=enable='between(t\\,{T:.3f}\\,{T + D:.3f})':volume=0.15[am];" if son == "solo"
                         else "[0:a]anull[am];")
            audio_cad = (principal + f"[1:a]atrim=start={desde:.3f}:duration={D:.3f},asetpts=PTS-STARTPTS,"
                         f"afade=t=in:d=0.2,afade=t=out:st={max(0.0, D - 0.3):.2f}:d=0.3,adelay={ms}|{ms}[ac];"
                         "[am][ac]amix=inputs=2:duration=first:normalize=0[ao]")
        _encima(src, dst, extra, capa, modo, W, H, F, T, D, tr, posicion, audio_cad)
    donde = {"completa": "a pantalla completa", "encima": "encima, al centro", "esquina": f"en la esquina {posicion}",
             "intercalar": "pausando el video"}[modo]
    return f"video en el {_mmss(T)} por {D:.1f} s ({donde}, {NOMBRE_TRANS.get(tr, tr)})"


EFECTOS = ("destello", "sacudida", "zoom_golpe", "glitch", "desenfoque", "negro")


def efecto(src, dst, t=0.0, tipo="destello", duracion=None):
    """Un golpe visual corto en el segundo t (sirve como transición dentro del mismo video)."""
    d, W, H, F = _medidas(src)
    tipo = (tipo or "destello").lower().replace(" ", "_")
    tipo = {"flash": "destello", "temblor": "sacudida", "shake": "sacudida", "zoom": "zoom_golpe",
            "golpe": "zoom_golpe", "borroso": "desenfoque", "fundido_negro": "negro"}.get(tipo, tipo)
    if tipo not in EFECTOS:
        tipo = "destello"
    D = max(0.15, min(2.0, _num(duracion, 0.4 if tipo in ("destello", "zoom_golpe") else 0.6)))
    T = max(0.0, min(_num(t, 0.0), d["dur"] - 0.1))
    a, b = T, min(d["dur"], T + D)
    en = f"enable='between(t\\,{a:.3f}\\,{b:.3f})'"
    if tipo == "destello":
        vf = (f"[0:v]setsar=1[b];color=c=white:s={W}x{H}:d={D:.3f}:r={F},format=yuva420p,"
              f"fade=t=out:st=0:d={D:.3f}:alpha=1,setpts=PTS-STARTPTS+{a:.3f}/TB[f];"
              f"[b][f]overlay=eof_action=pass:{en}[vo]")
    elif tipo == "negro":
        mitad = D / 2
        vf = (f"[0:v]setsar=1[b];color=c=black:s={W}x{H}:d={D:.3f}:r={F},format=yuva420p,"
              f"fade=t=in:st=0:d={mitad:.3f}:alpha=1,fade=t=out:st={mitad:.3f}:d={mitad:.3f}:alpha=1,"
              f"setpts=PTS-STARTPTS+{a:.3f}/TB[f];[b][f]overlay=eof_action=pass:{en}[vo]")
    elif tipo == "sacudida":
        amp = max(6, int(W * 0.025))
        vf = (f"[0:v]scale={W + 2 * amp}:{H + 2 * amp},crop={W}:{H}:"
              f"x='{amp}+if(between(t\\,{a:.3f}\\,{b:.3f})\\,{amp}*sin(t*70)\\,0)':"
              f"y='{amp}+if(between(t\\,{a:.3f}\\,{b:.3f})\\,{amp}*cos(t*55)\\,0)',setsar=1[vo]")
    elif tipo == "zoom_golpe":                         # acerca de golpe y vuelve
        z = f"if(between(t\\,{a:.3f}\\,{b:.3f})\\,1+0.25*sin(PI*(t-{a:.3f})/{D:.3f})\\,1)"
        vf = (f"[0:v]scale=w='trunc({W}*{z}/2)*2':h='trunc({H}*{z}/2)*2':eval=frame,"
              f"crop={W}:{H}:(iw-{W})/2:(ih-{H})/2,setsar=1[vo]")
    elif tipo == "glitch":
        k = max(4, int(W * 0.012))
        vf = (f"[0:v]split=2[b][g];[g]rgbashift=rh={k}:bh=-{k}:gv={k // 2},noise=alls=40:allf=t[gg];"
              f"[b][gg]overlay={en}[vo]")
    else:                                               # desenfoque
        vf = f"[0:v]split=2[b][g];[g]boxblur=18:3[gg];[b][gg]overlay={en}[vo]"
    _correr(["-i", src, "-filter_complex", vf, "-map", "[vo]", "-map", "0:a?"] + VIDEO_OUT + ["-c:a", "copy", dst])
    return f"efecto {tipo.replace('_', ' ')} en el {_mmss(T)}"


def _mmss(s):
    s = max(0.0, float(s))
    return f"{int(s // 60)}:{s % 60:04.1f}" if s >= 60 else f"segundo {s:.1f}".replace(".0", "")
