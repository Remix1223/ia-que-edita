"""
Estudio de Reels · Mi asistente Luna

Interfaz: fondo aurora animado, Luna como un orbe tipo Siri al lado, chat con botones rápidos,
video listo con vista previa, REPRODUCTOR DE MÚSICA y conversación por MICRÓFONO.
Luna habla sola: lee en voz alta lo que responde, te da recomendaciones mientras conversan, te avisa
cómo va el video y puede charlar contigo (y ponerte música) mientras lo edita.

Ejecutar:  python main.py
"""
import html
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np
from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QPropertyAnimation, QRect, QSize, Qt, QThread,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QLinearGradient, QPainter, QPainterPath,
                           QPalette, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFrame, QGraphicsOpacityEffect,
                               QHBoxLayout, QLabel, QLayout, QLineEdit, QProgressBar, QPushButton,
                               QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget)

try:
    from PySide6.QtMultimedia import QAudioFormat, QAudioOutput, QAudioSource, QMediaDevices, QMediaPlayer
except Exception:  # noqa: BLE001
    QAudioFormat = QAudioOutput = QAudioSource = QMediaDevices = QMediaPlayer = None

from llm_handler import LLMHandler
from tools import luna_voz as LV

FUENTE = "Segoe UI"
RAIZ = os.path.dirname(os.path.abspath(__file__))


