"""Orquesta todo: link/archivo -> clips detectados -> exportar con diseño, subtítulos y título."""
import re
from pathlib import Path

from . import CARPETA_CLIPS, CARPETA_TRABAJO
from . import camara as CAM
from . import chat as CH
from . import deteccion as DET
from . import disenos as DS
try:
    from . import descargas as F            # versión nueva (revisa que el video traiga imagen)
except ImportError:                          # falta descargas.py: se avisa al analizar
    from . import fuentes as F
from . import subtitulos as SB
from . import titulos as TT
from . import refinar as RF
from . import transcripcion as TR
from .utilidades import duracion, tiene_video

MODELO_IA = "openai/gpt-oss-120b"
CARPETA_FUENTES = Path(__file__).resolve().parent.parent / "tools" / "fuentes"


def miniatura(ruta, t, salida) -> str:
    """Un cuadro del video (para ver cada clip en la lista)."""
    import subprocess
    from .utilidades import ffmpeg
    try:
        subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", f"{max(0.0, t):.2f}", "-i", str(ruta), "-frames:v", "1",
                        "-vf", "scale=-2:240", str(salida)], capture_output=True, timeout=60)
        return str(salida) if Path(salida).exists() else ""
    except Exception:  # noqa: BLE001
        return ""


def analizar(entrada: str, client=None, n_clips=None, dur_min=15, dur_max=60, usar_voz=True, progreso=None) -> dict:
    """entrada = link o ruta de archivo. n_clips=None -> automático (~1 clip cada 3 min; 1 hora = 20).
    -> {"video": dict, "clips": [Clip], "linea": array, "palabras": [...]}"""
    video = F.descargar(entrada, progreso) if F.es_link(entrada) else F.desde_archivo(entrada)
    if not tiene_video(video["ruta"]) and F.es_link(entrada):
        if not hasattr(F, "_con_imagen"):
            raise RuntimeError("Falta el archivo clipping/descargas.py: ponlo en la carpeta clipping, cierra Luna "
                               "entera y vuelve a abrirla.")
        try:
            Path(video["ruta"]).unlink()            # se bajó sin imagen: se borra y se vuelve a bajar
        except OSError:
            pass
        video = F.descargar(entrada, progreso)
    if not tiene_video(video["ruta"]):
        raise RuntimeError("Ese archivo solo trae audio, sin imagen: no se pueden hacer clips de video con él.")
    mensajes = CH.cargar_youtube(video["chat"]) if video.get("chat") else []
    if not mensajes and F.es_link(entrada) and CH.hay_chat_downloader():
        if progreso:
            progreso("Leyendo el chat del video…")
        mensajes = CH.cargar_vod(entrada, progreso)
    palabras = TR.transcribir(video["ruta"], client=client, progreso=progreso) if usar_voz else []
    n_final = n_clips or DET.clips_automaticos(int(duracion(video["ruta"])))
    candidatos = min(120, int(n_final * 1.5) + 2)             # se buscan de más y se queda con los mejores
    clips, linea = DET.analizar(video["ruta"], mensajes, palabras, candidatos, dur_min, dur_max, progreso=progreso)
    if palabras:
        clips = RF.ajustar_a_frases(clips, palabras)
        if client is not None:
            if progreso:
                progreso("La IA está revisando qué clips son mejores…")
            clips = RF.refinar(client, MODELO_IA, clips, palabras)
    clips = sorted(clips, key=lambda c: -c.puntaje)[:n_final]
    if usar_voz and not palabras and clips:
        palabras = _voz_de_clips(video["ruta"], clips, client, progreso)
    base = CARPETA_TRABAJO / "min"
    base.mkdir(exist_ok=True)
    for i, c in enumerate(clips, 1):
        if progreso:
            progreso(f"Preparando miniaturas… {i}/{len(clips)}")
        c.miniatura = miniatura(video["ruta"], (c.inicio + c.fin) / 2, base / f"{abs(hash(video['ruta'])) % 10**8}_{int(c.inicio)}.jpg")
    return {"video": video, "clips": clips, "linea": linea, "palabras": palabras,
            "con_chat": bool(mensajes), "con_voz": bool(palabras)}


def _voz_de_clips(ruta, clips, client, progreso=None) -> list:
    """Si el video entero no se pudo transcribir a tiempo, se transcribe solo lo de cada clip
    (unos segundos cada uno, va rápido) para que tengan subtítulos."""
    palabras = []
    for i, c in enumerate(sorted(clips, key=lambda c: c.inicio), 1):
        if progreso:
            progreso(f"Sacando los subtítulos de los clips… {i}/{len(clips)}")
        palabras += TR.transcribir(ruta, max(0.0, c.inicio - 1), c.fin + 1, client=client)
    unicas = {(round(p["t0"], 2), p["w"]): p for p in palabras}     # clips que se pisan
    return sorted(unicas.values(), key=lambda p: p["t0"])


def texto_del_clip(palabras, clip) -> str:
    return " ".join(p["w"] for p in palabras if clip.inicio <= p["t0"] <= clip.fin)


def poner_titulo(clip, palabras, client, modelo):
    d = TT.generar(client, modelo, texto_del_clip(palabras, clip), clip.razon)
    clip.titulo, clip.hashtags = d.get("titulo", ""), {k: d.get(k, []) for k in ("tiktok", "reels", "shorts")}
    return clip


def _seguro(nombre):
    return re.sub(r"[^\w\- ]", "", nombre).strip()[:50] or "clip"


