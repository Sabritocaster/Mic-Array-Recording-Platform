"""Custom widgets: polar direction view, level meters, array panel, waveform."""

from __future__ import annotations

import time
from collections import deque
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import QPointF, QRectF, Qt

from .sources import CONNECTING, ERROR, LIVE, OFF, Source

GREEN = "#14532D"
GREEN_MID = "#3F8A5F"
GREEN_PALE = "#E6F0E9"
INK = "#16211B"
MUTED = "#5B6A61"
LINE = "#D5DED8"
ALERT = "#A3341F"
HISTORY_S = 30.0
CHECK = (Path(__file__).parent / "check.svg").as_posix()
CHEVRON = (Path(__file__).parent / "chevron.svg").as_posix()

STYLE = f"""
* {{ font-size: 13px; color: {INK}; }}
QMainWindow, QDialog, QMessageBox {{ background: white; }}
QToolTip {{ background: white; color: {INK}; border: 1px solid {LINE}; padding: 4px; }}
QLabel[role="title"] {{ font-size: 17px; font-weight: 600; }}
QLabel[role="section"] {{ font-size: 14px; font-weight: 600; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="alert"] {{ color: {ALERT}; }}
QFrame[role="card"] {{ background: white; border: 1px solid {LINE}; border-radius: 8px; }}
QPushButton {{ background: white; border: 1px solid #A9B8AE; border-radius: 6px; padding: 6px 12px; }}
QPushButton:hover {{ background: {GREEN_PALE}; }}
QPushButton:pressed {{ background: #CFE1D5; }}
QPushButton:focus {{ border: 2px solid {GREEN_MID}; padding: 5px 11px; }}
QPushButton:disabled {{ color: #94A199; border-color: {LINE}; background: #F7F9F7; }}
QPushButton[role="primary"] {{ background: {GREEN}; color: white; border: 1px solid {GREEN}; font-weight: 600; }}
QPushButton[role="primary"]:hover {{ background: #1C6B3B; }}
QPushButton[role="primary"]:disabled {{ background: #B9C8BE; border-color: #B9C8BE; color: white; }}
QPushButton#record {{ font-size: 17px; padding: 13px; border-radius: 8px; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
  background: white; border: 1px solid #A9B8AE; border-radius: 5px; padding: 4px 6px; min-height: 19px;
  selection-background-color: {GREEN}; selection-color: white; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {{ border-color: {GREEN}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #6F8277; border-radius: 4px; background: white; }}
QCheckBox::indicator:hover, QCheckBox::indicator:focus {{ border-color: {GREEN}; }}
QCheckBox::indicator:checked {{ background: {GREEN}; border-color: {GREEN}; image: url("{CHECK}"); }}
QCheckBox::indicator:disabled {{ border-color: #B9C8BE; }}
QCheckBox::indicator:checked:disabled {{ background: #8FA898; border-color: #8FA898; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ width: 0; border: none; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url("{CHEVRON}"); width: 12px; height: 12px; }}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {MUTED}; border-color: {LINE}; }}
QComboBox QAbstractItemView {{ background: white; selection-background-color: {GREEN_PALE}; selection-color: {INK}; }}
QTabWidget::pane {{ border: 1px solid {LINE}; border-radius: 8px; top: -1px; background: white; }}
QTabBar::tab {{ padding: 7px 16px; color: {MUTED}; background: white; border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {GREEN}; font-weight: 600; border-bottom: 2px solid {GREEN}; }}
QTableWidget {{ background: white; border: none; outline: 0; gridline-color: {LINE}; selection-background-color: {GREEN_PALE};
  selection-color: {INK}; }}
QHeaderView::section {{ background: white; color: {MUTED}; border: none; border-bottom: 1px solid {LINE}; padding: 5px 6px; }}
QScrollArea {{ border: none; background: white; }}
QScrollArea > QWidget > QWidget {{ background: white; }}
"""


def label(text: str = "", role: str | None = None, wrap: bool = False) -> QtWidgets.QLabel:
    w = QtWidgets.QLabel(text)
    if role:
        w.setProperty("role", role)
    w.setWordWrap(wrap)
    return w


