"""Pluggable signal metrics.

A Metric turns a stream of on-device reads into a scalar "level" where a higher
value means more RF energy on the tuned channel. The lap detector only sees
that scalar, so swapping metrics never touches the detector.

STATUS (2026-12-25):
  - iqest      : USE THIS. `phy_rxiqest` measures received power on the held
                 channel in the factory firmware, whether or not it is Wi-Fi.
                 About 470 reads/s. Quiet floor -97 dBm; home access point
                 beacons read about -65 dBm and line up with the 102.4 ms
                 beacon period. NOT yet tested against an analog VTX, and how
                 high it reads before it saturates is unknown.
  - rssi_ant   : clean per-antenna dBm, but "Not supported" on this WLTEST fw.
  - cca        : `cca_get_stats` (plain, NOT _ext) accepts chanspec+num_secs and
                 returns cca_congest_t counters -- BUT they are FROZEN in WLTEST
                 mode (the background channel sampler only runs in normal STA
                 mode). So cca tracks nothing while we hold a fixed test channel.
  - raw IQ     : works, see race.py. It is not a Metric because it gives a level
                 for several channels at once.
  - chanspec   : debug only, a constant, proves the Python<->phone stream path.

"""
from __future__ import annotations
import struct
from dataclasses import dataclass, field
from typing import Optional

from . import chanspec as cs, phone


@dataclass
class Metric:
    name: str
    description: str
    verified: bool = False
    higher_is_signal: bool = True
    units: str = ""

    def poll_args(self, chanspec: int) -> list[str]:
        """wlx sub-command + fixed args (count/delay appended by phone.stream)."""
        raise NotImplementedError

    def prepare(self) -> None:
        """One-off chip setup after tuning, before reading."""

    def parse(self, hexfield: str) -> Optional[float]:
        """Hex payload (one sample) -> scalar level, or None to skip."""
        raise NotImplementedError


class RxIqEst(Metric):
    """Received power (dBm) from the PHY's own estimator, `phy_rxiqest`.

    Request is one u32: log2(samples) << 8 | antenna mask. The reply holds one
    signed dBm byte per antenna; the level is the larger of the two.
    """
    def __init__(self, log2_samples: int = 10):
        super().__init__("iqest", "received power (phy_rxiqest)",
                         verified=True, units="dBm")
        self.request = (log2_samples << 8) | 3

    def prepare(self) -> None:
        # Reads are refused until the estimator has been set once per firmware load.
        phone.setint("phy_rxiqest", self.request)
        # One-core listen leaves antenna 1 asleep, reading -118.
        phone.setint("ocl_enable", 0)

    def poll_args(self, chanspec: int) -> list[str]:
        return ["pollio", "phy_rxiqest", struct.pack("<I", self.request).hex(), "4"]

    def parse(self, hexfield: str) -> Optional[float]:
        try:
            b = bytes.fromhex(hexfield)
        except ValueError:
            return None
        if len(b) < 2:
            return None
        return float(max(struct.unpack_from("2b", b)))


class ChanspecDebug(Metric):
    def __init__(self):
        super().__init__("chanspec", "debug: constant chanspec (plumbing test)",
                         verified=True, units="raw")

    def poll_args(self, chanspec: int) -> list[str]:
        return ["pollhex", "chanspec", "4"]

    def parse(self, hexfield: str) -> Optional[float]:
        b = bytes.fromhex(hexfield)
        return float(b[0] | (b[1] << 8))


class RssiAnt(Metric):
    """Per-antenna RSSI (dBm). Works on STA/other firmware; not on WLTEST here."""
    def __init__(self):
        super().__init__("rssi_ant", "per-antenna RSSI (dBm)",
                         verified=False, units="dBm")

    def poll_args(self, chanspec: int) -> list[str]:
        return ["pollhex", "phy_rssi_ant", "16"]

    def parse(self, hexfield: str) -> Optional[float]:
        b = bytes.fromhex(hexfield)
        if len(b) < 10:
            return None
        a0 = struct.unpack_from("b", b, 8)[0]
        a1 = struct.unpack_from("b", b, 9)[0]
        vals = [v for v in (a0, a1) if v != 0]
        return float(max(vals)) if vals else None


class CcaInterference(Metric):
    """Non-Wi-Fi energy fraction from `cca_get_stats` (plain, not _ext).

    Observed layout (confirmed by probing): req echo chanspec+num_secs at +0,
    then cca_congest_t {duration, congest_ibss, congest_obss, interference,
    timestamp} as u32 LE from +4.

    WARNING: these counters are FROZEN in WLTEST mode -- the firmware only
    accumulates them in normal STA operation. So this metric is dead while we
    hold a fixed factory test channel; kept for reference / possible STA-mode
    approach.
    """
    OUTLEN = 40

    def __init__(self, num_secs: int = 1):
        super().__init__("cca", "non-Wi-Fi energy fraction (cca_get_stats)",
                         verified=False, units="frac")
        self.num_secs = num_secs

    def poll_args(self, chanspec: int) -> list[str]:
        inhex = cs.chanspec_le_hex(chanspec) + struct.pack("<H", self.num_secs).hex()
        return ["pollio", "cca_get_stats", inhex, str(self.OUTLEN)]

    def parse(self, hexfield: str) -> Optional[float]:
        b = bytes.fromhex(hexfield)
        if len(b) < 24:
            return None
        duration = struct.unpack_from("<I", b, 4)[0]
        interference = struct.unpack_from("<I", b, 16)[0]
        if duration == 0:
            return None
        return interference / duration


def _registry() -> dict[str, Metric]:
    return {m.name: m for m in (RxIqEst(), ChanspecDebug(), RssiAnt(),
                                CcaInterference())}


def get(name: str) -> Metric:
    reg = _registry()
    if name not in reg:
        raise KeyError(f"unknown metric {name!r}; have {sorted(reg)}")
    return reg[name]


def names() -> list[str]:
    return sorted(_registry())
