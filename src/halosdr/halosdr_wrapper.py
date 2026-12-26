"""ctypes wrapper around halosdr native library (halosdr.dll / libhalosdr.so / libhalosdr.dylib)."""

from __future__ import annotations

import ctypes
import json
import math
import platform
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

ANTENNA_MAX = 0
ANTENNA_MEAN = 1
ANTENNA_A = 2
ANTENNA_B = 3

# Standard 5.8 GHz Analog FPV Band / Channel table (MHz)
FPV_CHANNELS_MHZ = {
    # Raceband (R1-R8)
    "R1": 5658, "R2": 5695, "R3": 5732, "R4": 5769,
    "R5": 5806, "R6": 5843, "R7": 5880, "R8": 5917,
    # Fatshark / ImmersionRC (F1-F8)
    "F1": 5740, "F2": 5760, "F3": 5780, "F4": 5800,
    "F5": 5820, "F6": 5840, "F7": 5860, "F8": 5880,
    # Boscam E (E1-E8)
    "E1": 5705, "E2": 5685, "E3": 5665, "E4": 5645,
    "E5": 5885, "E6": 5905, "E7": 5925, "E8": 5945,
    # Boscam A (A1-A8)
    "A1": 5865, "A2": 5845, "A3": 5825, "A4": 5805,
    "A5": 5785, "A6": 5765, "A7": 5745, "A8": 5725,
    # Boscam B (B1-B8)
    "B1": 5733, "B2": 5752, "B3": 5771, "B4": 5790,
    "B5": 5809, "B6": 5828, "B7": 5847, "B8": 5866,
    # Lowband (L1-L8)
    "L1": 5362, "L2": 5399, "L3": 5436, "L4": 5473,
    "L5": 5510, "L6": 5547, "L7": 5584, "L8": 5621,
}


def resolve_channel_mhz(token: str | int | float) -> float:
    """Resolve an FPV channel label like 'R5' or frequency like '5806' to MHz."""
    if isinstance(token, (int, float)):
        return float(token)
    key = str(token).strip().upper()
    if key in FPV_CHANNELS_MHZ:
        return float(FPV_CHANNELS_MHZ[key])
    return float(key)


def dbfs_to_rssi(dbfs: float, floor_dbfs: float = -72.0, ceiling_dbfs: float = -1.0) -> int:
    """Map logarithmic dBFS power linearly onto RotorHazard's 1..254 RSSI byte range.

    Because dBFS is already logarithmic (10*log10(P/P_fs)), free-space path loss (~6 dB per
    distance doubling) produces a clean, symmetric bell curve for RotorHazard's EnterAt/ExitAt
    apex detector without saturating when gain_db keeps peak passes around -8 dBFS (~226 RSSI).
    """
    if not math.isfinite(dbfs):
        return 1
    span = max(1.0, ceiling_dbfs - floor_dbfs)
    norm = (dbfs - floor_dbfs) / span
    val = int(round(1 + norm * 253.0))
    return max(1, min(254, val))


class HaloSdrError(RuntimeError):
    pass


class _CHaloChannelReading(ctypes.Structure):
    _fields_ = [
        ("freq_hz", ctypes.c_double),
        ("dbfs_a", ctypes.c_float),
        ("dbfs_b", ctypes.c_float),
        ("dbfs_combined", ctypes.c_float),
        ("peak_dbfs", ctypes.c_float),
        ("peak_age_ms", ctypes.c_float),
        ("nadir_dbfs", ctypes.c_float),
        ("nadir_age_ms", ctypes.c_float),
        ("clip_ratio", ctypes.c_float),
        ("sample_count", ctypes.c_uint32),
        ("last_update_age_ms", ctypes.c_float),
    ]


class _CHaloStatus(ctypes.Structure):
    _fields_ = [
        ("state", ctypes.c_int32),
        ("superspeed", ctypes.c_int32),
        ("active_windows", ctypes.c_int32),
        ("current_window", ctypes.c_int32),
        ("centre_hz", ctypes.c_double),
        ("fs_hz", ctypes.c_double),
        ("gain_db", ctypes.c_double),
        ("agc", ctypes.c_int32),
        ("igi", ctypes.c_int32),
        ("banks", ctypes.c_uint64),
        ("restarts", ctypes.c_uint64),
        ("drops", ctypes.c_uint64),
        ("suggested_gain_db", ctypes.c_float),
        ("chip", ctypes.c_char * 32),
        ("error", ctypes.c_char * 192),
    ]


