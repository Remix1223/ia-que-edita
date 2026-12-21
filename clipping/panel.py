"""
Pestaña "Clipping" de Luna (PySide6). Es un QWidget independiente:

    from clipping.panel import PanelClipping
    panel = PanelClipping(client=self.asistente.client, modelo=MODELO)   # client = Groq (puede ser None)
    panel.show()                                                          # ventana propia, o ponlo en una pestaña

VIDEO / LINK:  pega el link o elige un archivo -> Analizar -> aparecen TODOS los clips con miniatura
               (automático: ~1 cada 3 min, 1 hora = 20 clips) -> toca uno, cambia el diseño (se ve en vivo) -> Exportar.
DIRECTO:       pega el link del directo y toca Analizar (o «Grabar directo»). Con «Clipear automático» Luna
               va sacando clips sola cada vez que pasa algo, y se van sumando a la lista.
"""
import os
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QSlider, QSpinBox,
                               QVBoxLayout, QWidget)

from . import CARPETA_CLIPS, CARPETA_TRABAJO, LOG
from . import buffer_vivo as BV
from . import chat as CH
from . import disenos as DS
try:
    from . import descargas as F
except ImportError:
    from . import fuentes as F
from . import galeria as G
from . import pipeline as P
from . import subtitulos as SB
from . import transcripcion as TR
from .deteccion import Clip
from .utilidades import duracion, mmss

ORO = "#F0BC4E"
FONDO = "#0B1410"


def _al_salir():
    """Al cerrar Luna con algo trabajando: se espera un poco y se corta limpio (sin 'QThread destroyed')."""
    for h in list(Trabajo.vivos):
        if h.isRunning():
            h.wait(1500)
        if h.isRunning():
            h.terminate()
            h.wait(1000)
    try:
        P.borrar_temporales()
    except Exception:  # noqa: BLE001
        pass


class Trabajo(QThread):
    """Corre una función larga sin congelar la ventana."""
    avance = Signal(str)
    listo = Signal(object)
    fallo = Signal(str)

    vivos = []          # se guardan aquí para que Python no los borre mientras trabajan

    def __init__(self, fn, *a, **kw):
        super().__init__()
        self.fn, self.a, self.kw = fn, a, kw
        Trabajo.vivos.append(self)
        self.finished.connect(lambda: Trabajo.vivos.remove(self) if self in Trabajo.vivos else None)
        app = QApplication.instance()
        if app is not None and not getattr(app, "_clipping_cierre", False):
            app._clipping_cierre = True
            app.aboutToQuit.connect(_al_salir)

    def run(self):
        import inspect
        try:
            kw = dict(self.kw)
            if "progreso" in inspect.signature(self.fn).parameters:
                kw["progreso"] = self.avance.emit
            self.listo.emit(self.fn(*self.a, **kw))
        except Exception as e:  # noqa: BLE001
            import traceback
            LOG.error("falló un trabajo del panel:\n%s", traceback.format_exc())
            self.fallo.emit(f"{e.__class__.__name__}: {e}  (detalle en clipping.log)")


