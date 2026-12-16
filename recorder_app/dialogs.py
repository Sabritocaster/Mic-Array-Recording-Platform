"""Session and array settings dialogs."""

from __future__ import annotations

from datetime import date

from PyQt6 import QtCore, QtWidgets

from .plan import VEHICLES
from .sources import ReSpeakerSource, Source, input_devices
from .storage import safe_name
from .widgets import button, label, pad_spin


def _buttons(dialog: QtWidgets.QDialog, text: str, slot) -> QtWidgets.QHBoxLayout:
    row = QtWidgets.QHBoxLayout()
    row.addStretch()
    cancel = button("Cancel", dialog.reject)
    cancel.setAutoDefault(False)
    ok = button(text, slot, "primary")
    ok.setDefault(True)
    row.addWidget(cancel)
    row.addWidget(ok)
    return row


def editable_combo(items: list[str], text: str = "") -> QtWidgets.QComboBox:
    c = QtWidgets.QComboBox()
    c.setEditable(True)
    c.addItems(items)
    c.setCurrentText(text)
    return c


class SessionDialog(QtWidgets.QDialog):
    """Conditions that stay the same during one recording session."""

    def __init__(self, parent, data: dict | None, existing: list[str], previous: dict):
        super().__init__(parent)
        self.editing = data is not None
        self.existing = existing
        d = data or {}
        self.setWindowTitle("Edit session" if self.editing else "New session")
        self.setMinimumWidth(460)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.name = QtWidgets.QLineEdit(d.get("name", "session1"))
        self.name.setEnabled(not self.editing)
        self.place = QtWidgets.QLineEdit(d.get("place", previous.get("place", "")))
        self.weather = editable_combo(["", "Clear", "Partly cloudy", "Cloudy", "Fog"], d.get("weather", ""))
        self.temp = QtWidgets.QLineEdit(str(d.get("temperature_c", "")))
        self.wind = QtWidgets.QLineEdit(str(d.get("wind", "")))
        self.wind.setPlaceholderText("e.g. calm, 2 m/s from the left")
        self.ground = editable_combo(["", "Asphalt", "Concrete", "Gravel", "Grass", "Soil"],
                                     d.get("ground", previous.get("ground", "")))
        self.people = QtWidgets.QLineEdit(d.get("operators", previous.get("operators", "")))
        self.notes = QtWidgets.QLineEdit(d.get("notes", ""))
        for text, w in (("Session name", self.name), ("Place", self.place), ("Weather", self.weather),
                        ("Temperature (°C)", self.temp), ("Wind", self.wind), ("Ground surface", self.ground),
                        ("Operators", self.people)):
            form.addRow(text, w)
        cars = d.get("vehicles", previous.get("vehicles", {}))
        self.vehicles = {}
        for k, name in VEHICLES.items():
            e = QtWidgets.QLineEdit(cars.get(k, ""))
            e.setPlaceholderText("make, model, engine, year")
            self.vehicles[k] = e
            form.addRow(name, e)
        form.addRow("Notes", self.notes)
        self.warning = label("", "alert", wrap=True)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.warning)
        lay.addLayout(_buttons(self, "Save" if self.editing else "Create session", self._ok))

    def folder(self) -> str:
        return f"{date.today():%Y-%m-%d}_{safe_name(self.name.text())}"

    def _ok(self):
        if not self.editing and self.folder() in self.existing:
            self.warning.setText("A session with this name already exists today. Choose another name.")
            return
        self.accept()

    def data(self) -> dict:
        return {"name": self.name.text().strip(), "place": self.place.text().strip(),
                "weather": self.weather.currentText().strip(), "temperature_c": self.temp.text().strip(),
                "wind": self.wind.text().strip(), "ground": self.ground.currentText().strip(),
                "operators": self.people.text().strip(),
                "vehicles": {k: e.text().strip() for k, e in self.vehicles.items()},
                "notes": self.notes.text().strip()}