@dataclass
class ChannelReading:
    freq_hz: float
    dbfs_a: float
    dbfs_b: float
    dbfs_combined: float
    peak_dbfs: float
    peak_age_ms: float
    nadir_dbfs: float
    nadir_age_ms: float
    clip_ratio: float
    sample_count: int
    last_update_age_ms: float


@dataclass
class HaloStatusInfo:
    state: int
    state_name: str
    superspeed: bool
    active_windows: int
    current_window: int
    centre_hz: float
    fs_hz: float
    gain_db: float
    agc: bool
    igi: int
    banks: int
    restarts: int
    drops: int
    suggested_gain_db: float
    chip: str
    error: str


_STATE_NAMES = {
    0: "closed",
    1: "opening",
    2: "starting",
    3: "streaming",
    4: "lost",
    5: "error",
}

_LIB_CACHE: Optional[ctypes.CDLL] = None


def _load_library() -> ctypes.CDLL:
    global _LIB_CACHE
    if _LIB_CACHE is not None:
        return _LIB_CACHE

    here = Path(__file__).resolve().parent
    sys_name = platform.system()
    if sys_name == "Windows":
        lib_name = "halosdr.dll"
    elif sys_name == "Darwin":
        lib_name = "libhalosdr.dylib"
    else:
        lib_name = "libhalosdr.so"

    lib_path = here / lib_name
    if not lib_path.exists() and getattr(sys, "_MEIPASS", None):
        cand = Path(sys._MEIPASS) / "halosdr" / lib_name
        if cand.exists():
            lib_path = cand
    if not lib_path.exists():
        raise HaloSdrError(
            f"Native HaloSDR library not found at {lib_path}. "
            f"Run `python src/halosdr/build_halosdr.py` to compile it."
        )

    lib = ctypes.CDLL(str(lib_path))

    lib.halo_list_adapters.argtypes = [ctypes.c_char_p, ctypes.c_int]
    lib.halo_list_adapters.restype = ctypes.c_int

    lib.halo_request_usb3_all.argtypes = [ctypes.c_char_p, ctypes.c_int]
    lib.halo_request_usb3_all.restype = ctypes.c_int

    lib.halo_open.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_double,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
    ]
    lib.halo_open.restype = ctypes.c_void_p

    lib.halo_close.argtypes = [ctypes.c_void_p]
    lib.halo_close.restype = None

    lib.halo_set_frequencies.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_int,
    ]
    lib.halo_set_frequencies.restype = ctypes.c_int

    lib.halo_set_gain.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_int]
    lib.halo_set_gain.restype = None

    lib.halo_set_options.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_double,
    ]
    lib.halo_set_options.restype = None

    lib.halo_read_channels.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_CHaloChannelReading),
        ctypes.c_int,
    ]
    lib.halo_read_channels.restype = ctypes.c_int

    lib.halo_get_status.argtypes = [ctypes.c_void_p, ctypes.POINTER(_CHaloStatus)]
    lib.halo_get_status.restype = ctypes.c_int

    lib.halo_get_spectrum.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_float),
        ctypes.c_int,
    ]
    lib.halo_get_spectrum.restype = ctypes.c_int

    _LIB_CACHE = lib
    return lib


def list_adapters() -> List[dict]:
    """Return a list of connected RTL88x2U Wi-Fi SDR adapters."""
    lib = _load_library()
    buf = ctypes.create_string_buffer(8192)
    rc = lib.halo_list_adapters(buf, len(buf))
    if rc < 0:
        raise HaloSdrError("libusb failed to enumerate USB adapters")
    raw = buf.value.decode("utf-8", errors="replace")
    return json.loads(raw) if raw else []


def request_usb3_all() -> Tuple[int, str]:
    """Switch any USB-2 enumerated RTL8812BU/8822BU on a USB-3 port up to SuperSpeed."""
    lib = _load_library()
    buf = ctypes.create_string_buffer(4096)
    switched = lib.halo_request_usb3_all(buf, len(buf))
    return switched, buf.value.decode("utf-8", errors="replace").strip()