class LineaTiempo(QWidget):
    """Gráfica del puntaje del video; las franjas doradas son los clips encontrados."""
    elegido = Signal(object)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(70)
        self.linea, self.clips, self.sel = np.zeros(1), [], None

    def poner(self, linea, clips):
        self.linea, self.clips, self.sel = np.asarray(linea, np.float32), clips, None
        self.update()

    def seleccionar(self, clip):
        self.sel = clip
        self.update()

    def mousePressEvent(self, e):
        n = max(1, len(self.linea))
        t = e.position().x() / max(1, self.width()) * n
        for c in self.clips:
            if c.inicio <= t <= c.fin:
                self.elegido.emit(c)
                return

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#0F1B15"))
        n = max(1, len(self.linea))
        for c in self.clips:
            col = QColor(ORO)
            col.setAlpha(130 if c is self.sel else 50)
            p.fillRect(int(c.inicio / n * w), 0, max(3, int(c.dur / n * w)), h, col)
        if len(self.linea) > 1:
            ruta = QPainterPath(QPointF(0, h))
            paso = max(1, len(self.linea) // max(1, w))
            for x in range(0, len(self.linea), paso):
                ruta.lineTo(x / n * w, h - float(self.linea[x]) * (h - 8) - 2)
            ruta.lineTo(w, h)
            p.setPen(QPen(QColor(ORO), 1.5))
            p.drawPath(ruta)


try:                                            # reproductor de video (galería y vista previa que se mueve)
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget

    class VideoTocable(QVideoWidget):
        tocado = Signal(float, float)

        def mousePressEvent(self, e):
            self.tocado.emit(e.position().x(), e.position().y())
            super().mousePressEvent(e)
    HAY_VIDEO = True
except Exception:  # noqa: BLE001
    HAY_VIDEO = False


class PanelClipping(QWidget):
    aviso_vivo = Signal(float, str)

    def __init__(self, client=None, modelo="openai/gpt-oss-120b", parent=None):
        super().__init__(parent)
        self.client, self.modelo = client, modelo
        self.res = None                    # resultado del último análisis de un video
        self.clips = []                    # TODOS los clips (del video analizado + los sacados del directo)
        self.clip_actual = None
        self._cam_info = None
        self.buffer, self.monitor, self.chat_vivo = None, None, None
        self._hilos = []
        self._vista_pendiente = False
        self._gal_pendiente = None
        self._buscando_grabado, self._t_grabado = False, 0.0
        self.modo_vista = "galeria"        # "galeria" (muchos diseños a la vez) o "vista" (el elegido, en grande)
        self.combos = []                   # [(diseno, letra)] de la galería que se está viendo
        self.pag_tipo, self.pag_n = "disenos", 0
        self.setWindowTitle("Luna · Clipping")
        self.setStyleSheet(f"""QWidget{{background:{FONDO};color:#EAF2EC;font-size:13px}}
            QLineEdit,QComboBox,QSpinBox,QListWidget{{background:#13211A;border:1px solid #24402F;border-radius:8px;padding:6px}}
            QPushButton{{background:#1B3226;border:1px solid #2C5A40;border-radius:9px;padding:8px 12px}}
            QPushButton:hover{{background:#24442F}}
            QPushButton#oro{{background:{ORO};color:#1A1200;font-weight:700;border:none}}
            QListWidget::item{{padding:6px;border-bottom:1px solid #1B2D23}}
            QListWidget::item:selected{{background:#2A4A33}}""")
        self._ui()
        self.aviso_vivo.connect(self._al_detectar_vivo)
        self.reloj_vivo = QTimer(self, interval=5000)
        self.reloj_vivo.timeout.connect(self._msg_vivo)
        self.temporizador = QTimer(self, singleShot=True, interval=250)
        self.temporizador.timeout.connect(self._refrescar_vista)

    # ------------------------------------------------------------------ interfaz
    def _ui(self):
        """Pantalla simple: link -> Sacar clips -> tocas un clip -> ves los diseños moviéndose -> Guardar.
        Todo lo demás está en «⚙️ Más opciones» (escondido)."""
        raiz = QVBoxLayout(self)

        # --- arriba: el link y UN botón
        fila = QHBoxLayout()
        self.entrada = QLineEdit(placeholderText="Pega el link (YouTube, Twitch, Kick, TikTok… grabado o en vivo) "
                                                 "o elige un archivo")
        self.entrada.returnPressed.connect(self.analizar)
        b_arch = QPushButton("📁 Archivo")
        b_arch.clicked.connect(self._elegir_archivo)
        self.b_analizar = QPushButton("✂️  Sacar clips", objectName="oro")
        self.b_analizar.setMinimumWidth(150)
        self.b_analizar.clicked.connect(self.analizar)
        self.b_vivo = QPushButton("● Grabar directo")
        self.b_vivo.clicked.connect(self._alternar_vivo)
        self.b_vivo.setVisible(False)                 # solo aparece («■ Parar directo») cuando sigues un directo
        fila.addWidget(self.entrada, 1), fila.addWidget(b_arch), fila.addWidget(self.b_analizar)
        fila.addWidget(self.b_vivo)
        raiz.addLayout(fila)
        self.estado = QLabel("Pega un link y toca «Sacar clips». Te muestro los mejores momentos con distintos diseños.")
        self.estado.setWordWrap(True)
        raiz.addWidget(self.estado)

        cuerpo = QHBoxLayout()
        raiz.addLayout(cuerpo, 1)

        # --- izquierda: los mejores momentos
        izq = QVBoxLayout()
        t = QLabel("Mejores momentos")
        t.setStyleSheet(f"color:{ORO};font-weight:700;font-size:15px")
        izq.addWidget(t)
        self.lista = QListWidget()
        self.lista.setIconSize(QSize(54, 96))
        self.lista.currentRowChanged.connect(self._elegir_fila)
        izq.addWidget(self.lista, 1)
        cuerpo.addLayout(izq, 2)

        # --- derecha: los diseños moviéndose + guardar
        der = QVBoxLayout()
        if HAY_VIDEO:
            self.vista = VideoTocable()
            self.vista.tocado.connect(self._tocar_vista)
            self.reproductor, self.audio = QMediaPlayer(self), QAudioOutput(self)
            self.audio.setVolume(0.6)
            self.reproductor.setAudioOutput(self.audio)
            self.reproductor.setVideoOutput(self.vista)
            try:
                self.reproductor.setLoops(QMediaPlayer.Loops.Infinite)
            except Exception:  # noqa: BLE001
                self.reproductor.mediaStatusChanged.connect(
                    lambda st: self.reproductor.play() if st == QMediaPlayer.EndOfMedia else None)
            self._rango = None                        # (inicio, fin) cuando se ve el momento original
            self.reproductor.positionChanged.connect(self._vigilar_rango)
            self.reproductor.errorOccurred.connect(
                lambda _e, txt="": self.ayuda_vista.setText(f"⚠ No pude reproducir aquí: {txt or self.reproductor.errorString()}"))
        else:
            self.vista = QLabel("")
            self.vista.setAlignment(Qt.AlignCenter)
        self.vista.setMinimumSize(240, 300)
        self.vista.setStyleSheet("background:#050A07;border:1px solid #24402F;border-radius:12px")
        der.addWidget(self.vista, 1)
        self.ayuda_vista = QLabel("Toca un momento y aquí lo ves con muchos diseños a la vez. Nada se guarda hasta que toques «Guardar clip».")
        self.ayuda_vista.setWordWrap(True)
        self.ayuda_vista.setStyleSheet(f"color:{ORO};font-size:14px")
        der.addWidget(self.ayuda_vista)
        fb = QHBoxLayout()
        self.b_gal = QPushButton("🎨 Ver diseños")
        self.b_gal.setToolTip("Tu clip con 12 diseños y tipos de letra a la vez")
        self.b_gal.clicked.connect(lambda: self._galeria("disenos", nueva=True))
        self.b_otros = QPushButton("🔄 Otros diseños")
        self.b_otros.setToolTip("12 combinaciones nuevas de diseño + letra (tócalo las veces que quieras)")
        self.b_otros.clicked.connect(lambda: self._galeria("mezcla"))
        self.b_exp = QPushButton("⬇️  Guardar clip", objectName="oro")
        self.b_exp.clicked.connect(lambda: self._exportar())
        b_todos = QPushButton("Guardar todos")
        b_todos.setToolTip("Todos los momentos con el diseño elegido")
        b_todos.clicked.connect(self._exportar_todos)
        for w in (self.b_gal, self.b_otros, self.b_exp, b_todos):
            fb.addWidget(w)
        der.addLayout(fb)
        cuerpo.addLayout(der, 3)

        # --- ⚙️ más opciones (escondido)
        self.b_mas = QPushButton("⚙️ Más opciones")
        self.b_mas.setCheckable(True)
        self.b_mas.setStyleSheet("QPushButton{background:transparent;border:none;color:#8FB39C;text-align:left}")
        raiz.addWidget(self.b_mas, 0, Qt.AlignLeft)
        self.avanzado = QWidget()
        self.avanzado.setVisible(False)
        self.b_mas.toggled.connect(self.avanzado.setVisible)
        av = QVBoxLayout(self.avanzado)
        av.setContentsMargins(0, 0, 0, 0)
        raiz.addWidget(self.avanzado)

        aj = QHBoxLayout()
        self.n_clips = QSpinBox(minimum=0, maximum=80, value=0, specialValueText="Auto")
        self.n_clips.setToolTip("Auto = ~1 clip cada 3 minutos (1 hora = 20 clips)")
        self.dur_min = QSpinBox(minimum=5, maximum=60, value=15, suffix=" s mín")
        self.dur_max = QSpinBox(minimum=15, maximum=180, value=60, suffix=" s máx")
        self.usar_voz = QCheckBox("Usar la voz")
        self.usar_voz.setChecked(True)
        self.orden = QComboBox()
        self.orden.addItems(["Mejores primero", "Por tiempo"])
        self.orden.currentIndexChanged.connect(self._llenar_lista)
        for w in (QLabel("Clips:"), self.n_clips, self.dur_min, self.dur_max, self.usar_voz, self.orden):
            aj.addWidget(w)
        aj.addStretch(1)
        av.addLayout(aj)

        f1 = QHBoxLayout()
        self.c_diseno = QComboBox()
        for k, v in DS.DISENOS.items():
            self.c_diseno.addItem(DS.NOMBRES.get(k, k.capitalize()), k)
            self.c_diseno.setItemData(self.c_diseno.count() - 1, v, Qt.ToolTipRole)
        self.c_subs = QComboBox()
        for k in SB.ESTILOS:
            self.c_subs.addItem("Letra: " + SB.nombre(k), k)
        self.c_pos = QComboBox()
        for k, v in (("abajo", "Subs abajo"), ("centro", "Subs al centro"), ("arriba", "Subs arriba")):
            self.c_pos.addItem(v, k)
        self.k_subs = QCheckBox("Subtítulos")
        self.k_subs.setChecked(True)
        self.k_sonido = QCheckBox("Sonido")
        self.k_sonido.setChecked(True)
        if HAY_VIDEO:
            self.k_sonido.toggled.connect(lambda v: self.audio.setMuted(not v))
        self.k_cam = QCheckBox("Cámara auto")
        self.k_cam.setToolTip("Busca la cara del streamer para armar «Dividido» y centrar «Enfoque»")
        self.k_cam.setChecked(True)
        self.k_cam.toggled.connect(lambda _: self._poner_clip(self.clip_actual) if self.clip_actual else None)
        b_letras = QPushButton("🔤 Más letras")
        b_letras.setToolTip("Tu diseño elegido con 12 tipos de letra distintos")
        b_letras.clicked.connect(lambda: self._galeria("letras"))
        b_tit = QPushButton("Título + hashtags")
        b_tit.clicked.connect(self._titulo)
        for w in (self.c_diseno, self.c_subs, self.c_pos, self.k_subs, self.k_sonido, self.k_cam, b_letras, b_tit):
            f1.addWidget(w)
        av.addLayout(f1)
        f2 = QHBoxLayout()
        f2.addWidget(QLabel("Foco del recorte (izq ↔ der)"))
        self.foco = QSlider(Qt.Horizontal, minimum=0, maximum=100, value=50)
        f2.addWidget(self.foco, 1)
        av.addLayout(f2)
        for w in (self.c_diseno, self.c_subs, self.c_pos):
            w.currentIndexChanged.connect(self._pedir_vista)
        self.k_subs.toggled.connect(self._pedir_vista)
        self.foco.valueChanged.connect(self._pedir_vista)

        self.tiempo = LineaTiempo()
        self.tiempo.elegido.connect(self._seleccionar_clip)
        av.addWidget(self.tiempo)

        vivo = QHBoxLayout()
        self.b_atras = QPushButton("Clipear lo que acaba de pasar")
        self.b_atras.clicked.connect(self._clipear_atras)
        self.b_atras.setEnabled(False)
        self.seg_atras = QSpinBox(minimum=10, maximum=300, value=40, suffix=" s")
        self.min_buffer = QSpinBox(minimum=5, maximum=120, value=15, prefix="buffer ", suffix=" min")
        self.min_buffer.setToolTip("Cuánto directo se guarda hacia atrás (ocupa disco: ~3 GB por hora)")
        self.b_grabado = QPushButton("Analizar lo grabado")
        self.b_grabado.setToolTip("Une todo el buffer y saca los mejores clips como en un video normal")
        self.b_grabado.clicked.connect(self._analizar_grabado)
        self.b_grabado.setEnabled(False)
        self.k_auto = QCheckBox("Clipear automático")
        self.k_auto.setChecked(True)
        self.k_autoexp = QCheckBox("y guardar solo")
        self.k_voz = QCheckBox("Luna me avisa")
        self.k_voz.setChecked(True)
        self.espera = QSpinBox(minimum=10, maximum=600, value=45, prefix="cada ≥ ", suffix=" s")
        self.sens = QComboBox()
        self.sens.addItems(["Sensibilidad media", "Alta (más clips)", "Baja (solo lo mejor)"])
        for w in (QLabel("Directo:"), self.min_buffer, self.b_atras, self.seg_atras, self.b_grabado, self.k_auto,
                  self.k_autoexp, self.k_voz, self.espera, self.sens):
            vivo.addWidget(w)
        vivo.addStretch(1)
        av.addLayout(vivo)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        av.addWidget(self.info)

    # ------------------------------------------------------------------ utilidades
    def _msg(self, t):
        self.estado.setText(t)
        self._t_msg = time.time()

    def _correr(self, fn, *a, al_terminar=None, **kw):
        h = Trabajo(fn, *a, **kw)
        h.avance.connect(self._msg)
        h.fallo.connect(lambda e: None if str(e).startswith("EnVivo") else self._msg("⚠ " + e))
        if al_terminar:
            h.listo.connect(al_terminar)
        h.finished.connect(lambda: self._hilos.remove(h) if h in self._hilos else None)
        self._hilos.append(h)
        h.start()
        return h

    def _opc(self):
        o = {"foco": self.foco.value() / 100, "subtitulos": self.k_subs.isChecked(),
             "posicion_subs": self.c_pos.currentData() or "abajo"}
        if self.clip_actual is not None:
            try:
                o["titulo"] = P.titulo_de(self.clip_actual, self._fuente(self.clip_actual)[1])
            except Exception:  # noqa: BLE001
                pass
        if self.k_cam.isChecked() and self._cam_info:
            o["cam"], o["foco"] = self._cam_info["cam"], self._cam_info["foco"]
        return o

    def _fuente(self, clip):
        """(video, palabras) de ESE clip: los del directo traen su propio archivo."""
        if clip.fuente:
            return clip.fuente, clip.palabras
        return self.res["video"]["ruta"], self.res["palabras"]

    def _elegir_archivo(self):
        r, _ = QFileDialog.getOpenFileName(self, "Elige un video", "", "Videos (*.mp4 *.mov *.mkv *.webm *.avi *.m4v *.ts)")
        if r:
            self.entrada.setText(r)

    # ------------------------------------------------------------------ lista de clips
    def _llenar_lista(self, *_):
        actual = self.clip_actual
        orden = sorted(self.clips, key=(lambda c: -c.puntaje) if self.orden.currentIndex() == 0
                       else (lambda c: (not c.en_vivo, c.inicio)))
        orden = [c for c in orden if c.en_vivo] + [c for c in orden if not c.en_vivo]
        self.lista.blockSignals(True)
        self.lista.clear()
        for c in orden:
            marca = "🔴 " if c.en_vivo else ""
            it = QListWidgetItem(f"{marca}{mmss(c.inicio)}–{mmss(c.fin)}  ·  {c.dur:.0f} s  ·  {c.puntaje:.0f} pts\n"
                                 f"{c.titulo or c.razon}")
            if c.miniatura and os.path.exists(c.miniatura):
                it.setIcon(QIcon(c.miniatura))
            it.setData(Qt.UserRole, c)
            self.lista.addItem(it)
        self.lista.blockSignals(False)
        if actual in orden:
            self.lista.setCurrentRow(orden.index(actual))

    def _elegir_fila(self, fila):
        if fila < 0:
            return
        c = self.lista.item(fila).data(Qt.UserRole)
        self._poner_clip(c)

    def _seleccionar_clip(self, clip):
        for i in range(self.lista.count()):
            if self.lista.item(i).data(Qt.UserRole) is clip:
                self.lista.setCurrentRow(i)
                return

    def _poner_clip(self, c):
        self.clip_actual = c
        self.tiempo.seleccionar(c)
        self.info.setText(f"{c.titulo or '(sin título aún)'}\nDuración {c.dur:.0f} s · {c.razon}")
        self._cam_info = None
        self._ver_original(c)
        self._galeria("disenos", nueva=True)
        if self.k_cam.isChecked():
            video, _ = self._fuente(c)

            def buscar():
                return P.camara_de(video, c)

            def fin(info):
                if c is self.clip_actual and info:
                    self._cam_info = info
                    self.info.setText(self.info.text() + f"\nCámara detectada ✔ (confianza {info['confianza']:.0%})")
                    if self.modo_vista == "vista":
                        self._pedir_vista()
            self._correr(buscar, al_terminar=fin)

    # ------------------------------------------------------------------ analizar un video / link
    def analizar(self, ruta=None, auto=False):
        e = ruta or self.entrada.text().strip().strip('"')
        if not e:
            self._msg("Pega un link o elige un archivo.")
            return
        if not ruta and self.buffer is not None:       # ya sigo un directo: saco lo mejor de lo grabado
            seg = self.buffer.segundos_guardados()
            if seg < 60:
                self._msg(f"🔴 Estoy grabando el directo (llevo {seg} s). Al minuto y medio saco los mejores "
                          "momentos SOLA; no tienes que tocar nada más.")
                return
            self._analizar_grabado()
            return
        self.b_analizar.setEnabled(False)
        self._msg("Empezando…")
        n = self.n_clips.value() or None

        def trabajo(progreso=None):
            return P.analizar(e, self.client, n, self.dur_min.value(), self.dur_max.value(),
                              self.usar_voz.isChecked(), progreso)

        def fin(res):
            self.b_analizar.setEnabled(True)
            self.res = res
            for c in res["clips"]:                       # cada clip recuerda de qué archivo salió
                if not c.fuente:
                    c.fuente, c.palabras = res["video"]["ruta"], res["palabras"]
            self.clips = [c for c in self.clips if c.en_vivo] + list(res["clips"])
            self.tiempo.poner(res["linea"], res["clips"])
            self._llenar_lista()
            extra = ("con chat" if res["con_chat"] else "sin chat") + (", con voz" if res["con_voz"] else ", sin voz")
            if self.buffer is not None:
                self._msg(f"🔴 {len(res['clips'])} mejores momentos de lo grabado. Tócalos para ver los diseños; "
                          "sigo buscando más cada 4 min.")
            else:
                self._msg(f"{len(res['clips'])} clips en «{res['video']['titulo']}» ({extra}). "
                          "Toca cualquiera para ver su diseño.")
            if self.lista.count() and not (auto and self.clip_actual is not None):
                self.lista.setCurrentRow(0)

        h = self._correr(trabajo, al_terminar=fin)
        h.fallo.connect(lambda _: self.b_analizar.setEnabled(True))
        h.fallo.connect(lambda m: self._si_es_directo(m, e))
        return h

    def _si_es_directo(self, msg, url):
        if "EnVivo" in msg and not self.buffer:
            self._msg("🔴 Ese link es un directo EN VIVO: me conecto, lo voy grabando y te saco los momentos fuertes…")
            self._alternar_vivo()

    def _msg_vivo(self):
        """Cada 5 s, mientras sigo un directo: cuánto llevo grabado y cuántos momentos van."""
        if not self.buffer:
            self.reloj_vivo.stop()
            return
        seg = self.buffer.segundos_guardados()
        espera = 240 if self._t_grabado else 0          # la primera a los 90 s, luego cada 4 min
        if seg >= 90 and not self._buscando_grabado and time.time() - self._t_grabado >= espera:
            self._analizar_grabado(auto=True)
            return
        if time.time() - getattr(self, "_t_msg", 0) < 10:       # no tapo un mensaje recién puesto
            return
        n = len(self.clips)
        txt = (f"🔴 Grabando el directo · {seg // 60}:{seg % 60:02d} guardados · {n} momento(s) encontrados. ")
        if seg < 90:
            txt += f"Saco los primeros mejores momentos en {90 - seg} s, sola."
        elif self._t_grabado:
            falta = max(0, int(240 - (time.time() - self._t_grabado)))
            txt += f"Vuelvo a buscar en {falta // 60}:{falta % 60:02d} (o toca «Sacar clips de lo grabado»)."
        self.estado.setText(txt)

    # ------------------------------------------------------------------ galería y vista previa (se reproducen)
    def _vigilar_rango(self, pos):
        """Mientras se ve el momento original, se repite solo ese pedazo del video."""
        if not self._rango:
            return
        ini, fin = self._rango
        if pos < ini * 1000 - 800 or pos > fin * 1000:
            self.reproductor.setPosition(int(ini * 1000))

    def _ver_original(self, c):
        """Al instante: el momento tal cual, del video ya bajado (sin crear ningún archivo)."""
        if not HAY_VIDEO:
            return
        video, _ = self._fuente(c)
        self.modo_vista = "original"
        self._rango = (c.inicio, c.fin) if not c.fuente else (0.0, c.dur)
        self.reproductor.stop()
        self.reproductor.setSource(QUrl.fromLocalFile(str(video)))
        self.reproductor.setPosition(int(self._rango[0] * 1000))
        self.reproductor.play()

    def _poner_video(self, ruta):
        if HAY_VIDEO:
            self._rango = None
            self.reproductor.stop()
            self.reproductor.setSource(QUrl.fromLocalFile(str(ruta)))
            self.reproductor.play()
        else:                                           # sin QtMultimedia: un cuadro fijo
            png = str(Path(ruta).with_suffix(".png"))
            import subprocess
            from .utilidades import ffmpeg
            subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", "2", "-i", str(ruta), "-frames:v", "1", png],
                           capture_output=True)
            pm = QPixmap(png)
            if not pm.isNull():
                self.vista.setPixmap(pm.scaled(self.vista.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _ocupado(self, marca):
        return any(getattr(h, marca, False) and h.isRunning() for h in self._hilos)

    def _galeria(self, tipo="disenos", nueva=False):
        """Arma la galería: el clip con 12 diseños/letras a la vez. Tocar otra vez el mismo botón = página siguiente."""
        clip = self.clip_actual
        if not clip:
            self._msg("Primero elige un clip de la lista.")
            return
        if not nueva and tipo == self.pag_tipo and self.modo_vista == "galeria":
            self.pag_n += 1
        elif nueva or tipo != self.pag_tipo:
            self.pag_n = 0
        self.pag_tipo = tipo
        if self._ocupado("es_galeria"):
            self._gal_pendiente = tipo
            return
        self._gal_pendiente = None
        combos = G.pagina(tipo, self.c_diseno.currentData(), self.c_subs.currentData(), semilla=self.pag_n)
        video, pal = self._fuente(clip)
        opc = self._opc()
        nombres = {"disenos": "diseños", "letras": "tipos de letra", "mezcla": "combinaciones"}
        espera = f"⏳ Armando {len(combos)} {nombres.get(tipo, 'diseños')}…"
        if self.modo_vista == "original":
            espera = "▶ Así es el momento. " + espera + " (en un ratito los ves aquí mismo)"
        self.ayuda_vista.setText(espera)

        def trabajo(progreso=None):
            return P.galeria(video, clip, pal, combos, opc, progreso)

        def fin(ruta):
            if clip is not self.clip_actual:
                return
            self.combos, self.modo_vista = combos, "galeria"
            self._poner_video(ruta)
            extra = " (toca «🔤 Más letras» otra vez para ver más)" if tipo == "letras" else ""
            self.ayuda_vista.setText(f"👆 Toca el diseño que te guste y lo pongo en grande. ¿Ninguno? «🔄 Otros diseños».{extra}")
            self._msg(f"Galería lista: {len(combos)} {nombres.get(tipo, 'diseños')} de tu clip.")
            if self._gal_pendiente:
                self._galeria(self._gal_pendiente)

        h = self._correr(trabajo, al_terminar=fin)
        h.es_galeria = True
        h.avance.connect(lambda m: self.ayuda_vista.setText(
            ("▶ Así es el momento. " if self.modo_vista == "original" else "") + "⏳ " + m)
            if clip is self.clip_actual and "%" in m else None)
        h.fallo.connect(lambda m: self.ayuda_vista.setText("⚠ " + m))

    def _tocar_vista(self, x, y):
        if self.modo_vista != "galeria" or not self.combos:
            return
        k = G.celda_en(x, y, self.vista.width(), self.vista.height(), len(self.combos))
        if k is None:
            return
        d, e = self.combos[k]
        for combo, valor in ((self.c_diseno, d), (self.c_subs, e)):
            i = combo.findData(valor)
            if i >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(i)
                combo.blockSignals(False)
        self._msg(f"Elegiste «{G.etiqueta((d, e))}». Así queda tu clip; cambia lo que quieras o expórtalo.")
        self.modo_vista = "vista"
        self._refrescar_vista()

    def _ver_elegido(self):
        self.modo_vista = "vista"
        self._refrescar_vista()

    def _pedir_vista(self, *_):
        if self.modo_vista == "galeria" and self.combos:
            self.modo_vista = "vista"               # cambiaste algo a mano: se ve el elegido
        self.temporizador.start()

    def _refrescar_vista(self):
        if not self.clip_actual:
            return
        if self._ocupado("es_vista"):
            self._vista_pendiente = True
            return
        self._vista_pendiente = False
        clip = self.clip_actual
        video, pal = self._fuente(clip)
        diseno, estilo = self.c_diseno.currentData(), self.c_subs.currentData()
        opc = self._opc()
        nombre = G.etiqueta((diseno, estilo))
        self.ayuda_vista.setText(f"⏳ Preparando «{nombre}»…")

        def trabajo():
            return P.vista_video(video, clip, pal, diseno, estilo, opc)

        def fin(ruta):
            if clip is self.clip_actual and self.modo_vista == "vista":
                self._poner_video(ruta)
                self.ayuda_vista.setText(f"▶ «{nombre}» · así sale tu clip. Toca «🎨 Ver diseños» para volver a verlos todos, o «⬇️ Guardar clip».")
            if self._vista_pendiente:
                self._refrescar_vista()

        h = self._correr(trabajo, al_terminar=fin)
        h.es_vista = True
        h.fallo.connect(lambda m: self.ayuda_vista.setText("⚠ " + m))

    # ------------------------------------------------------------------ título y exportar
    def _titulo(self):
        clip = self.clip_actual
        if not clip:
            return
        _, pal = self._fuente(clip)

        def trabajo():
            return P.poner_titulo(clip, pal, self.client, self.modelo)

        def fin(c):
            h = c.hashtags
            self.info.setText(f"{c.titulo}\nTikTok: {' '.join(h.get('tiktok', []))}\n"
                              f"Reels: {' '.join(h.get('reels', []))}\nShorts: {' '.join(h.get('shorts', []))}")
            self._llenar_lista()
        self._correr(trabajo, al_terminar=fin)

    def _exportar(self, clip=None):
        clip = clip or self.clip_actual
        if not clip:
            return None
        video, pal = self._fuente(clip)
        diseno, estilo, opc = self.c_diseno.currentData(), self.c_subs.currentData(), self._opc()
        self._msg(f"Guardando el clip con «{G.etiqueta((diseno, estilo))}»…")

        def trabajo():
            if not clip.titulo:
                P.poner_titulo(clip, pal, self.client, self.modelo)
            return P.exportar(video, clip, pal, diseno, estilo, opc)

        return self._correr(trabajo, al_terminar=lambda r: self._msg(f"✅ Clip guardado: {r}"))

    def _exportar_todos(self):
        if not self.clips:
            return
        diseno, estilo, opc = self.c_diseno.currentData(), self.c_subs.currentData(), self._opc()
        clips = list(self.clips)
        fuentes = {id(c): self._fuente(c) for c in clips}

        def trabajo(progreso=None):
            salidas = []
            for i, c in enumerate(clips, 1):
                if progreso:
                    progreso(f"Exportando {i}/{len(clips)}…")
                video, pal = fuentes[id(c)]
                if not c.titulo:
                    P.poner_titulo(c, pal, self.client, self.modelo)
                salidas.append(P.exportar(video, c, pal, diseno, estilo, opc, rapido=True))
            return salidas

        self._correr(trabajo, al_terminar=lambda r: self._msg(f"{len(r)} clips guardados en {CARPETA_CLIPS}"))

    # ------------------------------------------------------------------ directo en vivo
    def _alternar_vivo(self):
        if self.buffer:
            self._detener_vivo()
            return
        url = self.entrada.text().strip()
        if not F.es_link(url):
            self._msg("Para seguir un directo pega el link del canal en vivo.")
            return
        self.b_vivo.setEnabled(False)
        self._msg("Conectando al directo…")
        minutos = self.min_buffer.value()

        def conectar():
            b = BV.BufferVivo(url, minutos=minutos)
            b.iniciar()
            return b

        def fin(b):
            self.buffer = b
            self.chat_vivo = CH.abrir_chat_vivo(url)
            if self.chat_vivo:
                self.chat_vivo.iniciar()
            sens = {0: 2.2, 1: 1.6, 2: 3.0}[self.sens.currentIndex()]
            self.monitor = BV.MonitorVivo(b, lambda p, r: self.aviso_vivo.emit(p, r), self.chat_vivo,
                                          sensibilidad=sens, espera=self.espera.value())
            self.monitor.start()
            self.reloj_vivo.start()
            self.b_vivo.setText("■ Parar directo")
            self.b_analizar.setText("✂️  Sacar clips de lo grabado")
            self.b_vivo.setVisible(True)
            self.b_vivo.setEnabled(True)
            self.b_atras.setEnabled(True)
            self.b_grabado.setEnabled(True)
            self._msg(f"🔴 Es un directo: lo estoy siguiendo («{b.titulo[:60]}»). Cada momento bueno aparece "
                      "solo en la lista; tócalo para ver los diseños.")
            QTimer.singleShot(6000, self._estado_chat)

        h = self._correr(conectar, al_terminar=fin)
        h.fallo.connect(lambda _: self.b_vivo.setEnabled(True))

    def _estado_chat(self):
        if not self.buffer:
            return
        if self.chat_vivo is None:
            self._msg(self.estado.text() + "  ·  Chat: esta plataforma no lo permite (uso audio y voz).")
        else:
            e = getattr(self.chat_vivo, "estado", "")
            self._msg(self.estado.text() + f"  ·  Chat: {e or 'conectado'}")

    def _analizar_grabado(self, auto=False):
        if not self.buffer or self._buscando_grabado:
            return
        self._buscando_grabado = True
        self._t_grabado = time.time()
        b = self.buffer
        salida = str(CARPETA_TRABAJO / f"grabado_{int(time.time())}.mp4")
        viejos = sorted(CARPETA_TRABAJO.glob("grabado_*.mp4"), key=lambda p: p.stat().st_mtime)
        usados = {str(c.fuente) for c in self.clips if c.fuente} | {str(getattr(self.clip_actual, "fuente", ""))}
        for p in viejos[:-1]:                           # no llenar el disco con copias viejas del directo
            if str(p) not in usados:
                try:
                    p.unlink()
                except OSError:
                    pass

        def unir():
            return b.exportar_todo(salida)

        def fin(ruta):
            def listo(*_):
                self._buscando_grabado = False
            h2 = self.analizar(ruta, auto=auto)         # el link del directo se queda en la caja
            if h2 is not None:
                h2.finished.connect(listo)
            else:
                listo()
        self._msg(f"🔴 Buscando los mejores momentos de lo grabado ({b.segundos_guardados() // 60} min)…")
        h = self._correr(unir, al_terminar=fin)
        h.fallo.connect(lambda _: setattr(self, "_buscando_grabado", False))

    def _detener_vivo(self):
        for o in (self.monitor, self.chat_vivo):
            if o:
                o.detener()
        if self.buffer:
            self.buffer.detener()
        self.buffer = self.monitor = self.chat_vivo = None
        self._t_grabado = 0.0
        self.b_vivo.setText("● Grabar directo")
        self.b_analizar.setText("✂️  Sacar clips")
        self.b_vivo.setVisible(False)
        self.b_atras.setEnabled(False)
        self.b_grabado.setEnabled(False)
        self._msg("Directo detenido. Tus clips quedan en la lista.")

    def _sacar_clip_vivo(self, puntaje, razon, espera):
        """Corta los últimos segundos del buffer, lo transcribe, le pone título y lo suma a la lista."""
        b, seg = self.buffer, self.seg_atras.value()
        if not b:
            return
        usar_voz, client, modelo = self.usar_voz.isChecked(), self.client, self.modelo

        def trabajo(progreso=None):
            if espera:
                time.sleep(espera)                      # deja que pase lo que viene DESPUÉS del momento
            salida = str(CARPETA_TRABAJO / f"vivo_{int(time.time())}.mp4")
            b.clip_ultimos(seg, salida)
            dur = duracion(salida)
            pal = TR.transcribir(salida, client=client) if usar_voz else []
            c = Clip(0.0, dur, puntaje, razon, fuente=salida, palabras=pal, en_vivo=True)
            P.poner_titulo(c, pal, client, modelo)
            c.miniatura = P.miniatura(salida, dur / 2, CARPETA_TRABAJO / f"min_{int(time.time())}.jpg")
            return c

        def fin(c):
            self.clips.insert(0, c)
            self._llenar_lista()
            if self.clip_actual is None and self.lista.count():
                self.lista.setCurrentRow(0)
            self._msg(f"🔴 Clip nuevo del directo: «{c.titulo or c.razon}» ({c.puntaje:.0f} pts)")
            if self.k_autoexp.isChecked():
                self._exportar(c)

        self._correr(trabajo, al_terminar=fin)

    def _clipear_atras(self):
        self._msg("Cortando lo que acaba de pasar…")
        self._sacar_clip_vivo(100.0, "clip manual", 0)

    def _al_detectar_vivo(self, puntaje, razon):
        self._msg(f"🔥 ¡Eso fue clipeable! ({razon}, {puntaje:.0f})")
        if self.k_auto.isChecked():
            self._sacar_clip_vivo(puntaje, razon, 8)
        if not self.k_voz.isChecked():
            return
        try:
            from tools import luna_voz as LV
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            ruta = LV.sintetizar("¡Eso fue clipeable!" + (" Ya lo estoy guardando." if self.k_auto.isChecked() else " Dime y lo recorto."))
            self._audio, self._reproductor = QAudioOutput(), QMediaPlayer()
            self._reproductor.setAudioOutput(self._audio)
            self._reproductor.setSource(QUrl.fromLocalFile(str(ruta)))
            self._reproductor.play()
        except Exception:  # noqa: BLE001
            pass

    def closeEvent(self, e):
        self._detener_vivo()
        if HAY_VIDEO:                                   # suelta el archivo de la vista para poder borrarlo
            try:
                self.reproductor.stop()
                self.reproductor.setSource(QUrl())
            except Exception:  # noqa: BLE001
                pass
        if not any(h.isRunning() for h in Trabajo.vivos):
            P.borrar_temporales()                       # nada de vista previa queda ocupando espacio
            self.res, self.clips, self.clip_actual = None, [], None
            try:
                self.lista.clear()
            except Exception:  # noqa: BLE001
                pass
        super().closeEvent(e)


if __name__ == "__main__":
    import sys
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    try:
        from dotenv import load_dotenv
        from groq import Groq
        load_dotenv()
        cli = Groq(api_key=os.getenv("GROQ_API_KEY")) if os.getenv("GROQ_API_KEY") else None
    except Exception:  # noqa: BLE001
        cli = None
    w = PanelClipping(client=cli)
    w.resize(1150, 760)
    w.show()
    sys.exit(app.exec())
