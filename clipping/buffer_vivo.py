"""
Directo en vivo: BUFFER HACIA ATRÁS + monitor que avisa cuando pasa algo clipeable.

    b = BufferVivo("https://twitch.tv/canal", minutos=10)
    b.iniciar()                      # graba el directo en trozos de 10 s (solo guarda los últimos N min)
    b.clip_ultimos(45, "clip.mp4")   # "clipea lo que acaba de pasar": los últimos 45 s, al instante
    b.detener()

MonitorVivo vigila el volumen (y el chat de Twitch si se lo das) y llama a `al_detectar(puntaje, razon)`
cuando algo se sale de lo normal; Luna lo usa para decir "eso fue clipeable".
"""
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

try:
    from . import descargas as F
except ImportError:
    from . import fuentes as F
from .deteccion import SR
from .utilidades import ffmpeg

TROZO = 4            # segundos por trozo: menos retraso al detectar (antes 10)


class BufferVivo:
    def __init__(self, url: str, minutos: int = 10, args_entrada=None):
        self.url, self.minutos = url, int(minutos)
        self.args_entrada = list(args_entrada or [])      # (para pruebas: ["-re"] simula un directo con un archivo)
        self.carpeta = Path(tempfile.mkdtemp(prefix="luna_buffer_"))
        self.titulo = ""
        self._proc = None
        self._parar = threading.Event()

    # --- control
    def iniciar(self):
        if os.path.exists(self.url):
            directa, self.titulo = self.url, Path(self.url).stem
        else:
            directa, self.titulo = F.url_directa(self.url)
        patron = str(self.carpeta / "%Y%m%d_%H%M%S.ts")
        self._proc = subprocess.Popen(
            [ffmpeg(), "-v", "error"]
            + ([] if os.path.exists(directa) else ["-reconnect", "1", "-reconnect_streamed", "1",
                                                   "-reconnect_delay_max", "5"])
            + self.args_entrada + ["-i", directa, "-c", "copy", "-f", "segment", "-segment_time", str(TROZO),
             "-segment_format", "mpegts", "-strftime", "1", "-reset_timestamps", "1", patron],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._limpiar, daemon=True).start()

    def detener(self, borrar=True):
        self._parar.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
        if borrar:
            shutil.rmtree(self.carpeta, ignore_errors=True)

    def activo(self) -> bool:
        return bool(self._proc and self._proc.poll() is None)

    def _limpiar(self):
        while not self._parar.wait(15):
            limite = time.time() - self.minutos * 60 - 30
            for p in self.carpeta.glob("*.ts"):
                try:
                    if p.stat().st_mtime < limite:
                        p.unlink()
                except OSError:
                    pass

    # --- trozos
    def trozos(self) -> list:
        return sorted(self.carpeta.glob("*.ts"))

    def segundos_guardados(self) -> int:
        return len(self.trozos()) * TROZO

    def exportar_todo(self, salida: str) -> str:
        """Une TODO lo que hay en el buffer en un solo video (para analizarlo completo como cualquier video)."""
        ts = self.trozos()
        ts = ts[:-1] if len(ts) > 1 else ts
        if not ts:
            raise RuntimeError("Todavía no hay directo grabado.")
        lista = self.carpeta / "todo.txt"
        lista.write_text("".join(f"file '{p.as_posix()}'\n" for p in ts), encoding="utf-8")
        r = subprocess.run([ffmpeg(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lista),
                            "-c", "copy", "-movflags", "+faststart", str(salida)],
                           capture_output=True, text=True, timeout=1800)
        if r.returncode != 0 or not os.path.exists(salida):
            raise RuntimeError("No pude unir lo grabado: " + (r.stderr or "")[-300:])
        return str(salida)

    def clip_ultimos(self, segundos: int, salida: str) -> str:
        """Une los últimos trozos y recorta exactamente los últimos `segundos`."""
        ts = self.trozos()
        if len(ts) < 2:
            raise RuntimeError("Todavía no hay suficiente directo grabado (espera unos segundos).")
        ts = ts[:-1] if len(ts) > 2 else ts            # el último trozo aún se está escribiendo
        necesarios = int(segundos / TROZO) + 2
        ts = ts[-necesarios:]
        lista = self.carpeta / "lista.txt"
        lista.write_text("".join(f"file '{p.as_posix()}'\n" for p in ts), encoding="utf-8")
        unido = self.carpeta / "unido.ts"
        r = subprocess.run([ffmpeg(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lista),
                            "-c", "copy", str(unido)], capture_output=True, text=True, timeout=300)
        if r.returncode != 0 or not unido.exists():
            raise RuntimeError("No pude unir el buffer: " + (r.stderr or "")[-300:])
        r = subprocess.run([ffmpeg(), "-v", "error", "-y", "-sseof", f"-{int(segundos)}", "-i", str(unido),
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac",
                            "-movflags", "+faststart", str(salida)], capture_output=True, text=True, timeout=600)
        unido.unlink(missing_ok=True)
        if r.returncode != 0 or not os.path.exists(salida):
            raise RuntimeError("No pude recortar el buffer: " + (r.stderr or "")[-300:])
        return str(salida)

    def ultimo_audio(self, segundos=10) -> np.ndarray:
        ts = self.trozos()
        if len(ts) < 2:
            return np.zeros(0, np.float32)
        r = subprocess.run([ffmpeg(), "-v", "error", "-i", str(ts[-2]), "-vn", "-ac", "1", "-ar", str(SR),
                            "-f", "f32le", "-"], capture_output=True, timeout=60)
        return np.frombuffer(r.stdout, np.float32)


