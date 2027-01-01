"""
MOTOR DE RENDER: convierte un Proyecto (proyecto.json) en UN solo comando de ffmpeg.

    from tools import motor_render as MR
    ruta = MR.preview(proyecto)                 # rápido, baja resolución, en proyectos/<nombre>/preview.mp4
    ruta = MR.render_final(proyecto, "videos_generados/mi_edit.mp4")   # calidad completa, usa la GPU si hay

Nunca dice que salió bien si no salió: si ffmpeg falla o el archivo no tiene la duración esperada lanza ErrorRender
con el motivo. Reutiliza editor_libre (texto en PNG, encuadre, filtros de color) y modo_amv.codificador() (GPU).
"""
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

import numpy as np

from tools import editor_libre as EL
from tools.proyecto import TRANSICIONES, ErrorEdicion, Proyecto, info_medio

FFMPEG = EL.FFMPEG
SR = 48000
PREVIEW_LADO = 360          # lado corto del preview (360x640 en vertical)
PREVIEW_FPS = 24


class ErrorRender(ErrorEdicion):
    """El render falló. El mensaje dice por qué."""


def _f(x):
    return f"{float(x):.3f}"


# ----------------------------------------------------------------------------- piezas del grafo
def _filtro_golpe(tipo, dur, intensidad, W, H, e=None):
    """Filtro para un tramo YA recortado (su t empieza en 0). Devuelve cadena de filtros (V->V, mismo tamaño)."""
    k = float(intensidad)
    if tipo.startswith("lut_"):                         # color del estilo (LUT 3D) + nitidez suave
        from tools import luts
        return luts.filtro(tipo[4:], k, min(W, H) / 1080, (e or {}).get("calido", 0.0), (e or {}).get("sat", 1.0))
    D = max(0.05, float(dur))
    if tipo == "destello":
        return f"eq=brightness='{0.85 * k:.3f}*max(0\\,1-t/{D:.3f})':eval=frame"
    if tipo == "negro":
        return "drawbox=c=black:t=fill"
    if tipo == "fundido_negro":                         # se oscurece y se queda en negro hasta el final del tramo
        return f"fade=t=out:st=0:d={min(0.8, D * 0.45):.3f}:color=black"
    if tipo == "vineta":
        return f"vignette=angle={min(1.3, 0.45 + 0.35 * k):.3f}"
    if tipo == "motion_blur":
        n = max(2, min(8, int(round(3 * k)) + 1))
        return f"tmix=frames={n}"
    if tipo == "desenfoque":
        r = max(2, int(10 * k * min(W, H) / 1080))
        return f"boxblur={r}:1"
    if tipo == "glitch":
        s = max(2, int(10 * k * W / 1080))
        return f"rgbashift=rh={s}:bh=-{s}:gv={max(1, s // 2)},noise=alls={int(18 * k)}:allf=t"
    if tipo == "sacudida":
        m = 1.0 + 0.08 * k
        return (f"scale={int(W * m) // 2 * 2}:{int(H * m) // 2 * 2},"
                f"crop={W}:{H}:x='(iw-ow)/2+(iw-ow)/2*sin(t*55)':y='(ih-oh)/2+(ih-oh)/2*cos(t*47)'")
    if tipo == "zoom":
        m = 1.0 + 0.25 * k
        return f"scale={int(W * m) // 2 * 2}:{int(H * m) // 2 * 2},crop={W}:{H}"
    if tipo == "zoom_golpe":
        z = f"(1+{0.3 * k:.3f}*max(0\\,1-t/{D:.3f}))"
        return (f"scale=w='trunc({W}*{z}/2)*2':h='trunc({H}*{z}/2)*2':eval=frame,"
                f"crop={W}:{H}:(iw-{W})/2:(ih-{H})/2")
    filtro = EL.FILTROS.get(tipo)
    if filtro:
        return filtro
    raise ErrorRender(f"el motor no sabe dibujar el efecto «{tipo}»")


def _y_texto(posicion, H, centrar=False):
    """centrar=True: el lienzo trae margen (brillo del neón), así que se coloca por su CENTRO en esa altura."""
    if centrar:
        return {"arriba": f"{int(H * 0.17)}-h/2", "centro": "(H-h)/2", "abajo": f"{int(H * 0.78)}-h/2"}.get(
            posicion, "(H-h)/2")
    return {"arriba": f"{int(H * 0.10)}", "centro": "(H-h)/2", "abajo": f"{int(H * 0.72)}"}.get(posicion, "(H-h)/2")


def _png_texto(t, W, cache: Path) -> Path:
    clave = hashlib.md5(json.dumps([t["texto"], t["tamano"], t["color"], t["fuente"], W]).encode()).hexdigest()[:12]
    ruta = cache / f"txt_{clave}.png"
    if not ruta.exists():
        img = EL._texto_png(t["texto"], W, t["tamano"], t["color"], t["fuente"])
        img.save(ruta)
    return ruta