class ArrayDialog(QtWidgets.QDialog):
    """Axis offset, level threshold and, for the ReSpeaker, device and channels."""

    def __init__(self, parent, source: Source, expected: float | None):
        super().__init__(parent)
        self.source = source
        self.restart = False
        self.setWindowTitle(f"{source.name} settings")
        self.setMinimumWidth(520)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(10)

        self.is_rs = source.key == "respeaker"
        self.device = None
        if self.is_rs:
            lay.addWidget(label("Audio device and channels", "section"))
            form = QtWidgets.QFormLayout()
            form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            self.device = QtWidgets.QComboBox()
            self.device.addItem("Automatic (name contains “respeaker”)", None)
            try:
                devices = input_devices(rescan=not source.is_live)
            except Exception:
                devices = []
            for _, name, n in devices:
                self.device.addItem(f"{name} ({n} ch)", name)
            wanted = source.settings.get("device")
            if wanted and self.device.findData(wanted) < 0:
                self.device.addItem(f"{wanted} (not connected)", wanted)
            self.device.setCurrentIndex(max(self.device.findData(wanted), 0))
            form.addRow("Device", self.device)
            current = source.channels if isinstance(source, ReSpeakerSource) else source.cfg["channels"]
            self.chans = []
            n_usb = max([6, max(current) + 1] + [n for _, name, n in devices if "respeaker" in name.lower()])
            for m in range(4):
                c = QtWidgets.QComboBox()
                for ch in range(n_usb):
                    use = {0: " (processed)", 5: " (playback)"}.get(ch, f" (raw mic {ch})" if ch < 5 else "")
                    c.addItem(f"USB channel {ch}{use}", ch)
                c.setCurrentIndex(current[m])
                self.chans.append(c)
                form.addRow(f"M{m + 1}", c)
            lay.addLayout(form)
            lay.addWidget(label("Names in brackets are for the 6-channel firmware. Tap one microphone and watch "
                                "which channel rises:", "muted", wrap=True))
            self.raw = label("")
            lay.addWidget(self.raw)
            lay.addWidget(button("Restore default channels", self._default_channels),
                          alignment=QtCore.Qt.AlignmentFlag.AlignLeft)

        lay.addWidget(label("Front direction (0°)", "section"))
        lay.addWidget(label("Place a steady sound source at a known angle, then press the button. This changes the "
                            "live display only. Recorded audio is never changed.", "muted", wrap=True))
        row = QtWidgets.QHBoxLayout()
        self.known = QtWidgets.QSpinBox()
        self.known.setRange(0, 359)
        self.known.setSuffix("°")
        self.known.setValue(int(round(expected or 0)) % 360)
        row.addWidget(label("The source is at"))
        row.addWidget(self.known)
        self.use = button("Use current direction", self._measure)
        row.addWidget(self.use)
        row.addStretch()
        lay.addLayout(row)
        form2 = QtWidgets.QFormLayout()
        self.offset = QtWidgets.QDoubleSpinBox()
        self.offset.setRange(-180, 180)
        self.offset.setDecimals(1)
        self.offset.setSuffix("°")
        self.offset.setValue(source.offset)
        self.min_db = QtWidgets.QDoubleSpinBox()
        self.min_db.setRange(-90, 0)
        self.min_db.setDecimals(0)
        self.min_db.setSuffix(" dBFS")
        self.min_db.setValue(source.min_dbfs)
        form2.addRow("Correction added to the angle", self.offset)
        form2.addRow("Show direction above", self.min_db)
        pad_spin(self.known, self.offset, self.min_db)
        self.level = label("", "muted")
        form2.addRow("Level now", self.level)
        lay.addLayout(form2)
        self.warning = label("", "alert", wrap=True)
        lay.addWidget(self.warning)
        lay.addLayout(_buttons(self, "Save", self._ok))
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(150)
        self._tick()

    def _tick(self):
        live = self.source.live
        ok = bool(self.source.is_live and live and live["az"] is not None)
        self.use.setEnabled(ok and live["valid"])
        self.level.setText(f"{live['level']:.0f} dBFS" if ok else "–")
        if self.is_rs:
            lv = getattr(self.source, "raw_levels", None)
            self.raw.setText("   ".join(f"ch {i}: {v:.0f} dB" for i, v in enumerate(lv)) if lv is not None
                             else "No live audio from the ReSpeaker.")

    def _measure(self):
        live = self.source.live
        if live and live["az"] is not None:
            raw = live["az"] - self.source.offset
            self.offset.setValue((self.known.value() - raw + 180) % 360 - 180)

    def _default_channels(self):
        for c, ch in zip(self.chans, self.source.cfg["channels"]):
            c.setCurrentIndex(ch)

    def _ok(self):
        st = self.source.settings
        if self.is_rs:
            chans = [c.currentData() for c in self.chans]
            if len(set(chans)) < 4:
                self.warning.setText("Every microphone needs its own USB channel.")
                return
            new = {"device": self.device.currentData(), "channels": chans}
            self.restart = new != {"device": st.get("device"),
                                   "channels": st.get("channels", self.source.cfg["channels"])}
            st.update(new)
        st["axis_offset_deg"] = round(self.offset.value(), 1)
        st["min_dbfs"] = self.min_db.value()
        self.accept()
