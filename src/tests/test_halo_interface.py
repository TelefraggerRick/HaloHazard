"""Unit tests for HaloHazard single-card Wi-Fi SDR interface (HaloInterface & halosdr)."""

import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "interface"))
sys.path.insert(0, str(ROOT / "src" / "server"))

from halosdr import SimulatedHaloSdr, dbfs_to_rssi, resolve_channel_mhz  # noqa: E402
import HaloInterface  # noqa: E402


class TestHaloSdrHelpers(unittest.TestCase):
    def test_resolve_fpv_channels(self):
        self.assertEqual(resolve_channel_mhz("R1"), 5658.0)
        self.assertEqual(resolve_channel_mhz("r5"), 5806.0)
        self.assertEqual(resolve_channel_mhz("R8"), 5917.0)
        self.assertEqual(resolve_channel_mhz("F4"), 5800.0)
        self.assertEqual(resolve_channel_mhz("L1"), 5362.0)
        self.assertEqual(resolve_channel_mhz("5769"), 5769.0)

    def test_dbfs_to_rssi_monotonic_and_bounded(self):
        self.assertEqual(dbfs_to_rssi(-90.0), 1)
        self.assertEqual(dbfs_to_rssi(5.0), 254)
        r_floor = dbfs_to_rssi(-56.0)
        r_far = dbfs_to_rssi(-36.0)
        r_near = dbfs_to_rssi(-18.0)
        r_apex = dbfs_to_rssi(-8.0)
        self.assertTrue(1 < r_floor < r_far < r_near < r_apex < 254)
        # -8 dBFS target peak should sit around ~225 RSSI with headroom below 254
        self.assertGreaterEqual(r_apex, 215)
        self.assertLessEqual(r_apex, 235)

    def test_simulated_window_clustering(self):
        sdr = SimulatedHaloSdr(gain_db=12.0)
        # 3 adjacent Raceband channels (R1=5658, R2=5695, R3=5732 -> 74 MHz span) fit in 1 80-MHz window
        self.assertEqual(sdr.set_frequencies_mhz([5658, 5695, 5732]), 1)
        # 4 spread Raceband channels (R1=5658, R2=5695, R6=5843, R8=5917) pack into 2 windows
        self.assertEqual(sdr.set_frequencies_mhz([5658, 5695, 5843, 5917]), 2)


class TestHaloInterfaceCrossing(unittest.TestCase):
    def test_crossing_and_apex_lap_callback(self):
        os.environ["HALO_SIMULATE"] = "1"
        intf = HaloInterface.get_hardware_interface(
            config={
                "WIFI_NODES": 4,
                "WIFI_GAIN_DB": 12.0,
                "WIFI_FILTER_ALPHA": 1.0,  # instant response for deterministic synthetic test
                "WIFI_SIMULATE": 1,
            }
        )
        self.assertEqual(len(intf.nodes), 4)
        self.assertEqual(intf.nodes[0].frequency, 5658)

        recorded_laps = []
        crossings = []
        intf.pass_record_callback = lambda node, ts, src, peak=0: recorded_laps.append((node.index, ts, peak))
        intf.node_crossing_callback = lambda node: crossings.append((node.index, node.crossing_flag))

        intf.set_enter_at_level(0, 170)
        intf.set_exit_at_level(0, 145)

        # Inject a clean synthetic gate pass bell curve (-55 -> -25 -> -12 -> -8 (apex) -> -14 -> -35 dBFS)
        from halosdr.halosdr_wrapper import ChannelReading

        curve_dbfs = [-55.0, -54.0, -35.0, -20.0, -13.0, -8.2, -12.5, -24.0, -42.0, -55.0]
        idle = ChannelReading(5695e6, -55.0, -55.0, -55.0, -55.0, 1.0, -55.0, 1.0, 0.0, 5, 1.0)

        for db in curve_dbfs:
            r0 = ChannelReading(5658e6, db, db, db, db, 1.0, db, 1.0, 0.0, 8, 1.0)
            intf.sdr.read_channels = lambda r0=r0: [r0, idle, idle, idle]
            intf.update()
            time.sleep(0.005)

        self.assertEqual(len(recorded_laps), 1, "Expected exactly 1 completed gate pass lap")
        node_idx, lap_ts, peak_rssi = recorded_laps[0]
        self.assertEqual(node_idx, 0)
        self.assertGreaterEqual(peak_rssi, 220)
        self.assertFalse(intf.nodes[0].crossing_flag)
        intf.stop()


if __name__ == "__main__":
    unittest.main()
