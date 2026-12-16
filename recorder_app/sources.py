"""Microphone array inputs: DIY array (USB serial), ReSpeaker (USB audio), simulator.

Every source runs in its own thread, reconnects by itself, keeps the last seconds of
audio for the live view and hands every block to the attached ArrayWriter.
"""

from __future__ import annotations

import queue
import threading
import time
from collections import deque
from math import gcd

import numpy as np
from scipy.signal import firwin, upfirdn
from serial.tools import list_ports

from .doa import ArrayModel, SrpPhat, bandpass, circular_median
from .receiver import USB_IDS, Receiver

RING_S = 3.0
OFF, CONNECTING, LIVE, ERROR = "off", "connecting", "live", "error"


class Source:
    """Base class. `_session()` connects, streams until the device is lost, and returns."""

    def __init__(self, key: str, cfg: dict, settings: dict):
        self.key = key
        self.cfg = cfg["arrays"][key]
        self.proc = cfg["processing"]
        self.settings = settings            # user settings of this array (persisted)
        self.name = self.cfg["name"]
        self.model = ArrayModel.from_config(
            {"array": self.cfg["array"], "calibration": self.cfg.get("calibration"), "processing": self.proc})
        if not self.cfg.get("calibration"):
            self.model.channel_delay = np.zeros(4)
        self.lock = threading.Lock()
        self.state, self.message = OFF, ""
        self.info: dict = {}                # stored in the metadata of every recording
        self.fs = 0
        self.ring = None
        self.total = 0
        self.gap_until = 0
        self.last_block = 0.0
        self.writer = None
        self.live: dict | None = None       # latest result of DoaWorker
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- control (GUI thread)
    def start(self):
        if self._thread and self._thread.is_alive() and not self._stop.is_set():
            return
        self._join()
        self._stop.clear()
        self.state, self.message = CONNECTING, "Connecting…"
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._join()
        self.state, self.message, self.live = OFF, "", None

    def _join(self):
        if self._thread:
            self._thread.join(timeout=4)

    @property
    def is_live(self) -> bool:
        return self.state == LIVE

    @property
    def offset(self) -> float:
        return float(self.settings.get("axis_offset_deg", 0.0))

    @property
    def min_dbfs(self) -> float:
        return float(self.settings.get("min_dbfs", self.cfg["min_dbfs"]))

    def attach(self, writer):
        with self.lock:
            self.writer = writer

    def detach(self):
        with self.lock:
            self.writer = None

    # ---- worker thread
    def _run(self):
        while not self._stop.is_set():
            try:
                self._session()
            except Exception as e:
                self._fail(str(e) or type(e).__name__)
            self.live = None
            self._stop.wait(1.5)

    def _fail(self, text: str):
        self.state, self.message = ERROR, text

    def _session(self):
        raise NotImplementedError

    def _begin_stream(self, fs: int):
        with self.lock:
            if self.writer is not None and self.writer.fs != fs:
                self.writer = None
            self.fs, self.total, self.gap_until = fs, 0, 0
            self.ring = np.zeros((int(RING_S * fs), 4), np.int16)

    def _block(self, data: np.ndarray, lost: int = 0, restarted: bool = False, dev_us: int | None = None):
        """New audio: int16 (frames, 4). `lost` = frames missing right before it."""
        now = time.monotonic()
        with self.lock:
            if self.writer is not None:
                self.writer.write(data, lost, restarted, now - len(data) / self.fs, dev_us)
            if lost:
                self._push(np.zeros((min(lost, len(self.ring)), 4), np.int16))
                self.gap_until = self.total
            self._push(data)
        self.last_block = now
        if self.state != LIVE:
            self.state, self.message = LIVE, ""

    def _push(self, x: np.ndarray):
        n, size = len(x), len(self.ring)
        i = self.total % size
        k = min(n, size - i)
        self.ring[i:i + k] = x[:k]
        self.ring[:n - k] = x[k:]
        self.total += n

    def latest(self, n: int):
        with self.lock:
            if self.ring is None or self.total < n:
                return None, None, False
            idx = np.arange(self.total - n, self.total) % len(self.ring)
            return self.total, self.ring[idx], self.total - n < self.gap_until


