'''HaloHazard single-card Wi-Fi SDR hardware interface layer.'''

import logging
import os
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic

import gevent

from BaseHardwareInterface import BaseHardwareInterface, MarshalType, PeakNadirHistory
from Node import Node
from RHInterface import (
    FW_BUILDDATE_PREFIXSTR,
    FW_BUILDTIME_PREFIXSTR,
    FW_PROCTYPE_PREFIXSTR,
    FW_TEXT_BLOCK_SIZE,
    FW_VERSION_PREFIXSTR,
)

# Ensure src/halosdr is importable regardless of working directory
_SRC_DIR = Path(__file__).resolve().parents[1]
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from halosdr import (  # noqa: E402
    ANTENNA_A,
    ANTENNA_B,
    ANTENNA_MAX,
    ANTENNA_MEAN,
    HaloSdr,
    HaloSdrError,
    SimulatedHaloSdr,
    dbfs_to_rssi,
    list_adapters,
)

logger = logging.getLogger(__name__)

DEFAULT_RACEBAND_FREQS = [5658, 5695, 5732, 5769, 5806, 5843, 5880, 5917]
DEFAULT_WIFI_NODES = 4
DEFAULT_UPDATE_SLEEP = 0.02  # 50 Hz server update loop (native C++ DSP runs at 200-500+ Hz)
NODE_API_LEVEL = 35          # Matches RotorHazard NODE_API_BEST


@dataclass
class _SeatDspState:
    """Per-seat smoothing filter and crossing/apex detector (mirrors RssiNode.cpp)."""
    median_buf: deque = field(default_factory=lambda: deque(maxlen=3))
    filtered_rssi: float = 0.0
    initialized: bool = False

    lap_id: int = 0
    crossing: bool = False
    pass_peak_rssi: int = 0
    pass_peak_first_t: float = 0.0
    pass_peak_last_t: float = 0.0
    pass_nadir_rssi: int = 254

    node_peak_rssi: int = 0
    node_nadir_rssi: int = 254
    last_pass_timestamp: float = 0.0
    last_dbfs_a: float = -90.0
    last_dbfs_b: float = -90.0
    last_dbfs_combined: float = -90.0
    last_clip_ratio: float = 0.0

    def reset_on_retune(self) -> None:
        self.median_buf.clear()
        self.filtered_rssi = 0.0
        self.initialized = False
        self.crossing = False
        self.pass_peak_rssi = 0
        self.pass_peak_first_t = 0.0
        self.pass_peak_last_t = 0.0
        self.pass_nadir_rssi = 254
        self.node_peak_rssi = 0
        self.node_nadir_rssi = 254
        self.last_clip_ratio = 0.0


