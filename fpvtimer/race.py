"""Time several race channels at once from raw IQ captures.

The phone moves its receive tuner in 80 MHz wide steps, grabs a few microseconds
of raw samples at each and measures the power around every race frequency (`wlx
bands`). Three steps cover all of Raceband 1-8. The frequency says which racer it
is; each channel has its own lap detector.

The firmware refuses Wi-Fi channels above 5825 MHz, so the chip stays on one 80 MHz
channel and `wlx` moves the synthesizer itself, using the firmware's own registers
and calibration steps. Receive only.

Two factory-firmware settings make this work (both reset on a firmware reload):
  - ocl_enable 0 : one-core listen puts the sample path to sleep, and captures
    then hold one frozen value.
  - receive gain : full gain clips at about -50 dBm, far too low for a video
    transmitter at the gate, so gain is held down through the override registers.
"""
from __future__ import annotations
import subprocess
from dataclasses import dataclass
from typing import Iterator, Optional

from . import detect, phone

BASE = 0xE09B            # the 80 MHz channel the chip is set to (5775 MHz)
PARK = 0xD0A1            # tuning here makes the firmware set its tuner up again
MIN_CENTRE, MAX_CENTRE = 5530, 5935    # tuner range checked on this phone
MAX_OFFSET = 37          # MHz from the centre; Raceband 1-3 just fit in one step
DC_GUARD = 10            # keep the tuner's own leakage off the race channels
CAPTURE_US = 4
HALF_WIDTH = 8           # MHz either side of the race frequency

# Receiver stages (lna1, lna2, mixer) and the dB to add to get rough dBm. From one
# reference: the home access point, -65 dBm on the chip's own power meter.
GAINS = {"low": ((2, 3, 3), -16.0), "mid": ((5, 6, 6), -30.5), "high": (None, -51.0)}
_REGS = (0x722, 0x730, 0x731, 0x734)
ALL_REGS = tuple(r + core for core in (0, 0x200) for r in _REGS)

# Loss towards the edge of the 80 MHz filter, from the shape of the noise floor.
_EDGE = ((0, 0.0), (25, 0.5), (31, 2.3), (32, 3.3), (42, 8.1), (43, 8.5))

SHADOW_DB = 20.0         # ignore a channel this far below the loudest one
FLOOR_DBM = -120.0


def edge_loss(offset_mhz: float) -> float:
    x = abs(offset_mhz)
    for (a, la), (b, lb) in zip(_EDGE, _EDGE[1:]):
        if x <= b:
            return la + (lb - la) * (x - a) / (b - a)
    return _EDGE[-1][1]


def plan(freqs: list[int]) -> dict[int, list[int]]:
    """Fewest tuner positions that cover the frequencies. {centre MHz: [MHz, ...]}"""
    for f in freqs:
        if not MIN_CENTRE - MAX_OFFSET <= f <= MAX_CENTRE + MAX_OFFSET:
            raise ValueError(f"{f} MHz is out of reach of this phone")
    groups: list[list[int]] = []
    for f in sorted(set(freqs)):
        if groups and f - groups[-1][0] <= 2 * MAX_OFFSET:
            groups[-1].append(f)
        else:
            groups.append([f])
    out = {}
    for g in groups:
        centres = range(max(MIN_CENTRE, g[-1] - MAX_OFFSET), min(MAX_CENTRE, g[0] + MAX_OFFSET) + 1)
        out[min(centres, key=lambda c: (any(abs(f - c) < DC_GUARD for f in g),
                                        max(abs(f - c) for f in g)))] = g
    return out


def _phyrd(*regs: int) -> dict[int, int]:
    rows = [l.split() for l in phone.sh(f"{phone.WLX} phyrd " + " ".join(map(hex, regs))).splitlines()]
    got = {int(r[0], 16): int(r[1], 16) for r in rows if len(r) == 3 and r[1] != "err"}
    if len(got) != len(regs):
        raise phone.PhoneError("could not read the gain registers")
    return got


def _phywr(vals: dict[int, int]) -> None:
    phone.sh("; ".join(f"{phone.WLX} phywr {r:#x} {v:#x}" for r, v in vals.items()))
    if _phyrd(*vals) != vals:
        raise phone.PhoneError("the chip did not take the gain setting")