class DiySource(Source):
    def _find_port(self) -> str:
        port = self.cfg["port"]
        if port != "auto":
            return port
        found = [p.device for p in list_ports.comports() if (p.vid, p.pid) in USB_IDS]
        if not found:
            raise RuntimeError("Not found. Connect the ESP32 with a USB data cable.")
        if len(found) > 1:
            raise RuntimeError(f"Several CP2102 boards found ({', '.join(found)}). Leave only one connected, "
                               "or set the port in config.yaml.")
        return found[0]

    def _session(self):
        port = self._find_port()
        try:
            rx = Receiver(port, self.cfg["baudrate"])
        except SystemExit:          # receiver.py is written for the command line
            raise RuntimeError(f"Cannot open {port}. Close other programs that use it (viz.py, serial monitor).")
        try:
            self._stream(rx, port)
        finally:
            try:
                rx.ser.close()
            except Exception:
                pass

    def _stream(self, rx: Receiver, port: str):
        restarts = 0
        settle = None
        for p in rx.packets():
            if self._stop.is_set():
                return
            if p is None:
                self._fail("Connected, but no audio arrives. Press EN on the ESP32 or reconnect the cable.")
                continue
            if p.data.shape[1] != 4:
                raise RuntimeError(f"Unexpected stream with {p.data.shape[1]} channels.")
            if settle is None:
                hpf = rx.apply_hpf_option("on")
                self.info = {"port": port, "highpass_20hz": hpf}
                self._begin_stream(p.sample_rate)
                settle = time.monotonic() + 0.5
            if p.sample_rate != self.fs:
                raise RuntimeError("The sample rate changed. Reconnecting.")
            restarted, restarts = rx.restarts != restarts, rx.restarts
            if time.monotonic() < settle:
                continue
            self._block(p.data, p.lost_before * len(p.data), restarted, p.t_us)
        raise RuntimeError("Connection lost. Check the USB cable.")


# PortAudio only sees devices that were connected when it was initialized.
# Initializing it again closes every open stream, so this waits while something is played.
pa_lock = threading.Lock()
playback_active = threading.Event()


def input_devices(rescan: bool = False) -> list[tuple[int, str, int]]:
    """(index, name, input channels) of all audio inputs."""
    import sounddevice as sd
    with pa_lock:
        if rescan and not playback_active.is_set():
            sd._terminate()
            sd._initialize()
        return [(i, d["name"], d["max_input_channels"]) for i, d in enumerate(sd.query_devices())
                if d["max_input_channels"] > 0]