class HaloInterface(BaseHardwareInterface):
    """Drives 1..8 virtual RotorHazard timing nodes from a single USB RTL88x2U Wi-Fi card."""

    def __init__(self, *args, **kwargs):
        BaseHardwareInterface.__init__(self)
        self.FW_TEXT_BLOCK_SIZE = FW_TEXT_BLOCK_SIZE
        self.FW_VERSION_PREFIXSTR = FW_VERSION_PREFIXSTR
        self.FW_BUILDDATE_PREFIXSTR = FW_BUILDDATE_PREFIXSTR
        self.FW_BUILDTIME_PREFIXSTR = FW_BUILDTIME_PREFIXSTR
        self.FW_PROCTYPE_PREFIXSTR = FW_PROCTYPE_PREFIXSTR

        self.marshal_type = MarshalType.FULL_RSSI
        self.update_thread = None
        self.config = kwargs.get("config")

        self.intf_read_block_count = 0
        self.intf_read_error_count = 0
        self.intf_write_block_count = 0
        self.intf_write_error_count = 0
        self.intf_error_report_limit = 0.0

        num_nodes = self._cfg_int("WIFI_NODES", int(os.environ.get("HALO_NODES", DEFAULT_WIFI_NODES)))
        num_nodes = max(1, min(8, num_nodes))

        self.gain_db = self._cfg_float("WIFI_GAIN_DB", float(os.environ.get("HALO_GAIN_DB", 12.0)))
        self.agc = bool(self._cfg_int("WIFI_AGC", int(os.environ.get("HALO_AGC", 0))))
        self.antenna_mode = self._parse_antenna_mode(
            self._cfg_str("WIFI_ANTENNA_MODE", os.environ.get("HALO_ANTENNA", "max"))
        )
        self.dwell_ms = self._cfg_int("WIFI_DWELL_MS", int(os.environ.get("HALO_DWELL_MS", 18)))
        self.max_span_mhz = self._cfg_float("WIFI_MAX_SPAN_MHZ", 74.0)
        self.floor_dbfs = self._cfg_float("WIFI_FLOOR_DBFS", -72.0)
        self.ceiling_dbfs = self._cfg_float("WIFI_CEILING_DBFS", -1.0)
        self.filter_alpha = self._cfg_float("WIFI_FILTER_ALPHA", 0.48)
        self.usb_bus = self._cfg_int("WIFI_USB_BUS", -1)
        self.usb_port = self._cfg_str("WIFI_USB_PORT", "")
        self.simulate = os.environ.get("HALO_SIMULATE", "0") == "1" or bool(self._cfg_int("WIFI_SIMULATE", 0))

        self.sdr = None
        self.simulated_fallback = False
        self.adapter_summary = "Uninitialized"
        self._seat_states = []
        self.nodes = []

        for index in range(num_nodes):
            node = Node()
            node.index = index
            node.i2c_addr = 2 * index + 8
            node.api_level = NODE_API_LEVEL
            node.init()
            node.frequency = DEFAULT_RACEBAND_FREQS[index % len(DEFAULT_RACEBAND_FREQS)]
            node.enter_at_level = 165
            node.exit_at_level = 140
            node.node_lap_id = 0
            node.firmware_version_str = "HaloSDR 1.0"
            node.firmware_proctype_str = "RTL8822BU"
            node.firmware_timestamp_str = "Wi-Fi SDR"
            self.nodes.append(node)
            self._seat_states.append(_SeatDspState())

        self._open_sdr()

    # ------------------------------------------------------------------ Config helpers

    def _cfg_get(self, key, default=None):
        if self.config and hasattr(self.config, "item_exists"):
            if self.config.item_exists("HARDWARE", key):
                return self.config.get_item("HARDWARE", key)
        elif isinstance(self.config, dict) and key in self.config:
            return self.config[key]
        return default

    def _cfg_int(self, key, default: int) -> int:
        val = self._cfg_get(key, None)
        if val is None or val is False:
            return default
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    def _cfg_float(self, key, default: float) -> float:
        val = self._cfg_get(key, None)
        if val is None or val is False:
            return default
        try:
            return float(val)
        except (TypeError, ValueError):
            return default

    def _cfg_str(self, key, default: str) -> str:
        val = self._cfg_get(key, None)
        if val is None or val is False:
            return default
        return str(val)

    @staticmethod
    def _parse_antenna_mode(val) -> int:
        s = str(val).strip().lower()
        if s in ("1", "mean", "avg"):
            return ANTENNA_MEAN
        if s in ("2", "a", "path_a"):
            return ANTENNA_A
        if s in ("3", "b", "path_b"):
            return ANTENNA_B
        return ANTENNA_MAX

    # ------------------------------------------------------------------ Hardware lifecycle

    def _open_sdr(self) -> None:
        if self.simulate:
            self.log("Opening HaloSDR in simulated RF mode")
            self.sdr = SimulatedHaloSdr(gain_db=self.gain_db, agc=self.agc)
            self.simulated_fallback = True
            self.adapter_summary = "Simulated RTL8822BU"
        else:
            try:
                adapters = list_adapters()
                if not adapters:
                    raise HaloSdrError("No WinUSB-bound RTL88x2U Wi-Fi adapter detected")
                ad = adapters[0]
                self.log(
                    "Found Wi-Fi SDR adapter: {0} ({1}) on USB {2}-{3} ({4})".format(
                        ad["name"],
                        ad["usb_id"],
                        ad["bus"],
                        ad["port"],
                        "USB 3" if ad["superspeed"] else "USB 2",
                    )
                )
                self.sdr = HaloSdr(
                    bus=self.usb_bus,
                    port=self.usb_port,
                    gain_db=self.gain_db,
                    agc=self.agc,
                    antenna_mode=self.antenna_mode,
                    dwell_ms=self.dwell_ms,
                    max_span_mhz=self.max_span_mhz,
                )
                st = self.sdr.status()
                self.simulated_fallback = False
                self.adapter_summary = "{0} ({1})".format(
                    ad["name"], "USB 3 SuperSpeed" if st.superspeed else "USB 2"
                )
                for node in self.nodes:
                    if st.chip:
                        node.firmware_proctype_str = st.chip
            except Exception as ex:
                logger.warning(
                    "HaloInterface: could not open physical Wi-Fi SDR (%s); falling back to idle simulation",
                    ex,
                )
                self.ready_failure_msg = str(ex)
                self.sdr = SimulatedHaloSdr(gain_db=self.gain_db, agc=self.agc)
                self.simulated_fallback = True
                self.adapter_summary = f"Offline ({ex})"

        self._sync_sdr_frequencies()

    def _sync_sdr_frequencies(self) -> None:
        if not self.sdr:
            return
        freqs_mhz = []
        for node in self.nodes:
            # RotorHazard uses 0 or 1111 for powered-down / disabled seats
            if node.frequency and node.frequency != 1111:
                freqs_mhz.append(float(node.frequency))
            else:
                freqs_mhz.append(0.0)
        wins = self.sdr.set_frequencies_mhz(freqs_mhz)
        active = [int(f) for f in freqs_mhz if f > 0]
        self.log(f"Configured {len(active)} active channel(s) {active} MHz across {wins} RF window(s)")

    def start(self):
        if self.update_thread is None:
            self.log("Starting HaloHazard Wi-Fi SDR polling loop")
            self.update_thread = gevent.spawn(self.update_loop)

    def stop(self):
        if self.update_thread:
            self.log("Stopping HaloHazard Wi-Fi SDR polling loop")
            self.update_thread.kill(block=True, timeout=0.5)
            self.update_thread = None
        if self.sdr:
            try:
                self.sdr.close()
            except Exception:
                pass
            self.sdr = None

    def get_update_interval(self) -> float:
        env_val = os.environ.get("RH_UPDATE_INTERVAL")
        try:
            return max(0.01, float(env_val)) if env_val else DEFAULT_UPDATE_SLEEP
        except ValueError:
            return DEFAULT_UPDATE_SLEEP

    def update_loop(self):
        try:
            while True:
                self.update()
                gevent.sleep(self.get_update_interval())
        except KeyboardInterrupt:
            logger.info("HaloInterface update thread terminated by keyboard interrupt")

    # ------------------------------------------------------------------ Signal processing & Crossing state machine

    def update(self):
        if not self.sdr:
            return

        upd_list = []
        cross_list = []
        start_thresh_lower_node = None

        readtime = monotonic()
        readings = self.sdr.read_channels()

        for index, node in enumerate(self.nodes):
            st = self._seat_states[index]
            if not node.frequency or node.frequency == 1111 or index >= len(readings):
                node.current_rssi = 0
                continue

            r = readings[index]
            st.last_dbfs_a = r.dbfs_a
            st.last_dbfs_b = r.dbfs_b
            st.last_dbfs_combined = r.dbfs_combined
            st.last_clip_ratio = max(st.last_clip_ratio * 0.85, r.clip_ratio)

            # Skip stale / unmeasured slot while multi-window hopper hasn't visited yet
            if r.sample_count == 0 and not st.initialized and r.dbfs_combined <= -85.0:
                continue

            raw_rssi = dbfs_to_rssi(r.dbfs_combined, self.floor_dbfs, self.ceiling_dbfs)
            raw_peak_rssi = dbfs_to_rssi(r.peak_dbfs, self.floor_dbfs, self.ceiling_dbfs)
            raw_nadir_rssi = dbfs_to_rssi(r.nadir_dbfs, self.floor_dbfs, self.ceiling_dbfs)

            # 3-sample running median + exponential low-pass filter to reject single-frame FM video sync spikes
            st.median_buf.append(raw_rssi)
            if len(st.median_buf) == 3:
                med = sorted(st.median_buf)[1]
            else:
                med = raw_rssi

            if not st.initialized:
                st.filtered_rssi = float(med)
                st.initialized = True
            else:
                alpha = max(0.08, min(1.0, self.filter_alpha))
                st.filtered_rssi = alpha * float(med) + (1.0 - alpha) * st.filtered_rssi

            rssi_val = max(1, min(254, int(round(st.filtered_rssi))))
            node.loop_time = max(1, int(round(r.last_update_age_ms)))

            # Lifetime node peak / nadir
            if rssi_val > st.node_peak_rssi:
                st.node_peak_rssi = rssi_val
            if rssi_val < st.node_nadir_rssi:
                st.node_nadir_rssi = rssi_val

            # Crossing transition & symmetric peak-plateau apex timing (mirrors RssiNode.cpp)
            ms_val = 0
            enter_lvl = node.enter_at_level
            exit_lvl = node.exit_at_level if node.exit_at_level > 0 else max(1, enter_lvl - 10)

            if not st.crossing and enter_lvl > 0 and rssi_val >= enter_lvl:
                st.crossing = True
                st.pass_peak_rssi = rssi_val
                st.pass_peak_first_t = readtime - (r.peak_age_ms / 1000.0)
                st.pass_peak_last_t = st.pass_peak_first_t

            if st.crossing:
                cand_peak = max(rssi_val, min(254, int(round(0.5 * (rssi_val + raw_peak_rssi)))))
                cand_t = readtime - (r.peak_age_ms / 1000.0)
                if cand_peak > st.pass_peak_rssi:
                    st.pass_peak_rssi = cand_peak
                    st.pass_peak_first_t = cand_t
                    st.pass_peak_last_t = cand_t
                elif cand_peak == st.pass_peak_rssi:
                    st.pass_peak_last_t = cand_t

                if rssi_val < exit_lvl:
                    self._complete_crossing(node, st, readtime)
                    ms_val = max(0, int(round((readtime - st.last_pass_timestamp) * 1000.0)))
            else:
                if rssi_val < st.pass_nadir_rssi:
                    st.pass_nadir_rssi = rssi_val

            node.current_rssi = rssi_val
            node.node_peak_rssi = st.node_peak_rssi
            node.node_nadir_rssi = st.node_nadir_rssi
            if st.crossing:
                node.pass_peak_rssi = st.pass_peak_rssi
            node.pass_nadir_rssi = st.pass_nadir_rssi

            pn_history = PeakNadirHistory(node.index)
            pn_history.peakRssi = max(rssi_val, min(254, raw_peak_rssi))
            pn_history.peakFirstTime = int(round(r.peak_age_ms))
            pn_history.peakLastTime = int(round(r.peak_age_ms))
            pn_history.nadirRssi = min(rssi_val, max(1, raw_nadir_rssi))
            pn_history.nadirFirstTime = int(round(r.nadir_age_ms))
            pn_history.nadirLastTime = int(round(r.nadir_age_ms))

            self.process_lap_stats(
                node,
                readtime,
                st.lap_id,
                ms_val,
                st.crossing,
                pn_history,
                cross_list,
                upd_list,
            )

            if node.start_thresh_lower_flag:
                if monotonic() >= node.start_thresh_lower_time:
                    if start_thresh_lower_node is None or (
                        node.start_thresh_lower_time < start_thresh_lower_node.start_thresh_lower_time
                    ):
                        start_thresh_lower_node = node

        self.process_crossings(cross_list)
        self.process_updates(upd_list)

        if start_thresh_lower_node:
            self.set_enter_at_level(start_thresh_lower_node.index, start_thresh_lower_node.enter_at_level)
            self.set_exit_at_level(start_thresh_lower_node.index, start_thresh_lower_node.exit_at_level)
            start_thresh_lower_node.start_thresh_lower_flag = False
            start_thresh_lower_node.start_thresh_lower_time = 0

    @staticmethod
    def _complete_crossing(node: Node, st: _SeatDspState, now_t: float) -> None:
        apex_t = 0.5 * (st.pass_peak_first_t + st.pass_peak_last_t)
        if apex_t <= 0 or apex_t > now_t:
            apex_t = now_t
        node.pass_peak_rssi = st.pass_peak_rssi
        node.pass_nadir_rssi = st.pass_nadir_rssi
        st.last_pass_timestamp = apex_t
        st.lap_id += 1
        st.crossing = False
        st.pass_peak_rssi = 0
        st.pass_nadir_rssi = 254

    # ------------------------------------------------------------------ HaloSDR Live Tuner Controls

    def set_gain_db(self, gain_db: float, agc: bool = False) -> float:
        self.gain_db = max(-20.0, min(49.0, float(gain_db)))
        self.agc = bool(agc)
        if self.sdr:
            self.sdr.set_gain(self.gain_db, agc=self.agc)
        if self.config and hasattr(self.config, "set_item"):
            self.config.set_item("HARDWARE", "WIFI_GAIN_DB", self.gain_db)
            self.config.set_item("HARDWARE", "WIFI_AGC", 1 if self.agc else 0)
        return self.gain_db

    def apply_suggested_gain(self) -> float:
        if not self.sdr:
            return self.gain_db
        st = self.sdr.status()
        return self.set_gain_db(st.suggested_gain_db, agc=False)

    def set_halo_options(
        self,
        antenna_mode: int | str | None = None,
        dwell_ms: int | None = None,
        filter_alpha: float | None = None,
    ) -> None:
        if antenna_mode is not None:
            self.antenna_mode = (
                antenna_mode if isinstance(antenna_mode, int) else self._parse_antenna_mode(antenna_mode)
            )
            if self.config and hasattr(self.config, "set_item"):
                names = {ANTENNA_MAX: "max", ANTENNA_MEAN: "mean", ANTENNA_A: "a", ANTENNA_B: "b"}
                self.config.set_item("HARDWARE", "WIFI_ANTENNA_MODE", names.get(self.antenna_mode, "max"))
        if dwell_ms is not None:
            self.dwell_ms = max(8, min(200, int(dwell_ms)))
            if self.config and hasattr(self.config, "set_item"):
                self.config.set_item("HARDWARE", "WIFI_DWELL_MS", self.dwell_ms)
        if filter_alpha is not None:
            self.filter_alpha = max(0.08, min(1.0, float(filter_alpha)))
            if self.config and hasattr(self.config, "set_item"):
                self.config.set_item("HARDWARE", "WIFI_FILTER_ALPHA", self.filter_alpha)
        if self.sdr:
            self.sdr.set_options(
                antenna_mode=self.antenna_mode,
                dwell_ms=self.dwell_ms,
                max_span_mhz=self.max_span_mhz,
            )

    def get_halo_status(self) -> dict:
        st = self.sdr.status() if self.sdr else None
        max_clip = max((s.last_clip_ratio for s in self._seat_states), default=0.0)
        seat_dbfs = [round(s.last_dbfs_combined, 1) for s in self._seat_states]
        return {
            "adapter": self.adapter_summary,
            "simulated": self.simulated_fallback,
            "state": st.state_name if st else "closed",
            "chip": st.chip if st else "",
            "superspeed": st.superspeed if st else False,
            "active_windows": st.active_windows if st else 0,
            "centre_mhz": round(st.centre_hz / 1e6, 1) if st else 0.0,
            "fs_msps": round(st.fs_hz / 1e6, 1) if st else 0.0,
            "gain_db": round(self.gain_db, 1),
            "agc": self.agc,
            "igi_hex": f"0x{st.igi:02X}" if (st and st.igi >= 0) else "AGC",
            "suggested_gain_db": round(st.suggested_gain_db, 1) if st else round(self.gain_db, 1),
            "banks": st.banks if st else 0,
            "restarts": st.restarts if st else 0,
            "max_clip_ratio": round(max_clip, 4),
            "seat_dbfs": seat_dbfs,
        }

    # ------------------------------------------------------------------ RotorHazard Hardware Interface Contract

    def set_frequency(self, node_index, frequency, *_args):
        if node_index < 0 or node_index >= len(self.nodes):
            return False
        node = self.nodes[node_index]
        node.debug_pass_count = 0
        freq_int = int(frequency) if frequency else 0
        if freq_int != node.frequency:
            node.frequency = 0 if freq_int == 1111 else freq_int
            self._seat_states[node_index].reset_on_retune()
            node.node_peak_rssi = 0
            node.node_nadir_rssi = 254
            if not node.scan_enabled:
                self._sync_sdr_frequencies()
            elif self.sdr:
                # Fast scanner retune without spamming logs
                freqs_mhz = [
                    float(n.frequency) if (n.frequency and n.frequency != 1111) else 0.0
                    for n in self.nodes
                ]
                self.sdr.set_frequencies_mhz(freqs_mhz)
        return True

    def transmit_enter_at_level(self, node, level):
        return int(level)

    def set_enter_at_level(self, node_index, level):
        node = self.nodes[node_index]
        if node.api_valid_flag:
            node.enter_at_level = self.transmit_enter_at_level(node, level)

    def transmit_exit_at_level(self, node, level):
        return int(level)

    def set_exit_at_level(self, node_index, level):
        node = self.nodes[node_index]
        if node.api_valid_flag:
            node.exit_at_level = self.transmit_exit_at_level(node, level)

    def force_end_crossing(self, node_index):
        if 0 <= node_index < len(self.nodes):
            node = self.nodes[node_index]
            st = self._seat_states[node_index]
            if st.crossing:
                now_t = monotonic()
                self._complete_crossing(node, st, now_t)
                ms_val = max(0, int(round((now_t - st.last_pass_timestamp) * 1000.0)))
                cross_list = []
                upd_list = []
                self.process_lap_stats(
                    node, now_t, st.lap_id, ms_val, False, None, cross_list, upd_list
                )
                self.process_crossings(cross_list)
                self.process_updates(upd_list)

    def get_serial_port_names(self):
        return set()

    def get_open_serial_ports(self):
        return {}

    def set_fwupd_serial_obj(self, serial_obj):
        pass

    def set_mock_fwupd_serial_obj(self, port_name):
        pass

    def get_fwupd_serial_name(self):
        return None

    def close_fwupd_serial_port(self):
        pass

    def jump_to_bootloader(self):
        self.log("HaloInterface uses USB Wi-Fi SDR RAM firmware; bootloader jump not applicable")

    def send_status_message(self, msgTypeVal, msgDataVal):
        return False

    def send_shutdown_button_state(self, stateVal):
        return False

    def send_shutdown_started_message(self):
        return False

    def send_server_idle_message(self):
        return False

    def get_info_node_obj(self):
        return self.nodes[0] if self.nodes else None

    def inc_intf_read_block_count(self):
        self.intf_read_block_count += 1

    def inc_intf_read_error_count(self):
        self.intf_read_error_count += 1

    def inc_intf_write_block_count(self):
        self.intf_write_block_count += 1

    def inc_intf_write_error_count(self):
        self.intf_write_error_count += 1

    def get_intf_total_error_count(self):
        return self.intf_read_error_count + self.intf_write_error_count

    def set_intf_error_report_percent_limit(self, percentVal):
        self.intf_error_report_limit = float(percentVal)

    def get_intf_error_report_str(self, forceFlag=False):
        return None


def get_hardware_interface(*args, **kwargs):
    '''Factory entry point called by HaloHazard / RotorHazard server.py.'''
    logger.info("Using HaloHazard single-card Wi-Fi SDR hardware interface")
    return HaloInterface(*args, **kwargs)