def _lista_subtitulos(p: Proyecto, W, H, cache: Path) -> Path:
    """Arma un archivo concat de ffmpeg: cada frase es un PNG W x 30% de H (transparente, texto centrado) con su
    duración; los huecos son un PNG vacío. Así 300 frases son UNA entrada y un solo overlay."""
    from PIL import Image
    est = p.d.get("estilo_subtitulos") or {}
    alto = int(H * 0.30) // 2 * 2
    vacio = cache / f"sub_vacio_{W}x{alto}.png"
    if not vacio.exists():
        Image.new("RGBA", (W, alto), (0, 0, 0, 0)).save(vacio)
    lineas, t = [], 0.0

    def poner(ruta, dur):
        ruta_s = str(ruta).replace("\\", "/").replace("'", "'\\''")
        lineas.append(f"file '{ruta_s}'\nduration {dur:.3f}")

    colores = est.get("colores") or []                      # «palabra a palabra» de YouTuber: un color cada una
    for i, s in enumerate(sorted(p.pistas["subtitulos"], key=lambda x: x["en"])):
        if s["en"] < t - 0.01:                                  # se pisa con la anterior: empieza al acabar ella
            recorte = t - s["en"]
            s = dict(s, en=t, dur=s["dur"] - recorte)
            if s["dur"] < 0.05:
                continue
        if s["en"] > t + 0.001:
            poner(vacio, s["en"] - t)
        d = dict(texto=s["texto"], tamano=est.get("tamano", "mediano"), color=colores[i % len(colores)] if colores else est.get("color", "blanco"),
                 fuente=est.get("fuente", "anton"))
        if colores:
            d["contorno"] = 7
        clave = hashlib.md5(json.dumps([d, W, alto]).encode()).hexdigest()[:12]
        ruta = cache / f"sub_{clave}.png"
        if not ruta.exists():
            img = EL._texto_png(d["texto"], W, d["tamano"], d["color"], d["fuente"], contorno=d.get("contorno", 14))
            lienzo = Image.new("RGBA", (W, alto), (0, 0, 0, 0))
            img.thumbnail((W, alto))
            lienzo.alpha_composite(img, ((W - img.width) // 2, (alto - img.height) // 2))
            lienzo.save(ruta)
        poner(ruta, s["dur"])
        t = s["en"] + s["dur"]
    poner(vacio, max(0.1, p.duracion() - t + 0.5))
    lineas.append(f"file '{str(vacio).replace(chr(92), '/')}'")       # el concat necesita repetir el último
    lista = cache / "subtitulos.txt"
    lista.write_text("ffconcat version 1.0\n" + "\n".join(lineas) + "\n", encoding="utf-8")
    return lista


VERSION_DETRAS = 3


def _secuencia_detras(p, t, W, H, fps, cache: Path):
    """Texto DETRÁS de la persona: cuadro a cuadro, a las letras se les quita la silueta de la persona en ese
    cuadro del video final. -> (lista .ffconcat, x, y) o None si no se ve ninguna persona (va delante, normal)."""
    from tools import recorte_persona as RP
    from tools import texto_animado as TA
    a, dur = float(t["en"]), float(t["dur"])
    clips = [(c["id"], c["medio"], c["desde"], c["hasta"], c.get("velocidad", 1.0), round(x, 3))
             for c, x, y in p.posiciones() if y > a and x < a + dur]
    clave = hashlib.md5(json.dumps([VERSION_DETRAS, TA.VERSION, {k: t.get(k) for k in (
        "texto", "en", "dur", "tamano", "color", "fuente", "animacion", "estilo", "emocion", "posicion")},
        clips, p.d.get("relleno"), W, H, fps], sort_keys=True).encode()).hexdigest()[:12]
    carpeta = cache / f"td_{clave}"
    lista = carpeta / "lista.ffconcat"
    if (carpeta / "sin_persona").is_file():
        return None
    if lista.is_file():
        x, y = (int(v) for v in (carpeta / "pos.txt").read_text().split())
        return lista, x, y
    carpeta.mkdir(parents=True, exist_ok=True)
    # cuadros del texto (animado o fijo), uno por cuadro del video
    if TA.animado(t):
        cs = TA.cuadros(t, W, fps)
    else:
        from PIL import Image
        cs = [(Image.open(_png_texto(t, W, cache)).convert("RGBA"), dur)]
    w = max(c.size[0] for c, _d in cs)
    h = max(c.size[1] for c, _d in cs)
    n = max(1, int(round(dur * fps)))
    marcas = np.cumsum([d for _c, d in cs])
    mascaras = RP.mascaras_linea(p, a, a + dur, fps, W, H)
    if not RP.hay_persona(mascaras):
        (carpeta / "sin_persona").write_text("1")
        return None
    pos = t.get("posicion", "centro")
    x = (W - w) // 2
    y = _altura_detras(mascaras, W, H, w, h, {"arriba": int(H * 0.17) - h // 2,
                                              "abajo": int(H * 0.78) - h // 2}.get(pos, (H - h) // 2))
    import cv2
    from PIL import Image
    lineas = ["ffconcat version 1.0"]
    for k in range(n):
        tk = (k + 0.5) / fps
        img = cs[min(len(cs) - 1, int(np.searchsorted(marcas, tk, side="right")))][0]
        lienzo = np.zeros((h, w, 4), np.uint8)
        ox, oy = (w - img.size[0]) // 2, (h - img.size[1]) // 2
        lienzo[oy:oy + img.size[1], ox:ox + img.size[0]] = np.asarray(img)
        m = cv2.resize(mascaras[min(k, len(mascaras) - 1)], (W, H), interpolation=cv2.INTER_LINEAR)
        # la parte de la máscara que cae bajo el texto (el texto puede salirse del cuadro: se recorta)
        sub = np.zeros((h, w), np.float32)
        ya, yb, xa, xb = max(0, y), min(H, y + h), max(0, x), min(W, x + w)
        if yb > ya and xb > xa:
            sub[ya - y:yb - y, xa - x:xb - x] = m[ya:yb, xa:xb]
        lienzo[..., 3] = (lienzo[..., 3].astype(np.float32) * (1.0 - sub)).astype(np.uint8)
        ruta = carpeta / f"d{k:05d}.png"
        Image.fromarray(lienzo, "RGBA").save(ruta, compress_level=1)
        lineas += [f"file '{ruta.as_posix()}'", f"duration {1.0 / fps:.5f}"]
    lineas.append(f"file '{ruta.as_posix()}'")
    (carpeta / "pos.txt").write_text(f"{x} {y}")
    lista.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return lista, x, y


def _altura_detras(mascaras, W, H, w, h, y_pedida, tapado=0.22):
    """Altura del texto detrás: como en los vlogs, a la altura de la cabeza, donde la persona tapa una parte
    (~22 %) y el resto se lee. Si la persona no cruza el texto en ninguna altura, se queda donde se pidió."""
    import cv2
    muestras = mascaras[::max(1, len(mascaras) // 8)]
    prom = np.mean([cv2.resize(m, (W // 4, H // 4), interpolation=cv2.INTER_AREA) for m in muestras], axis=0)
    x0, x1 = max(0, (W - w) // 8), min(W // 4, (W + w) // 8)
    mejor, costo_mejor = y_pedida, None
    for yc in np.arange(0.12, 0.66, 0.02) * H:
        y = int(yc - h / 2)
        if y < 0.06 * H - h * 0.15 or y + h > 0.9 * H:   # que no se pegue al borde (la letra trae su margen)
            continue
        ya, yb = max(0, y // 4), min(H // 4, (y + h) // 4)
        if yb <= ya:
            continue
        cubre = float(prom[ya:yb, x0:x1].mean())
        if cubre < 0.06:                                # la persona ni lo toca: no parece «detrás»
            continue
        costo = abs(cubre - tapado) + 0.15 * abs(y - y_pedida) / H
        if costo_mejor is None or costo < costo_mejor:
            mejor, costo_mejor = y, costo
    return int(mejor)


def _encuadre_clip(p, c, m, W, H, i):
    """Filtro [vr{i}] -> [ve{i}]. relleno «seguir»: el recorte vertical sigue a la cara o a la acción del clip."""
    relleno = p.d["relleno"]
    if relleno == "seguir":
        sw, sh = m.get("w") or 0, m.get("h") or 0
        ancho = (sh * W / H) / sw if sw and sh else 1.0
        if ancho < 0.98:                                    # el video es más ancho que el formato: hay que elegir
            from tools import seguimiento as SG
            try:
                tr = SG.trayectoria(m.get("ruta_original") or m["ruta"], c["desde"], c["hasta"], ancho)
                cw = int(sh * W / H) // 2 * 2
                x = SG.expresion_x(tr, c.get("velocidad", 1.0))
                return (f"[vr{i}]crop=w={cw}:h={sh // 2 * 2}:x='max(0\,min(iw-ow\,{x}))':y=0,"
                        f"scale={W}:{H},setsar=1[ve{i}]")
            except Exception:  # noqa: BLE001  (si falla el seguimiento: recorte al centro, nunca se rompe el render)
                relleno = "recorte"
        else:
            relleno = "recorte"
    return EL.filtro_encuadre(W, H, relleno, f"vr{i}", f"ve{i}", tag=f"q{i}")


PROXY_LADO = 720              # lado corto de la copia liviana para el preview


def _proxy(m):
    """Video grande (4K) -> copia liviana de 720p para el PREVIEW, hecha una sola vez (caché). Decodificar 4K una
    vez por clip (40 clips en un AMV) se comía la memoria de una PC de 8 GB y el preview fallaba (get_buffer).
    El render final usa el original."""
    import tempfile
    w, h = m.get("w") or 0, m.get("h") or 0
    if min(w, h) <= PROXY_LADO * 1.5:
        return m
    from tools import memoria as MEM
    ruta = Path(m["ruta"])
    st = ruta.stat()
    clave = hashlib.md5(f"{ruta.resolve()}|{st.st_size}|{st.st_mtime_ns}|{PROXY_LADO}".encode()).hexdigest()[:10]
    carpeta = Path(tempfile.gettempdir()) / "luna_proxy"
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"{re.sub(r'[^A-Za-z0-9_-]+', '_', ruta.stem)[:40]}_{clave}.mp4"
    if not destino.is_file():
        with MEM.paso("proxy", 500, "preparar una copia liviana del video para el preview"):
            tmp = destino.with_suffix(".parcial.mp4")
            lado = (f"scale=-2:{PROXY_LADO}" if w >= h else f"scale={PROXY_LADO}:-2")
            r = subprocess.run([FFMPEG, "-hide_banner", "-y", "-v", "error", "-threads", "2", "-i", str(ruta),
                                "-vf", lado, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-g", "24",
                                "-threads", "2", "-c:a", "copy", str(tmp)], capture_output=True, text=True,
                               timeout=3600)
            if r.returncode != 0 or not tmp.is_file():
                tmp.unlink(missing_ok=True)
                return m                                    # sin copia: el preview usa el original
            tmp.replace(destino)
    try:
        inf = info_medio(str(destino))
    except ErrorEdicion:
        return m
    return dict(m, ruta=str(destino), w=inf["w"], h=inf["h"], ruta_original=m["ruta"])


def construir(p: Proyecto, escala=1.0, fps=None):
    """-> (entradas [args], grafo str, duracion). Un input por clip / texto / música / sticker."""
    clips = p.posiciones()
    if not clips:
        raise ErrorRender("el proyecto no tiene ningún clip de video: no hay nada que renderizar")
    W, H = p.tamano(escala)
    fps = fps or p.d.get("fps", 30)
    total = p.duracion()
    cache = p.carpeta / "cache"
    cache.mkdir(exist_ok=True)
    entradas, g = [], []
    n_in = 0

    def entrada(args):
        nonlocal n_in
        entradas.extend(args)
        n_in += 1
        return n_in - 1

    # --- pista de video (+ su audio) ---------------------------------------------------------------------
    vids, auds = [], []
    for i, (c, _a, _b) in enumerate(clips):
        m = p.d["medios"].get(c["medio"])
        if not m or not Path(m["ruta"]).is_file():
            raise ErrorRender(f"falta el video del clip {c['id']}: «{m['ruta'] if m else '?'}»")
        vel = c.get("velocidad", 1.0)
        largo = p.largo_clip(c)
        if escala < 1:                                 # preview: la copia liviana si el original es 4K
            m = _proxy(m)
        k = entrada(["-ss", _f(c["desde"]), "-t", _f(c["hasta"] - c["desde"]), "-i", m["ruta"]])
        g.append(f"[{k}:v]setpts=(PTS-STARTPTS)/{vel:.4f},fps={fps},format=yuv420p[vr{i}]")
        g.append(_encuadre_clip(p, c, m, W, H, i))
        g.append(f"[ve{i}]trim=duration={_f(largo)},setpts=PTS-STARTPTS,settb=AVTB,format=yuv420p[v{i}]")
        if m.get("audio"):
            g.append(f"[{k}:a]asetpts=PTS-STARTPTS,aresample={SR},aformat=sample_fmts=fltp:channel_layouts=stereo,"
                     f"{EL._atempo(vel)},volume={c.get('volumen', 1.0):.3f},apad,atrim=duration={_f(largo)}[a{i}]")
        else:
            g.append(f"anullsrc=r={SR}:cl=stereo,atrim=duration={_f(largo)},aformat=sample_fmts=fltp[a{i}]")
        vids.append(f"v{i}")
        auds.append(f"a{i}")

    # unir clips: corte seco (concat) o transición (xfade / acrossfade)
    cv, ca, acumulado = vids[0], auds[0], p.largo_clip(clips[0][0])
    for i in range(1, len(clips)):
        prev = clips[i - 1][0]
        tr = prev.get("transicion")
        nv, na = f"jv{i}", f"ja{i}"
        if tr:
            d = tr["dur"]
            g.append(f"[{cv}][{vids[i]}]xfade=transition={TRANSICIONES[tr['tipo']]}:duration={_f(d)}:"
                     f"offset={_f(acumulado - d)}[{nv}]")
            g.append(f"[{ca}][{auds[i]}]acrossfade=d={_f(d)}[{na}]")
            acumulado += p.largo_clip(clips[i][0]) - d
        else:
            g.append(f"[{cv}][{ca}][{vids[i]}][{auds[i]}]concat=n=2:v=1:a=1[{nv}][{na}]")
            acumulado += p.largo_clip(clips[i][0])
        cv, ca = nv, na

    # --- texto DETRÁS de la persona: va antes de los efectos (un zoom o una sacudida lo mueven junto con ella) ---
    for j, t in enumerate(p.pistas["texto"]):
        if not t.get("detras"):
            continue
        r = _secuencia_detras(p, t, W, H, fps, cache)
        if r is None:                                    # no se ve persona: el texto va delante, como uno normal
            t["_delante"] = True
            continue
        lista, x, y = r
        k = entrada(["-f", "concat", "-safe", "0", "-i", str(lista)])
        g.append(f"[{k}:v]format=rgba,setpts=PTS-STARTPTS+{_f(t['en'])}/TB[td{j}]")
        g.append(f"[{cv}][td{j}]overlay=x={x}:y={y}:eof_action=pass:"
                 f"enable='between(t,{_f(t['en'])},{_f(t['en'] + t['dur'])})'[tdo{j}]")
        cv = f"tdo{j}"

    # --- efectos (cada uno solo en su tramo) --------------------------------------------------------------
    # El video se parte en ANTES | TRAMO (con el efecto) | DESPUÉS y se vuelve a pegar con concat. concat consume
    # en orden y trim descarta lo que no es suyo, así que no se acumulan cuadros en memoria. (Antes era
    # split+overlay: overlay esperaba el primer cuadro del efecto y, con un efecto en el segundo 44 a 1080x1920,
    # ffmpeg guardaba ~44 s de cuadros en RAM y el render final no terminaba.)
    # TODOS los efectos van en UNA sola pasada: la línea de tiempo se parte en tramos (límites ajustados a la
    # rejilla de cuadros) y cada tramo lleva los efectos activos en él (aunque se pisen: zoom + sacudida). Así
    # 30 golpes no son 30 pasadas del video completo.
    paso = 1.0 / (fps or 30)
    rej = lambda x: round(round(x / paso) * paso, 6)                       # noqa: E731
    efs = []
    for e in p.pistas["efectos"]:
        a, b = rej(e["en"]), rej(min(e["en"] + e["dur"], total))
        if b - a >= paso - 1e-6:
            efs.append((a, b, e))
    if efs:
        fin = rej(total)
        cortes = sorted({0.0, fin} | {a for a, _b, _e in efs} | {b for _a, b, _e in efs})
        cortes = [c for c in cortes if 0.0 <= c <= fin]
        tramos = [(x, y) for x, y in zip(cortes, cortes[1:]) if y - x >= paso - 1e-6]
        partes = []
        for x, y in tramos:
            cad = f"trim=start={_f(x)}:end={_f(y)},setpts=PTS-STARTPTS"
            for a, b, e in efs:
                if a <= x + 1e-6 and b >= y - 1e-6:                          # este efecto está activo aquí
                    fx = _filtro_golpe(e["tipo"], b - a, e.get("intensidad", 1.0), W, H, e)
                    # el filtro cuenta su t desde el inicio DEL EFECTO, no del tramo
                    cad += f",setpts=PTS-STARTPTS+{_f(x - a)}/TB,{fx},setpts=PTS-STARTPTS"
            partes.append(cad)
        n = len(partes)
        if n == 1:
            g.append(f"[{cv}]{partes[0]},scale={W}:{H},setsar=1,format=yuv420p[fo]")
        else:
            g.append(f"[{cv}]split={n}" + "".join(f"[fs{i}]" for i in range(n)))
            for i, fil in enumerate(partes):
                g.append(f"[fs{i}]{fil},scale={W}:{H},setsar=1,format=yuv420p[fp{i}]")
            g.append("".join(f"[fp{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[fo]")
        cv = "fo"

    # --- motion graphics (estilo C): UNA capa de Remotion para todo el video, encima de los efectos ---------
    graficos = [dict(e, t0=e["en"], t1=e["en"] + e["dur"]) for e in p.pistas.get("graficos") or [] if e["en"] < total]
    if graficos:
        from tools import motion as MO
        info = json.loads(Path(MO.capa([{k: v for k, v in e.items() if k not in ("id", "en", "dur")} for e in graficos],
                                       W, H, fps, cache, paso=2 if escala < 1 else 1)).read_text(encoding="utf-8"))
        # preview: la mitad de cuadros (Remotion es lo lento); el render final, todos. Una entrada por escena.
        for i, tr in enumerate(info["tramos"]):
            k = entrada(["-framerate", f"{info['fps']:g}", "-start_number", str(tr["desde"]), "-i", info["patron"]])
            g.append(f"[{k}:v]trim=end_frame={tr['n']},format=rgba,fps={fps},"
                     f"setpts=PTS-STARTPTS+{tr['t0']:.3f}/TB[mg{i}]")
            g.append(f"[{cv}][mg{i}]overlay=x=0:y=0:eof_action=pass:"
                     f"enable='between(t,{tr['t0']:.3f},{tr['t0'] + tr['dur']:.3f})'[mgo{i}]")
            cv = f"mgo{i}"

    # --- stickers -----------------------------------------------------------------------------------------
    for j, s in enumerate(p.pistas["stickers"]):
        if not Path(s["ruta"]).is_file():
            raise ErrorRender(f"falta la imagen del sticker {s['id']}: «{s['ruta']}»")
        es_gif = s["ruta"].lower().endswith(".gif")
        k = entrada((["-ignore_loop", "0"] if es_gif else ["-loop", "1", "-framerate", str(fps)])
                    + ["-t", _f(s["dur"]), "-i", s["ruta"]])
        ancho = max(8, int(W * s["escala"]) // 2 * 2)
        g.append(f"[{k}:v]fps={fps},scale={ancho}:-2,format=rgba,setpts=PTS-STARTPTS+{_f(s['en'])}/TB[st{j}]")
        g.append(f"[{cv}][st{j}]overlay=x='{s['x']:.4f}*W-w/2':y='{s['y']:.4f}*H-h/2':eof_action=pass:"
                 f"enable='between(t,{_f(s['en'])},{_f(s['en'] + s['dur'])})'[so{j}]")
        cv = f"so{j}"

    # --- subtítulos: UNA sola entrada (secuencia de PNG del mismo tamaño con su duración) -------------------
    est = p.d.get("estilo_subtitulos") or {}
    if p.pistas["subtitulos"] and est.get("animado") == "letra":     # letra palabra por palabra, animada
        from tools import texto_animado as TA
        negro = min([e["en"] for e in p.pistas["efectos"] if e["tipo"] == "fundido_negro"] + [total])
        lista = TA.secuencia_letra([{"texto": s["texto"], "en": s["en"], "dur": min(s["dur"], negro - s["en"])}
                                    for s in p.pistas["subtitulos"] if s["en"] < negro - 0.1],   # el final va limpio
                                   W, H, fps, cache, total, est.get("tamano", "grande"), est.get("golpes") or (),
                                   todo_gigante=bool(est.get("todo_gigante")))     # AMV: cada palabra enorme
        k = entrada(["-f", "concat", "-safe", "0", "-i", str(lista)])
        alto = int(H * 0.42) // 2 * 2
        y = {"arriba": int(H * 0.04), "centro": (H - alto) // 2, "abajo": int(H * 0.56)}.get(
            est.get("posicion", "centro"), (H - alto) // 2)
        g.append(f"[{k}:v]format=rgba,setpts=PTS-STARTPTS[subs]")
        g.append(f"[{cv}][subs]overlay=x=0:y={y}:eof_action=pass[sub]")
        cv = "sub"
    elif p.pistas["subtitulos"]:
        k = entrada(["-f", "concat", "-safe", "0", "-i", str(_lista_subtitulos(p, W, H, cache))])
        alto = int(H * 0.30) // 2 * 2
        y = {"arriba": int(H * 0.06), "centro": (H - alto) // 2, "abajo": int(H * 0.64)}.get(
            est.get("posicion", "abajo"), int(H * 0.64))
        g.append(f"[{k}:v]format=rgba,setpts=PTS-STARTPTS[subs]")
        g.append(f"[{cv}][subs]overlay=x=0:y={y}:eof_action=pass[sub]")
        cv = "sub"

    # --- textos -------------------------------------------------------------------------------------------
    textos = [t for t in p.pistas["texto"] if not t.get("detras") or t.pop("_delante", False)]
    from tools import texto_animado as TA
    for j, t in enumerate(textos):
        if TA.animado(t):                            # neón, pop, parpadeo…: secuencia de cuadros dibujada en la PC
            k = entrada(["-f", "concat", "-safe", "0", "-i", str(TA.secuencia(t, W, fps, cache))])
            g.append(f"[{k}:v]format=rgba,setpts=PTS-STARTPTS+{_f(t['en'])}/TB[tx{j}]")
            yy = f"{int(t['y'] * H)}-h/2" if t.get("y") is not None else _y_texto(t["posicion"], H, centrar=True)
            g.append(f"[{cv}][tx{j}]overlay=x=(W-w)/2:y={yy}:eof_action=pass:"
                     f"enable='between(t,{_f(t['en'])},{_f(t['en'] + t['dur'])})'[to{j}]")
            cv = f"to{j}"
            continue
        png = _png_texto(t, W, cache)
        k = entrada(["-loop", "1", "-framerate", str(fps), "-t", _f(t["dur"]), "-i", str(png)])
        fades = ""
        if t.get("animacion", "fundido") == "fundido" and t["dur"] > 0.6:
            fd = min(0.25, t["dur"] / 4)
            fades = (f",fade=t=in:st=0:d={_f(fd)}:alpha=1,"
                     f"fade=t=out:st={_f(t['dur'] - fd)}:d={_f(fd)}:alpha=1")
        g.append(f"[{k}:v]format=rgba{fades},setpts=PTS-STARTPTS+{_f(t['en'])}/TB[tx{j}]")
        yy = f"{int(t['y'] * H)}-h/2" if t.get("y") is not None else _y_texto(t["posicion"], H)
        g.append(f"[{cv}][tx{j}]overlay=x=(W-w)/2:y={yy}:eof_action=pass:"
                 f"enable='between(t,{_f(t['en'])},{_f(t['en'] + t['dur'])})'[to{j}]")
        cv = f"to{j}"

    # --- música -------------------------------------------------------------------------------------------
    musicas = []
    for j, m in enumerate(p.pistas["musica"]):
        if not Path(m["ruta"]).is_file():
            raise ErrorRender(f"falta el archivo de música «{m['ruta']}»")
        d = min(m["dur"], total - m["en"])
        k = entrada(["-ss", _f(m["desde"]), "-t", _f(d), "-i", m["ruta"]])
        ms = int(m["en"] * 1000)
        fi, fo = min(m.get("fade_in", 0), d / 2), min(m.get("fade_out", 0), d / 2)
        cad = (f"[{k}:a]asetpts=PTS-STARTPTS,aresample={SR},aformat=sample_fmts=fltp:channel_layouts=stereo,"
               f"volume={m['volumen']:.3f}")
        if fi > 0:
            cad += f",afade=t=in:st=0:d={_f(fi)}"
        if fo > 0:
            cad += f",afade=t=out:st={_f(d - fo)}:d={_f(fo)}"
        g.append(cad + f",adelay={ms}:all=1[mu{j}]")
        musicas.append((f"mu{j}", m.get("bajar_con_voz", False)))
    if musicas:
        bajar = [x for x, b in musicas if b]
        partes = [ca]
        if bajar:                                     # la voz del video manda: la música se agacha cuando hablan
            g.append(f"[{ca}]asplit={len(bajar) + 1}[vz0]" + "".join(f"[vz{i + 1}]" for i in range(len(bajar))))
            partes = ["vz0"]
            for i, x in enumerate(bajar):
                g.append(f"[{x}][vz{i + 1}]sidechaincompress=threshold=0.04:ratio=6:attack=15:release=350[{x}d]")
        partes += [f"{x}d" if b else x for x, b in musicas]
        g.append("".join(f"[{x}]" for x in partes) +
                 f"amix=inputs={len(partes)}:duration=first:normalize=0[am]")
        ca = "am"

    # --- efectos de sonido: TODOS en un solo wav (una entrada), encima de todo, sin agacharse con la voz ------
    sfx = [e for e in p.pistas.get("sfx") or [] if e["en"] < total]
    if sfx:
        from tools import sfx as SFX
        clave = hashlib.md5(json.dumps([[e["nombre"], e["en"], e.get("volumen", 1)] for e in sfx] + [total]
                                       ).encode()).hexdigest()[:12]
        wav = cache / f"sfx_{clave}.wav"
        if not wav.is_file():
            SFX.mezcla_wav(sfx, total, wav)
        k = entrada(["-i", str(wav)])
        g.append(f"[{k}:a]aresample={SR},aformat=sample_fmts=fltp:channel_layouts=stereo[sfx]")
        g.append(f"[{ca}][sfx]amix=inputs=2:duration=first:normalize=0[asx]")
        ca = "asx"

    g.append(f"[{cv}]format=yuv420p,trim=duration={_f(total)}[vout]")
    # pico máximo -1 dB (regla del prompt). El AAC vuelve a subir los picos de forma irregular (medido: con
    # límite 0.84 salía a -0.1 dB); con 0.66 (-3.6 dBFS) queda en -1.5 / -2.4 dB tras codificar
    # fundido a negro: TODO el audio (video + música) baja junto con la imagen y queda en silencio
    fin_negro = [e for e in p.pistas["efectos"] if e.get("tipo") == "fundido_negro" and e["en"] < total]
    fade_a = ""
    if fin_negro:
        e = min(fin_negro, key=lambda e: e["en"])
        fade_a = f",afade=t=out:st={_f(e['en'])}:d={_f(max(0.3, min(total, e['en'] + e['dur']) - e['en']))}"
    g.append(f"[{ca}]atrim=duration={_f(total)}{fade_a},alimiter=limit=0.66:level=false:attack=3:release=60[aout]")
    return entradas, ";\n".join(g), total


# ----------------------------------------------------------------------------- correr ffmpeg
def _duracion(ruta):
    try:
        return info_medio(ruta)["dur"]
    except ErrorEdicion:
        return 0.0


def memoria_render(p: Proyecto, escala, n_entradas=8):
    """MB que necesita el render (estimado y medido en la PC de 8 GB): ffmpeg + un cuadro RGBA por cada capa."""
    W, H = p.tamano(escala)
    mp = W * H / 1e6
    return int(min(2500, 220 + mp * (60 + 9 * n_entradas)))


def _correr(p: Proyecto, salida: Path, escala, fps, video_args, progreso=None, timeout=3600):
    from tools import memoria as MEM
    # en su turno (nunca a la vez que Whisper o Remotion); se avisa ANTES si la memoria no alcanza
    que = "el preview" if escala < 1 else "el render final"
    with MEM.paso("render", memoria_render(p, escala), que):
        entradas, grafo, total = construir(p, escala, fps)       # (los gráficos de Remotion van en este turno)
        n = sum(1 for x in entradas if x == "-i")
        msg = MEM.aviso(memoria_render(p, escala, n), que)
        if msg:
            raise MEM.PocaMemoria(msg)
        return _correr_ffmpeg(p, salida, escala, entradas, grafo, total, video_args, progreso, timeout)


def _correr_ffmpeg(p, salida, escala, entradas, grafo, total, video_args, progreso, timeout):
    salida = Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    script = p.carpeta / "cache" / "grafo.txt"
    script.write_text(grafo, encoding="utf-8")
    tmp = salida.with_name(salida.stem + ".parcial" + salida.suffix)
    cmd = ([FFMPEG, "-hide_banner", "-y", "-v", "error", "-nostats", "-progress", "pipe:1"] + entradas +
           ["-/filter_complex", str(script), "-map", "[vout]", "-map", "[aout]"] + video_args +
           ["-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-movflags", "+faststart", "-t", _f(total), str(tmp)])
    t0 = time.time()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                            errors="ignore")
    import threading
    err = []
    hilo = threading.Thread(target=lambda: err.extend(proc.stderr.readlines()), daemon=True)
    hilo.start()
    for linea in proc.stdout:
        m = re.match(r"out_time_us=(\d+)", linea.strip())
        if m and progreso and total > 0:
            try:
                progreso(min(1.0, int(m.group(1)) / 1e6 / total))
            except Exception:  # noqa: BLE001  (un callback roto no debe tumbar el render)
                pass
        if time.time() - t0 > timeout:
            proc.kill()
            raise ErrorRender(f"el render tardó más de {timeout // 60} minutos y lo detuve")
    proc.wait()
    hilo.join(5)
    if proc.returncode != 0:
        motivo = [x.strip() for x in err if x.strip()]
        if any(re.search(r"get_buffer|Cannot allocate memory|out of memory|malloc", x, re.I) for x in motivo):
            from tools import memoria as MEM               # se quedó sin memoria a mitad: lo que hay que cerrar
            raise MEM.PocaMemoria(MEM.sin_memoria("hacer el video"))
        raise ErrorRender("ffmpeg falló: " + (" | ".join(motivo[-3:])[:400] if motivo else f"código {proc.returncode}"))
    real = _duracion(tmp)
    if real < total - 0.5:
        raise ErrorRender(f"el video salió incompleto: dura {real:.1f}s y debía durar {total:.1f}s")
    salida = _mover_libre(tmp, Path(salida))
    return {"ruta": str(salida), "duracion": round(real, 2), "segundos_render": round(time.time() - t0, 1),
            "tamano": p.tamano(escala)}


def _mover_libre(tmp: Path, salida: Path) -> Path:
    """tmp -> salida. Si Windows tiene la salida abierta (el reproductor de la app), se guarda con otro nombre
    (preview_2.mp4, preview_3.mp4…) en vez de fallar."""
    try:
        tmp.replace(salida)
        return salida
    except PermissionError:
        for k in range(2, 50):
            otra = salida.with_name(f"{salida.stem}_{k}{salida.suffix}")
            try:
                tmp.replace(otra)
                return otra
            except PermissionError:
                continue
        raise ErrorRender(f"no puedo guardar «{salida.name}»: está abierto en otro programa")


def preview(p: Proyecto, progreso=None, salida=None) -> dict:
    """Render rápido de baja resolución para mirar (o para que la IA lo revise)."""
    W, H = p.tamano()
    escala = PREVIEW_LADO / min(W, H)
    destino = Path(salida) if salida else p.carpeta / "preview.mp4"
    args = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p"]
    return _correr(p, destino, escala, PREVIEW_FPS, args, progreso)


def render_final(p: Proyecto, salida, progreso=None) -> dict:
    """Render en calidad completa. Usa la tarjeta gráfica si hay (NVIDIA / Intel / AMD), si no el procesador."""
    from tools.modo_amv import codificador
    nombre, args = codificador()
    r = None
    try:
        r = _correr(p, salida, 1.0, None, ["-c:v", nombre] + args + ["-pix_fmt", "yuv420p"], progreso)
    except ErrorRender:
        if nombre == "libx264":
            raise
        # la GPU falló a mitad: se reintenta con el procesador antes de rendirse
        r = _correr(p, salida, 1.0, None, ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                                            "-pix_fmt", "yuv420p"], progreso)
        nombre = "libx264"
    r["codificador"] = nombre
    return r


def captura(ruta_video, t, destino) -> str:
    """Un cuadro del video en el segundo t (para revisar visualmente)."""
    EL._correr(["-ss", _f(t), "-i", str(ruta_video), "-frames:v", "1", "-q:v", "3", str(destino)])
    if not Path(destino).is_file():
        raise ErrorRender(f"no pude sacar el cuadro del segundo {t}")
    return str(destino)