def button(text: str, slot, role: str | None = None, tip: str = "") -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    if role:
        b.setProperty("role", role)
    b.setToolTip(tip)
    b.clicked.connect(lambda: slot())
    return b


def pad_spin(*boxes: QtWidgets.QAbstractSpinBox):
    """The style sheet padding does not reach the text of spin boxes."""
    for b in boxes:
        b.lineEdit().setTextMargins(5, 0, 0, 0)


class PolarView(QtWidgets.QWidget):
    """Seen from above: 0° (front) at the top, clockwise."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(150, 150)
        self.map = None
        self.grid = None
        self.offset = 0.0
        self.az = self.az2 = None
        self.valid = False
        self.truth: list[float] = []

    def show_result(self, live: dict | None, offset: float, truth: list[float], two: bool):
        self.offset, self.truth = offset, truth
        if live is None:
            self.map = self.az = self.az2 = None
        elif live["map"] is not None:
            self.map, self.grid = live["map"], live["grid"]
            self.az, self.valid = live["az"], live["valid"]
            self.az2 = live["az2"] if two else None
        elif live["dead"].any():
            self.map = self.az = self.az2 = None
        self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        radius = min(w, h) / 2 - 20
        c = QPointF(w / 2, h / 2)

        def at(deg: float, r: float) -> QPointF:
            a = np.radians(deg)
            return QPointF(c.x() + r * np.sin(a), c.y() - r * np.cos(a))

        p.setPen(QtGui.QPen(QtGui.QColor(LINE), 1))
        for f in (0.5, 1.0):
            p.drawEllipse(c, radius * f, radius * f)
        for a in range(0, 360, 45):
            p.drawLine(at(a, radius * 0.1), at(a, radius))
        p.setPen(QtGui.QColor(MUTED))
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        for a in range(0, 360, 45):
            q = at(a, radius + 12)
            p.drawText(QRectF(q.x() - 22, q.y() - 9, 44, 18), Qt.AlignmentFlag.AlignCenter, f"{a}°")

        if self.map is not None:
            m = self.map
            r = radius * (0.12 + 0.86 * (m - m.min()) / max(m.max() - m.min(), 1e-12))
            poly = QtGui.QPolygonF([at(a + self.offset, x) for a, x in zip(self.grid[::2], r[::2])])
            p.setPen(QtGui.QPen(QtGui.QColor(GREEN_MID if self.valid else "#B4BFB8"), 1.5))
            p.setBrush(QtGui.QColor(63, 138, 95, 38) if self.valid else QtGui.QColor(180, 191, 184, 40))
            p.drawPolygon(poly)
        for a in self.truth:
            p.setPen(QtGui.QPen(QtGui.QColor(INK), 1.5, Qt.PenStyle.DashLine))
            p.drawLine(c, at(a, radius))
        for a, width in ((self.az2, 3), (self.az, 5)):
            if a is None:
                continue
            color = QtGui.QColor(GREEN if self.valid else "#9AA79F")
            p.setPen(QtGui.QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(c, at(a, radius * 0.86))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawPolygon(QtGui.QPolygonF([at(a, radius), at(a - 5, radius * 0.85), at(a + 5, radius * 0.85)]))


class LevelMeter(QtWidgets.QWidget):
    """Level of the four microphones, -80 to 0 dBFS."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(84)
        self.setMinimumWidth(130)
        self.live = None

    def set_live(self, live: dict | None):
        self.live = live
        self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        x0, x1 = 26, self.width() - 52
        for i in range(4):
            y = i * 21
            p.setPen(QtGui.QColor(MUTED))
            p.drawText(QRectF(0, y, 24, 18), Qt.AlignmentFlag.AlignVCenter, f"M{i + 1}")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor("#EDF1EE"))
            p.drawRoundedRect(QRectF(x0, y + 5, x1 - x0, 8), 4, 4)
            if self.live is None:
                continue
            dead, clip, lv = self.live["dead"][i], self.live["clip"][i], self.live["levels"][i]
            frac = 0 if dead else float(np.clip((lv + 80) / 80, 0, 1))
            p.setBrush(QtGui.QColor(ALERT if clip else GREEN))
            if frac > 0:
                p.drawRoundedRect(QRectF(x0, y + 5, max(frac * (x1 - x0), 4), 8), 4, 4)
            p.setPen(QtGui.QColor(ALERT if dead or clip else INK))
            p.drawText(QRectF(x1 + 4, y, 48, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       "no signal" if dead else "CLIP" if clip else f"{lv:.0f} dB")


class ArrayPanel(QtWidgets.QFrame):
    """Selection, status and live direction of one array."""

    toggled = QtCore.pyqtSignal(str, bool)
    settings_clicked = QtCore.pyqtSignal(str)

    def __init__(self, source: Source):
        super().__init__()
        self.source = source
        self.setProperty("role", "card")
        self.history: deque = deque()
        self.last_t = 0.0

        self.check = QtWidgets.QCheckBox(source.name)
        self.check.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.check.setToolTip("Use this array for live view and recording")
        self.check.toggled.connect(lambda on: self.toggled.emit(source.key, on))
        self.settings_btn = button("Settings…", lambda: self.settings_clicked.emit(source.key))
        self.status = label("", "muted", wrap=True)
        self.status.setMinimumHeight(34)
        self.status.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.polar = PolarView()
        self.angle = QtWidgets.QLabel("–")
        self.angle.setStyleSheet("font-size: 34px; font-weight: 600;")
        self.error = label("", "muted", wrap=True)
        self.error.setMinimumHeight(34)
        self.error.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.meter = LevelMeter()

        self.plot = pg.PlotWidget(background="w")
        self.plot.setFixedHeight(84)
        self.plot.setMouseEnabled(False, False)
        self.plot.hideButtons()
        self.plot.setMenuEnabled(False)
        self.plot.setYRange(-35, 395, padding=0)
        self.plot.setXRange(-HISTORY_S - 1.5, 1, padding=0)
        left, bottom = self.plot.getAxis("left"), self.plot.getAxis("bottom")
        left.setTicks([[(a, f"{a}°") for a in (0, 180, 360)]])
        left.setWidth(36)
        bottom.setTicks([[(-30, "30 s ago"), (-20, "20"), (-10, "10"), (0, "now")]])
        for ax in (left, bottom):
            ax.setPen(LINE)
            ax.setTextPen(MUTED)
        self.plot.showGrid(x=False, y=True, alpha=0.25)
        self.dots = self.plot.plot([], [], pen=None, symbol="o", symbolSize=4, symbolBrush=GREEN, symbolPen=None)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.check)
        top.addStretch()
        top.addWidget(self.settings_btn)
        side = QtWidgets.QVBoxLayout()
        side.addStretch()
        side.addWidget(self.angle)
        side.addWidget(self.error)
        side.addSpacing(6)
        side.addWidget(self.meter)
        side.addStretch()
        mid = QtWidgets.QHBoxLayout()
        mid.addWidget(self.polar, 4)
        mid.addLayout(side, 3)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 8)
        lay.setSpacing(4)
        lay.addLayout(top)
        lay.addWidget(self.status)
        lay.addLayout(mid, 1)
        lay.addWidget(self.plot)

    def set_status(self, text: str, alert: bool = False):
        role = "alert" if alert else "muted"
        if self.status.property("role") != role:
            self.status.setProperty("role", role)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
        self.status.setText(text)

    def refresh(self, truth: list[float], two: bool):
        s, live = self.source, self.source.live
        dead_text = None
        if live is not None and live["dead"].any():
            names = ", ".join(f"M{i + 1}" for i in np.flatnonzero(live["dead"]))
            if live["dead"].all() and s.key == "respeaker":
                dead_text = ("Only silence arrives. Allow the microphone for Terminal in System Settings > "
                             "Privacy & Security > Microphone, then restart the program.")
            else:
                dead_text = f"{names}: no signal. Check the microphone wiring."
        if s.state == LIVE:
            base = f"Connected · {s.fs / 1000:g} kHz" + (" · simulated" if s.info.get("simulated") else "")
            self.set_status(dead_text or base, bool(dead_text))
        elif s.state == ERROR:
            self.set_status(s.message, True)
        else:
            self.set_status("Not in use" if s.state == OFF else s.message)
            assert s.state in (OFF, CONNECTING)
        if not s.is_live:
            live = None
        self.polar.show_result(live, s.offset, truth if s.state != OFF else [], two)
        self.meter.set_live(live)

        now = time.monotonic()
        if live is None or live["az"] is None:
            self.angle.setText("–")
            self.error.setText("")
        elif not live["valid"]:
            self.angle.setText("–")
            self.error.setText("Too quiet for a reliable direction")
        else:
            az = live["az"]
            self.angle.setText(f"{round(az) % 360}°")
            if two and live["az2"] is not None:
                self.angle.setText(f"{round(az) % 360}° / {round(live['az2']) % 360}°")
                self.error.setText("Two strongest directions")
            elif len(truth) == 1:
                err = (az - truth[0] + 180) % 360 - 180
                self.error.setText(f"Expected {truth[0]:.0f}°, error {err:+.0f}°")
            else:
                self.error.setText("")
            if live["t"] != self.last_t:
                self.history.append((live["t"], az))
                self.last_t = live["t"]
        while self.history and now - self.history[0][0] > HISTORY_S:
            self.history.popleft()
        self.dots.setData([t - now for t, _ in self.history], [a for _, a in self.history])