class HaloSdr:
    """High-level single-card multi-channel RF energy receiver."""

    def __init__(
        self,
        bus: int = -1,
        port: str = "",
        gain_db: float = 12.0,
        agc: bool = False,
        auto_usb3: bool = True,
        antenna_mode: int = ANTENNA_MAX,
        dwell_ms: int = 18,
        max_span_mhz: float = 74.0,
    ):
        self._lib = _load_library()
        self._handle: Optional[int] = None

        if auto_usb3:
            switched, _ = request_usb3_all()
            if switched > 0:
                # Wait briefly for Windows/Linux USB re-enumeration at SuperSpeed
                time.sleep(2.0)

        err_buf = ctypes.create_string_buffer(512)
        port_bytes = port.encode("utf-8") if port else b""
        handle = self._lib.halo_open(
            int(bus),
            port_bytes,
            float(gain_db),
            1 if agc else 0,
            err_buf,
            len(err_buf),
        )
        if not handle:
            msg = err_buf.value.decode("utf-8", errors="replace") or "Failed to open Wi-Fi SDR adapter"
            raise HaloSdrError(msg)

        self._handle = handle
        self.set_options(antenna_mode=antenna_mode, dwell_ms=dwell_ms, max_span_mhz=max_span_mhz)

    def close(self) -> None:
        if self._handle:
            self._lib.halo_close(self._handle)
            self._handle = None

    def __enter__(self) -> "HaloSdr":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def set_frequencies_mhz(self, freqs_mhz: Sequence[float]) -> int:
        """Configure active pilot frequencies in MHz. Returns number of RF windows required."""
        if not self._handle:
            raise HaloSdrError("HaloSdr is closed")
        n = len(freqs_mhz)
        arr = (ctypes.c_double * max(1, n))(*[float(f) * 1e6 for f in freqs_mhz])
        rc = self._lib.halo_set_frequencies(self._handle, arr if n > 0 else None, n)
        if rc < 0:
            raise HaloSdrError("Invalid frequency list (max 16 channels)")
        return rc

    def set_gain(self, gain_db: float, agc: bool = False) -> None:
        if not self._handle:
            raise HaloSdrError("HaloSdr is closed")
        self._lib.halo_set_gain(self._handle, float(gain_db), 1 if agc else 0)

    def set_options(
        self,
        antenna_mode: int = ANTENNA_MAX,
        dwell_ms: int = 18,
        max_span_mhz: float = 74.0,
    ) -> None:
        if not self._handle:
            raise HaloSdrError("HaloSdr is closed")
        self._lib.halo_set_options(
            self._handle,
            int(antenna_mode),
            int(dwell_ms),
            float(max_span_mhz),
        )

    def read_channels(self) -> List[ChannelReading]:
        if not self._handle:
            return []
        arr = (_CHaloChannelReading * 16)()
        n = self._lib.halo_read_channels(self._handle, arr, 16)
        out: List[ChannelReading] = []
        for i in range(max(0, n)):
            c = arr[i]
            out.append(
                ChannelReading(
                    freq_hz=c.freq_hz,
                    dbfs_a=c.dbfs_a,
                    dbfs_b=c.dbfs_b,
                    dbfs_combined=c.dbfs_combined,
                    peak_dbfs=c.peak_dbfs,
                    peak_age_ms=c.peak_age_ms,
                    nadir_dbfs=c.nadir_dbfs,
                    nadir_age_ms=c.nadir_age_ms,
                    clip_ratio=c.clip_ratio,
                    sample_count=int(c.sample_count),
                    last_update_age_ms=c.last_update_age_ms,
                )
            )
        return out

    def status(self) -> HaloStatusInfo:
        if not self._handle:
            return HaloStatusInfo(
                state=0, state_name="closed", superspeed=False, active_windows=0,
                current_window=0, centre_hz=0.0, fs_hz=0.0, gain_db=0.0, agc=False,
                igi=-1, banks=0, restarts=0, drops=0, suggested_gain_db=12.0,
                chip="", error="",
            )
        st = _CHaloStatus()
        self._lib.halo_get_status(self._handle, ctypes.byref(st))
        return HaloStatusInfo(
            state=int(st.state),
            state_name=_STATE_NAMES.get(int(st.state), "?"),
            superspeed=bool(st.superspeed),
            active_windows=int(st.active_windows),
            current_window=int(st.current_window),
            centre_hz=float(st.centre_hz),
            fs_hz=float(st.fs_hz),
            gain_db=float(st.gain_db),
            agc=bool(st.agc),
            igi=int(st.igi),
            banks=int(st.banks),
            restarts=int(st.restarts),
            drops=int(st.drops),
            suggested_gain_db=float(st.suggested_gain_db),
            chip=st.chip.decode("utf-8", errors="replace"),
            error=st.error.decode("utf-8", errors="replace"),
        )

    def spectrum(self) -> Optional[Tuple[float, float, List[float]]]:
        if not self._handle:
            return None
        c_hz = ctypes.c_double(0.0)
        fs_hz = ctypes.c_double(0.0)
        bins = (ctypes.c_float * 1024)()
        n = self._lib.halo_get_spectrum(
            self._handle,
            ctypes.byref(c_hz),
            ctypes.byref(fs_hz),
            bins,
            1024,
        )
        if n <= 0:
            return None
        return float(c_hz.value), float(fs_hz.value), [float(bins[i]) for i in range(n)]