def ass_para(clip, palabras, estilo, carpeta=CARPETA_TRABAJO, posicion="abajo", fin=None):
    if not palabras:
        return None
    Path(carpeta).mkdir(parents=True, exist_ok=True)
    ruta, n = SB.generar_ass(palabras, clip.inicio, fin or clip.fin, Path(carpeta) / "subs_tmp.ass", estilo,
                             posicion=posicion)
    return ruta if n else None


def titulo_de(clip, palabras) -> str:
    """El título para los diseños que lo muestran: el de la IA, o las primeras palabras que se dicen."""
    if clip.titulo:
        return clip.titulo
    txt = texto_del_clip(palabras or [], clip).split()
    return " ".join(txt[:7]) if len(txt) >= 3 else "MIRA ESTO"


def vista(video_ruta, clip, palabras, diseno, estilo_subs, t_rel, opc=None, salida=None):
    salida = salida or str(CARPETA_TRABAJO / "vista.png")
    pos = (opc or {}).get("posicion_subs", "abajo")
    ass = ass_para(clip, palabras, estilo_subs, posicion=pos) if (opc or {}).get("subtitulos", True) else None
    return DS.vista_previa(video_ruta, clip.inicio, clip.dur, diseno, salida, t_rel, opc, ass,
                           CARPETA_TRABAJO, CARPETA_FUENTES)


_N_VISTA = [0]


def vista_video(video_ruta, clip, palabras, diseno, estilo_subs, opc=None, segundos=20.0) -> str:
    """Vista previa que se REPRODUCE (con sonido) del diseño elegido. Nombre nuevo cada vez (en Windows el
    reproductor deja bloqueado el archivo anterior)."""
    carpeta = CARPETA_TRABAJO / "vista"
    _N_VISTA[0] += 1
    salida = carpeta / f"vista_{_N_VISTA[0]}.mp4"
    _limpiar_viejos(carpeta, "vista_*.mp4", salida)
    dur = min(clip.dur, float(segundos))
    pos = (opc or {}).get("posicion_subs", "abajo")
    ass = ass_para(clip, palabras, estilo_subs, carpeta, pos, clip.inicio + dur) \
        if (opc or {}).get("subtitulos", True) else None
    return DS.vista_video(video_ruta, clip.inicio, dur, diseno, str(salida), opc, ass, carpeta, CARPETA_FUENTES)


def galeria(video_ruta, clip, palabras, combos, opc=None, progreso=None) -> str:
    """El clip con muchos diseños y letras a la vez, en un video que se reproduce."""
    from . import galeria as G
    carpeta = CARPETA_TRABAJO / "galeria"
    _N_VISTA[0] += 1
    salida = carpeta / f"galeria_{_N_VISTA[0]}.mp4"
    _limpiar_viejos(carpeta, "galeria_*.mp4", salida)
    return G.render(video_ruta, clip.inicio, clip.dur, palabras, combos, opc, carpeta, CARPETA_FUENTES, salida,
                    subtitulos=(opc or {}).get("subtitulos", True), progreso=progreso)


def _limpiar_viejos(carpeta, patron, nuevo, dejar=1):
    carpeta.mkdir(parents=True, exist_ok=True)
    viejos = sorted(carpeta.glob(patron), key=lambda p: p.stat().st_mtime)
    for p in viejos[:-dejar] if len(viejos) > dejar else []:
        if p != nuevo:
            try:
                p.unlink()
            except OSError:
                pass                                   # todavía lo está usando el reproductor


def borrar_temporales():
    """Borra todo lo de vista previa (video bajado, galerías, miniaturas). Los clips guardados NO se tocan."""
    import os
    import shutil

    def _quitar(f, ruta, _e):
        try:                                           # en Windows los enlaces de carpeta se quitan con rmdir
            os.rmdir(ruta) if os.path.isdir(ruta) else os.unlink(ruta)
        except OSError:
            pass
    if not CARPETA_TRABAJO.exists():
        return
    for p in CARPETA_TRABAJO.iterdir():
        try:
            if p.is_symlink():
                p.unlink() if p.is_file() else os.rmdir(p)
            elif p.is_dir():
                shutil.rmtree(p, onerror=_quitar)
            else:
                p.unlink()
        except OSError:
            pass                                       # algo todavía en uso: se borra la próxima vez


def exportar(video_ruta, clip, palabras, diseno, estilo_subs, opc=None, nombre=None, rapido=False) -> str:
    base = _seguro(nombre or clip.titulo or "clip")
    salida = CARPETA_CLIPS / f"{base}_{int(clip.inicio)}.mp4"
    ass = ass_para(clip, palabras, estilo_subs, posicion=(opc or {}).get("posicion_subs", "abajo")) \
        if (opc or {}).get("subtitulos", True) else None
    DS.exportar(video_ruta, clip.inicio, clip.dur, diseno, str(salida), opc, ass, CARPETA_TRABAJO,
                CARPETA_FUENTES, rapido)
    if clip.hashtags:
        (salida.with_suffix(".txt")).write_text(
            f"{clip.titulo}\n\nTikTok: {' '.join(clip.hashtags.get('tiktok', []))}\n"
            f"Reels: {' '.join(clip.hashtags.get('reels', []))}\n"
            f"Shorts: {' '.join(clip.hashtags.get('shorts', []))}\n", encoding="utf-8")
    return str(salida)


_CAM_CACHE = {}


def camara_de(video_ruta, clip):
    """Cámara/cara del streamer en ese clip (guardada para no repetir). None si no hay cara."""
    k = (video_ruta, round(clip.inicio))
    if k not in _CAM_CACHE:
        _CAM_CACHE[k] = CAM.detectar(video_ruta, clip.inicio, min(20.0, max(4.0, clip.dur)))
    return _CAM_CACHE[k]
