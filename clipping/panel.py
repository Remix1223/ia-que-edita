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
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QSlider, QSpinBox,
                               QVBoxLayout, QWidget)

from . import CARPETA_CLIPS, CARPETA_TRABAJO, LOG
from . import buffer_vivo as BV
from . import chat as CH
from . import disenos as DS
from . import fuentes as F
from . import pipeline as P
from . import subtitulos as SB
from . import transcripcion as TR
from .deteccion import Clip
from .utilidades import duracion, mmss

ORO = "#F0BC4E"
FONDO = "#0B1410"


class Trabajo(QThread):
    """Corre una función larga sin congelar la ventana."""
    avance = Signal(str)
    listo = Signal(object)
    fallo = Signal(str)

    def __init__(self, fn, *a, **kw):
        super().__init__()
        self.fn, self.a, self.kw = fn, a, kw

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
        self.temporizador = QTimer(self, singleShot=True, interval=250)
        self.temporizador.timeout.connect(self._refrescar_vista)

    # ------------------------------------------------------------------ interfaz
    def _ui(self):
        raiz = QHBoxLayout(self)
        izq, der = QVBoxLayout(), QVBoxLayout()
        raiz.addLayout(izq, 5)
        raiz.addLayout(der, 4)

        fila = QHBoxLayout()
        self.entrada = QLineEdit(placeholderText="Pega un link (YouTube, Twitch, Kick, TikTok…, en vivo o grabado) o elige un archivo")
        b_arch = QPushButton("Archivo…")
        b_arch.clicked.connect(self._elegir_archivo)
        self.b_analizar = QPushButton("Analizar", objectName="oro")
        self.b_analizar.clicked.connect(self.analizar)
        fila.addWidget(self.entrada, 1), fila.addWidget(b_arch), fila.addWidget(self.b_analizar)
        izq.addLayout(fila)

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
        izq.addLayout(aj)

        self.estado = QLabel("Listo.")
        self.estado.setWordWrap(True)
        izq.addWidget(self.estado)
        self.tiempo = LineaTiempo()
        self.tiempo.elegido.connect(self._seleccionar_clip)
        izq.addWidget(self.tiempo)
        self.lista = QListWidget()
        self.lista.setIconSize(QSize(54, 96))
        self.lista.currentRowChanged.connect(self._elegir_fila)
        izq.addWidget(self.lista, 1)

        vivo = QHBoxLayout()
        self.b_vivo = QPushButton("● Grabar directo")
        self.b_vivo.clicked.connect(self._alternar_vivo)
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
        for w in (self.b_vivo, self.min_buffer, self.b_atras, self.seg_atras, self.b_grabado):
            vivo.addWidget(w)
        izq.addLayout(vivo)
        auto = QHBoxLayout()
        self.k_auto = QCheckBox("Clipear automático")
        self.k_auto.setChecked(True)
        self.k_autoexp = QCheckBox("y exportar solo")
        self.k_voz = QCheckBox("Luna me avisa")
        self.k_voz.setChecked(True)
        self.espera = QSpinBox(minimum=10, maximum=600, value=45, prefix="cada ≥ ", suffix=" s")
        self.sens = QComboBox()
        self.sens.addItems(["Sensibilidad media", "Alta (más clips)", "Baja (solo lo mejor)"])
        for w in (self.k_auto, self.k_autoexp, self.k_voz, self.espera, self.sens):
            auto.addWidget(w)
        izq.addLayout(auto)

        # derecha: vista previa en vivo
        self.vista = QLabel("Elige un clip para ver el diseño")
        self.vista.setAlignment(Qt.AlignCenter)
        self.vista.setMinimumSize(300, 530)
        self.vista.setStyleSheet("background:#050A07;border:1px solid #24402F;border-radius:12px")
        der.addWidget(self.vista, 1)
        self.t_slider = QSlider(Qt.Horizontal)
        self.t_slider.valueChanged.connect(self._pedir_vista)
        der.addWidget(self.t_slider)

        f1 = QHBoxLayout()
        self.c_diseno = QComboBox()
        for k, v in DS.DISENOS.items():
            self.c_diseno.addItem(k.capitalize(), k)
            self.c_diseno.setItemData(self.c_diseno.count() - 1, v, Qt.ToolTipRole)
        self.c_subs = QComboBox()
        for k in SB.ESTILOS:
            self.c_subs.addItem("Subtítulos: " + k, k)
        self.k_subs = QCheckBox("Subs")
        self.k_subs.setChecked(True)
        self.k_cam = QCheckBox("Cámara auto")
        self.k_cam.setToolTip("Busca la cara del streamer para armar «Dividido» y centrar «Enfoque»")
        self.k_cam.setChecked(True)
        self.k_cam.toggled.connect(lambda _: self._poner_clip(self.clip_actual) if self.clip_actual else None)
        for w in (self.c_diseno, self.c_subs, self.k_subs, self.k_cam):
            f1.addWidget(w)
        der.addLayout(f1)
        self.foco = QSlider(Qt.Horizontal, minimum=0, maximum=100, value=50)
        der.addWidget(QLabel("Foco del recorte (izq ↔ der)"))
        der.addWidget(self.foco)
        for w in (self.c_diseno, self.c_subs):
            w.currentIndexChanged.connect(self._pedir_vista)
        self.k_subs.toggled.connect(self._pedir_vista)
        self.foco.valueChanged.connect(self._pedir_vista)

        self.info = QLabel("")
        self.info.setWordWrap(True)
        der.addWidget(self.info)
        fb = QHBoxLayout()
        b_tit = QPushButton("Título + hashtags")
        b_tit.clicked.connect(self._titulo)
        self.b_exp = QPushButton("Exportar clip", objectName="oro")
        self.b_exp.clicked.connect(lambda: self._exportar())
        b_todos = QPushButton("Exportar todos")
        b_todos.clicked.connect(self._exportar_todos)
        for w in (b_tit, self.b_exp, b_todos):
            fb.addWidget(w)
        der.addLayout(fb)

    # ------------------------------------------------------------------ utilidades
    def _msg(self, t):
        self.estado.setText(t)

    def _correr(self, fn, *a, al_terminar=None, **kw):
        h = Trabajo(fn, *a, **kw)
        h.avance.connect(self._msg)
        h.fallo.connect(lambda e: self._msg("⚠ " + e))
        if al_terminar:
            h.listo.connect(al_terminar)
        h.finished.connect(lambda: self._hilos.remove(h) if h in self._hilos else None)
        self._hilos.append(h)
        h.start()
        return h

    def _opc(self):
        o = {"foco": self.foco.value() / 100, "subtitulos": self.k_subs.isChecked()}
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
            it = QListWidgetItem(f"{marca}{c.puntaje:.0f} pts  ·  {mmss(c.inicio)}–{mmss(c.fin)}  ·  {c.dur:.0f} s\n{c.titulo or c.razon}")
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
        self.t_slider.blockSignals(True)
        self.t_slider.setRange(0, max(1, int(c.dur * 10) - 1))
        self.t_slider.setValue(min(15, self.t_slider.maximum()))
        self.t_slider.blockSignals(False)
        self.info.setText(f"{c.titulo or '(sin título aún)'}\nDuración {c.dur:.0f} s · {c.razon}")
        self._cam_info = None
        self._pedir_vista()
        if self.k_cam.isChecked():
            video, _ = self._fuente(c)

            def buscar():
                return P.camara_de(video, c)

            def fin(info):
                if c is self.clip_actual and info:
                    self._cam_info = info
                    self.info.setText(self.info.text() + f"\nCámara detectada ✔ (confianza {info['confianza']:.0%})")
                    self._pedir_vista()
            self._correr(buscar, al_terminar=fin)

    # ------------------------------------------------------------------ analizar un video / link
    def analizar(self):
        e = self.entrada.text().strip().strip('"')
        if not e:
            self._msg("Pega un link o elige un archivo.")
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
            self.clips = [c for c in self.clips if c.en_vivo] + list(res["clips"])
            self.tiempo.poner(res["linea"], res["clips"])
            self._llenar_lista()
            extra = ("con chat" if res["con_chat"] else "sin chat") + (", con voz" if res["con_voz"] else ", sin voz")
            self._msg(f"{len(res['clips'])} clips en «{res['video']['titulo']}» ({extra}). "
                      "Toca cualquiera para ver su diseño.")
            if self.lista.count():
                self.lista.setCurrentRow(0)

        h = self._correr(trabajo, al_terminar=fin)
        h.fallo.connect(lambda _: self.b_analizar.setEnabled(True))
        h.fallo.connect(lambda m: self._si_es_directo(m, e))

    def _si_es_directo(self, msg, url):
        if "EnVivo" in msg and not self.buffer:
            self._msg("Ese link es un directo en vivo: empiezo a seguirlo y a clipear.")
            self._alternar_vivo()

    # ------------------------------------------------------------------ vista previa
    def _pedir_vista(self, *_):
        self.temporizador.start()

    def _refrescar_vista(self):
        if not self.clip_actual:
            return
        if any(getattr(h, "es_vista", False) and h.isRunning() for h in self._hilos):
            self._vista_pendiente = True
            return
        self._vista_pendiente = False
        clip = self.clip_actual
        video, pal = self._fuente(clip)
        diseno, estilo, t = self.c_diseno.currentData(), self.c_subs.currentData(), self.t_slider.value() / 10
        opc = self._opc()
        salida = str(CARPETA_TRABAJO / "vista.png")

        def trabajo():
            return P.vista(video, clip, pal, diseno, estilo, t, opc, salida)

        def fin(ruta):
            pm = QPixmap(ruta)
            if not pm.isNull():
                self.vista.setPixmap(pm.scaled(self.vista.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            if self._vista_pendiente:
                self._refrescar_vista()

        h = self._correr(trabajo, al_terminar=fin)
        h.es_vista = True

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.clip_actual:
            self._pedir_vista()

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
        self._msg("Exportando…")

        def trabajo():
            if not clip.titulo:
                P.poner_titulo(clip, pal, self.client, self.modelo)
            return P.exportar(video, clip, pal, diseno, estilo, opc)

        return self._correr(trabajo, al_terminar=lambda r: self._msg(f"Listo: {r}"))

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
            self.b_vivo.setText("■ Parar directo")
            self.b_vivo.setEnabled(True)
            self.b_atras.setEnabled(True)
            self.b_grabado.setEnabled(True)
            self._msg(f"Siguiendo «{b.titulo}». Los clips irán saliendo solos en la lista.")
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

    def _analizar_grabado(self):
        if not self.buffer:
            return
        b = self.buffer
        salida = str(CARPETA_TRABAJO / f"grabado_{int(time.time())}.mp4")
        self._msg("Uniendo lo grabado del directo…")

        def unir():
            return b.exportar_todo(salida)

        def fin(ruta):
            self.entrada.setText(ruta)
            self.analizar()
        self._correr(unir, al_terminar=fin)

    def _detener_vivo(self):
        for o in (self.monitor, self.chat_vivo):
            if o:
                o.detener()
        if self.buffer:
            self.buffer.detener()
        self.buffer = self.monitor = self.chat_vivo = None
        self.b_vivo.setText("● Grabar directo")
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
