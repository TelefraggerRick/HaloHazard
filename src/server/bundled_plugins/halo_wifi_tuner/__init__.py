"""HaloSDR Single-Card Wi-Fi Receiver live settings panel & RF spectrum monitor for HaloHazard."""

import logging
from pathlib import Path
from flask import Blueprint, jsonify, request, send_file
from eventmanager import Evt
from RHUI import UIField, UIFieldSelectOption, UIFieldType

logger = logging.getLogger(__name__)

PANEL_NAME = "halo_wifi_sdr"
_HERE = Path(__file__).resolve().parent


class HaloWifiTunerPlugin:
    def __init__(self, rhapi):
        self._rhapi = rhapi

    def _get_halo_interface(self):
        try:
            rc = self._rhapi._racecontext
            for meta in rc.interface.mapped_interfaces:
                if hasattr(meta.interface, "get_halo_status"):
                    return meta.interface
        except Exception:
            pass
        return None

    def _status_markdown(self) -> str:
        intf = self._get_halo_interface()
        if not intf:
            return "*HaloInterface is not active (running legacy RH/Mock interface).*"
        st = intf.get_halo_status()
        clip_pct = st["max_clip_ratio"] * 100.0
        clip_warn = (
            f" | **CLIPPING ({clip_pct:.1f}% - lower Gain dB!)**"
            if clip_pct > 0.2
            else " | No ADC clipping"
        )
        levels = ", ".join(f"S{i+1}: {v:.1f} dBFS" for i, v in enumerate(st["seat_dbfs"]))
        return (
            f"**Adapter:** {st['adapter']} (`{st['state']}`)\n\n"
            f"**RF Engine:** LO `{st['centre_mhz']} MHz` @ `{st['fs_msps']} MS/s` | "
            f"`{st['active_windows']}` window(s) | "
            f"**Gain:** `{st['gain_db']:+.1f} dB` (`IGI {st['igi_hex']}`, suggested `{st['suggested_gain_db']:+.0f} dB`)"
            f"{clip_warn}\n\n"
            f"**Seat Levels:** {levels}\n\n"
            f"**[Open Live RF Spectrum & Gate Spike Monitor](/halosdr/monitor)**"
        )

    def _register_blueprint(self):
        bp = Blueprint("halosdr_monitor", __name__)

        @bp.route("/halosdr/monitor")
        def monitor_page():
            return send_file(str(_HERE / "monitor.html"))

        @bp.route("/halosdr/api/live")
        def api_live():
            intf = self._get_halo_interface()
            if not intf:
                return jsonify({"error": "HaloInterface not active"}), 503
            st = intf.get_halo_status()
            seats = []
            for idx, node in enumerate(intf.nodes):
                dsp = intf._seat_states[idx]
                seats.append(
                    {
                        "index": idx,
                        "frequency": node.frequency,
                        "rssi": node.current_rssi,
                        "node_peak_rssi": node.node_peak_rssi,
                        "enter_at": node.enter_at_level,
                        "exit_at": node.exit_at_level,
                        "crossing": bool(node.crossing_flag),
                        "dbfs_a": round(dsp.last_dbfs_a, 1),
                        "dbfs_b": round(dsp.last_dbfs_b, 1),
                        "dbfs_combined": round(dsp.last_dbfs_combined, 1),
                    }
                )
            spec_payload = None
            if intf.sdr and hasattr(intf.sdr, "spectrum"):
                sp = intf.sdr.spectrum()
                if sp:
                    c_hz, fs_hz, bins = sp
                    # Decimate 1024 -> 256 bins (max-pooling 4 bins) for crisp, light JSON updates
                    dec = [round(max(bins[i : i + 4]), 1) for i in range(0, len(bins), 4)]
                    spec_payload = {
                        "centre_mhz": round(c_hz / 1e6, 2),
                        "fs_mhz": round(fs_hz / 1e6, 2),
                        "bins": dec,
                    }
            return jsonify(
                {
                    "status": st,
                    "antenna_mode": self.get_antenna(),
                    "seats": seats,
                    "spectrum": spec_payload,
                }
            )

        @bp.route("/halosdr/api/control", methods=["POST"])
        def api_control():
            intf = self._get_halo_interface()
            if not intf:
                return jsonify({"error": "HaloInterface not active"}), 503
            body = request.get_json(silent=True) or {}
            if body.get("apply_suggested"):
                intf.apply_suggested_gain()
            elif "gain_db" in body:
                intf.set_gain_db(float(body["gain_db"]), agc=bool(body.get("agc", intf.agc)))
            if "antenna_mode" in body:
                intf.set_halo_options(antenna_mode=str(body["antenna_mode"]))
            if "dwell_ms" in body:
                intf.set_halo_options(dwell_ms=int(body["dwell_ms"]))
            self._refresh_markdown()
            return jsonify({"ok": True, "status": intf.get_halo_status()})

        self._rhapi.ui.blueprint_add(bp)

    def get_gain(self, _args=None):
        intf = self._get_halo_interface()
        return round(intf.gain_db, 1) if intf else 12.0

    def set_gain(self, val, _args=None):
        intf = self._get_halo_interface()
        if intf:
            try:
                new_g = intf.set_gain_db(float(val), agc=intf.agc)
                self._refresh_markdown()
                self._rhapi.ui.message_notify(f"HaloSDR fixed gain set to {new_g:+.1f} dB")
            except (TypeError, ValueError):
                pass

    def get_antenna(self, _args=None):
        intf = self._get_halo_interface()
        if not intf:
            return "max"
        return {0: "max", 1: "mean", 2: "a", 3: "b"}.get(intf.antenna_mode, "max")

    def set_antenna(self, val, _args=None):
        intf = self._get_halo_interface()
        if intf:
            intf.set_halo_options(antenna_mode=str(val))
            self._refresh_markdown()

    def get_dwell(self, _args=None):
        intf = self._get_halo_interface()
        return intf.dwell_ms if intf else 18

    def set_dwell(self, val, _args=None):
        intf = self._get_halo_interface()
        if intf:
            try:
                intf.set_halo_options(dwell_ms=int(val))
                self._refresh_markdown()
            except (TypeError, ValueError):
                pass

    def on_apply_suggested_gain(self, _args=None):
        intf = self._get_halo_interface()
        if not intf:
            return
        new_g = intf.apply_suggested_gain()
        st = intf.get_halo_status()
        self._rhapi.ui.update_field(PANEL_NAME, "halo_gain_db", new_g)
        self._refresh_markdown()
        self._rhapi.ui.broadcast_ui("settings")
        self._rhapi.ui.message_notify(
            f"Applied suggested HaloSDR gain: {new_g:+.1f} dB (IGI {st['igi_hex']})"
        )

    def on_refresh_status(self, _args=None):
        self._refresh_markdown()
        self._rhapi.ui.broadcast_ui("settings")

    def _refresh_markdown(self):
        self._rhapi.ui.update_markdown(PANEL_NAME, "halo_status_md", self._status_markdown())

    def on_startup(self, _args=None):
        self._register_blueprint()
        self._rhapi.ui.register_panel(
            PANEL_NAME,
            "HaloSDR Wi-Fi Card Receiver (<=250mW Analog Gate)",
            "settings",
            order=1,
            open=True,
        )
        self._rhapi.ui.register_markdown(PANEL_NAME, "halo_status_md", self._status_markdown())

        self._rhapi.fields.register_function_binding(
            UIField(
                name="halo_gain_db",
                label="Fixed RF Gain (dB)",
                field_type=UIFieldType.NUMBER,
                value=self.get_gain(),
                desc="Controls Realtek IGI attenuation (-18 to +48 dB; ~12 dB recommended for <=250mW gate passes without clipping).",
                html_attributes={"min": "-18", "max": "48", "step": "1"},
            ),
            self.get_gain,
            self.set_gain,
            panel=PANEL_NAME,
        )

        self._rhapi.fields.register_function_binding(
            UIField(
                name="halo_antenna_mode",
                label="Dual-Antenna Combining",
                field_type=UIFieldType.SELECT,
                value=self.get_antenna(),
                desc="Combines both RX chains (Path A & Path B) of the RTL8822BU to eliminate polarization nulls.",
                options=[
                    UIFieldSelectOption("max", "Max (Path A / Path B) - Recommended"),
                    UIFieldSelectOption("mean", "Linear Power Average (A + B)"),
                    UIFieldSelectOption("a", "Antenna Path A Only"),
                    UIFieldSelectOption("b", "Antenna Path B Only"),
                ],
            ),
            self.get_antenna,
            self.set_antenna,
            panel=PANEL_NAME,
        )

        self._rhapi.fields.register_function_binding(
            UIField(
                name="halo_dwell_ms",
                label="Multi-Window Hop Dwell (ms)",
                field_type=UIFieldType.BASIC_INT,
                value=self.get_dwell(),
                desc="Used only when active pilot channels span >74 MHz and require >1 80-MHz window.",
                html_attributes={"min": "10", "max": "150"},
            ),
            self.get_dwell,
            self.set_dwell,
            panel=PANEL_NAME,
        )

        self._rhapi.ui.register_quickbutton(
            PANEL_NAME,
            "halo_auto_gain_btn",
            "Apply Auto-Suggested Gain (-8 dBFS Peak)",
            self.on_apply_suggested_gain,
        )
        self._rhapi.ui.register_quickbutton(
            PANEL_NAME,
            "halo_refresh_btn",
            "Refresh Wi-Fi SDR Status",
            self.on_refresh_status,
        )


def initialize(rhapi):
    plugin = HaloWifiTunerPlugin(rhapi)
    rhapi.events.on(Evt.STARTUP, plugin.on_startup)