class MonitorVivo(threading.Thread):
    """Mira cada trozo nuevo; si su volumen o el chat se disparan sobre lo normal, avisa."""

    def __init__(self, buffer: BufferVivo, al_detectar, chat=None, sensibilidad=2.2, espera=40, calentamiento=6):
        super().__init__(daemon=True)
        self.b, self.cb, self.chat = buffer, al_detectar, chat
        self.sens, self.espera, self.calentamiento = sensibilidad, espera, calentamiento
        self.hist, self.vistos, self.ult_aviso, self.crudo = [], set(), 0.0, []
        self.base_chat = []
        self._parar = threading.Event()

    def detener(self):
        self._parar.set()

    def run(self):
        while not self._parar.wait(1.5):
            ts = self.b.trozos()
            if len(ts) < 2:
                continue
            nuevo = ts[-2]
            if nuevo.name in self.vistos:
                continue
            self.vistos.add(nuevo.name)
            audio = self.b.ultimo_audio()
            if len(audio) < SR:
                continue
            db = 20 * np.log10(np.sqrt((audio ** 2).mean()) + 1e-6)
            self.crudo = (self.crudo + [db])[-2:]
            db = float(np.mean(self.crudo))             # promedio de los 2 últimos trozos
            pico = 20 * np.log10(np.percentile(np.abs(audio), 99.5) + 1e-6)
            self.hist.append(db)
            self.hist = self.hist[-40:]
            razones, puntaje = [], 0.0
            if len(self.hist) >= self.calentamiento:
                base, sd = np.median(self.hist[:-1]), max(1.5, np.std(self.hist[:-1]))
                z = (db - base) / sd
                if z > self.sens:
                    razones.append("pico de audio")
                    puntaje = max(puntaje, min(100, 50 + z * 12))
            if self.chat:
                r = self.chat.ritmo(10)
                self.base_chat.append(r)
                self.base_chat = self.base_chat[-40:]
                if len(self.base_chat) >= self.calentamiento and r > max(1.0, np.median(self.base_chat[:-1]) * 3):
                    razones.append("chat explotó")
                    puntaje = max(puntaje, min(100, 55 + r * 5))
            if razones and time.time() - self.ult_aviso > self.espera:
                self.ult_aviso = time.time()
                self.cb(round(puntaje, 1), " + ".join(razones))
