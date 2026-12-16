"""Vehicle Sound Recorder: records vehicle sounds with one or two microphone arrays.

    python -m recorder_app               normal use
    python -m recorder_app --simulate    simulated arrays, no hardware needed
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pyqtgraph as pg
import yaml
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import Qt

from . import plan as P
from . import storage as S
from .dialogs import ArrayDialog, SessionDialog
from .player import Player
from .sources import DiySource, DoaWorker, ReSpeakerSource, SimSource
from .widgets import ALERT, GREEN, GREEN_PALE, INK, LINE, MUTED, STYLE, ArrayPanel, Waveform, button, label, pad_spin

APP = "Vehicle Sound Recorder"
CONFIG = Path(__file__).resolve().parent.parent / "config.yaml"
SETTINGS = Path.home() / "Library" / "Application Support" / "VehicleSoundRecorder" / "settings.json"
DEFAULT_ROOT = Path.home() / "VehicleRecordings"


def combo(items: list[tuple[str, object]]) -> QtWidgets.QComboBox:
    c = QtWidgets.QComboBox()
    for text, value in items:
        c.addItem(text, value)
    c.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
    return c


def spin(lo: float, hi: float, value: float, suffix: str, decimals: int = 1) -> QtWidgets.QDoubleSpinBox:
    s = QtWidgets.QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(decimals)
    s.setValue(value)
    s.setSuffix(suffix)
    pad_spin(s)
    return s


class SetupForm(QtWidgets.QWidget):
    """The conditions of the next recording. Shows only the fields of the chosen scenario."""

    changed = QtCore.pyqtSignal()

    def __init__(self):
        super().__init__()
        self.form = QtWidgets.QFormLayout(self)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setVerticalSpacing(7)
        self.form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        vehicles = [(t, k) for k, t in P.VEHICLES.items()]
        self.scenario = combo([(t, k) for k, t in P.SCENARIOS.items()])
        self.f = {
            "moment": combo([("Start of session", "start"), ("End of session", "end")]),
            "vehicle": combo(vehicles),
            "vehicle_b": combo(vehicles),
            "distance_m": spin(0.5, 100, 5, " m"),
            "angle_deg": combo([(f"{a}°", a) for a in range(0, 360, 45)]),
            "separation_deg": combo([(f"{a}°", a) for a in (180, 90, 45)]),
            "engine": combo([]),
            "speed_kmh": combo([(f"{v} km/h", v) for v in (10, 20, 30)]),
            "direction": combo([]),
            "repeat_no": combo([(f"{n} of {P.REPEATS}", n) for n in range(1, P.REPEATS + 1)]),
            "laps": combo([(str(n), n) for n in (1, 2, 3, 4, 5)]),
            "angle_method": combo([("Array is rotated", "array_rotated"), ("Vehicle is moved", "vehicle_moved")]),
            "vehicle_side": combo([(t, k) for k, t in P.SIDES.items()]),
            "spacing_m": spin(0, 50, 0.2, " m"),
            "left_array": combo([("DIY array", "diy"), ("ReSpeaker", "respeaker")]),
        }
        self.labels = {
            "moment": "When", "vehicle": "Vehicle", "vehicle_b": "Second vehicle", "distance_m": "Distance",
            "angle_deg": "Vehicle angle", "separation_deg": "Separation", "engine": "Engine", "speed_kmh": "Speed",
            "direction": "Direction", "repeat_no": "Repeat", "laps": "Laps", "angle_method": "Angle set by",
            "vehicle_side": "Side facing array", "spacing_m": "Array spacing", "left_array": "Left array",
        }
        self.fields = {
            "static": ["vehicle", "distance_m", "angle_deg", "engine", "repeat_no", "angle_method", "vehicle_side"],
            "circular": ["vehicle", "distance_m", "speed_kmh", "direction", "laps", "repeat_no"],
            "passby": ["vehicle", "distance_m", "speed_kmh", "direction", "repeat_no"],
            "two": ["vehicle", "angle_deg", "vehicle_b", "separation_deg", "distance_m", "engine", "repeat_no"],
            "distance": ["vehicle", "distance_m", "engine", "repeat_no", "vehicle_side"],
            "ambient": ["moment"],
            "free": ["vehicle", "distance_m"],
        }
        self.form.addRow("Scenario", self.scenario)
        for w in (self.scenario, *self.f.values()):     # may become narrower than the longest item
            w.setMinimumWidth(80)
            w.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
        for k, w in self.f.items():
            self.form.addRow(self.labels[k], w)
        self.f["left_array"].setToolTip("Seen from behind the arrays, facing the vehicle")
        self.duration = QtWidgets.QSpinBox()
        self.duration.setRange(0, 3600)
        self.duration.setSuffix(" s")
        pad_spin(self.duration)
        self.duration.setSpecialValueText("Until I press Finish")
        self.form.addRow("Duration", self.duration)
        self.clap = QtWidgets.QCheckBox("Clap at start and end")
        self.clap.setToolTip("Clap at the same distance from both arrays, in view of the camera.\n"
                             "The first clap gives the time offset, the second the clock drift.")
        self.form.addRow("Sync", self.clap)
        self.both = True
        self._scenario_changed()
        self.scenario.currentIndexChanged.connect(self._scenario_changed)
        for k in ("vehicle", "vehicle_b"):
            self.f[k].currentIndexChanged.connect(self._update_engines)
        for w in self.f.values():
            (w.currentIndexChanged if isinstance(w, QtWidgets.QComboBox) else w.valueChanged).connect(
                lambda *_: self.changed.emit())
        self.duration.valueChanged.connect(lambda *_: self.changed.emit())

    def set_both(self, both: bool):
        if both != self.both:
            self.clap.setChecked(both)
        self.both = both
        self._show_rows()

    def _visible(self) -> list[str]:
        s = self.scenario.currentData()
        extra = ["spacing_m", "left_array"] if self.both else []
        return self.fields[s] + extra

    def _show_rows(self):
        vis = self._visible()
        for k, w in self.f.items():
            self.form.setRowVisible(w, k in vis)
        s = self.scenario.currentData()
        self.form.labelForField(self.f["angle_deg"]).setText("First at angle" if s == "two" else "Vehicle angle")
        self.form.labelForField(self.f["distance_m"]).setText(
            {"circular": "Radius", "passby": "Distance to path"}.get(s, "Distance"))

    def _update_engines(self, *_):
        """The engine settings depend on the vehicle; the current one is kept if it still exists."""
        e, two = self.f["engine"], self.scenario.currentData() == "two"
        keep = e.currentData()
        e.blockSignals(True)
        e.clear()
        for k in P.engine_options(*(self.f[v].currentData() for v in (("vehicle", "vehicle_b") if two else ("vehicle",)))):
            e.addItem(P.ENGINES[k], k)
        e.setCurrentIndex(max(e.findData(keep), 0))
        e.blockSignals(False)

    def _scenario_changed(self):
        s = self.scenario.currentData()
        d = self.f["direction"]
        d.blockSignals(True)
        d.clear()
        if s == "passby":
            d.addItem("Left → right", "lr")
            d.addItem("Right → left", "rl")
        else:
            d.addItem("Clockwise", "cw")
            d.addItem("Counter-clockwise", "ccw")
        d.blockSignals(False)
        self.f["distance_m"].setValue({"static": 5, "passby": 7.5, "distance": 5}.get(s, 10))
        self._select("speed_kmh", 20 if s == "passby" else 10)
        self._select("angle_deg", 0)
        self._select("laps", 3)
        self._select("repeat_no", 1)
        if s == "two" and self.f["vehicle_b"].currentIndex() == self.f["vehicle"].currentIndex():
            self.f["vehicle_b"].setCurrentIndex((self.f["vehicle"].currentIndex() + 1) % 3)
        self._update_engines()
        self.f["spacing_m"].setValue(P.SPACING[s])
        self.duration.setValue(P.DURATION[s])
        self.clap.setChecked(self.both)
        self._show_rows()
        self.changed.emit()

    def _select(self, key: str, value):
        w = self.f[key]
        if key == "engine" and w.findData(value) < 0:   # setting of an old recording
            w.addItem(P.ENGINES[value], value)
        i = w.findData(value)
        if i >= 0:
            w.setCurrentIndex(i)

    def conditions(self) -> dict:
        c = {"scenario": self.scenario.currentData()}
        for k in self._visible():
            w = self.f[k]
            c[k] = w.currentData() if isinstance(w, QtWidgets.QComboBox) else round(w.value(), 2)
        return c

    def load(self, c: dict, defaults: bool = True):
        """Fill in a plan item or the conditions of an old recording."""
        if self.scenario.currentData() != c["scenario"]:
            self.scenario.setCurrentIndex(self.scenario.findData(c["scenario"]))
        for k, v in c.items():
            if k in self.f:
                if isinstance(self.f[k], QtWidgets.QComboBox):
                    self._select(k, v)
                else:
                    self.f[k].setValue(v)
        self.changed.emit()

    def error(self) -> str | None:
        c = self.conditions()
        if c["scenario"] == "two" and c["vehicle"] == c["vehicle_b"]:
            return "Choose two different vehicles."
        return None


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, simulate: bool, cfg: dict, settings_path: Path):
        super().__init__()
        self.cfg, self.simulate, self.settings_path = cfg, simulate, settings_path
        try:
            self.settings = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.settings = {}
        arrays = self.settings.setdefault("arrays", {})
        classes = {"diy": SimSource, "respeaker": SimSource} if simulate else \
                  {"diy": DiySource, "respeaker": ReSpeakerSource}
        self.sources = {k: cls(k, cfg, arrays.setdefault(k, {})) for k, cls in classes.items()}
        self.root = Path(self.settings.get("root", str(DEFAULT_ROOT)))
        self.session_dir: Path | None = None
        self.takes: list[dict] = []
        self.plan = P.build_plan()
        self.take: S.Take | None = None
        self.state = "idle"                 # idle, clap_start, measure, clap_end
        self.hold = False                   # a dialog is open: do not finish automatically
        self.replace: dict | None = None    # recording to trash once the new one is saved
        self.marker_queue: list[str] = []
        self.message = ("", False)          # last result shown while idle
        self.player = Player()
        self.loaded: tuple | None = None    # (take id, array, channel) in the player

        self.setWindowTitle(APP + (" (simulation)" if simulate else ""))
        self._build()
        self._open_root()
        for k, s in self.sources.items():
            if self.settings.get("selected", {"diy": True, "respeaker": True}).get(k):
                self.panels[k].check.setChecked(True)
        self._selection_changed()
        self.doa = DoaWorker(list(self.sources.values()))
        self.doa.start()
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(66)
        self.table.setFocus()

    # ------------------------------------------------------------ layout
    def _build(self):
        root = QtWidgets.QWidget()
        root.setObjectName("root")
        root.setStyleSheet("#root { background: white; }")
        self.setCentralWidget(root)
        outer = QtWidgets.QVBoxLayout(root)
        outer.setContentsMargins(16, 10, 16, 12)
        outer.setSpacing(10)

        # Top: main folder and session
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(label("Main folder", "muted"))
        self.root_label = label()
        self.root_label.setMinimumWidth(60)
        self.root_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        self.root_btn = button("Choose folder…", self._choose_root)
        bar.addWidget(self.root_label, 1)
        bar.addWidget(self.root_btn)
        bar.addSpacing(18)
        bar.addWidget(label("Session", "muted"))
        self.session_box = QtWidgets.QComboBox()
        self.session_box.setMinimumWidth(210)
        self.session_box.currentIndexChanged.connect(self._session_selected)
        self.new_btn = button("New session…", self._new_session)
        self.edit_btn = button("Edit…", self._edit_session)
        for w in (self.session_box, self.new_btn, self.edit_btn):
            bar.addWidget(w)
        outer.addLayout(bar)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(14)
        outer.addLayout(body, 1)

        # Left: setup
        left = QtWidgets.QFrame()
        left.setProperty("role", "card")
        left.setFixedWidth(320)
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(14, 12, 14, 14)
        ll.addWidget(label("Next recording", "section"))
        self.form = SetupForm()
        self.form.changed.connect(self._form_changed)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QtWidgets.QWidget()
        il = QtWidgets.QVBoxLayout(inner)
        il.setContentsMargins(0, 4, 6, 0)
        il.addWidget(self.form)
        self.hint = label("", "muted", wrap=True)
        il.addWidget(self.hint)
        il.addStretch()
        scroll.setWidget(inner)
        ll.addWidget(scroll, 1)
        ll.addWidget(label("Notes", "muted"))
        self.notes = QtWidgets.QPlainTextEdit()
        self.notes.setFixedHeight(48)
        self.notes.setPlaceholderText("Can also be written during the recording")
        self.notes.setTabChangesFocus(True)
        ll.addWidget(self.notes)
        self.record_btn = button("Record", self._record, "primary", "⌘R")
        self.record_btn.setObjectName("record")
        ll.addWidget(self.record_btn)
        body.addWidget(left)

        # Right: transport, arrays, tables
        right = QtWidgets.QVBoxLayout()
        right.setSpacing(10)
        body.addLayout(right, 1)
        self.strip = QtWidgets.QFrame()
        self.strip.setObjectName("strip")
        self.strip.setFixedHeight(74)
        sl = QtWidgets.QHBoxLayout(self.strip)
        sl.setContentsMargins(16, 6, 12, 6)
        text = QtWidgets.QVBoxLayout()
        text.setSpacing(0)
        self.big = QtWidgets.QLabel("Ready")
        self.sub = QtWidgets.QLabel("")
        for w in (self.big, self.sub):
            w.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        text.addStretch()
        text.addWidget(self.big)
        text.addWidget(self.sub)
        text.addStretch()
        sl.addLayout(text, 1)
        self.mark_btn = button("Mark", self._mark, tip="Log that the vehicle passes a ground marker (⌘K)")
        self.finish_btn = button("Finish", self._finish_pressed, tip="⌘E")
        self.discard_btn = button("Discard", self._discard)
        for b in (self.mark_btn, self.finish_btn, self.discard_btn):
            b.setVisible(False)
            sl.addWidget(b)
        right.addWidget(self.strip)

        arrays = QtWidgets.QHBoxLayout()
        arrays.setSpacing(12)
        self.panels: dict[str, ArrayPanel] = {}
        for k, s in self.sources.items():
            p = ArrayPanel(s)
            p.toggled.connect(self._toggle_source)
            p.settings_clicked.connect(self._array_settings)
            self.panels[k] = p
            arrays.addWidget(p, 1)
        right.addLayout(arrays, 8)
        self.position = label("", "muted")
        right.addWidget(self.position)

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setMinimumHeight(262)
        self.tabs.addTab(self._build_recordings(), "Recordings")
        self.tabs.addTab(self._build_plan(), "Plan")
        right.addWidget(self.tabs, 4)

        for key, slot in (("Ctrl+R", self._record), ("Ctrl+E", self._finish_pressed), ("Ctrl+K", self._mark)):
            QtGui.QShortcut(QtGui.QKeySequence(key), self, activated=slot)

    def _table(self, headers: list[str], stretch: int) -> QtWidgets.QTableWidget:
        t = QtWidgets.QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(26)
        t.setShowGrid(False)
        t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        h = t.horizontalHeader()
        h.setHighlightSections(False)
        h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for i in range(len(headers)):
            h.setSectionResizeMode(i, QtWidgets.QHeaderView.ResizeMode.Stretch if i == stretch
                                   else QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        return t

    def _build_recordings(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 10)
        self.table = self._table(["Time", "Scenario", "Conditions", "Arrays", "Length", "Check"], 2)
        self.table.itemSelectionChanged.connect(self._take_selected)
        self.table.itemDoubleClicked.connect(lambda *_: self._play())
        lay.addWidget(self.table, 1)
        self.wave = Waveform()
        self.wave.seek.connect(self._seek)
        lay.addWidget(self.wave)
        row = QtWidgets.QHBoxLayout()
        self.play_btn = button("Play", self._play)
        self.play_array = combo([])
        self.play_channel = combo([("Mix of 4 microphones", None)] + [(m, i) for i, m in enumerate(S.MICS)])
        for c in (self.play_array, self.play_channel):
            c.currentIndexChanged.connect(self._load_audio)
        self.reveal_btn = button("Show in Finder", self._reveal)
        self.again_btn = button("Record again…", self._record_again)
        self.delete_btn = button("Delete…", self._delete)
        for x in (self.play_btn, self.play_array, self.play_channel):
            row.addWidget(x)
        row.addStretch()
        for x in (self.reveal_btn, self.again_btn, self.delete_btn):
            row.addWidget(x)
        lay.addLayout(row)
        return w

    def _build_plan(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 10)
        row = QtWidgets.QHBoxLayout()
        self.plan_filter = combo([("All scenarios", None)] + [(t, k) for k, t in P.SCENARIOS.items() if k != "free"])
        self.plan_open = QtWidgets.QCheckBox("Only missing")
        self.plan_next = QtWidgets.QCheckBox("Go to the next item after saving")
        self.plan_next.setChecked(self.settings.get("auto_next", True))
        self.plan_filter.currentIndexChanged.connect(self._fill_plan)
        self.plan_open.toggled.connect(self._fill_plan)
        self.plan_progress = label("", "muted")
        self.plan_use = button("Use for next recording", self._use_plan)
        for x in (self.plan_filter, self.plan_open, self.plan_next):
            row.addWidget(x)
        row.addStretch()
        row.addWidget(self.plan_progress)
        row.addWidget(self.plan_use)
        lay.addLayout(row)
        self.plan_table = self._table(["Scenario", "Conditions", "DIY array", "ReSpeaker"], 1)
        self.plan_table.itemDoubleClicked.connect(lambda *_: self._use_plan())
        lay.addWidget(self.plan_table, 1)
        return w

    # ------------------------------------------------------------ settings, folder, session
    def _save_settings(self):
        self.settings.update(root=str(self.root), session=self.session_dir.name if self.session_dir else "",
                             selected={k: p.check.isChecked() for k, p in self.panels.items()},
                             auto_next=self.plan_next.isChecked())
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            S.write_json(self.settings_path, self.settings)
        except OSError as e:
            print(f"Settings not saved: {e}")

    def _open_root(self, select: str | None = None):
        self.root_label.setText(str(self.root).replace(str(Path.home()), "~", 1))
        self.root_label.setToolTip(str(self.root))
        names = S.list_sessions(self.root)
        want = select or self.settings.get("session")
        self.session_box.blockSignals(True)
        self.session_box.clear()
        self.session_box.addItems(names)
        self.session_box.setPlaceholderText("No session yet")
        self.session_box.setCurrentIndex(names.index(want) if want in names else (0 if names else -1))
        self.session_box.blockSignals(False)
        self._session_selected()

    def _session_selected(self, *_):
        name = self.session_box.currentText()
        self.session_dir = self.root / name if name else None
        self.edit_btn.setEnabled(bool(name))
        self._reload_takes()

    def _choose_root(self):
        start = self.root if self.root.exists() else Path.home()
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose the main folder for recordings", str(start))
        if d:
            self.root = Path(d)
            self._open_root()
            self._save_settings()

    def _new_session(self) -> bool:
        prev = S.load_session(self.session_dir) if self.session_dir else {}
        dlg = SessionDialog(self, None, S.list_sessions(self.root), prev)
        if not dlg.exec():
            return False
        path = self.root / dlg.folder()
        try:
            path.mkdir(parents=True, exist_ok=True)
            S.write_json(path / "session.json", dlg.data())
        except OSError as e:
            self._warn("The session folder could not be created", f"{e}\n\nChoose another main folder.")
            return False
        self._open_root(select=path.name)
        self._save_settings()
        return True

    def _edit_session(self):
        if not self.session_dir:
            return
        dlg = SessionDialog(self, S.load_session(self.session_dir), [], {})
        if dlg.exec():
            try:
                S.write_json(self.session_dir / "session.json", dlg.data())
            except OSError as e:
                self._warn("The session could not be saved", str(e))

    # ------------------------------------------------------------ dialogs
    def _warn(self, title: str, text: str):
        self._box(title, text, "OK", None)

    def _confirm(self, title: str, text: str, yes: str, no: str = "Cancel") -> bool:
        return self._box(title, text, yes, no)

    def _box(self, title: str, text: str, yes: str, no: str | None) -> bool:
        m = QtWidgets.QMessageBox(self)
        m.setIcon(QtWidgets.QMessageBox.Icon.NoIcon)
        m.setText(f"<b>{title}</b>")
        m.setInformativeText(text)
        y = m.addButton(yes, QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        if no:
            n = m.addButton(no, QtWidgets.QMessageBox.ButtonRole.RejectRole)
            m.setDefaultButton(n)
            m.setEscapeButton(n)
        m.exec()
        return m.clickedButton() is y

    # ------------------------------------------------------------ microphones
    def selected(self) -> list:
        return [s for k, s in self.sources.items() if self.panels[k].check.isChecked()]

    def _toggle_source(self, key: str, on: bool):
        s = self.sources[key]
        s.start() if on else s.stop()
        self._selection_changed()

    def _selection_changed(self):
        self.form.set_both(len(self.selected()) == 2)
        self._form_changed()

    def _array_settings(self, key: str):
        s = self.sources[key]
        angles = P.true_angles(self.form.conditions(), key, len(self.selected()) == 2)
        dlg = ArrayDialog(self, s, angles[0] if angles else None)
        if dlg.exec():
            self._save_settings()
            if dlg.restart and self.panels[key].check.isChecked():
                s.stop()
                s.start()

    # ------------------------------------------------------------ recording
    def _form_changed(self):
        c = self.form.conditions()
        both = len(self.selected()) == 2
        s = c["scenario"]
        hint = {
            "static": "0° is the front mark of the array. Angles increase clockwise, seen from above.",
            "circular": "Press Mark each time the vehicle passes a ground marker.",
            "passby": "Press Mark at -20 m, 0 m and +20 m.",
            "two": "The second vehicle stands clockwise from the first.",
            "distance": "The vehicle stands in front of the midpoint between the arrays." if both else
                        "This test needs both arrays.",
            "ambient": "Switch all vehicles off.",
            "free": "Use this for pilot tests. It does not count towards the plan.",
        }[s]
        if both and s in ("static", "circular", "two"):
            hint += " Keep the two arrays side by side, with their 0° marks parallel."
        self.hint.setText(hint)

    def _blocker(self) -> str | None:
        """Reason why recording cannot start now."""
        sel = self.selected()
        if not sel:
            return "Select at least one microphone array."
        for s in sel:
            if not s.is_live:
                return f"Waiting for {s.name}. Connect it, or clear its checkbox to record without it."
        return self.form.error()

    def _record(self):
        if self.state != "idle" or self._blocker():
            return
        if self.session_dir is None and not self._new_session():
            return
        if self._blocker():                 # may have changed while the dialog was open
            return
        self._start_take(self.form.conditions())

    def _start_take(self, cond: dict):
        self._stop_playback()
        clap = self.form.clap.isChecked()
        try:
            self.take = S.Take(self.session_dir, cond, self.selected(), clap)
        except OSError as e:
            self.replace = None
            self._warn("Recording could not start", f"{e}\n\nCheck the main folder and the free disk space.")
            return
        self.marker_queue = P.marker_labels(cond)
        self.state = "clap_start" if clap else "measure"
        self.take.begin_phase(self.state)
        self._set_recording(True)

    def _set_recording(self, on: bool):
        for w in (self.form, self.root_btn, self.session_box, self.new_btn, self.record_btn, self.plan_use,
                  self.again_btn, self.delete_btn, self.play_btn):
            w.setEnabled(not on)
        self.edit_btn.setEnabled(not on and self.session_dir is not None)
        for p in self.panels.values():
            p.check.setEnabled(not on)
            p.settings_btn.setEnabled(not on)
        for b in (self.finish_btn, self.discard_btn):
            b.setVisible(on)
        self.mark_btn.setVisible(on)
        if not on:
            self._take_buttons()

    def _mark(self):
        if self.state != "measure":
            return
        text = self.marker_queue.pop(0) if self.marker_queue else f"mark {len(self.take.markers) + 1}"
        self.take.mark(text)

    def _finish_pressed(self):
        """Ends the current phase early."""
        if self.state != "idle":
            self._next_phase()

    def _next_phase(self):
        if self.state == "clap_start":
            self.state = "measure"
        elif self.state == "measure" and self.take.with_clap:
            self.state = "clap_end"
        else:
            self._save_take()
            return
        self.take.begin_phase(self.state)

    def _save_take(self, interrupted: str | None = None):
        take, self.take, self.state = self.take, None, "idle"
        old, self.replace = self.replace, None
        take.conditions["notes"] = self.notes.toPlainText().strip()
        try:
            meta = take.finish(S.load_session(self.session_dir), interrupted)
        except Exception as e:              # the raw files are already on disk
            self._set_recording(False)
            self._reload_takes()
            self._warn("The recording could not be completed",
                       f"{e}\n\nThe raw audio files are in:\n{take.dir}")
            return
        if interrupted:
            text = f"Recording stopped early. {interrupted} The part before that was saved."
            self.message = (text + (" The old recording was kept." if old else ""), True)
        else:
            if old:
                self._trash(old["dir"])
            if meta["problems"]:
                self.message = (f"Saved. Please check: {'; '.join(meta['problems'])}.", True)
            else:
                sync = f" Claps found: {meta['sync']['text']}." if "sync" in meta else ""
                self.message = (f"Saved: {P.describe(meta['conditions']) or meta['id']}.{sync}", False)
        self.notes.clear()
        self._reload_takes(select=take.id)
        self._set_recording(False)
        if not interrupted and self.plan_next.isChecked():
            self._advance(P.plan_key(meta["conditions"]))

    def _advance(self, key: tuple | None):
        keys = [P.plan_key(c) for c in self.plan]
        if key not in keys:
            return
        done = S.done_map(self.takes)
        need = {s.key for s in self.selected()}
        i = keys.index(key)
        for c in self.plan[i + 1:] + self.plan[:i]:
            if c["scenario"] == "ambient" and c["moment"] == "end":
                continue                    # chosen by hand when the session ends
            if not need <= done.get(P.plan_key(c), set()):
                self.form.load(c)
                return

    def _discard(self):
        if self.state == "idle":
            return
        self.hold = True
        yes = self._confirm("Discard this recording?", "The audio recorded so far is moved to the Trash."
                            + (" The old recording is kept." if self.replace else ""), "Discard", "Keep recording")
        self.hold = False
        if not yes or self.state == "idle":
            return
        take, self.take, self.state, self.replace = self.take, None, "idle", None
        take.abort()
        self._trash(take.dir)
        self.message = ("Recording discarded.", False)
        self._set_recording(False)

    def _trash(self, path: Path) -> bool:
        ok = QtCore.QFile.moveToTrash(str(path))
        ok = ok[0] if isinstance(ok, tuple) else ok
        if not ok:
            self._warn("The recording could not be moved to the Trash", f"Delete this folder in Finder:\n{path}")
        return ok

    # ------------------------------------------------------------ recordings tab
    def _reload_takes(self, select: str | None = None):
        self.takes = S.load_takes(self.session_dir) if self.session_dir else []
        t = self.table
        t.blockSignals(True)
        t.setRowCount(len(self.takes))
        for r, take in enumerate(self.takes):
            c = take["conditions"]
            dur = max((a.get("duration_s", 0) for a in take["arrays"].values()), default=0)
            problems = take.get("problems", [])
            check = "; ".join(problems) or "OK"
            cells = [take["started"][11:19], P.SCENARIOS[c["scenario"]], P.describe(c),
                     " + ".join({"diy": "DIY", "respeaker": "ReSpeaker"}.get(k, k) for k in take["arrays"]),
                     f"{dur:.0f} s" if dur else "–", check if len(check) < 46 else check[:44] + "…"]
            for col, text in enumerate(cells):
                it = QtWidgets.QTableWidgetItem(text)
                if col == 5:
                    it.setForeground(QtGui.QColor(ALERT if problems else GREEN))
                    sync = take.get("sync", {}).get("text")
                    it.setToolTip("\n".join(problems + ([f"Sync: {sync}"] if sync else [])))
                elif c.get("notes"):
                    it.setToolTip(c["notes"])
                t.setItem(r, col, it)
        t.clearSelection()
        t.blockSignals(False)
        self.tabs.setTabText(0, f"Recordings ({len(self.takes)})")
        ids = [x["id"] for x in self.takes]
        if select in ids:
            t.selectRow(ids.index(select))
        else:
            t.setCurrentCell(-1, -1)
        self._take_selected()
        self._fill_plan()
        if self.session_dir:
            try:
                S.write_index(self.session_dir, self.takes)
            except OSError as e:
                print(f"recordings.csv not written: {e}")

    def _current(self) -> dict | None:
        rows = self.table.selectionModel().selectedRows()
        return self.takes[rows[0].row()] if rows and rows[0].row() < len(self.takes) else None

    def _take_buttons(self):
        on = self._current() is not None and self.state == "idle"
        for b in (self.play_btn, self.again_btn, self.delete_btn):
            b.setEnabled(on)
        self.reveal_btn.setEnabled(self._current() is not None)

    def _take_selected(self):
        take = self._current()
        self._take_buttons()
        self.play_array.blockSignals(True)
        keep = self.play_array.currentData()
        self.play_array.clear()
        for k, a in (take["arrays"] if take else {}).items():
            self.play_array.addItem(a["name"], k)
        self.play_array.setCurrentIndex(max(self.play_array.findData(keep), 0) if take else -1)
        self.play_array.blockSignals(False)
        self._load_audio()

    def _load_audio(self, *_):
        take, key = self._current(), self.play_array.currentData()
        want = (take["id"], key, self.play_channel.currentData()) if take and key else None
        if want == self.loaded:
            return
        self._stop_playback()
        self.loaded = None
        self.wave.clear()
        if want is None:
            return
        a = take["arrays"][key]
        try:
            fs, x = S.read_wav(take["dir"] / a["file"])
        except Exception as e:
            self.message = (f"The audio file cannot be read: {e}", True)
            return
        if not len(x):
            return
        ch = self.play_channel.currentData()
        y = x.astype(np.float32).mean(axis=1) if ch is None else x[:, ch]
        self.player.load(y, fs)
        n = len(x)
        spans = [(p["start_sample"][key] / n, p["end_sample"][key] / n) for p in take.get("phases", [])
                 if p["name"] != "measure" and "end_sample" in p]
        lines = [(m["sample"][key] / n, m["label"]) for m in take.get("markers", [])]
        self.wave.set_audio(y, spans, lines)
        self.loaded = want

    def _play(self):
        if self.state != "idle":
            return
        if self.player.playing:
            self._stop_playback()
            return
        if self.loaded is None:
            return
        if not self.player.play():
            self._warn("Playback failed", self.player.error)

    def _stop_playback(self):
        self.player.stop()

    def _seek(self, f: float):
        self.player.seek(f)
        self.wave.set_pos(f)

    def _reveal(self):
        if take := self._current():
            subprocess.Popen(["open", "-R", str(take["dir"] / "take.json")])

    def _title(self, take: dict) -> str:
        c = take["conditions"]
        return f"{P.SCENARIOS[c['scenario']]}, {P.describe(c)} ({take['started'][11:19]})".replace(",  (", " (")

    def _delete(self):
        take = self._current()
        if not take or self.state != "idle":
            return
        if self._confirm("Delete this recording?", f"{self._title(take)}\n\nAll its files are moved to the Trash.",
                         "Delete"):
            self._stop_playback()
            self._trash(take["dir"])
            self._reload_takes()

    def _record_again(self):
        take = self._current()
        if not take or self.state != "idle":
            return
        if reason := self._blocker_for(take):
            self._warn("Recording cannot start yet", reason)
            return
        missing = [a["name"] for k, a in take["arrays"].items() if k not in {s.key for s in self.selected()}]
        extra = f"\n\nThe new recording will not contain: {', '.join(missing)}." if missing else ""
        if not self._confirm("Record this again?",
                             f"{self._title(take)}\n\nRecording starts right away. When the new recording is saved, "
                             f"the old one is moved to the Trash.{extra}", "Record again"):
            return
        self.form.load(take["conditions"])
        self.notes.setPlainText(take["conditions"].get("notes", ""))
        if reason := self._blocker():
            self._warn("Recording cannot start yet", reason)
            return
        self.replace = take
        self._start_take(self.form.conditions())

    def _blocker_for(self, take: dict) -> str | None:
        reason = self._blocker()
        return None if reason == "Choose two different vehicles." else reason

    # ------------------------------------------------------------ plan tab
    def _fill_plan(self, *_):
        done = S.done_map(self.takes)
        want, only = self.plan_filter.currentData(), self.plan_open.isChecked()
        selected = {s.key for s in self.selected()} or set(self.sources)
        rows = []
        for c in self.plan:
            have = done.get(P.plan_key(c), set())
            if (want is None or c["scenario"] == want) and not (only and selected <= have):
                rows.append((c, have))
        self.plan_rows = [c for c, _ in rows]
        t = self.plan_table
        t.setRowCount(len(rows))
        for r, (c, have) in enumerate(rows):
            for col, text in enumerate([P.SCENARIOS[c["scenario"]], P.describe(c),
                                        "Done" if "diy" in have else "–", "Done" if "respeaker" in have else "–"]):
                it = QtWidgets.QTableWidgetItem(text)
                it.setForeground(QtGui.QColor(GREEN if text == "Done" else MUTED if text == "–" else INK))
                t.setItem(r, col, it)
        n = {k: sum(k in done.get(P.plan_key(c), set()) for c in self.plan) for k in self.sources}
        total = len(self.plan)
        self.plan_progress.setText(f"DIY {n['diy']} / {total} · ReSpeaker {n['respeaker']} / {total}")
        self.tabs.setTabText(1, "Plan")

    def _use_plan(self):
        rows = self.plan_table.selectionModel().selectedRows()
        if rows and self.state == "idle":
            self.form.load(self.plan_rows[rows[0].row()])

    # ------------------------------------------------------------ live update
    def _tick(self):
        if self.take is not None and not self.hold:
            problem = self.take.problem()
            limit = {"clap_start": self.cfg["recording"]["clap_window_s"],
                     "clap_end": self.cfg["recording"]["clap_window_s"],
                     "measure": self.form.duration.value()}[self.state]
            if problem:
                self._save_take(interrupted=problem)
            elif limit and self.take.phase_seconds() >= limit:
                self._next_phase()
        self._show_strip()
        cond = self.take.conditions if self.take else self.form.conditions()
        both = len(self.selected()) == 2
        two = cond["scenario"] == "two"
        for k, p in self.panels.items():
            p.refresh(P.true_angles(cond, k, both), two)
        self._show_position(cond, both)
        playing = self.player.playing
        self.play_btn.setText("Stop" if playing else "Play")
        if playing:
            self.wave.set_pos(self.player.fraction)

    def _show_position(self, c: dict, both: bool):
        spacing = c.get("spacing_m", 0)
        self.position.setVisible(both and spacing >= 1)
        if not both or spacing < 1:
            return
        left = self.sources[c["left_array"]]
        right = next(s for s in self.sources.values() if s is not left)
        text = "Position from both arrays: "
        a, b = left.live, right.live
        if a and b and a["valid"] and b["valid"]:
            pos = P.triangulate(a["az"], b["az"], spacing)
            if pos:
                x, y = pos
                text += f"{y:.1f} m in front, {abs(x):.1f} m to the {'right' if x >= 0 else 'left'}"
            else:
                text += "the two directions do not cross clearly"
        else:
            text += "waiting for a clear direction from both"
        self.position.setText(text)

    def _show_strip(self):
        st = self.state
        idle = st == "idle"
        blocker = self._blocker() if idle else None
        if idle:
            self.record_btn.setEnabled(blocker is None)
        if idle:
            self.big.setText("Ready" if blocker is None else "Not ready")
            msg, alert = self.message
            sub = blocker or msg or "Press Record to start."
            alert = alert and not blocker
            self._strip_style("white", INK, ALERT if alert else MUTED, LINE)
        else:
            t = self.take.phase_seconds()
            clap_s = self.cfg["recording"]["clap_window_s"]
            what = P.describe(self.take.conditions) or P.SCENARIOS[self.take.conditions["scenario"]]
            if st == "measure":
                limit = self.form.duration.value()
                self.big.setText(f"Recording   {t:.1f} s" + (f" of {limit} s" if limit else ""))
                last = f"   Last mark: {self.take.markers[-1]['label']}" if self.take.markers else ""
                sub = what + last
                self._strip_style(GREEN_PALE, GREEN, INK, GREEN)
            else:
                self.big.setText(f"Clap now   {max(clap_s - t, 0):.0f} s")
                sub = "Clap once, at the same distance from both arrays. " + (
                    "Keep the engine as it is." if st == "clap_end" else "The measurement starts after this.")
                self._strip_style(GREEN, "white", "white", GREEN)
            self.mark_btn.setText(f"Mark {self.marker_queue[0]}" if self.marker_queue else "Mark")
            self.mark_btn.setEnabled(st == "measure")
            self.finish_btn.setText({"clap_start": "Start now", "measure": "Finish", "clap_end": "Save now"}[st])
        self.sub.setText(sub)
        self.sub.setToolTip(sub)

    def _strip_style(self, bg: str, big: str, sub: str, border: str):
        key = (bg, big, sub, border)
        if getattr(self, "_strip_key", None) != key:
            self._strip_key = key
            self.strip.setStyleSheet(f"#strip {{ background: {bg}; border: 1px solid {border}; border-radius: 8px; }}")
            self.big.setStyleSheet(f"font-size: 24px; font-weight: 600; color: {big};")
            self.sub.setStyleSheet(f"color: {sub};")

    def closeEvent(self, ev):
        if self.take is not None:
            self.hold = True
            stop = self._confirm("A recording is running", "Stop it, save it and quit?", "Save and quit",
                                 "Keep recording")
            self.hold = False
            if not stop:
                ev.ignore()
                return
            if self.take is not None:
                self._save_take(interrupted="Stopped because the program was closed.")
        self.timer.stop()
        self._stop_playback()
        self._save_settings()
        self.doa.running = False
        for s in self.sources.values():
            s.stop()
        super().closeEvent(ev)


def make_app() -> QtWidgets.QApplication:
    QtCore.QLocale.setDefault(QtCore.QLocale(QtCore.QLocale.Language.English, QtCore.QLocale.Country.UnitedStates))
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName(APP)
    app.setStyle("Fusion")
    pal = QtGui.QPalette()      # fixed light colours, also when macOS is in dark mode
    R = QtGui.QPalette.ColorRole
    for role, color in ((R.Window, "white"), (R.Base, "white"), (R.AlternateBase, "#F5F8F6"), (R.Button, "white"),
                        (R.Text, INK), (R.WindowText, INK), (R.ButtonText, INK), (R.PlaceholderText, "#7A877F"),
                        (R.Highlight, GREEN), (R.HighlightedText, "white"), (R.ToolTipBase, "white"),
                        (R.ToolTipText, INK), (R.Accent, GREEN)):
        pal.setColor(role, QtGui.QColor(color))
    app.setPalette(pal)
    app.setStyleSheet(STYLE)
    pg.setConfigOptions(antialias=True)
    return app


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--simulate", action="store_true", help="use simulated arrays instead of hardware")
    args = ap.parse_args()
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    app = make_app()
    path = SETTINGS.with_name("settings-simulation.json") if args.simulate else SETTINGS
    win = MainWindow(args.simulate, cfg, path)
    win.resize(win.screen().availableSize().boundedTo(QtCore.QSize(1480, 940)))
    win.show()
    sys.exit(app.exec())
