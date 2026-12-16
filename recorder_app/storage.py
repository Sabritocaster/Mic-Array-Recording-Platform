"""Files on disk.

<main folder>/<date>_<session>/
    session.json                        place, weather, ground, vehicles
    recordings.csv                      one line per recording (rewritten automatically)
    <time>_<conditions>/                one folder per recording
        take.json                       everything about the recording
        <id>_<array>_4ch.wav            raw audio of all four microphones
        <id>_<array>_4ch.json           metadata of that file (gaps, geometry, conditions)
        <id>_<array>_M1.wav ... M4.wav  one file per microphone
        <id>_<array>_mix.wav            the four microphones averaged into one channel
"""

from __future__ import annotations

import csv
import json
import os
import re
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfiltfilt

from .plan import KEY_FIELDS, SCENARIOS, describe, plan_key, slug, true_angles

MICS = ["M1", "M2", "M3", "M4"]


def write_json(path: Path, data: dict):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def write_wav(path: Path, fs: int, x: np.ndarray):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1 if x.ndim == 1 else x.shape[1])
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes(x.astype("<i2").tobytes())


def read_wav(path: Path) -> tuple[int, np.ndarray]:
    with wave.open(str(path), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        return w.getframerate(), x.reshape(-1, w.getnchannels())


class ArrayWriter:
    """Streams the four raw channels of one array to disk. Called from the source's thread."""

    def __init__(self, path: Path, fs: int):
        self.path, self.fs = path, fs
        self.n = 0
        self.gaps: list[list[int]] = []
        self.restarts: list[int] = []
        self.clock: list[list] = []
        self.overflows = 0
        self.error: str | None = None
        self.last_write = time.monotonic()
        # wave updates the header after every block, so the file stays readable after a crash.
        self.wav = wave.open(str(path), "wb")
        self.wav.setnchannels(4)
        self.wav.setsampwidth(2)
        self.wav.setframerate(fs)

    def write(self, data: np.ndarray, lost: int, restarted: bool, t_host: float, dev_us: int | None):
        if self.error:
            return
        try:
            if self.n == 0:
                lost = 0                # a gap before the first block is not part of the recording
            if restarted:
                self.restarts.append(self.n)
            elif lost:
                self.gaps.append([self.n, lost])
                self.wav.writeframes(bytes(lost * 8))
                self.n += lost
            if not self.clock or self.n - self.clock[-1][0] >= self.fs:
                self.clock.append([self.n, round(t_host, 4), dev_us])
            self.wav.writeframes(data.astype("<i2").tobytes())
            self.n += len(data)
            self.last_write = time.monotonic()
        except OSError as e:
            self.error = str(e)

    def close(self):
        try:
            self.wav.close()
        except OSError as e:
            self.error = self.error or str(e)


def check_audio(w: ArrayWriter, x: np.ndarray) -> tuple[dict, list[str]]:
    """Levels and problems of a finished recording."""
    problems = []
    if not len(x):
        return {"rms_dbfs": [], "clipped_samples": []}, ["no audio"]
    rms = [round(float(20 * np.log10(max(x[:, c].std(), 1e-3) / 32768)), 1) for c in range(4)]
    clipped = [int((np.abs(x[:, c].astype(np.int32)) >= 32767).sum()) for c in range(4)]
    dead = [MICS[c] for c in range(4) if not x[:, c].any()]
    if len(dead) == 4:
        problems.append("all channels silent")
    elif dead:
        problems.append(f"{', '.join(dead)} silent")
    elif max(rms) - min(rms) > 12:
        problems.append(f"{MICS[int(np.argmin(rms))]} much quieter than the others")
    if sum(clipped) > 20:
        problems.append("clipping")
    if w.gaps:
        problems.append(f"{sum(g[1] for g in w.gaps) / w.fs * 1000:.0f} ms audio lost")
    if w.overflows:
        problems.append(f"{w.overflows} audio dropout(s)")
    if w.restarts:
        problems.append("device restarted")
    if w.error:
        problems.append(f"write error: {w.error}")
    return {"rms_dbfs": rms, "clipped_samples": clipped}, problems


def find_clap(x: np.ndarray, fs: int, start: int, end: int) -> float | None:
    """Onset time (s) of the clap between two samples, or None if nothing stands out."""
    seg = x[max(start, 0):end].astype(np.float64)
    if len(seg) < fs // 2:
        return None
    sos = butter(4, [800, 4000], btype="band", fs=fs, output="sos")
    power = (sosfiltfilt(sos, seg, axis=0) ** 2).mean(axis=1)
    n = max(int(0.002 * fs), 1)
    env = np.convolve(power, np.ones(n) / n, mode="same")
    k = int(np.argmax(env))
    if env[k] < 30 * (np.median(env) + 1e-9):       # 15 dB above the background
        return None
    lo = max(k - int(0.02 * fs), 0)
    onset = lo + int(np.argmax(env[lo:k + 1] >= env[k] / 4))
    return (max(start, 0) + onset) / fs


class Take:
    """One recording in progress: writers of all arrays, phases and markers."""

    def __init__(self, session_dir: Path, conditions: dict, sources: list, with_clap: bool):
        now = datetime.now()
        self.id = f"{now:%Y%m%d_%H%M%S}_{slug(conditions)}"
        self.dir = session_dir / self.id
        self.conditions = conditions
        self.sources = sources
        self.started = now.astimezone().isoformat(timespec="milliseconds")
        self.with_clap = with_clap
        self.phases: list[dict] = []
        self.markers: list[dict] = []
        self.dir.mkdir(parents=True)
        self.writers = {s.key: ArrayWriter(self.dir / f"{self.id}_{s.key}_4ch.wav", s.fs) for s in sources}
        write_json(self.dir / "take.json", self._meta("recording"))
        for s in sources:
            s.attach(self.writers[s.key])

    def positions(self) -> dict:
        return {k: w.n for k, w in self.writers.items()}

    def begin_phase(self, name: str):
        self.end_phase()
        self.phases.append({"name": name, "start_sample": self.positions(), "t0": time.monotonic()})

    def end_phase(self):
        if self.phases and "end_sample" not in self.phases[-1]:
            self.phases[-1]["end_sample"] = self.positions()

    def phase_seconds(self) -> float:
        """Audio recorded in the current phase by the slowest array."""
        start = self.phases[-1]["start_sample"]
        return min((w.n - start[k]) / w.fs for k, w in self.writers.items())

    def mark(self, label: str):
        self.markers.append({"label": label, "sample": self.positions(),
                             "time": datetime.now().astimezone().isoformat(timespec="milliseconds")})

    def problem(self) -> str | None:
        """Why the recording cannot continue, if so."""
        for s in self.sources:
            w = self.writers[s.key]
            if w.error:
                return f"{s.name}: cannot write to disk ({w.error})."
            if time.monotonic() - w.last_write > 2.5:
                return f"{s.name}: audio stopped. {s.message}"
        return None

    def _close_writers(self):
        for s in self.sources:
            s.detach()
        for w in self.writers.values():
            w.close()

    def abort(self):
        self._close_writers()
        write_json(self.dir / "take.json", self._meta("discarded"))

    def _meta(self, status: str) -> dict:
        both = len(self.sources) > 1
        return {
            "id": self.id, "status": status, "started": self.started, "conditions": self.conditions,
            "phases": [{k: v for k, v in p.items() if k != "t0"} for p in self.phases],
            "markers": self.markers,
            "arrays": {s.key: {
                "name": s.name, "file": f"{self.id}_{s.key}_4ch.wav", "sample_rate": s.fs,
                "true_angles_deg": [round(a, 1) for a in true_angles(self.conditions, s.key, both)],
            } for s in self.sources},
        }

    def finish(self, session: dict, interrupted: str | None = None) -> dict:
        self.end_phase()
        self._close_writers()
        meta = self._meta("interrupted" if interrupted else "complete")
        meta["session"] = session
        problems = [interrupted] if interrupted else []
        audio = {}
        for s in self.sources:
            w = self.writers[s.key]
            stem = self.dir / f"{self.id}_{s.key}"
            _, x = read_wav(w.path)
            audio[s.key] = x
            for c, mic in enumerate(MICS):
                write_wav(Path(f"{stem}_{mic}.wav"), w.fs, x[:, c])
            mix = np.round(x.mean(axis=1)) if len(x) else np.zeros(0)
            write_wav(Path(f"{stem}_mix.wav"), w.fs, mix)
            quality, found = check_audio(w, x)
            problems += [f"{s.name}: {p}" for p in found]
            a = meta["arrays"][s.key]
            a.update({
                "duration_s": round(w.n / w.fs, 3), "channel_order": MICS, "source": s.info,
                "gaps": w.gaps, "stream_restarts_at_sample": w.restarts, "audio_dropouts": w.overflows,
                "array": s.cfg["array"], "calibration": s.cfg.get("calibration"),
                "axis_offset_deg": s.offset,        # live display only, the audio is not changed
                **quality,
                # [sample, computer clock (s), device clock (us)]: arrival times, for diagnosis only.
                "clock_log": w.clock,
            })
        if self.with_clap and len(self.sources) > 1:
            meta["sync"] = self._sync(audio)
            if meta["sync"]["status"] != "ok":
                problems.append(meta["sync"]["text"])
        meta["problems"] = problems
        for key, a in meta["arrays"].items():
            own = {k: v for k, v in meta.items() if k not in ("arrays", "phases", "markers")}
            own["phases"] = [{"name": p["name"], "start_sample": p["start_sample"][key],
                              "end_sample": p["end_sample"][key]} for p in meta["phases"]]
            own["markers"] = [{**m, "sample": m["sample"][key]} for m in meta["markers"]]
            write_json(self.dir / f"{self.id}_{key}_4ch.json", {**own, **a})
        write_json(self.dir / "take.json", meta)
        return meta

    def _sync(self, audio: dict) -> dict:
        """Offset between the files from the two claps (DIY time minus ReSpeaker time)."""
        times: dict = {}
        for phase in self.phases:
            if phase["name"] in ("clap_start", "clap_end") and phase["name"] not in times:
                times[phase["name"]] = {
                    k: find_clap(x, self.writers[k].fs, phase["start_sample"][k], phase["end_sample"][k])
                    for k, x in audio.items()}
        a, b = list(audio)
        out: dict = {"clap_times_s": times, "status": "ok"}
        offsets = {}
        for name, t in times.items():
            if t[a] is not None and t[b] is not None:
                offsets[name] = 1000 * (t[a] - t[b])
        out["offset_ms"] = {k: round(v, 1) for k, v in offsets.items()}
        if len(offsets) < 2:
            missing = [{"clap_start": "start", "clap_end": "end"}[n] for n in ("clap_start", "clap_end")
                       if n not in offsets]
            return {**out, "status": "missing", "text": f"{' and '.join(missing)} clap not found"}
        drift = offsets["clap_end"] - offsets["clap_start"]
        out["drift_ms"] = round(drift, 1)
        if abs(drift) > 20:
            return {**out, "status": "mismatch", "text": "claps do not match between the arrays"}
        return {**out, "text": f"offset {offsets['clap_start']:+.0f} ms, drift {drift:+.1f} ms"}


# ---------------------------------------------------------------- sessions
def safe_name(text: str) -> str:
    return re.sub(r"[^\w-]+", "-", text.strip()).strip("-") or "session"


def list_sessions(root: Path) -> list[str]:
    try:
        return sorted((p.name for p in root.iterdir() if (p / "session.json").is_file()), reverse=True)
    except OSError:
        return []


def load_session(path: Path) -> dict:
    try:
        return json.loads((path / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_takes(session_dir: Path) -> list[dict]:
    """All recordings of a session, newest first."""
    takes = []
    for f in session_dir.glob("*/take.json"):
        try:
            t = json.loads(f.read_text(encoding="utf-8"))
            c = t["conditions"]
            if c["scenario"] in KEY_FIELDS and c["scenario"] != "ambient" and "repeat_no" not in c:
                c["repeat_no"] = c.pop("pass_no", 1)    # recordings of the first program version
            describe(c)       # rejects files with missing fields
            t["arrays"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if t.get("status") == "discarded":
            continue
        t["dir"] = f.parent
        if t["status"] == "recording":
            t["problems"] = ["not finished (program was closed)"]
        takes.append(t)
    return sorted(takes, key=lambda t: t["id"], reverse=True)


def done_map(takes: list[dict]) -> dict[tuple, set[str]]:
    """Plan item -> arrays that have a complete recording of it."""
    done: dict = {}
    for t in takes:
        key = plan_key(t["conditions"])
        if key and t["status"] == "complete":
            done.setdefault(key, set()).update(t["arrays"])
    return done


CSV_FIELDS = ["vehicle", "vehicle_b", "distance_m", "angle_deg", "separation_deg", "engine", "speed_kmh", "direction",
              "repeat_no", "laps", "moment", "vehicle_side", "angle_method", "spacing_m", "left_array", "notes"]


def write_index(session_dir: Path, takes: list[dict]):
    with open(session_dir / "recordings.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["id", "started", "status", "scenario", *CSV_FIELDS, "arrays", "duration_s", "sync", "problems"])
        for t in reversed(takes):
            c = t["conditions"]
            dur = max((a.get("duration_s", 0) for a in t["arrays"].values()), default=0)
            w.writerow([t["id"], t["started"], t["status"], SCENARIOS[c["scenario"]],
                        *(c.get(k, "") for k in CSV_FIELDS), "+".join(t["arrays"]), dur,
                        t.get("sync", {}).get("text", ""), "; ".join(t.get("problems", []))])