# =============================================================================
# Fondo aurora animado
# =============================================================================
class FondoAurora(QWidget):
    COLORES = [(120, 70, 255, 70), (0, 190, 255, 55), (255, 60, 160, 45), (255, 170, 60, 28)]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.t = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(40)

    def _tick(self):
        self.t += 0.012
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        base = QLinearGradient(0, 0, w, h)
        base.setColorAt(0, QColor(7, 7, 22))
        base.setColorAt(1, QColor(10, 6, 30))
        p.fillRect(self.rect(), base)
        m = max(w, h)
        for i, (r, g, b, a) in enumerate(self.COLORES):
            cx = w * (0.5 + 0.42 * math.sin(self.t * (0.6 + 0.2 * i) + i * 1.9))
            cy = h * (0.5 + 0.40 * math.cos(self.t * (0.5 + 0.17 * i) + i * 2.4))
            rad = m * (0.55 + 0.08 * math.sin(self.t + i))
            grad = QRadialGradient(QPointF(cx, cy), rad)
            grad.setColorAt(0, QColor(r, g, b, a))
            grad.setColorAt(1, QColor(r, g, b, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawEllipse(QPointF(cx, cy), rad, rad)
        vin = QRadialGradient(QPointF(w / 2, h / 2), m * 0.8)
        vin.setColorAt(0.6, QColor(0, 0, 0, 0))
        vin.setColorAt(1, QColor(0, 0, 0, 120))
        p.setBrush(vin)
        p.drawRect(self.rect())


# =============================================================================
# Orbe de la IA (tipo Siri)
# =============================================================================
class OrbeIA(QWidget):
    ESTADOS = {"reposo": 0.16, "pensando": 0.55, "trabajando": 0.95, "hablando": 0.60,
               "escuchando": 0.30}
    TINTES = {"escuchando": (70, 200, 255), "hablando": (215, 115, 255)}
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(250, 250)
        self.setCursor(Qt.PointingHandCursor)
        self.estado = "reposo"
        self.nivel = 0.0
        self.t = 0.0
        self.energia = 0.16
        self.objetivo = 0.16
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(16)
        self._fin_pulso = QTimer(self)
        self._fin_pulso.setSingleShot(True)
        self._fin_pulso.timeout.connect(lambda: self.set_estado("reposo"))

    def set_estado(self, nombre):
        self.estado = nombre
        self.objetivo = self.ESTADOS.get(nombre, 0.16)

    def set_nivel(self, n):
        """Volumen de tu voz (0 a 1): el orbe se mueve con lo que dices."""
        self.nivel = max(self.nivel * 0.5, float(n))

    def mousePressEvent(self, e):
        self.clicked.emit()

    def pulso(self, ms=1400):
        """La IA 'habla' un momento."""
        self.set_estado("hablando")
        self._fin_pulso.start(ms)

    def _tick(self):
        if self.estado == "escuchando":
            self.nivel *= 0.88
            self.objetivo = 0.22 + 0.85 * self.nivel
        elif self.estado == "hablando":     # respira como una voz tranquila
            self.objetivo = 0.50 + 0.20 * math.sin(self.t * 3.3) * math.sin(self.t * 1.3 + 1.0)
        self.t += 0.016 * (1.0 + 2.6 * self.energia)
        self.energia += (self.objetivo - self.energia) * 0.07
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        c = QPointF(w / 2, h / 2)
        e, t = self.energia, self.t
        R = min(w, h) * 0.33 * (1 + 0.018 * math.sin(t * 1.6) + 0.035 * e * math.sin(t * 6.5))

        # halo exterior
        for k, (mult, alfa) in enumerate(((1.5, 40), (1.3, 58), (1.15, 75))):
            g = QRadialGradient(c, R * mult)
            tr, tg, tb = self.TINTES.get(self.estado, (150, 90, 255))
            col = QColor(tr, tg, tb, int(alfa * (0.6 + e)))
            g.setColorAt(0.35, col)
            g.setColorAt(1, QColor(80, 120, 255, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawEllipse(c, R * mult, R * mult)

        path = QPainterPath()
        path.addEllipse(c, R, R)
        cuerpo = QRadialGradient(c + QPointF(-R * 0.25, -R * 0.35), R * 1.5)
        cuerpo.setColorAt(0, QColor(55, 40, 120))
        cuerpo.setColorAt(1, QColor(6, 4, 22))
        p.fillPath(path, cuerpo)

        p.save()
        p.setClipPath(path)
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        colores = [(0, 205, 255), (190, 70, 255), (255, 70, 160), (255, 175, 70)]
        for i, (r, g_, b) in enumerate(colores):
            ang = t * (0.7 + 0.28 * i) + i * 1.7
            off = R * (0.30 + 0.20 * e)
            bx = c.x() + math.cos(ang) * off * (1 + 0.3 * math.sin(t * 0.9 + i))
            by = c.y() + math.sin(ang * 1.25) * off
            rad = R * (0.70 + 0.14 * math.sin(t * 1.3 + i * 2) + 0.22 * e)
            gr = QRadialGradient(QPointF(bx, by), rad)
            gr.setColorAt(0, QColor(r, g_, b, 185))
            gr.setColorAt(1, QColor(r, g_, b, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(gr)
            p.drawEllipse(QPointF(bx, by), rad, rad)

        # ondas (como la voz de Siri)
        amp = R * (0.05 + 0.36 * e)
        for j, (alfa, ancho, vel, frec) in enumerate(((235, 2.6, 1.0, 2.6), (150, 2.0, 1.45, 3.4),
                                                      (95, 1.6, 0.8, 4.4))):
            onda = QPainterPath()
            n = 70
            for k in range(n + 1):
                u = -1 + 2 * k / n
                env = max(0.0, 1 - u * u) ** 1.4
                y = c.y() + math.sin(u * math.pi * frec + t * 3.2 * vel + j * 1.7) * amp * env
                pt = QPointF(c.x() + u * R, y)
                onda.moveTo(pt) if k == 0 else onda.lineTo(pt)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(120, 200, 255, int(alfa * 0.35)), ancho * 4.2, Qt.SolidLine, Qt.RoundCap))
            p.drawPath(onda)
            p.setPen(QPen(QColor(255, 255, 255, alfa), ancho, Qt.SolidLine, Qt.RoundCap))
            p.drawPath(onda)
        p.restore()

        # brillo de vidrio y borde
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        brillo = QRadialGradient(c + QPointF(-R * 0.35, -R * 0.55), R * 0.9)
        brillo.setColorAt(0, QColor(255, 255, 255, 120))
        brillo.setColorAt(1, QColor(255, 255, 255, 0))
        p.save()
        p.setClipPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(brillo)
        p.drawEllipse(c + QPointF(-R * 0.35, -R * 0.55), R * 0.9, R * 0.55)
        p.restore()
        borde = QLinearGradient(c + QPointF(-R, -R), c + QPointF(R, R))
        borde.setColorAt(0, QColor(255, 255, 255, 150))
        borde.setColorAt(0.5, QColor(160, 140, 255, 40))
        borde.setColorAt(1, QColor(0, 200, 255, 120))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(borde, 2))
        p.drawEllipse(c, R, R)


# =============================================================================
# Layout que acomoda los botones en varias líneas
# =============================================================================
class FlowLayout(QLayout):
    def __init__(self, parent=None, h=8, v=8):
        super().__init__(parent)
        self._items, self._h, self._v = [], h, v
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._layout(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _layout(self, rect, solo_medir):
        x, y, alto_linea = rect.x(), rect.y(), 0
        for it in self._items:
            w, h = it.sizeHint().width(), it.sizeHint().height()
            if x + w > rect.right() and alto_linea > 0:
                x, y, alto_linea = rect.x(), y + alto_linea + self._v, 0
            if not solo_medir:
                it.setGeometry(QRect(x, y, w, h))
            x += w + self._h
            alto_linea = max(alto_linea, h)
        return y + alto_linea - rect.y()


# =============================================================================
# Piezas del chat
# =============================================================================
ESTILO_BURBUJA_IA = ("QLabel{background:rgba(22,20,50,0.78);border:1px solid rgba(255,255,255,0.12);"
                     "border-radius:18px;color:#EEEBFF;padding:12px 16px;}")
ESTILO_BURBUJA_YO = ("QLabel{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #7C4DFF,stop:1 #00A8FF);"
                     "border-radius:18px;color:white;padding:12px 16px;}")
ESTILO_CHIP = ("QPushButton{background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.22);"
               "border-radius:17px;color:#F2EFFF;padding:8px 16px;}"
               "QPushButton:hover{background:rgba(124,77,255,0.45);border:1px solid rgba(190,170,255,0.9);}"
               "QPushButton:pressed{background:rgba(0,168,255,0.55);}")


def _aparecer(widget):
    ef = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(ef)
    an = QPropertyAnimation(ef, b"opacity", widget)
    an.setDuration(380)
    an.setStartValue(0.0)
    an.setEndValue(1.0)
    an.setEasingCurve(QEasingCurve.OutCubic)
    an.finished.connect(lambda: widget.setGraphicsEffect(None))
    an.start()
    widget._anim = an


def _con_negritas(texto):
    """El markdown que a veces trae Luna (**negrita**, # título, `código`) -> texto con formato, sin asteriscos."""
    t = html.escape(re.sub(r"(?m)^#{1,4} +(.+)$", r"**\1**", texto))
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t).replace("**", "")
    t = re.sub(r"`([^`\n]+)`", r"\1", t)
    return '<span style="white-space:pre-wrap;">' + t.replace("\n", "<br>") + "</span>"


class Burbuja(QWidget):
    def __init__(self, texto, es_yo, ancho_max):
        super().__init__()
        fila = QHBoxLayout(self)
        fila.setContentsMargins(0, 0, 0, 0)
        self.lbl = QLabel()
        self.lbl.setTextFormat(Qt.PlainText if es_yo else Qt.RichText)
        self.lbl.setText(texto if es_yo else _con_negritas(texto))
        self.lbl.setWordWrap(True)
        self.lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl.setStyleSheet(ESTILO_BURBUJA_YO if es_yo else ESTILO_BURBUJA_IA)
        self.lbl.setFont(QFont(FUENTE, 11))
        self.lbl.setMaximumWidth(ancho_max)
        self.lbl.setMinimumWidth(min(ancho_max, 420 if not es_yo else 120))
        self.lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        if es_yo:
            fila.addStretch(1)
            fila.addWidget(self.lbl)
        else:
            fila.addWidget(self.lbl)
            fila.addStretch(1)
        _aparecer(self)


class FilaChips(QWidget):
    elegido = Signal(dict)

    def __init__(self, opciones):
        super().__init__()
        lay = FlowLayout(self)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.MinimumExpanding)
        for o in opciones:
            b = QPushButton(o["texto"])
            b.setCursor(Qt.PointingHandCursor)
            b.setFont(QFont(FUENTE, 10))
            b.setStyleSheet(ESTILO_CHIP)
            b.clicked.connect(lambda _=False, op=o: self.elegido.emit(op))
            lay.addWidget(b)
        _aparecer(self)


class TarjetaMomentos(QFrame):
    """Los momentos que eligió Luna, en miniaturas numeradas: ✕ lo quita, ↻ lo cambia por otro."""
    elegido = Signal(dict)

    def __init__(self, momentos, antes=False):
        super().__init__()
        self.setStyleSheet("QFrame{background:rgba(22,20,50,0.78);border:1px solid rgba(255,255,255,0.14);"
                           "border-radius:18px;} QLabel{background:transparent;border:none;color:#EEEBFF;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        titulo = QLabel(("Los mejores momentos" if antes else "Momentos elegidos") + " · ✕ quitar · ↻ cambiar")
        titulo.setFont(QFont(FUENTE, 10, QFont.DemiBold))
        lay.addWidget(titulo)
        rejilla = QWidget()
        flujo = FlowLayout(rejilla)
        for m in momentos:
            celda = QWidget()
            col = QVBoxLayout(celda)
            col.setContentsMargins(2, 2, 2, 2)
            col.setSpacing(2)
            img = QLabel()
            pm = QPixmap(m["png"])
            if not pm.isNull():
                img.setPixmap(pm.scaled(92, 70, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
            img.setFixedSize(92, 70)
            img.setToolTip(m.get("ayuda") or f"Momento {m['n']} · en {m['t']:.1f} s del edit")
            col.addWidget(img)
            fila = QHBoxLayout()
            num = QLabel(f"{m['n']}" + (f" · {m['pie']}" if m.get("pie") else ""))
            num.setFont(QFont(FUENTE, 9, QFont.Bold))
            fila.addWidget(num)
            for txt, verbo, ayuda in (("✕", "Quita", "Quitar este momento"), ("↻", "Cambia", "Cambiarlo por otro")):
                b = QPushButton(txt)
                b.setToolTip(ayuda)
                b.setCursor(Qt.PointingHandCursor)
                b.setFixedSize(26, 22)
                b.setStyleSheet(ESTILO_CHIP)
                b.clicked.connect(lambda _=False, n=m["n"], v=verbo: self.elegido.emit(
                    {"texto": f"{v} el momento {n}", "valor": f"{v} el momento {n}", "accion": "directo"}))
                fila.addWidget(b)
            col.addLayout(fila)
            flujo.addWidget(celda)
        lay.addWidget(rejilla)
        self.setMaximumWidth(560)
        _aparecer(self)


class TarjetaImagen(QFrame):
    """Cuadros del ejemplo (arriba) y de tu edit (abajo). Un clic la abre en grande."""

    def __init__(self, ruta):
        super().__init__()
        self.ruta = ruta
        self.setStyleSheet("QFrame{background:rgba(22,20,50,0.78);border:1px solid rgba(255,255,255,0.14);"
                           "border-radius:18px;} QLabel{background:transparent;border:none;color:#EEEBFF;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        titulo = QLabel("El ejemplo y tu edit, lado a lado")
        titulo.setFont(QFont(FUENTE, 10, QFont.DemiBold))
        lay.addWidget(titulo)
        img = QLabel()
        pm = QPixmap(ruta)
        if not pm.isNull():
            img.setPixmap(pm.scaledToWidth(min(530, pm.width()), Qt.SmoothTransformation))
        lay.addWidget(img)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Ver en grande")
        self.setMaximumWidth(560)
        _aparecer(self)

    def mousePressEvent(self, _e):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.ruta))


class TarjetaCanciones(QFrame):
    """Las canciones recomendadas, por secciones: por qué encaja cada una, ▶️ Escuchar (aquí mismo) y ✅ Usar esta."""
    elegido = Signal(dict)

    def __init__(self, secciones):
        super().__init__()
        self.botones = {}                                # id -> sus botones ▶️/⏸
        self.setStyleSheet("QFrame{background:rgba(22,20,50,0.78);border:1px solid rgba(255,255,255,0.14);"
                           "border-radius:18px;} QLabel{background:transparent;border:none;color:#EEEBFF;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(4)
        for k, sec in enumerate(secciones):
            cab = QLabel(("" if k == 0 else "\n") + sec["titulo"])
            cab.setFont(QFont(FUENTE, 12, QFont.Bold))
            cab.setStyleSheet("color:#F3D58A;")
            lay.addWidget(cab)
            for c in sec["canciones"]:
                fila = QHBoxLayout()
                col = QVBoxLayout()
                col.setSpacing(0)
                nombre = f"{c['titulo']} — {c['artista']}"
                titulo = QLabel(f"{c['n']}. {nombre}" + (f" ({c['anio']})" if c.get("anio") else ""))
                titulo.setFont(QFont(FUENTE, 10, QFont.DemiBold))
                por = QLabel(c.get("por_que", ""))
                por.setStyleSheet("color:#B7B2E8;")
                por.setFont(QFont(FUENTE, 9))
                for lb in (titulo, por):
                    lb.setTextFormat(Qt.PlainText)
                    lb.setWordWrap(True)
                    col.addWidget(lb)
                fila.addLayout(col, 1)
                for txt, ayuda, op in (
                        ("▶️ Escuchar", "Escuchar aquí, desde el estribillo", {"texto": nombre, "valor": c["id"], "accion": "escuchar"}),
                        ("✅ Usar", "Bajarla y usarla en el edit", {"texto": f"Usar «{c['titulo']}»",
                                                                "valor": f"Usar la recomendada {c['id']}", "accion": "directo"})):
                    b = QPushButton(txt)
                    b.setToolTip(ayuda)
                    b.setCursor(Qt.PointingHandCursor)
                    b.setFont(QFont(FUENTE, 10))
                    b.setStyleSheet(ESTILO_CHIP)
                    b.clicked.connect(lambda _=False, o=op: self.elegido.emit(o))
                    fila.addWidget(b, 0, Qt.AlignVCenter)
                    if op["accion"] == "escuchar":
                        self.botones[c["id"]] = b
                lay.addLayout(fila)
        self.setMaximumWidth(680)
        _aparecer(self)

    def marcar(self, id_, estado):
        """estado de la canción id_: «sonando», «cargando» o None; las demás vuelven a ▶️ Escuchar."""
        for k, b in self.botones.items():
            b.setText({"sonando": "⏸ Pausar", "cargando": "⏳ Cargando"}.get(estado, "▶️ Escuchar") if k == id_ else "▶️ Escuchar")


class TarjetaVideo(QFrame):
    def __init__(self, ruta, titulo=None):
        super().__init__()
        self.ruta = ruta
        self.setStyleSheet("QFrame{background:rgba(22,20,50,0.78);border:1px solid rgba(255,255,255,0.14);"
                           "border-radius:18px;} QLabel{background:transparent;border:none;color:#EEEBFF;}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(16)
        miniatura = QLabel()
        miniatura.setFixedSize(112, 200)
        miniatura.setAlignment(Qt.AlignCenter)
        pm = self._miniatura(ruta)
        if pm:
            miniatura.setPixmap(pm.scaled(112, 200, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
            miniatura.setStyleSheet("border-radius:12px;")
        else:
            miniatura.setText("🎬")
            miniatura.setStyleSheet("font-size:40px;")
        lay.addWidget(miniatura)
        col = QVBoxLayout()
        nombre = QLabel(titulo or os.path.basename(ruta))
        nombre.setFont(QFont(FUENTE, 11, QFont.Bold))
        nombre.setWordWrap(True)
        sub = QLabel("Video vertical 1080×1920 · listo para subir")
        sub.setStyleSheet("color:#A8A3D6;")
        col.addWidget(nombre)
        col.addWidget(sub)
        col.addStretch(1)
        fila = QHBoxLayout()
        for texto, fn in (("▶  Ver aquí", self.abrir), ("↗  Abrir fuera", self.abrir_fuera),
                          ("📁  Carpeta", self.carpeta)):
            b = QPushButton(texto)
            b.setCursor(Qt.PointingHandCursor)
            b.setFont(QFont(FUENTE, 10, QFont.DemiBold))
            b.setStyleSheet("QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #7C4DFF,stop:1 #00A8FF);"
                            "border:none;border-radius:16px;color:white;padding:9px 18px;}"
                            "QPushButton:hover{background:#8F68FF;}")
            b.clicked.connect(fn)
            fila.addWidget(b)
        fila.addStretch(1)
        col.addLayout(fila)
        lay.addLayout(col, 1)
        self.setMaximumWidth(560)
        _aparecer(self)

    @staticmethod
    def _miniatura(ruta):
        try:
            import imageio_ffmpeg
            png = os.path.join(tempfile.gettempdir(), "miniatura_reel.png")
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-v", "error", "-ss", "1.2", "-i", ruta,
                            "-frames:v", "1", "-vf", "scale=224:-1", png], timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            pm = QPixmap(png)
            return pm if not pm.isNull() else None
        except Exception:  # noqa: BLE001
            return None

    def abrir(self):
        """Reproduce el video AQUÍ, dentro del chat (si tu PySide6 no trae video, lo abre fuera)."""
        try:
            from PySide6.QtMultimedia import QAudioOutput as _AO, QMediaPlayer as _MP
            from PySide6.QtMultimediaWidgets import QVideoWidget
        except Exception:  # noqa: BLE001
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.ruta))
            return
        if getattr(self, "_player", None) is not None:          # segundo clic: pausa / sigue
            if self._player.playbackState() == _MP.PlaybackState.PlayingState:
                self._player.pause()
            else:
                self._player.play()
            return
        self._video = QVideoWidget()
        self._video.setFixedSize(270, 480)
        self._video.setStyleSheet("background:black;border-radius:12px;")
        lay = self.layout()
        vieja = lay.itemAt(0).widget()
        lay.replaceWidget(vieja, self._video)
        vieja.hide()
        self._player, self._audio = _MP(self), _AO(self)
        self._player.setAudioOutput(self._audio)
        self._player.setVideoOutput(self._video)
        self._player.setSource(QUrl.fromLocalFile(self.ruta))
        self._player.setLoops(_MP.Loops.Infinite if hasattr(_MP, "Loops") else 1)
        self._player.play()
        self.setMaximumWidth(720)

    def abrir_fuera(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.ruta))

    def carpeta(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(self.ruta)))


# =============================================================================
# Hilo de trabajo (el chat y el render no congelan la ventana)
# =============================================================================
class Trabajador(QThread):
    listo = Signal(dict)
    fallo = Signal(str)
    estado = Signal(str)
    habla = Signal(str)
    habla_frase = Signal(str)       # frases sueltas de la respuesta, apenas están listas

    def __init__(self, handler, mensaje, archivos):
        super().__init__()
        self.handler, self.mensaje, self.archivos = handler, mensaje, archivos

    def run(self):
        self.handler.on_estado = self.estado.emit
        self.handler.on_habla = self.habla.emit
        self.handler.on_habla_frase = self.habla_frase.emit
        try:
            r = self.handler.enviar_mensaje(self.mensaje, self.archivos or None)
            if isinstance(r, str):
                r = {"texto": r, "opciones": [], "video": None}
            self.listo.emit(r)
        except Exception as e:  # noqa: BLE001
            self.fallo.emit(str(e))


class HiloHabla(QThread):
    """Prepara la voz de Luna por frases: la primera sale rápido y el resto llega mientras ella habla."""
    parte = Signal(int, str, bool)      # ident, ruta del audio, ¿es la última?
    fallo = Signal(int, str)

    def __init__(self, ident, texto):
        super().__init__()
        self.ident, self.t = ident, texto
        self._cancelado = False

    def cancelar(self):
        self._cancelado = True

    @property
    def cancelado(self):
        return self._cancelado

    def run(self):
        try:
            partes = LV.dividir_texto(self.t)
            for i, trozo in enumerate(partes):
                if self._cancelado:
                    return
                ruta = LV.sintetizar(trozo)
                if self._cancelado:
                    return
                self.parte.emit(self.ident, ruta, i == len(partes) - 1)
        except Exception as e:  # noqa: BLE001
            self.fallo.emit(self.ident, str(e))


# =============================================================================
# Micrófono (se captura con Qt, sin instalar nada extra) y trabajos en segundo plano
# =============================================================================
FORMATOS_AUDIO = {}
if QAudioFormat is not None:
    FORMATOS_AUDIO = {QAudioFormat.SampleFormat.Int16: "int16", QAudioFormat.SampleFormat.Float: "float32",
                      QAudioFormat.SampleFormat.Int32: "int32", QAudioFormat.SampleFormat.UInt8: "uint8"}


class Microfono(QObject):
    """Escucha el micrófono: detecta tu frase (modo 'frase') o solo muestra el volumen (modo 'prueba')."""
    nivel = Signal(float)
    frase = Signal(bytes)       # WAV con lo que dijiste
    vacio = Signal()            # no dijiste nada
    fallo = Signal(str)
    prueba = Signal(float)      # volumen máximo al terminar la prueba

    def __init__(self, parent=None):
        super().__init__(parent)
        self.src = self.io = self.conv = self.det = None
        self.modo = "frase"
        self.pend = np.zeros(0, np.int16)
        self.pico = 0.0
        self.nombre = ""
        self.watch = QTimer(self)
        self.watch.setSingleShot(True)
        self.watch.timeout.connect(self._sin_datos)
        self.fin_prueba = QTimer(self)
        self.fin_prueba.setSingleShot(True)
        self.fin_prueba.timeout.connect(self._terminar_prueba)

    @property
    def activo(self):
        return self.src is not None

    def iniciar(self, nombre=None, modo="frase"):
        self.detener()
        if QMediaDevices is None:
            self.fallo.emit("Tu instalación de PySide6 no trae el audio (QtMultimedia). "
                            "Reinstala con:  pip install --upgrade PySide6")
            return False
        disp = None
        if nombre:
            for d in QMediaDevices.audioInputs():
                if d.description() == nombre:
                    disp = d
                    break
        if disp is None:
            disp = QMediaDevices.defaultAudioInput()
        if disp is None or disp.isNull():
            self.fallo.emit("No encuentro ningún micrófono en esta computadora. Conéctalo o actívalo en "
                            "Configuración → Sistema → Sonido → Entrada.")
            return False
        fmt = QAudioFormat()
        fmt.setSampleRate(LV.SR)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not disp.isFormatSupported(fmt):
            fmt = disp.preferredFormat()
        formato = FORMATOS_AUDIO.get(fmt.sampleFormat())
        if formato is None:
            self.fallo.emit("Ese micrófono usa un formato de audio que no puedo leer. Prueba con otro de la lista.")
            return False
        self.nombre = disp.description()
        self.conv = LV.ConversorPCM(fmt.channelCount(), fmt.sampleRate(), formato)
        self.src = QAudioSource(disp, fmt, self)
        self.io = self.src.start()
        err = getattr(self.src.error(), "name", str(self.src.error()))
        if self.io is None or "NoError" not in err:
            self.detener()
            self.fallo.emit("No pude abrir el micrófono. Revisa que Windows permita a las apps de escritorio "
                            "usarlo (Configuración → Privacidad y seguridad → Micrófono) y que ninguna otra "
                            "app lo tenga bloqueado.")
            return False
        self.io.readyRead.connect(self._leer)
        self.modo = modo
        self.det = LV.DetectorHabla() if modo == "frase" else None
        self.pend = np.zeros(0, np.int16)
        self.pico = 0.0
        self.watch.start(3500)
        if modo == "prueba":
            self.fin_prueba.start(6000)
        return True

    def detener(self):
        self.watch.stop()
        self.fin_prueba.stop()
        if self.src is not None:
            try:
                self.src.stop()
            except Exception:  # noqa: BLE001
                pass
        self.src = self.io = None

    def _leer(self):
        if self.io is None:
            return
        datos = bytes(self.io.readAll())
        if datos:
            self.alimentar_bytes(datos)

    def alimentar_bytes(self, datos: bytes):
        """Entrada del audio crudo (separado para poder probarlo sin micrófono)."""
        self.watch.stop()
        pcm = self.conv.convertir(datos)
        if pcm.size == 0:
            return
        self.pend = np.concatenate([self.pend, pcm])
        while self.pend.size >= LV.BLOQUE and self.src is not None:
            b, self.pend = self.pend[:LV.BLOQUE], self.pend[LV.BLOQUE:]
            if self.modo == "prueba":
                rms = float(np.sqrt(np.mean(b.astype(np.float32) ** 2)))
                self.pico = max(self.pico, rms)
                self.nivel.emit(min(1.0, rms / 1800.0))
                continue
            self.nivel.emit(self.det.alimentar(b))
            if self.det.estado == "listo":
                audio = self.det.audio()
                self.detener()
                self.frase.emit(LV.a_wav(audio))
                return
            if self.det.estado == "nada":
                self.detener()
                self.vacio.emit()
                return

    def _sin_datos(self):
        self.detener()
        self.fallo.emit("El micrófono no me está mandando audio. Puede estar silenciado, bloqueado por "
                        "Windows o ser otro dispositivo: prueba elegir otro en la lista «Micrófono».")

    def _terminar_prueba(self):
        pico = self.pico
        self.detener()
        self.prueba.emit(pico)


class HiloTranscribe(QThread):
    """Convierte lo que dijiste en texto (Whisper de Groq) sin congelar la ventana."""
    texto = Signal(str)
    vacio = Signal()
    fallo = Signal(str)

    def __init__(self, client, wav):
        super().__init__()
        self.client, self.wav = client, wav

    def run(self):
        try:
            t = LV.transcribir(self.client, self.wav)
            self.texto.emit(t) if t else self.vacio.emit()
        except Exception as e:  # noqa: BLE001
            self.fallo.emit(str(e))


class HiloMusica(QThread):
    """Resuelve un comando de música (puede buscar en internet) sin congelar la ventana."""
    listo = Signal(dict)
    fallo = Signal(str)

    def __init__(self, handler, intent):
        super().__init__()
        self.handler, self.intent = handler, intent

    def run(self):
        try:
            self.listo.emit(self.handler.ejecutar_musica(self.intent))
        except Exception as e:  # noqa: BLE001
            self.fallo.emit(str(e))


class HiloEscuchar(QThread):
    """Busca en YouTube dónde está lo mejor de una canción recomendada sin congelar la ventana (no baja nada)."""
    listo = Signal(dict)
    fallo = Signal(str)

    def __init__(self, handler, id_, de_nuevo=False):
        super().__init__()
        self.handler, self.id_, self.de_nuevo = handler, id_, de_nuevo

    def run(self):
        try:
            self.listo.emit(self.handler.escuchar_cancion(self.id_, self.de_nuevo))
        except Exception as e:  # noqa: BLE001
            self.fallo.emit(str(e))


class HiloCharla(QThread):
    """Conversa con Luna mientras ella está editando un video."""
    listo = Signal(dict)
    fallo = Signal(str)

    def __init__(self, handler, texto):
        super().__init__()
        self.handler, self.texto = handler, texto

    def run(self):
        try:
            self.listo.emit(self.handler.charla_mientras_trabaja(self.texto))
        except Exception as e:  # noqa: BLE001
            self.fallo.emit(str(e))


# =============================================================================
# Ventana principal
# =============================================================================
class Ventana(QWidget):
    TXT_REPOSO = "Aquí estoy contigo"
    IDLE_PRIMER = 45        # segundos sin actividad antes del primer consejo
    IDLE_ENTRE = 90         # segundos entre consejos
    IDLE_MAX = 8            # consejos por sesión
    DESPEDIDAS = ("adios", "chao", "hasta luego", "eso es todo", "gracias luna", "nos vemos",
                  "deja de escucharme", "para de escucharme")
    DUCK = 0.12             # la música baja a este nivel cuando Luna habla o te escucha

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Estudio de Reels · Luna")
        self.resize(1220, 800)
        self.setMinimumSize(980, 720)
        self.setAcceptDrops(True)
        self.handler = LLMHandler()
        self.ajustes = LV.cargar_ajustes()
        self.hilo = None
        self.adjuntos = []
        self.fila_chips = None
        self.voz_activa = True          # Luna habla en voz alta
        self.modo_voz = False           # conversación por micrófono encendida
        self._transcribiendo = False
        self._vacios = 0
        self.habla = None
        self._voz_id = 0
        self._hablando = False
        self._hilos_voz = set()
        self._aux = set()               # hilos de música / charla vivos
        self._cola = []                 # audios listos esperando su turno
        self._textos_pend = []          # frases por preparar (una a la vez, en orden)
        self._stream_activo = False     # la IA todavía está escribiendo y Luna va hablando por frases
        self._sonando = False
        self._avisos = set()
        self._ult_actividad = time.time()
        self._ult_consejo = 0.0
        self._n_consejos = 0
        # --- voz de Luna
        self.reproductor = None
        # --- música
        self.musica = None
        self.lista_musica, self.idx_musica = [], -1
        self._pide_oir = None                            # la recomendada que tocaste para oír
        self.vol_musica = float(self.ajustes.get("volumen_musica", 0.6))
        self._fade = None
        self._saltar_a = 0
        if QMediaPlayer is not None:
            try:
                self.salida = QAudioOutput()
                self.salida.setVolume(0.9)
                self.reproductor = QMediaPlayer()
                self.reproductor.setAudioOutput(self.salida)
                self.reproductor.mediaStatusChanged.connect(self._estado_audio)
                self.reproductor.errorOccurred.connect(lambda *_: self._siguiente_audio())
            except Exception:  # noqa: BLE001
                self.reproductor = None
            try:
                self.musica_sal = QAudioOutput()
                self.musica_sal.setVolume(self.vol_musica)
                self.musica = QMediaPlayer()
                self.musica.setAudioOutput(self.musica_sal)
                self.musica.mediaStatusChanged.connect(self._musica_estado)
                self.musica.errorOccurred.connect(self._musica_error)
                self.musica.playbackStateChanged.connect(lambda *_: self._actualiza_musica_ui())
            except Exception:  # noqa: BLE001
                self.musica = None
        # --- micrófono
        self.mic = Microfono(self)
        self.mic.nivel.connect(self._nivel_mic)
        self.mic.frase.connect(self._frase_lista)
        self.mic.vacio.connect(self._mic_vacio)
        self.mic.fallo.connect(self._fallo_mic)
        self.mic.prueba.connect(self._fin_prueba)

        self.fondo = FondoAurora(self)
        raiz = QHBoxLayout(self)
        raiz.setContentsMargins(26, 26, 26, 26)
        raiz.setSpacing(22)

        # ---- panel de Luna (izquierda)
        izq = QFrame()
        izq.setFixedWidth(330)
        izq.setStyleSheet("QFrame{background:rgba(255,255,255,0.045);border:1px solid rgba(255,255,255,0.10);"
                          "border-radius:28px;} QLabel{background:transparent;border:none;}")
        li = QVBoxLayout(izq)
        li.setContentsMargins(18, 20, 18, 18)
        li.setSpacing(4)
        marca = QLabel("Mi asistente Luna")
        marca.setAlignment(Qt.AlignCenter)
        marca.setFont(QFont(FUENTE, 13, QFont.Bold))
        marca.setStyleSheet("color:#F3D58A;letter-spacing:2px;")
        li.addWidget(marca)
        self.orbe = OrbeIA()
        self.orbe.setMinimumSize(200, 200)
        self.orbe.clicked.connect(self.dar_consejo)
        li.addWidget(self.orbe, 1)
        self.titulo = QLabel("Estudio de Reels")
        self.titulo.setAlignment(Qt.AlignCenter)
        self.titulo.setFont(QFont(FUENTE, 16, QFont.Bold))
        self.titulo.setStyleSheet("color:white;")
        self.sub = QLabel(self.TXT_REPOSO)
        self.sub.setAlignment(Qt.AlignCenter)
        self.sub.setWordWrap(True)
        self.sub.setFont(QFont(FUENTE, 10))
        self.sub.setStyleSheet("color:#B7B2E8;")
        li.addWidget(self.titulo)
        li.addWidget(self.sub)
        self.barra = QProgressBar()
        self.barra.setFixedHeight(6)
        self.barra.setTextVisible(False)
        self.barra.setRange(0, 100)
        self.barra.setStyleSheet("QProgressBar{background:rgba(255,255,255,0.10);border:none;border-radius:3px;}"
                                 "QProgressBar::chunk{border-radius:3px;background:qlineargradient("
                                 "x1:0,y1:0,x2:1,y2:0,stop:0 #7C4DFF,stop:1 #00D0FF);}")
        self.barra.hide()
        li.addSpacing(4)
        li.addWidget(self.barra)
        li.addSpacing(6)

        fila_voz = QHBoxLayout()
        self.btn_idea = QPushButton("💡  Dame una idea")
        self.btn_idea.setCursor(Qt.PointingHandCursor)
        self.btn_idea.setFont(QFont(FUENTE, 10, QFont.DemiBold))
        self.btn_idea.setMinimumHeight(38)
        self.btn_idea.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.18);"
            "border-radius:19px;color:#EEEBFF;padding:6px 12px;}"
            "QPushButton:hover{background:rgba(124,77,255,0.40);}")
        self.btn_idea.clicked.connect(self.dar_consejo)
        self.btn_vol = QPushButton("🔊")
        self.btn_vol.setFixedSize(38, 38)
        self.btn_vol.setCursor(Qt.PointingHandCursor)
        self.btn_vol.setToolTip("Voz de Luna: activar / silenciar")
        self.btn_vol.clicked.connect(self.toggle_volumen)
        fila_voz.addWidget(self.btn_idea, 1)
        fila_voz.addWidget(self.btn_vol)
        li.addLayout(fila_voz)

        self.btn_clipping = QPushButton("🎬  Clipping")
        self.btn_clipping.setCursor(Qt.PointingHandCursor)
        self.btn_clipping.setFont(QFont(FUENTE, 10, QFont.DemiBold))
        self.btn_clipping.setMinimumHeight(38)
        self.btn_clipping.setToolTip("Saca clips de videos, links y directos")
        self.btn_clipping.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.18);"
            "border-radius:19px;color:#EEEBFF;padding:6px 12px;}"
            "QPushButton:hover{background:rgba(124,77,255,0.40);}")
        self.btn_clipping.clicked.connect(self.abrir_clipping)
        li.addWidget(self.btn_clipping)

        self.btn_hablar = QPushButton()
        self.btn_hablar.setCursor(Qt.PointingHandCursor)
        self.btn_hablar.setFont(QFont(FUENTE, 11, QFont.DemiBold))
        self.btn_hablar.setMinimumHeight(42)
        self.btn_hablar.clicked.connect(self.toggle_conversacion)
        li.addWidget(self.btn_hablar)

        fila_mic = QHBoxLayout()
        self.combo_mic = QComboBox()
        self.combo_mic.setFont(QFont(FUENTE, 9))
        self.combo_mic.setToolTip("Micrófono que usa Luna")
        self.combo_mic.setStyleSheet(
            "QComboBox{background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.18);"
            "border-radius:13px;color:#EEEBFF;padding:5px 10px;}"
            "QComboBox::drop-down{border:none;width:22px;}"
            "QComboBox QAbstractItemView{background:#15123a;color:#EEEBFF;border:1px solid "
            "rgba(255,255,255,0.2);selection-background-color:#7C4DFF;outline:none;}")
        self.combo_mic.activated.connect(self._eligio_mic)
        btn_probar = QPushButton("Probar")
        btn_probar.setCursor(Qt.PointingHandCursor)
        btn_probar.setFont(QFont(FUENTE, 9, QFont.DemiBold))
        btn_probar.setStyleSheet("QPushButton{background:rgba(255,255,255,0.08);border:1px solid "
                                 "rgba(255,255,255,0.18);border-radius:13px;color:#EEEBFF;padding:6px 10px;}"
                                 "QPushButton:hover{background:rgba(124,77,255,0.40);}")
        btn_probar.clicked.connect(self.probar_mic)
        fila_mic.addWidget(self.combo_mic, 1)
        fila_mic.addWidget(btn_probar)
        li.addLayout(fila_mic)
        self.nivel_mic = QProgressBar()
        self.nivel_mic.setFixedHeight(6)
        self.nivel_mic.setTextVisible(False)
        self.nivel_mic.setRange(0, 100)
        self.nivel_mic.setStyleSheet(
            "QProgressBar{background:rgba(255,255,255,0.10);border:none;border-radius:3px;}"
            "QProgressBar::chunk{border-radius:3px;background:qlineargradient("
            "x1:0,y1:0,x2:1,y2:0,stop:0 #35E0A1,stop:1 #00D0FF);}")
        li.addWidget(self.nivel_mic)

        # ---- reproductor de música
        tarjeta = QFrame()
        tarjeta.setStyleSheet("QFrame{background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.12);"
                              "border-radius:16px;} QLabel{background:transparent;border:none;}")
        lm = QVBoxLayout(tarjeta)
        lm.setContentsMargins(12, 8, 12, 8)
        lm.setSpacing(4)
        self.lbl_musica = QLabel("🎵 Nada sonando · pídeme «ponme música»")
        self.lbl_musica.setFont(QFont(FUENTE, 9))
        self.lbl_musica.setStyleSheet("color:#D8D3FF;")
        lm.addWidget(self.lbl_musica)
        fila_m = QHBoxLayout()
        fila_m.setSpacing(4)
        estilo_mb = ("QPushButton{background:transparent;border:none;color:#EEEBFF;font-size:15px;"
                     "border-radius:14px;} QPushButton:hover{background:rgba(255,255,255,0.14);}")
        self.btn_prev = QPushButton("⏮")
        self.btn_play = QPushButton("▶")
        self.btn_next = QPushButton("⏭")
        self.btn_carpeta = QPushButton("📂")
        for b, tip in ((self.btn_prev, "Anterior"), (self.btn_play, "Pausa / seguir"),
                       (self.btn_next, "Siguiente"), (self.btn_carpeta, "Abrir mi carpeta de música")):
            b.setFixedSize(30, 28)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.setStyleSheet(estilo_mb)
            fila_m.addWidget(b)
        self.btn_prev.clicked.connect(self._musica_anterior)
        self.btn_play.clicked.connect(self._musica_toggle)
        self.btn_next.clicked.connect(self._musica_siguiente)
        self.btn_carpeta.clicked.connect(self._abrir_carpeta_musica)
        self.slider_vol = QSlider(Qt.Horizontal)
        self.slider_vol.setRange(0, 100)
        self.slider_vol.setValue(int(self.vol_musica * 100))
        self.slider_vol.setToolTip("Volumen de la música")
        self.slider_vol.setStyleSheet(
            "QSlider::groove:horizontal{height:4px;background:rgba(255,255,255,0.18);border-radius:2px;}"
            "QSlider::sub-page:horizontal{background:#7C4DFF;border-radius:2px;}"
            "QSlider::handle:horizontal{width:12px;height:12px;margin:-4px 0;border-radius:6px;background:white;}")
        self.slider_vol.valueChanged.connect(self._slider_volumen)
        fila_m.addWidget(self.slider_vol, 1)
        lm.addLayout(fila_m)
        li.addSpacing(2)
        li.addWidget(tarjeta)

        nuevo = QPushButton("＋  Nuevo chat")
        nuevo.setCursor(Qt.PointingHandCursor)
        nuevo.setFont(QFont(FUENTE, 10, QFont.DemiBold))
        nuevo.setStyleSheet("QPushButton{background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.18);"
                            "border-radius:16px;color:#EEEBFF;padding:8px;}"
                            "QPushButton:hover{background:rgba(124,77,255,0.40);}")
        nuevo.clicked.connect(self.nuevo_chat)
        li.addWidget(nuevo)
        raiz.addWidget(izq)

        # ---- chat (derecha)
        der = QFrame()
        der.setStyleSheet("QFrame#panel{background:rgba(255,255,255,0.045);border:1px solid rgba(255,255,255,0.10);"
                          "border-radius:28px;}")
        der.setObjectName("panel")
        ld = QVBoxLayout(der)
        ld.setContentsMargins(22, 20, 22, 18)
        ld.setSpacing(12)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(
            "QScrollArea{background:transparent;} QWidget#cont{background:transparent;}"
            "QScrollBar:vertical{background:transparent;width:8px;margin:2px;}"
            "QScrollBar::handle:vertical{background:rgba(255,255,255,0.22);border-radius:4px;min-height:30px;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}")
        self.cont = QWidget()
        self.cont.setObjectName("cont")
        self.lista = QVBoxLayout(self.cont)
        self.lista.setContentsMargins(4, 4, 10, 4)
        self.lista.setSpacing(12)
        self.lista.addStretch(1)
        self.scroll.setWidget(self.cont)
        ld.addWidget(self.scroll, 1)

        self.lbl_adj = QLabel("")
        self.lbl_adj.setStyleSheet("color:#F0C060;background:transparent;border:none;")
        self.lbl_adj.setFont(QFont(FUENTE, 9))
        self.lbl_adj.hide()
        ld.addWidget(self.lbl_adj)

        barra_in = QFrame()
        barra_in.setObjectName("entrada")
        barra_in.setStyleSheet("QFrame#entrada{background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.16);"
                               "border-radius:26px;}")
        bi = QHBoxLayout(barra_in)
        bi.setContentsMargins(10, 6, 8, 6)
        self.btn_adj = QPushButton("📎")
        self.btn_adj.setFixedSize(40, 40)
        self.btn_adj.setCursor(Qt.PointingHandCursor)
        self.btn_adj.setStyleSheet("QPushButton{background:transparent;border:none;font-size:18px;border-radius:20px;}"
                                   "QPushButton:hover{background:rgba(255,255,255,0.12);}")
        self.btn_adj.clicked.connect(self.elegir_adjuntos)
        self.btn_mic = QPushButton("🎙️")
        self.btn_mic.setFixedSize(40, 40)
        self.btn_mic.setCursor(Qt.PointingHandCursor)
        self.btn_mic.setToolTip("Hablar con Luna")
        self.btn_mic.setStyleSheet("QPushButton{background:transparent;border:none;font-size:18px;border-radius:20px;}"
                                   "QPushButton:hover{background:rgba(255,255,255,0.12);}")
        self.btn_mic.clicked.connect(self.toggle_conversacion)
        self.caja = QLineEdit()
        self.caja.setPlaceholderText("Escríbele a Luna: mándame un video con 📎 y dime qué quieres, o «ponme música de lofi»…")
        self.caja.setFont(QFont(FUENTE, 11))
        self.caja.setStyleSheet("QLineEdit{background:transparent;border:none;color:white;padding:8px;"
                                "selection-background-color:#7C4DFF;}")
        self.caja.returnPressed.connect(self.enviar_desde_caja)
        self.caja.textChanged.connect(lambda _: self._actividad())
        self.btn_env = QPushButton("➤")
        self.btn_env.setFixedSize(42, 42)
        self.btn_env.setCursor(Qt.PointingHandCursor)
        self.btn_env.setStyleSheet("QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #7C4DFF,stop:1 #00A8FF);"
                                   "border:none;border-radius:21px;color:white;font-size:17px;}"
                                   "QPushButton:hover{background:#8F68FF;} QPushButton:disabled{background:#3a3560;}")
        self.btn_env.clicked.connect(self.enviar_desde_caja)
        bi.addWidget(self.btn_adj)
        bi.addWidget(self.btn_mic)
        bi.addWidget(self.caja, 1)
        bi.addWidget(self.btn_env)
        ld.addWidget(barra_in)
        raiz.addWidget(der, 1)

        self.fondo.lower()
        self._actualiza_vol()
        self._actualiza_mic()
        self._actualiza_musica_ui()
        self._llenar_mics()
        self.t_idle = QTimer(self)
        self.t_idle.timeout.connect(self._revisar_idle)
        self.t_idle.start(5000)
        QTimer.singleShot(150, self.bienvenida)

    # ------------------------------------------------------------------ utilidades UI
    def resizeEvent(self, e):
        self.fondo.setGeometry(self.rect())
        super().resizeEvent(e)

    def _actividad(self):
        self._ult_actividad = time.time()

    def _ancho_burbuja(self):
        return max(320, int(self.scroll.viewport().width() * 0.78))

    def _agregar(self, widget):
        self.lista.insertWidget(self.lista.count() - 1, widget)
        QTimer.singleShot(60, lambda: self.scroll.verticalScrollBar().setValue(
            self.scroll.verticalScrollBar().maximum()))
        QTimer.singleShot(420, lambda: self.scroll.verticalScrollBar().setValue(
            self.scroll.verticalScrollBar().maximum()))

    def _luna_dice(self, texto, voz=None):
        """Burbuja de Luna + la dice en voz alta."""
        self._agregar(Burbuja(texto, False, self._ancho_burbuja()))
        if not self.decir(voz or texto):
            self.orbe.pulso()

    def _quitar_chips(self):
        if self.fila_chips is not None:
            self.fila_chips.setParent(None)
            self.fila_chips.deleteLater()
            self.fila_chips = None

    def bienvenida(self):
        texto, voz = self.handler.saludo()
        self._agregar(Burbuja(texto, False, self._ancho_burbuja()))
        ops = [{"texto": "✂️ Editar un video", "valor": "editar_video", "accion": None},
               {"texto": "🔥 Tendencia con fotos", "valor": "Quiero hacer una tendencia con fotos", "accion": None},
               {"texto": "📊 Video explicativo", "valor": "Hazme un video explicativo", "accion": None}]
        self._poner_chips(ops)
        if not self.decir(voz):
            self.orbe.pulso(1800)

    def nuevo_chat(self):
        if self.hilo and self.hilo.isRunning():
            return
        self.parar_voz()
        self.handler.reiniciar()
        self._quitar_chips()
        while self.lista.count() > 1:
            it = self.lista.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.adjuntos = []
        self._actualiza_adj()
        self._actividad()
        self.bienvenida()

    # ------------------------------------------------------------------ adjuntos
    def elegir_adjuntos(self):
        rutas, _ = QFileDialog.getOpenFileNames(
            self, "Elige archivos", "", "Imágenes, GIFs y videos (*.png *.jpg *.jpeg *.gif *.webp *.bmp *.mp4 *.mov *.mkv *.webm *.avi *.m4v *.mp3 *.wav *.m4a *.ogg *.flac);;Todos (*.*)")
        if rutas:
            self.adjuntos += rutas
            self._actualiza_adj()

    def _actualiza_adj(self):
        if self.adjuntos:
            self.lbl_adj.setText(f"📎 {len(self.adjuntos)} archivo(s) listo(s) para enviar "
                                 "(se mandan con tu próximo mensaje)")
            self.lbl_adj.show()
        else:
            self.lbl_adj.hide()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        rutas = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if rutas:
            self.adjuntos += rutas
            self._actualiza_adj()

    # ------------------------------------------------------------------ chips
    def _poner_chips(self, opciones):
        self._quitar_chips()
        if not opciones:
            return
        self.fila_chips = FilaChips(opciones)
        self.fila_chips.elegido.connect(self._chip)
        self._agregar(self.fila_chips)

    def _chip(self, op):
        accion = op.get("accion")
        if accion == "abrir_carpeta_musica":
            self._abrir_carpeta_musica()
            return
        if accion == "abrir_url":
            url = QUrl(op["valor"])
            if url.isLocalFile() and url.toLocalFile().lower().endswith(".mp4") and os.path.exists(url.toLocalFile()):
                self._agregar(TarjetaVideo(url.toLocalFile()))          # los previews se ven aquí mismo
                return
            QDesktopServices.openUrl(url)
            return
        if accion == "editar_linea":
            self._linea_de_tiempo()
            return
        if accion == "escuchar":                         # los botones se quedan: puedes escuchar las 3 y elegir
            self._escuchar(op)
            return
        if accion == "directo":                          # botón de la editora: va a Luna, no al reproductor
            if self.hilo and self.hilo.isRunning():
                return
            self.enviar(op["texto"], [], valor=op.get("valor") or None, sin_musica=True)
            return
        if self.hilo and self.hilo.isRunning():
            return
        archivos = []
        if accion == "elegir_imagen":
            ruta, _ = QFileDialog.getOpenFileName(self, "Elige tu imagen de fondo", "",
                                                  "Imágenes (*.png *.jpg *.jpeg *.bmp *.webp)")
            if not ruta:
                return
            archivos = [ruta]
        elif accion == "elegir_stickers":
            rutas, _ = QFileDialog.getOpenFileNames(self, "Elige tus GIFs o stickers", "",
                                                    "GIFs y stickers (*.gif *.png *.webp *.jpg *.jpeg)")
            if not rutas:
                return
            archivos = rutas
        self.enviar(op["texto"], archivos, valor=op.get("valor") or None)

    def _escuchar(self, op, de_nuevo=False):
        """▶️ / ⏸ de una recomendada: suena aquí mismo, en el reproductor de la izquierda, sin bajar nada."""
        id_ = op["valor"]
        p = self._pista()
        if p and p.get("yt") == id_ and self.musica is not None and not de_nuevo:           # la que ya está puesta: pausa / sigue
            self._musica_toggle()
            return
        self._pide_oir = id_                                               # si tocas otra mientras carga, manda la última
        if self.musica is not None:
            self.musica.pause()
        self.lbl_musica.setText("🎵 Cargando la canción…")
        self._marcar_canciones(id_, "cargando")
        hilo = HiloEscuchar(self.handler, id_, de_nuevo)

        def sonar(r):
            if self._pide_oir != r["id"]:
                return
            if not r.get("stream") or self.musica is None:
                self._fallo_stream(r)
                return
            self._parar_audio()                                            # que la voz de Luna no tape la canción
            self._musica_reproducir([{"yt": r["id"], "url": r["stream"], "titulo": r["titulo"], "artista": r["artista"],
                                      "segundo": r["segundo"], "web": r["url"], "otra_vez": de_nuevo}])
        self._aux.add(hilo)
        hilo.finished.connect(lambda h=hilo: self._aux.discard(h))
        hilo.listo.connect(sonar)
        hilo.fallo.connect(lambda m, i=id_: self._fallo_stream({"id": i, "titulo": op["texto"], "url": f"https://www.youtube.com/watch?v={i}"}))
        hilo.start()

    def _pista(self):
        return self.lista_musica[self.idx_musica] if 0 <= self.idx_musica < len(self.lista_musica) else None

    def _marcar_canciones(self, id_, estado):
        for i in range(self.lista.count()):
            w = self.lista.itemAt(i).widget()
            if isinstance(w, TarjetaCanciones):
                w.marcar(id_, estado)

    def _fallo_stream(self, r):
        """No se pudo oír aquí: se avisa y se ofrece YouTube (los botones de la pregunta se quedan)."""
        self._musica_parar()
        self._marcar_canciones(None, None)
        self._agregar(Burbuja(f"No pude reproducir «{r['titulo']}» aquí (YouTube no me dejó). Si quieres, ábrela allí.",
                              False, self._ancho_burbuja()))
        fila = FilaChips([{"texto": "🌐 Abrir en YouTube", "valor": r["url"], "accion": "abrir_url"}])
        fila.elegido.connect(self._chip)
        self._agregar(fila)

    def _linea_de_tiempo(self):
        """Línea de tiempo sencilla: cambiar las palabras (texto y tiempos) y los planos (segundo y efecto)."""
        asist = getattr(self.handler, "asist", None)
        r = getattr(asist, "ultimo_r", None) if asist else None
        if not r:
            return
        from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QTableWidget, QTableWidgetItem, QTabWidget,
                                       QVBoxLayout as _V)
        dlg = QDialog(self)
        dlg.setWindowTitle("Editar cortes y letras")
        dlg.resize(620, 560)
        lay = _V(dlg)
        tabs = QTabWidget()
        pal = r.get("palabras_ev") or []
        tp = QTableWidget(len(pal), 4)
        tp.setHorizontalHeaderLabels(["Empieza (s)", "Termina (s)", "Palabra", "Estilo (0-7)"])
        for i, (a, b, w, e) in enumerate(pal):
            for j, v in enumerate((f"{a:.2f}", f"{b:.2f}", w, str(e))):
                tp.setItem(i, j, QTableWidgetItem(v))
        plan = r.get("plan_dir") or []
        tc = QTableWidget(len(plan), 4)
        tc.setHorizontalHeaderLabels(["Corte", "Segundo del video", "Efecto", "Zoom"])
        for i, (c, p) in enumerate(zip(r.get("guion") or [], plan)):
            celdas = (f"{c[0]:.2f}-{c[1]:.2f}", f"{p['src']:.2f}", p["efecto"], f"{p.get('zoom', 1.0):.2f}")
            for j, v in enumerate(celdas):
                it = QTableWidgetItem(v)
                if j == 0:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                tc.setItem(i, j, it)
        tabs.addTab(tp, "🔤 Letras")
        tabs.addTab(tc, "🎬 Cortes (efecto: normal, rampa, negro, congelar, repetir, lento, cine, final)")
        lay.addWidget(tabs)
        botones = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        botones.button(QDialogButtonBox.Ok).setText("Rehacer con mis cambios")
        botones.accepted.connect(dlg.accept)
        botones.rejected.connect(dlg.reject)
        lay.addWidget(botones)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            nuevas = []
            for i in range(tp.rowCount()):
                nuevas.append((float(tp.item(i, 0).text()), float(tp.item(i, 1).text()), tp.item(i, 2).text(),
                               int(tp.item(i, 3).text() or 0)))
            nuevo_plan = []
            for i in range(tc.rowCount()):
                ef = tc.item(i, 2).text().strip().lower()
                nuevo_plan.append({"src": float(tc.item(i, 1).text()),
                                   "efecto": ef if ef in ("normal", "rampa", "negro", "congelar", "repetir", "lento", "cine", "final")
                                   else "normal", "zoom": float(tc.item(i, 3).text() or 1)})
        except Exception:  # noqa: BLE001
            self._agregar(Burbuja("Hay un número mal escrito en la tabla; no cambié nada.", False, self._ancho_burbuja()))
            return
        asist.ajustes["palabras_fijas"], asist.ajustes["plan_fijo"] = nuevas, nuevo_plan
        self.enviar("🎚️ Rehacer con mis cambios", [], valor="rehacer con cambios")

    # ------------------------------------------------------------------ enviar / recibir
    def enviar_desde_caja(self):
        texto = self.caja.text().strip()
        if not texto and not self.adjuntos:
            return
        self.caja.clear()
        self.enviar(texto or "Estos son mis archivos", [])

    def _lanzar_aux(self, hilo, al_terminar):
        """Hilos cortos (música, charla): se guardan hasta que terminan para que no se cierren solos."""
        self._aux.add(hilo)
        hilo.finished.connect(lambda h=hilo: self._aux.discard(h))
        hilo.listo.connect(al_terminar)
        hilo.fallo.connect(self._error_aux)
        hilo.start()

    def enviar(self, texto, archivos, valor=None, sin_musica=False):
        """`texto` es lo que se ve en el chat; `valor` (botones) es lo que recibe Luna."""
        self._actividad()
        archivos = list(archivos) + self.adjuntos
        ocupada = bool(self.hilo and self.hilo.isRunning())
        # 1) Música: se maneja al instante, también mientras Luna edita un video
        if not archivos and not sin_musica:
            intent = self.handler.intencion_musica(valor or texto, en_flujo=False)
            if intent and intent["accion"] in ("reproducir", "siguiente") and self.handler.espera_cancion():
                intent = None                             # «pon X» mientras Luna pregunta la música del edit
            if intent and not ocupada and self.handler.es_pregunta(valor or texto):
                intent = None                             # «¿por qué corta ahí la canción?»: se responde
            if intent:
                self._agregar(Burbuja(texto, True, self._ancho_burbuja()))
                self._lanzar_aux(HiloMusica(self.handler, intent), self._resp_musica)
                return
        # 2) Luna está editando un video: puedes charlar con ella, pero no empezar otra cosa
        if ocupada:
            self.adjuntos = []
            self._actualiza_adj()
            self._agregar(Burbuja(texto, True, self._ancho_burbuja()))
            self._lanzar_aux(HiloCharla(self.handler, texto), self._resp_charla)
            return
        # 3) Camino normal
        if (self._pista() or {}).get("yt") and "recomendada" in (valor or ""):
            self._musica_parar()                          # ya elegiste: la de prueba se calla
        self.adjuntos = []
        self._actualiza_adj()
        self._quitar_chips()
        extra = f"\n📎 {len(archivos)} archivo(s)" if archivos else ""
        self._agregar(Burbuja(texto + extra, True, self._ancho_burbuja()))
        self._ocupado(True, "Pensando…")
        self.hilo = Trabajador(self.handler, valor or texto, archivos)
        self.hilo.estado.connect(self._estado)
        self.hilo.habla.connect(self.habla_sola)
        self.hilo.habla_frase.connect(self._habla_stream)
        self.hilo.listo.connect(self._respuesta)
        self.hilo.fallo.connect(self._error)
        self.hilo.start()

    def _ocupado(self, si, texto=""):
        if si:
            self.sub.setText(texto)
            if not self._hablando and not self.mic.activo:
                self.orbe.set_estado("pensando")
            self.barra.setRange(0, 0)
            self.barra.show()
        else:
            if not self.mic.activo and not self._hablando:
                self.sub.setText(self.TXT_REPOSO)
                self.orbe.set_estado("reposo")
            self.barra.hide()
            self.barra.setRange(0, 100)
            self.caja.setFocus()

    def _estado(self, msg):
        if not self._hablando and not self.mic.activo:
            self.sub.setText(msg)
            self.orbe.set_estado("trabajando")
        if "%" in msg:
            try:
                n = int(msg.rsplit(" ", 1)[1].rstrip("%"))
                self.barra.setRange(0, 100)
                self.barra.setValue(n)
            except ValueError:
                pass
        else:
            self.barra.setRange(0, 0)

    def _respuesta(self, r):
        self._ocupado(False)
        self._actividad()
        self._agregar(Burbuja(r.get("texto", ""), False, self._ancho_burbuja()))
        if r.get("video"):
            self._agregar(TarjetaVideo(r["video"], "Versión A" if r.get("video_b") else None))
        if r.get("video_b"):
            self._agregar(TarjetaVideo(r["video_b"], "Versión B"))
        if r.get("imagen"):
            self._agregar(TarjetaImagen(r["imagen"]))
        if r.get("momentos"):
            tarjeta = TarjetaMomentos(r["momentos"], antes=bool(r.get("antes_de_editar")))
            tarjeta.elegido.connect(self._chip)
            self._agregar(tarjeta)
        if r.get("canciones"):
            tarjeta = TarjetaCanciones(r["canciones"])
            tarjeta.elegido.connect(self._chip)
            self._agregar(tarjeta)
        self._poner_chips(r.get("opciones") or [])
        self._aplicar_musica(r.get("musica"))
        if r.get("hablado"):                    # Luna ya la fue diciendo por frases mientras llegaba
            self._stream_activo = False
            self._chequear_fin()
            if not self._hablando and self.modo_voz:
                QTimer.singleShot(250, self.escuchar)
        else:
            self._cerrar_turno(r.get("voz") or r.get("texto", ""))

    def _cerrar_turno(self, voz):
        """Luna dice la respuesta; si no puede hablar y estás en modo micrófono, vuelve a escucharte."""
        if not self.decir(voz):
            self.orbe.pulso()
            if self.modo_voz:
                QTimer.singleShot(300, self.escuchar)

    def _resp_musica(self, r):
        self._actividad()
        self._agregar(Burbuja(r.get("texto", ""), False, self._ancho_burbuja()))
        if r.get("opciones"):
            self._poner_chips(r["opciones"])
        self._aplicar_musica(r.get("musica"))
        self._cerrar_turno(r.get("voz") or r.get("texto", ""))

    def _resp_charla(self, r):
        self._actividad()
        self._agregar(Burbuja(r.get("texto", ""), False, self._ancho_burbuja()))
        self._cerrar_turno(r.get("voz") or r.get("texto", ""))

    def _error(self, msg):
        self._ocupado(False)
        self._agregar(Burbuja(f"Uy, algo salió mal: {msg}", False, self._ancho_burbuja()))
        self._poner_chips([{"texto": "✂️ Editar un video", "valor": "editar_video", "accion": None}])
        if self.modo_voz:
            QTimer.singleShot(300, self.escuchar)

    def _error_aux(self, msg):
        self._agregar(Burbuja(f"Uy, algo salió mal: {msg}", False, self._ancho_burbuja()))
        if self.modo_voz:
            QTimer.singleShot(300, self.escuchar)

    # ------------------------------------------------------------------ MICRÓFONO: hablar con Luna
    def _mic_elegido(self):
        return self.combo_mic.currentData()

    def _mic_nombre(self):
        return self._mic_elegido() or "el micrófono predeterminado de Windows"

    def _llenar_mics(self):
        self.combo_mic.clear()
        self.combo_mic.addItem("Predeterminado de Windows", None)
        try:
            for d in QMediaDevices.audioInputs():
                self.combo_mic.addItem(d.description(), d.description())
        except Exception as e:  # noqa: BLE001
            self.combo_mic.setToolTip(f"No pude listar los micrófonos: {e}")
            return
        guardado = self.ajustes.get("mic")
        if guardado:
            i = self.combo_mic.findData(guardado)
            if i >= 0:
                self.combo_mic.setCurrentIndex(i)

    def _eligio_mic(self, _i):
        LV.guardar_ajustes(mic=self._mic_elegido())
        self.probar_mic()

    def _nivel_mic(self, n):
        self.nivel_mic.setValue(int(max(0.0, min(1.0, n)) * 100))
        if self.orbe.estado == "escuchando":
            self.orbe.set_nivel(n)

    def probar_mic(self):
        """Mira el volumen de tu micrófono en vivo durante 6 segundos."""
        self.parar_voz()
        if self.mic.iniciar(self._mic_elegido(), "prueba"):
            self.sub.setText("Di algo para probar el micrófono…")
            self.orbe.set_estado("escuchando")

    def _fin_prueba(self, pico):
        self.nivel_mic.setValue(0)
        self.orbe.set_estado("reposo")
        self.sub.setText(self.TXT_REPOSO)
        mic = self._mic_nombre()
        if pico < 25:
            msg = (f"No me llega nada de sonido de {mic}. Prueba elegir otro en la lista «Micrófono», o revisa "
                   "en Windows (Configuración → Privacidad y seguridad → Micrófono) que esté permitido para "
                   "apps de escritorio.")
        elif pico < 120:
            msg = f"Con {mic} te capto muy bajito. Acércate o sube el volumen de entrada en Windows."
        else:
            msg = f"Con {mic} te escucho bien. Ya puedes tocar «Hablar con Luna»."
        self._agregar(Burbuja(msg, False, self._ancho_burbuja()))

    def _actualiza_mic(self):
        if self.modo_voz:
            self.btn_hablar.setText("⏹   Te escucho · parar")
            self.btn_hablar.setStyleSheet(
                "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #FF4D8D,stop:1 #8E5BFF);"
                "border:none;border-radius:21px;color:white;padding:8px 14px;}"
                "QPushButton:hover{background:#FF6AA2;}")
        else:
            self.btn_hablar.setText("🎙️   Hablar con Luna")
            self.btn_hablar.setStyleSheet(
                "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #7C4DFF,stop:1 #00A8FF);"
                "border:none;border-radius:21px;color:white;padding:8px 14px;}"
                "QPushButton:hover{background:#8F68FF;}")

    def toggle_conversacion(self):
        if self.modo_voz:
            self.parar_voz()
            return
        self.modo_voz = True
        self._vacios = 0
        self._actualiza_mic()
        self._parar_audio()
        self.escuchar()

    def parar_voz(self):
        """Apaga el micrófono (y corta lo que Luna esté diciendo)."""
        self.modo_voz = False
        self.mic.detener()
        self._parar_audio()
        self.nivel_mic.setValue(0)
        if not (self.hilo and self.hilo.isRunning()):
            self.orbe.set_estado("reposo")
            self.sub.setText(self.TXT_REPOSO)
        self._actualiza_mic()
        self._ducking()

    def escuchar(self):
        if not self.modo_voz or self.mic.activo or self._hablando or self._transcribiendo:
            return
        self._ducking()
        if self.mic.iniciar(self._mic_elegido(), "frase"):
            self.orbe.set_estado("escuchando")
            self.sub.setText("Te escucho… habla con calma")

    def _frase_lista(self, wav):
        self.nivel_mic.setValue(0)
        self._transcribiendo = True
        self.orbe.set_estado("pensando")
        self.sub.setText("Entendiendo lo que dijiste…")
        h = HiloTranscribe(self.handler.client, wav)
        self._aux.add(h)
        h.finished.connect(lambda x=h: self._aux.discard(x))
        h.texto.connect(self._oyo)
        h.vacio.connect(self._no_entendi)
        h.fallo.connect(self._fallo_transcribir)
        h.start()

    def _oyo(self, texto):
        self._transcribiendo = False
        self._vacios = 0
        import unicodedata
        x = unicodedata.normalize("NFD", texto).encode("ascii", "ignore").decode().lower()
        x = " ".join("".join(ch for ch in x if ch.isalnum() or ch == " ").split())
        if x in self.DESPEDIDAS or any(x.startswith(d + " ") for d in ("adios", "chao", "hasta luego")):
            self.modo_voz = False
            self._actualiza_mic()
            self._agregar(Burbuja(texto, True, self._ancho_burbuja()))
            self._luna_dice("Aquí estaré cuando me necesites. Descansa.")
            return
        self.enviar(texto, [])

    def _no_entendi(self):
        self._transcribiendo = False
        self._vacios += 1
        if self.modo_voz and self._vacios < 3:
            self.sub.setText("No te entendí bien, te sigo escuchando…")
            QTimer.singleShot(300, self.escuchar)
        else:
            self.modo_voz = False
            self._actualiza_mic()
            self.orbe.set_estado("reposo")
            self.sub.setText("No te estoy entendiendo. Toca el micrófono cuando quieras.")
            self._agregar(Burbuja("No logro entenderte bien. Prueba hablar un poquito más cerca del micrófono o "
                                  "toca «Probar» para revisar el volumen.", False, self._ancho_burbuja()))
            self._ducking()

    def _mic_vacio(self):
        """Pasaron unos segundos y no dijiste nada: se apaga sin hacer ruido (salvo que no llegue sonido)."""
        self.nivel_mic.setValue(0)
        self.modo_voz = False
        self._actualiza_mic()
        self.orbe.set_estado("reposo")
        self.sub.setText("Dejé de escucharte. Toca el micrófono cuando quieras.")
        if LV.DIAG.get("pico", 0.0) < 25:
            self._agregar(Burbuja(LV.explicar_silencio(self._mic_nombre()), False, self._ancho_burbuja()))
        self._ducking()

    def _fallo_mic(self, msg):
        self.nivel_mic.setValue(0)
        self.modo_voz = False
        self._actualiza_mic()
        self.orbe.set_estado("reposo")
        self.sub.setText(self.TXT_REPOSO)
        self._agregar(Burbuja(msg, False, self._ancho_burbuja()))
        self._ducking()

    def _fallo_transcribir(self, msg):
        self._transcribiendo = False
        self.modo_voz = False
        self._actualiza_mic()
        self.orbe.set_estado("reposo")
        self.sub.setText(self.TXT_REPOSO)
        self._agregar(Burbuja(msg, False, self._ancho_burbuja()))
        self._ducking()

    # ------------------------------------------------------------------ MÚSICA
    def _musica_error(self, *_):
        p = self._pista()
        if p and p.get("yt"):                       # una recomendada en streaming: aviso y botón de YouTube
            if p.get("otra_vez"):
                self._fallo_stream({"id": p["yt"], "titulo": p["titulo"], "url": p["web"]})
            elif self._pide_oir == p["yt"]:         # un corte de YouTube: se pide un enlace nuevo, una vez
                self._musica_parar()
                self._escuchar({"texto": p["titulo"], "valor": p["yt"]}, de_nuevo=True)
            return
        if "musica" not in self._avisos:
            self._avisos.add("musica")
            self._agregar(Burbuja("No pude reproducir esa pista (¿el archivo está dañado o falta internet?). "
                                  "Paso a la siguiente.", False, self._ancho_burbuja()))
        if len(self.lista_musica) > 1:
            QTimer.singleShot(200, lambda: self._musica_siguiente(auto=True))

    def _aplicar_musica(self, m):
        """Ejecuta la orden de música que viene de Luna."""
        if not m:
            return
        a = m.get("accion")
        if a == "abrir_url":
            QDesktopServices.openUrl(QUrl(m["url"]))
            return
        if a == "reproducir":
            self._musica_reproducir(m.get("pistas") or [])
        elif self.musica is None:
            return
        elif a == "pausa":
            if self.musica.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.musica.pause()
        elif a == "seguir":
            if self.idx_musica >= 0:
                self.musica.play()
        elif a == "parar":
            self._musica_parar()
        elif a == "siguiente":
            self._musica_siguiente()
        elif a == "anterior":
            self._musica_anterior()
        elif a == "volumen":
            if m.get("abs") is not None:
                self.slider_vol.setValue(int(m["abs"]))
            else:
                self.slider_vol.setValue(max(0, min(100, self.slider_vol.value() + int(m.get("delta", 0)))))
        self._actualiza_musica_ui()

    def _musica_reproducir(self, pistas):
        if not pistas or self.musica is None:
            return
        self.lista_musica = list(pistas)
        self._musica_tocar(0)

    def _musica_tocar(self, i):
        if not self.lista_musica or self.musica is None:
            return
        self.idx_musica = i % len(self.lista_musica)
        p = self.lista_musica[self.idx_musica]
        self.musica.setSource(QUrl(p["url"]) if p.get("url") else QUrl.fromLocalFile(p["ruta"]))
        self._saltar_a = p.get("segundo") or 0          # el estribillo: cuando la pista ya se puede mover
        self._ducking(inmediato=True)
        self.musica.play()
        self._actualiza_musica_ui()

    def _musica_siguiente(self, auto=False):
        if not self.lista_musica:
            return
        if auto and len(self.lista_musica) == 1:
            self._musica_tocar(0)               # una sola pista: se repite
            return
        self._musica_tocar(self.idx_musica + 1)

    def _musica_anterior(self):
        if self.lista_musica:
            self._musica_tocar(self.idx_musica - 1)

    def _musica_toggle(self):
        if self.musica is None or self.idx_musica < 0:
            self._agregar(Burbuja("Todavía no hay música. Dime «ponme música» o «ponme música de lofi».",
                                  False, self._ancho_burbuja()))
            return
        if self.musica.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.musica.pause()
        else:
            self.musica.play()
        self._actualiza_musica_ui()

    def _musica_parar(self):
        if self.musica is not None:
            self.musica.stop()
        self.lista_musica, self.idx_musica = [], -1
        self._actualiza_musica_ui()

    def _musica_estado(self, estado):
        listo = (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia)
        if estado in listo and self._saltar_a and self.musica.isSeekable():
            seg, self._saltar_a = self._saltar_a, 0
            self.musica.setPosition(int(seg * 1000))
        if estado == QMediaPlayer.MediaStatus.EndOfMedia and not (self._pista() or {}).get("yt"):
            self._musica_siguiente(auto=True)

    def _slider_volumen(self, v):
        self.vol_musica = v / 100.0
        LV.guardar_ajustes(volumen_musica=self.vol_musica)
        self._ducking(inmediato=True)

    def _ducking(self, inmediato=False):
        """La música baja cuando Luna habla o te escucha, y vuelve sola."""
        if self.musica is None:
            return
        bajar = self._hablando or self.modo_voz or self.mic.activo
        destino = self.vol_musica * (self.DUCK if bajar else 1.0)
        if self._fade is not None:
            self._fade.stop()
        if inmediato:
            self.musica_sal.setVolume(destino)
            return
        self._fade = QPropertyAnimation(self.musica_sal, b"volume", self)
        self._fade.setDuration(300)
        self._fade.setStartValue(self.musica_sal.volume())
        self._fade.setEndValue(destino)
        self._fade.start()

    def _actualiza_musica_ui(self):
        sonando = (self.musica is not None and
                   self.musica.playbackState() == QMediaPlayer.PlaybackState.PlayingState)
        self.btn_play.setText("⏸" if sonando else "▶")
        if self.idx_musica < 0 or not self.lista_musica:
            txt = "🎵 Nada sonando · pídeme «ponme música»"
        else:
            p = self.lista_musica[self.idx_musica]
            txt = "🎵 " + p["titulo"] + (f" — {p['artista']}" if p.get("artista") else "")
            if len(self.lista_musica) > 1:
                txt += f"  ({self.idx_musica + 1}/{len(self.lista_musica)})"
        yt = (self._pista() or {}).get("yt")
        self._marcar_canciones(yt, "sonando" if sonando else None)
        self.lbl_musica.setToolTip(txt)
        self.lbl_musica.setText(self.lbl_musica.fontMetrics().elidedText(txt, Qt.ElideRight, 262))

    def _abrir_carpeta_musica(self):
        from tools import musica as MU
        MU.CARPETA_MUSICA.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(MU.CARPETA_MUSICA)))

    # ------------------------------------------------------------------ Luna habla (y da consejos sola)
    def _actualiza_vol(self):
        self.btn_vol.setText("🔊" if self.voz_activa else "🔇")
        self.btn_vol.setStyleSheet("QPushButton{background:rgba(255,255,255,0.08);border:1px solid "
                                   "rgba(255,255,255,0.18);border-radius:19px;font-size:16px;}"
                                   "QPushButton:hover{background:rgba(124,77,255,0.40);}")

    def abrir_clipping(self):
        """Abre la ventana de Clipping (carpeta clipping/ junto a main.py)."""
        try:
            from clipping.panel import PanelClipping
            if getattr(self, "_panel_clipping", None) is None:
                self._panel_clipping = PanelClipping(client=self.handler.client)
                self._panel_clipping.resize(1150, 760)
            self._panel_clipping.show()
            self._panel_clipping.raise_()
        except Exception as e:  # noqa: BLE001
            self.decir(f"No pude abrir el clipping: {e}")

    def toggle_volumen(self):
        self.voz_activa = not self.voz_activa
        if not self.voz_activa:
            self._parar_audio()
            self._fin_audio()
        else:                                    # al volver a prenderla se prueba y se vuelve a avisar si falla
            self._avisos.discard("voz")
            self.decir("Aquí estoy de nuevo. ¿Me escuchas?")
        self._actualiza_vol()

    def dar_consejo(self, auto=False):
        """Luna te recomienda algo (al tocar el orbe o el botón, o sola si llevas rato quieto)."""
        texto = self.handler.consejo()
        self._ult_consejo = time.time()
        if auto is True:
            self._n_consejos += 1
        else:
            self._actividad()
        self._agregar(Burbuja("💡 " + texto, False, self._ancho_burbuja()))
        if not self.decir(texto):
            self.orbe.pulso()

    def _revisar_idle(self):
        if not self.voz_activa or self._n_consejos >= self.IDLE_MAX or self.modo_voz or self.mic.activo:
            return
        if (self.hilo and self.hilo.isRunning()) or self._hablando:
            return
        if self.caja.text().strip() or self.adjuntos:
            return
        ahora = time.time()
        if ahora - self._ult_actividad < self.IDLE_PRIMER or ahora - self._ult_consejo < self.IDLE_ENTRE:
            return
        self.dar_consejo(auto=True)

    def habla_sola(self, texto):
        """Frases que Luna dice por su cuenta (avances del video). No interrumpe si ya habla o te escucha."""
        if not self._hablando and not self.mic.activo:
            self.decir(texto)

    def decir(self, texto):
        """Luna lo dice en voz alta (corta lo que estuviera diciendo). False si no puede."""
        if not self.voz_activa or self.reproductor is None:
            return False
        t = LV.texto_hablable(texto)
        if not t:
            return False
        if self.mic.activo:                     # no te escuches a ti misma: pausa el micrófono mientras habla
            self.mic.detener()
        self._parar_audio()
        self._hablando = True
        self._ducking()
        self.orbe.set_estado("pensando")
        self._iniciar_tts(t)
        return True

    def decir_seguido(self, texto):
        """Suma otra frase a lo que Luna ya está diciendo, sin cortarla."""
        if not self.voz_activa or self.reproductor is None:
            return False
        t = LV.texto_hablable(texto)
        if not t:
            return False
        self._hablando = True
        self._ducking()
        if any(not h.cancelado for h in self._hilos_voz):
            self._textos_pend.append(t)         # se prepara una a la vez para que salgan en orden
        else:
            self._iniciar_tts(t)
        return True

    def _habla_stream(self, frase):
        """Frase que llega mientras la IA todavía escribe: Luna empieza a hablar con la primera."""
        if not self._stream_activo:
            self._stream_activo = True
            if not self.decir(frase):
                self._stream_activo = False
        else:
            self.decir_seguido(frase)

    def _iniciar_tts(self, texto):
        h = HiloHabla(self._voz_id, texto)
        self.habla = h
        self._hilos_voz.add(h)
        h.parte.connect(self._reproducir)
        h.fallo.connect(self._fallo_voz)
        h.finished.connect(lambda x=h: self._tts_listo(x))
        h.start()

    def _tts_listo(self, h):
        self._hilos_voz.discard(h)
        if h.cancelado:
            return
        if self._textos_pend:
            self._iniciar_tts(self._textos_pend.pop(0))
            return
        self._chequear_fin()

    def _reproducir(self, ident, ruta, ultima=True):
        if ident != self._voz_id or not self.voz_activa:
            return
        if self._sonando:                       # ya está hablando: esta frase espera su turno
            self._cola.append(ruta)
            return
        self._tocar(ruta)

    def _tocar(self, ruta):
        self._sonando = True
        self.reproductor.setSource(QUrl.fromLocalFile(ruta))
        self.reproductor.play()
        self.orbe.set_estado("hablando")
        self.sub.setText("Luna está hablando…")

    def _estado_audio(self, estado):
        if QMediaPlayer is not None and estado == QMediaPlayer.MediaStatus.EndOfMedia:
            self._siguiente_audio()

    def _siguiente_audio(self):
        self._sonando = False
        if self._cola:
            self._tocar(self._cola.pop(0))
            return
        self._chequear_fin()

    def _chequear_fin(self):
        """Termina de hablar solo cuando ya no queda nada: ni audio, ni frases por preparar, ni respuesta en curso."""
        if self._sonando or self._cola or self._textos_pend or self._stream_activo:
            return
        if any(not h.cancelado for h in self._hilos_voz):
            return
        if self._hablando:
            self._fin_audio()

    def _fin_audio(self):
        self._hablando = False
        self._stream_activo = False
        self._ducking()
        if self.hilo and self.hilo.isRunning():
            self.orbe.set_estado("trabajando")
        else:
            self.orbe.set_estado("reposo")
            self.sub.setText(self.TXT_REPOSO)
        if self.modo_voz and not self.mic.activo and not self._transcribiendo:
            QTimer.singleShot(250, self.escuchar)

    def _fallo_voz(self, ident, msg):
        if ident != self._voz_id:
            return
        if "voz" not in self._avisos:
            self._avisos.add("voz")
            print(f"[luna] error de voz: {msg}")
            self._agregar(Burbuja(
                "No pude usar mi voz ahora. " + LV.explicar_error_voz(msg) +
                "\n\nTe sigo respondiendo por texto. Cuando lo arregles, apaga y prende el botón 🔊 para probar."
                f"\n\nDetalle técnico: {msg[:260]}", False, self._ancho_burbuja()))
        self._textos_pend = []
        self._cola = []
        self._sonando = False
        self._fin_audio()

    def _parar_audio(self):
        self._voz_id += 1                       # ignora cualquier voz que venga en camino
        self._hablando = False
        self._stream_activo = False
        self._cola = []
        self._textos_pend = []
        self._sonando = False
        for h in list(self._hilos_voz):
            h.cancelar()                        # que no siga preparando frases que ya no van
        if self.reproductor is not None:
            try:
                self.reproductor.stop()
            except Exception:  # noqa: BLE001
                pass

    def closeEvent(self, e):
        self.t_idle.stop()
        self.modo_voz = False
        self.mic.detener()
        if self.musica is not None:
            self.musica.stop()
        for h in list(self._hilos_voz) + list(self._aux):
            if hasattr(h, "cancelar"):
                h.cancelar()
            h.wait(1500)
        if self.hilo and self.hilo.isRunning():
            self.hilo.terminate()
            self.hilo.wait(500)
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(8, 7, 24))
    pal.setColor(QPalette.WindowText, QColor(238, 235, 255))
    pal.setColor(QPalette.Base, QColor(12, 10, 32))
    pal.setColor(QPalette.Text, QColor(238, 235, 255))
    pal.setColor(QPalette.Button, QColor(30, 26, 70))
    pal.setColor(QPalette.ButtonText, QColor(238, 235, 255))
    app.setPalette(pal)
    v = Ventana()
    v.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()