def set_gain(name: str) -> dict[int, int]:
    """Hold the receive gain; returns the previous registers for _phywr()."""
    old = _phyrd(*ALL_REGS)
    stages = GAINS[name][0]
    if stages:
        lna1, lna2, mix = stages
        new = {}
        for core in (0, 0x200):
            new[0x730 + core] = lna1 | lna2 << 3 | mix << 6
            new[0x734 + core] = 0
            new[0x722 + core] = old[0x722 + core] | 0xE    # override on, last
        _phywr(new)
    return old


@dataclass
class Reading:
    t_us: int
    dbm: dict[int, float]    # MHz -> rough dBm
    peak: int                # largest raw sample, clips at 4095
    stale: bool


def parse(line: str, hops: dict[int, list[int]], offset: float) -> Optional[Reading]:
    p = line.split()
    if len(p) < 5 or p[-1] not in ("ok", "STALE"):
        return None
    spec, _, at = p[1].partition("@")
    if int(spec, 16) != BASE:
        return None
    centre = int(at)
    fs = hops.get(centre)
    if fs is None or len(p) != len(fs) + 4:
        return None
    return Reading(int(p[0]),
                   {f: float(v) + offset + edge_loss(f - centre) for f, v in zip(fs, p[2:-2])},
                   int(p[-2]), p[-1] == "STALE")


def stream(hops: dict[int, list[int]], gain: str, secs: float) -> Iterator[Reading]:
    """Yield one Reading per capture. Expects factory firmware, tuned and up."""
    phone.setint("ocl_enable", 0)
    if phone.getint("ocl_enable") != 0:
        raise phone.PhoneError("could not switch off one-core listen; captures would be frozen")
    old = set_gain(gain)
    specs = [f"{BASE:#x}:{c}:160:" + ",".join(map(str, fs)) for c, fs in hops.items()]
    cmd = [phone.ADB, "-s", phone.DEVICE, "exec-out", "su", "-c",
           f"{phone.WLX} bands {CAPTURE_US} {secs} {HALF_WIDTH} 1 {' '.join(specs)}"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, bufsize=1)
    n = lost = 0
    try:
        for line in proc.stdout:
            r = parse(line, hops, GAINS[gain][1])
            if r:
                n += 1
                yield r
            elif "err tune" in line:
                raise phone.PhoneError(line.strip())
            elif "err lo" in line:       # that step did not lock and gave no reading
                lost += 1
                if lost > 20 + n // 10:
                    raise phone.PhoneError("the tuner keeps failing to lock: " + line.strip())
        if n == 0:
            raise phone.PhoneError("no captures came back")
    finally:
        proc.terminate()
        proc.stdout.close()
        proc.wait()
        try:                  # only ever matches our own scanner
            phone.sh(f"pkill -f '^{phone.WLX} bands '; true")
            _phywr(old)
            phone.tune(PARK)
        except Exception as e:
            print("WARNING: could not put the receiver back:", e)


class Race:
    """Readings in, (MHz, Lap) out."""
    def __init__(self, hops: dict[int, list[int]], enter: float, exit_: float,
                 min_lap_s: float, smooth: int = 3,
                 shadow_db: float = SHADOW_DB):
        self.shadow = shadow_db
        self.freqs = [f for fs in hops.values() for f in fs]
        self.det = {f: detect.LapDetector(enter, exit_, min_lap_s) for f in self.freqs}
        self.med = {f: detect.Median(smooth) for f in self.freqs}
        self.last = {f: FLOOR_DBM for f in self.freqs}
        self.n = self.stale = self.clipped = 0

    def push(self, r: Reading) -> list[tuple[int, detect.Lap]]:
        self.n += 1
        if r.stale:
            self.stale += 1
            return []
        self.clipped += r.peak >= 4000
        self.last.update(r.dbm)
        loudest = max(self.last.values())
        out = []
        for f, v in r.dbm.items():
            # A very loud transmitter spills a little into other channels.
            s = self.med[f].push(r.t_us, v if v > loudest - self.shadow else FLOOR_DBM)
            lap = self.det[f].push(*s) if s else None
            if lap:
                out.append((f, lap))
        return out