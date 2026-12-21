"""
Revisa que todo lo que necesita Luna Clipping esté listo y te dice qué instalar si falta algo.

    python -m clipping.diagnostico
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

OK, MAL, AVISO = "✔", "✘", "⚠"
resultados = []


def linea(estado, nombre, detalle=""):
    resultados.append(estado)
    print(f" {estado} {nombre:28} {detalle}")


def modulo(nombre, paquete, obligatorio=True, para=""):
    try:
        m = __import__(nombre)
        v = getattr(m, "__version__", "") or getattr(getattr(m, "version", None), "__version__", "")
        linea(OK, paquete, str(v))
        return True
    except Exception:  # noqa: BLE001
        linea(MAL if obligatorio else AVISO, paquete, f"falta → pip install {paquete}" + (f"   ({para})" if para else ""))
        return False


def main():
    from . import RAIZ
    from .utilidades import ffmpeg
    print("\n=== Luna Clipping · diagnóstico ===\n")
    print("Programas")
    f = ffmpeg()
    ok_ff = shutil.which(f) or os.path.exists(f)
    linea(OK if ok_ff else MAL, "ffmpeg", f if ok_ff else "instálalo (ffmpeg.org) o: pip install imageio-ffmpeg")
    if ok_ff:
        filtros = subprocess.run([f, "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        linea(OK if " ass " in filtros else MAL, "ffmpeg con subtítulos (libass)",
              "" if " ass " in filtros else "tu ffmpeg no puede quemar subtítulos: usa una versión 'full' (gyan.dev en Windows)")
    print("\nLibrerías")
    modulo("numpy", "numpy")
    modulo("PIL", "pillow")
    modulo("PySide6", "PySide6", para="la ventana")
    modulo("yt_dlp", "yt-dlp[default]", para="descargar links")
    modulo("yt_dlp_ejs", "yt-dlp[default]", False, "YouTube: resolver sus retos de JavaScript")
    try:
        from clipping.fuentes import deno as _deno
        _d = _deno()
    except Exception:  # noqa: BLE001
        _d = None
    linea(OK if _d else MAL, "Deno (motor JavaScript que YouTube exige)", _d or "pip install deno")
    modulo("chat_downloader", "chat-downloader", False, "chat de YouTube y Twitch")
    modulo("websocket", "websocket-client", False, "chat de Kick")
    modulo("TikTokLive", "TikTokLive", False, "chat de TikTok en vivo")
    modulo("curl_cffi", "curl_cffi", False, "ayuda con Cloudflare en Kick")
    modulo("faster_whisper", "faster-whisper", False, "transcripción local")
    modulo("groq", "groq", False, "IA y transcripción por Groq")
    tiene_cara = False
    try:
        import cv2
        tiene_cara = os.path.exists(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml"))
    except Exception:  # noqa: BLE001
        pass
    try:
        import skimage  # noqa: F401
        tiene_cara = True
    except Exception:  # noqa: BLE001
        pass
    linea(OK if tiene_cara else AVISO, "detector de caras", "" if tiene_cara else "pip install opencv-python  (o scikit-image)")

    print("\nClaves (.env)")
    try:
        from dotenv import load_dotenv
        load_dotenv(RAIZ / ".env")
    except Exception:  # noqa: BLE001
        pass
    linea(OK if os.getenv("GROQ_API_KEY") else AVISO, "GROQ_API_KEY", "" if os.getenv("GROQ_API_KEY") else
          "sin ella no hay IA ni transcripción por Groq (si tienes faster-whisper, la transcripción sigue)")
    if os.getenv("KICK_CHATROOM_ID"):
        linea(OK, "KICK_CHATROOM_ID", "(la pusiste tú)")

    print("\nInternet")
    for nombre, host in (("YouTube", "www.youtube.com"), ("Twitch", "www.twitch.tv"), ("Kick", "kick.com"),
                         ("TikTok", "www.tiktok.com")):
        try:
            socket.create_connection((host, 443), 6).close()
            linea(OK, nombre)
        except Exception:  # noqa: BLE001
            linea(AVISO, nombre, "no conecta (¿sin internet o bloqueado?)")

    print("\nPrueba real (video inventado de 40 s)")
    if ok_ff:
        try:
            import numpy as np
            import wave
            from . import deteccion as DET
            from . import disenos as DS
            tmp = tempfile.mkdtemp(prefix="luna_diag_")
            sr, rng = 16000, np.random.default_rng(0)
            a = rng.standard_normal(sr * 40).astype(np.float32) * 0.02
            a[sr * 20: sr * 26] += rng.standard_normal(sr * 6).astype(np.float32) * 0.4
            wav = os.path.join(tmp, "a.wav")
            w = wave.open(wav, "wb")
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
            w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())
            w.close()
            mp4 = os.path.join(tmp, "t.mp4")
            subprocess.run([f, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=15:d=40", "-i", wav,
                            "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-g", "15", "-c:a", "aac", mp4], check=True)
            t = time.time()
            clips, _ = DET.analizar(mp4, n_clips=2)
            linea(OK if clips and 15 <= clips[0].inicio + 12 <= 30 else MAL, "detección de clips",
                  f"{len(clips)} clip(s) en {time.time() - t:.1f} s")
            for d in DS.DISENOS:
                DS.vista_previa(mp4, 10, 10, d, os.path.join(tmp, f"{d}.png"), 2.0, carpeta=tmp)
            linea(OK, "diseños", ", ".join(DS.DISENOS))
        except Exception as e:  # noqa: BLE001
            linea(MAL, "prueba real", f"{e.__class__.__name__}: {str(e)[:150]}")
    else:
        linea(MAL, "prueba real", "necesita ffmpeg")

    malos = resultados.count(MAL)
    print(f"\n{'Todo listo ✔' if not malos else f'{malos} cosa(s) por arreglar ✘'}"
          f"  ·  {resultados.count(AVISO)} aviso(s) (opcionales)\n")
    return 1 if malos else 0


if __name__ == "__main__":
    sys.exit(main())