class SimulatedHaloSdr:
    """Drop-in simulated single-card Wi-Fi SDR for offline development & unit tests."""

    def __init__(self, gain_db: float = 12.0, agc: bool = False, **_kwargs):
        self._freqs_mhz: List[float] = []
        self._gain_db = float(gain_db)
        self._agc = bool(agc)
        self._t0 = time.monotonic()
        self._banks = 0

    def close(self) -> None:
        pass

    def __enter__(self) -> "SimulatedHaloSdr":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def set_frequencies_mhz(self, freqs_mhz: Sequence[float]) -> int:
        self._freqs_mhz = [float(f) for f in freqs_mhz]
        active = sorted(f for f in self._freqs_mhz if f > 0)
        if not active:
            return 0
        wins = 1
        lo = active[0]
        for f in active[1:]:
            if f - lo > 74.0:
                wins += 1
                lo = f
        return wins

    def set_gain(self, gain_db: float, agc: bool = False) -> None:
        self._gain_db = float(gain_db)
        self._agc = bool(agc)

    def set_options(self, **_kwargs) -> None:
        pass

    def read_channels(self) -> List[ChannelReading]:
        t = time.monotonic() - self._t0
        self._banks += 12
        out: List[ChannelReading] = []
        for idx, f_mhz in enumerate(self._freqs_mhz):
            if f_mhz <= 0:
                out.append(ChannelReading(0.0, -90.0, -90.0, -90.0, -90.0, 0.0, -90.0, 0.0, 0.0, 0, 9999.0))
                continue
            # Simulate a periodic gate fly-by every (11 + 2.3*idx) seconds
            period = 11.0 + 2.3 * idx
            phase = ((t + idx * 3.1) % period) - (period * 0.5)
            # Distance in meters along flight line: v ~ 14 m/s, closest approach d_min = 0.8 m
            dist_m = math.hypot(phase * 14.0, 0.8)
            # 200 mW VTX (+23 dBm), FSPL, mapped to dBFS at gain_db
            rx_dbm = 23.0 - (47.7 + 20.0 * math.log10(dist_m))
            dbfs_base = rx_dbm + (self._gain_db - 12.0) + 18.0
            noise = -56.0 + random.uniform(-1.2, 1.2)
            sig_a = min(0.0, 10.0 * math.log10(10 ** (noise / 10.0) + 10 ** (dbfs_base / 10.0)))
            sig_b = min(0.0, sig_a + random.uniform(-1.8, 1.8))
            comb = max(sig_a, sig_b)
            clip = max(0.0, (comb + 1.5) / 2.0) if comb > -1.5 else 0.0
            out.append(
                ChannelReading(
                    freq_hz=f_mhz * 1e6,
                    dbfs_a=sig_a,
                    dbfs_b=sig_b,
                    dbfs_combined=comb,
                    peak_dbfs=comb + 0.3,
                    peak_age_ms=4.0,
                    nadir_dbfs=comb - 0.3,
                    nadir_age_ms=8.0,
                    clip_ratio=min(1.0, clip),
                    sample_count=10,
                    last_update_age_ms=2.0,
                )
            )
        return out

    def status(self) -> HaloStatusInfo:
        return HaloStatusInfo(
            state=3,
            state_name="streaming",
            superspeed=True,
            active_windows=max(1, len([f for f in self._freqs_mhz if f > 0])),
            current_window=0,
            centre_hz=(self._freqs_mhz[0] * 1e6) if self._freqs_mhz else 5805e6,
            fs_hz=20e6,
            gain_db=self._gain_db,
            agc=self._agc,
            igi=max(0x1C, min(0x65, int(round(0x50 - self._gain_db / 0.95)))),
            banks=self._banks,
            restarts=0,
            drops=0,
            suggested_gain_db=self._gain_db,
            chip="SIM-RTL8822BU",
            error="",
        )
