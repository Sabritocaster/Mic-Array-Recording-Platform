"""Playback of one channel (or the mix) of a recording."""

from __future__ import annotations

from math import gcd

import numpy as np
from scipy.signal import resample_poly

from .sources import pa_lock, playback_active

OUT_FS = 48000


class Player:
    def __init__(self):
        self.stream = None
        self.data = np.zeros(0, np.float32)
        self.pos = 0
        self.error = ""

    def load(self, x: np.ndarray, fs: int):
        """Prepare int16 mono audio. Levels are raised for listening; files stay unchanged."""
        self.stop()
        g = gcd(OUT_FS, fs)
        y = resample_poly(x.astype(np.float64), OUT_FS // g, fs // g) if len(x) else np.zeros(0)
        # The 99.9 % level instead of the peak: a loud clap must not make the rest inaudible.
        ref = float(np.quantile(np.abs(y), 0.999)) if len(y) else 1.0
        self.data = np.clip(0.7 * y / max(ref, 1.0), -1, 1).astype(np.float32)
        self.pos = 0

    @property
    def playing(self) -> bool:
        return self.stream is not None and self.stream.active

    @property
    def fraction(self) -> float:
        return self.pos / len(self.data) if len(self.data) else 0.0

    def seek(self, f: float):
        self.pos = int(f * len(self.data))

    @staticmethod
    def _output_device(sd):
        """Default output, unless that is the ReSpeaker (it also has a headphone jack)."""
        devs = sd.query_devices()
        out = sd.default.device[1]
        if out >= 0 and "respeaker" not in devs[out]["name"].lower():
            return out
        rest = [i for i, d in enumerate(devs) if d["max_output_channels"] > 0 and "respeaker" not in d["name"].lower()]
        speakers = [i for i in rest if "speaker" in devs[i]["name"].lower()]
        if not rest:
            raise RuntimeError("No audio output found.")
        return (speakers or rest)[0]

    def play(self) -> bool:
        import sounddevice as sd
        self.stop()
        if self.pos >= len(self.data):
            self.pos = 0

        def callback(out, frames, t, status):
            part = self.data[self.pos:self.pos + frames]
            out[:len(part), 0] = part
            out[len(part):, 0] = 0
            self.pos += len(part)
            if len(part) < frames:
                raise sd.CallbackStop

        try:
            with pa_lock:
                self.stream = sd.OutputStream(samplerate=OUT_FS, channels=1, dtype="float32",
                                              device=self._output_device(sd), callback=callback)
                self.stream.start()
                playback_active.set()
        except Exception as e:
            self.stream, self.error = None, str(e)
            return False
        return True

    def stop(self):
        s, self.stream = self.stream, None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
        playback_active.clear()