class Waveform(QtWidgets.QWidget):
    """Overview of a recording with phases, markers and the playback position. Click to seek."""

    seek = QtCore.pyqtSignal(float)     # 0..1

    def __init__(self):
        super().__init__()
        self.setFixedHeight(54)
        self.clear()

    def clear(self):
        self.lo = self.hi = None
        self.lines: list[tuple[float, str]] = []
        self.spans: list[tuple[float, float]] = []
        self.pos = None
        self.update()

    def set_audio(self, x: np.ndarray, spans: list[tuple[float, float]], lines: list[tuple[float, str]]):
        n = max(len(x) // 900, 1)
        y = x[:len(x) // n * n].reshape(-1, n).astype(np.float64)
        peak = max(np.abs(y).max(), 1.0) if y.size else 1.0
        self.lo, self.hi = (y.min(axis=1) / peak, y.max(axis=1) / peak) if y.size else (None, None)
        self.spans, self.lines, self.pos = spans, lines, None
        self.update()

    def set_pos(self, f: float | None):
        self.pos = f
        self.update()

    def mousePressEvent(self, ev):
        if self.lo is not None:
            self.seek.emit(min(max(ev.position().x() / self.width(), 0.0), 1.0))

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QtGui.QColor("#F5F8F6"))
        if self.lo is None:
            p.setPen(QtGui.QColor(MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Select a recording to listen to it")
            return
        for a, b in self.spans:         # clap windows
            p.fillRect(QRectF(a * w, 0, (b - a) * w, h), QtGui.QColor("#DCE8E0"))
        p.setPen(QtGui.QPen(QtGui.QColor(GREEN_MID), 1))
        k = len(self.lo)
        mid, amp = h / 2, h / 2 - 3
        for x in range(w):
            i = min(x * k // w, k - 1)
            j = max(min((x + 1) * k // w, k), i + 1)
            p.drawLine(QPointF(x, mid - self.hi[i:j].max() * amp), QPointF(x, mid - self.lo[i:j].min() * amp))
        font = p.font()
        font.setPixelSize(10)
        p.setFont(font)
        for f, text in self.lines:
            p.setPen(QtGui.QPen(QtGui.QColor(INK), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(f * w, 0), QPointF(f * w, h))
            p.drawText(QPointF(f * w + 3, 11), text)
        if self.pos is not None:
            p.setPen(QtGui.QPen(QtGui.QColor(INK), 2))
            p.drawLine(QPointF(self.pos * w, 0), QPointF(self.pos * w, h))