class Resampler:
    """Sample rate conversion of a continuous stream, block by block.

    All channels pass the same linear-phase filter, so the time differences between the
    microphones (and therefore the direction) are unchanged. Adds a fixed delay of about 2 ms.
    Block lengths must be a multiple of `down`.
    """

    def __init__(self, fs_in: int, fs_out: int, channels: int):
        g = gcd(fs_in, fs_out)
        self.up, self.down = fs_out // g, fs_in // g
        half = 20 * max(self.up, self.down)
        # Pass band up to 4.5 kHz at 10 kHz output, stop band from 5 kHz (no aliasing).
        self.h = firwin(2 * half + 1, 0.95 / max(self.up, self.down), window=("kaiser", 6.0)) * self.up
        need = -(-len(self.h) // self.up)
        self.keep = -(-need // self.down) * self.down
        self.past = np.zeros((self.keep, channels))

    def __call__(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate([self.past, x])
        self.past = buf[-self.keep:]
        a, b = self.keep * self.up // self.down, len(buf) * self.up // self.down
        y = upfirdn(self.h, buf, self.up, self.down, axis=0)[a:b]
        return np.clip(np.round(y), -32768, 32767).astype(np.int16)


class ReSpeakerSource(Source):
    raw_levels: np.ndarray | None = None    # dBFS of every USB channel, for the channel dialog

    @property
    def channels(self) -> list[int]:
        return list(self.settings.get("channels", self.cfg["channels"]))

    def _find_device(self) -> tuple[int, str, int]:
        wanted = self.settings.get("device")
        for dev in input_devices(rescan=True):
            if dev[1] == wanted if wanted else self.cfg["device_match"].lower() in dev[1].lower():
                return dev
        raise RuntimeError(f"Not found: {wanted}. Connect it or choose another device in Settings." if wanted else
                           "Not found. Connect the ReSpeaker by USB, or choose the device in Settings.")

    def _session(self):
        import sounddevice as sd
        index, name, n_ch = self._find_device()
        chans = self.channels
        if max(chans) >= n_ch:
            raise RuntimeError(
                f"“{name}” has only {n_ch} input channel(s), so the raw microphones are not available. "
                "The ReSpeaker needs the 6-channel firmware.")
        fs = int(self.cfg["sample_rate"])
        self.info = {"device": name, "usb_channels": n_ch, "usb_channel_of_mic": chans,
                     "device_sample_rate": fs}
        out_fs = int(self.cfg.get("record_rate", fs))
        convert = Resampler(fs, out_fs, 4) if out_fs != fs else None
        q: queue.Queue = queue.Queue()

        def callback(indata, frames, t, status):
            q.put((indata.copy(), bool(status.input_overflow)))

        self._begin_stream(out_fs)
        with sd.InputStream(device=index, channels=n_ch, samplerate=fs, dtype="int16",
                            blocksize=fs // 20, latency="high", callback=callback):
            while not self._stop.is_set():
                try:
                    x, overflow = q.get(timeout=1.5)
                except queue.Empty:
                    raise RuntimeError("Connection lost. Check the USB cable.")
                y = x.astype(np.float32)
                self.raw_levels = 20 * np.log10(np.maximum(y.std(axis=0), 1e-3) / 32768)
                # Length of an overflow is unknown: mark it, so the recording can be checked.
                if overflow and self.writer is not None:
                    self.writer.overflows += 1
                mics = x[:, chans]
                self._block(convert(mics) if convert else mics)
        self.raw_levels = None


class SimSource(Source):
    """A noise source moving slowly around the array. For trying the program without hardware."""

    def _session(self):
        fs = int(self.cfg.get("record_rate", 10000))
        n = fs // 50
        rng = np.random.default_rng(1)
        self.info = {"simulated": True}
        self._begin_stream(fs)
        pos, c = self.model.positions, self.model.c
        extra = self.model.channel_delay / self.model.delay_fs * fs
        src, base, i0 = rng.standard_normal(4 * fs), 0, 100
        t0 = time.monotonic()
        while not self._stop.is_set():
            k = i0 + np.arange(n)
            if k[-1] + 100 > base + len(src):
                src = np.concatenate([src[-2 * fs:], rng.standard_normal(2 * fs)])
                base += 2 * fs
            az = np.radians(40 + 8 * k / fs)
            u = np.stack([np.sin(az), np.cos(az), 0 * az], axis=1)
            at = k[:, None] + (u @ pos.T) / c * fs - extra - base
            j = np.floor(at).astype(int)
            x = src[j] + (at - j) * (src[j + 1] - src[j])
            self._block(np.clip(1500 * x + 20 * rng.standard_normal(x.shape), -32768, 32767).astype(np.int16))
            i0 += n
            time.sleep(max(0.0, t0 + (i0 - 100) / fs - time.monotonic()))


class DoaWorker(threading.Thread):
    """Computes direction and levels of all live sources; results go to source.live."""

    def __init__(self, sources: list[Source]):
        super().__init__(daemon=True)
        self.sources = sources
        self.running = True

    def run(self):
        srp: dict = {}
        last = {s.key: 0 for s in self.sources}
        recent = {s.key: deque(maxlen=s.proc["smooth"]) for s in self.sources}
        while self.running:
            for s in self.sources:
                if not s.is_live:
                    recent[s.key].clear()
                    last[s.key] = 0
                    continue
                try:
                    self._process(s, srp, last, recent[s.key])
                except Exception as e:      # never let the live view stop because of one bad window
                    print(f"DOA {s.key}: {e!r}")
            time.sleep(0.03)

    def _process(self, s: Source, srp: dict, last: dict, recent: deque):
        fs = s.fs
        win, hop = int(s.proc["window_s"] * fs), int(s.proc["hop_s"] * fs)
        if 0 <= s.total - last[s.key] < hop:
            return
        end, x, gap = s.latest(win)
        if end is None:
            return
        last[s.key] = end
        tail = x[-hop:].astype(np.float64)
        levels = 20 * np.log10(np.maximum(tail.std(axis=0), 1e-3) / 32768)
        out = {"t": time.monotonic(), "levels": levels, "dead": ~x.any(axis=0),
               "clip": (np.abs(x.astype(np.int32)) >= 32767).any(axis=0),
               "map": None, "az": None, "az2": None, "valid": False}
        if not gap and not out["dead"].any():
            if (s.key, fs) not in srp:
                srp[s.key, fs] = SrpPhat(s.model, fs, 2 * win, s.proc["azimuth_step_deg"])
            est = srp[s.key, fs]
            xb = bandpass(x.astype(np.float64), fs, s.model.band)
            p = est.azimuth_map(xb)
            level = 20 * np.log10(max(np.sqrt(np.mean(xb ** 2)), 1e-3) / 32768)
            az = float(est.az[int(np.argmax(p))])
            out["valid"] = bool(level >= s.min_dbfs)
            if out["valid"]:
                recent.append(az)
                az = circular_median(np.array(recent))
            out.update(map=p, grid=est.az, level=level, az=(az + s.offset) % 360)
            second = second_peak(est.az, p)
            if second is not None:
                out["az2"] = (second + s.offset) % 360
        s.live = out


def second_peak(grid: np.ndarray, p: np.ndarray, min_sep: float = 30.0) -> float | None:
    """Second-highest local maximum at least min_sep degrees away from the highest one."""
    k = int(np.argmax(p))
    local = (p >= np.roll(p, 1)) & (p > np.roll(p, -1))
    far = np.abs((grid - grid[k] + 180) % 360 - 180) >= min_sep
    cand = np.flatnonzero(local & far & (p > np.median(p)))
    return float(grid[cand[np.argmax(p[cand])]]) if len(cand) else None
