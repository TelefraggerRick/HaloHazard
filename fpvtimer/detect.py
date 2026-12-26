"""RotorHazard-style lap detection on a scalar signal level.

Model (same idea as RotorHazard's enter/exit RSSI gating):
  - A pass begins when level rises to >= enter_level.
  - While inside, track the peak level and its time.
  - A pass ends when level falls to <= exit_level.
  - The lap is timed at the PEAK (closest approach to the antenna/gate). If the
    peak is a flat top (1 dB steps, or the reading saturates) the middle of the
    time spent at that level is used.
  - A new pass is ignored until min_lap_s after the last accepted lap, to
    reject multi-trigger chatter from one gate crossing.

enter_level > exit_level gives hysteresis. Levels are whatever the chosen
Metric emits (dBm, fraction, ...); only ordering matters, with higher = more
signal (Metric.higher_is_signal).
"""
from __future__ import annotations
from collections import deque
from dataclasses import dataclass, field
from typing import Optional


class Median:
    """Running median: drops Wi-Fi bursts, which last a reading or two, and keeps
    a drone pass, which lasts dozens. 15 readings is about 32 ms at 470/s."""
    def __init__(self, window: int = 15):
        if window < 1 or window % 2 == 0:
            raise ValueError("window must be odd")
        self._buf: deque = deque(maxlen=window)

    def push(self, t_us: int, level: float) -> Optional[tuple[int, float]]:
        self._buf.append((t_us, level))
        n = len(self._buf)
        if n < self._buf.maxlen:
            return None
        return self._buf[n // 2][0], sorted(v for _, v in self._buf)[n // 2]


@dataclass
class Lap:
    number: int
    t_peak_us: int
    peak_level: float
    lap_time_s: Optional[float]  # None for the first detected pass


@dataclass
class LapDetector:
    enter_level: float
    exit_level: float
    min_lap_s: float = 3.0
    _inside: bool = field(default=False, init=False)
    _peak: float = field(default=0.0, init=False)
    _peak_t: int = field(default=0, init=False)      # first time at the peak
    _peak_end: int = field(default=0, init=False)    # last time at the peak
    _last_lap_t: Optional[int] = field(default=None, init=False)
    _count: int = field(default=0, init=False)

    def push(self, t_us: int, level: float) -> Optional[Lap]:
        if not self._inside:
            if level >= self.enter_level:
                if (self._last_lap_t is not None and
                        (t_us - self._last_lap_t) < self.min_lap_s * 1e6):
                    return None  # still inside the lock-out window
                self._inside = True
                self._peak = level
                self._peak_t = self._peak_end = t_us
            return None
        # inside a pass
        if level > self._peak:
            self._peak = level
            self._peak_t = self._peak_end = t_us
        elif level == self._peak:
            self._peak_end = t_us
        if level <= self.exit_level:
            self._inside = False
            self._count += 1
            t = (self._peak_t + self._peak_end) // 2
            lt = (None if self._last_lap_t is None
                  else (t - self._last_lap_t) / 1e6)
            lap = Lap(self._count, t, self._peak, lt)
            self._last_lap_t = t
            return lap
        return None


@dataclass
class Stats:
    n: int
    mean: float
    std: float
    lo: float
    hi: float


def summarize(levels: list[float]) -> Stats:
    n = len(levels)
    if n == 0:
        return Stats(0, 0, 0, 0, 0)
    mean = sum(levels) / n
    var = sum((x - mean) ** 2 for x in levels) / n
    return Stats(n, mean, var ** 0.5, min(levels), max(levels))


def thresholds_from_signal(noise_dbm: float, signal_dbm: float,
                           enter_drop: float = 12.0, exit_drop: float = 18.0,
                           margin: float = 6.0) -> Optional[tuple[float, float]]:
    """Enter/exit in dBm, set down from the level seen at the gate.

    In open air power falls 6 dB per doubling of distance, so these are roughly
    4x and 8x the calibration distance. They are not placed by a fraction of the
    way to the noise floor: a drone on a normal track never fades that far, so
    the pass would never end. None if the signal is too close to the noise.
    """
    enter, exit_ = signal_dbm - enter_drop, signal_dbm - exit_drop
    return (enter, exit_) if exit_ >= noise_dbm + margin else None


def suggest_thresholds(noise: Stats, signal: Optional[Stats] = None,
                       k_sigma: float = 6.0,
                       hysteresis_frac: float = 0.3,
                       min_bump: float = 0.0) -> tuple[float, float]:
    """Pick enter/exit from a noise baseline (and optional signal sample).

    No signal: enter = noise.mean + k_sigma*noise.std (fallback to a small bump
    if std is ~0), exit halfway back toward noise.
    With signal: put enter/exit between noise and signal means.
    """
    if signal is not None and signal.mean > noise.mean:
        span = signal.mean - noise.mean
        enter = noise.mean + 0.6 * span
        exit_ = noise.mean + 0.3 * span
        return enter, exit_
    bump = k_sigma * noise.std if noise.std > 1e-9 else max(abs(noise.mean) * 0.05, 1.0)
    bump = max(bump, min_bump)
    enter = noise.mean + bump
    exit_ = noise.mean + (1 - hysteresis_frac) * bump
    return enter, exit_
