#!/usr/bin/env python3
"""HaloHazard Live RF Spike & Gain Calibration Tester for single USB Wi-Fi cards.

Examples:
  # Watch Raceband 5 (5806 MHz) with default 12 dB fixed gain (tailored for <=250 mW VTXs):
  python tools/halo_spike_test.py --channels R5

  # Watch 4 Raceband channels simultaneously on ONE TP-Link Archer T4U v3:
  python tools/halo_spike_test.py --channels R1,R2,R5,R6 --gain 12

Interactive keys (Windows console):
  [ / - : Decrease gain by 2 dB (increases IGI attenuation for hot 250 mW passes)
  ] / + : Increase gain by 2 dB (more sensitive for 25 mW whoops / wider gates)
  a     : Apply auto-suggested gain (targets -8 dBFS at peak pass)
  g     : Toggle fixed IGI gain vs chip AGC
  r     : Reset peak holds
  q     : Quit
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from halosdr import (  # noqa: E402
    ANTENNA_A,
    ANTENNA_B,
    ANTENNA_MAX,
    ANTENNA_MEAN,
    HaloSdr,
    SimulatedHaloSdr,
    dbfs_to_rssi,
    list_adapters,
    resolve_channel_mhz,
)


def _poll_key() -> str | None:
    if os.name == "nt":
        import msvcrt

        if msvcrt.kbhit():
            ch = msvcrt.getwch()
            return ch
    return None


def _bar(rssi: int, peak_rssi: int, width: int = 38) -> str:
    fill = int(round((rssi / 255.0) * width))
    pk = int(round((peak_rssi / 255.0) * width))
    chars = []
    for i in range(width):
        if i == pk and peak_rssi > 5:
            chars.append("|")
        elif i < fill:
            chars.append("#")
        else:
            chars.append(".")
    return "".join(chars)


def main() -> int:
    ap = argparse.ArgumentParser(description="HaloHazard single-card Wi-Fi SDR analog RF spike tester")
    ap.add_argument("--channels", default="R5", help="Comma-separated FPV channels or MHz (e.g. R5 or R1,R3,R5,R6)")
    ap.add_argument("--gain", type=float, default=12.0, help="Fixed gain in dB (-20..49, default 12 dB for <=250 mW)")
    ap.add_argument("--agc", action="store_true", help="Enable chip AGC (not recommended for gate apex timing)")
    ap.add_argument("--antenna", choices=["max", "mean", "a", "b"], default="max", help="Dual-antenna combining mode")
    ap.add_argument("--dwell-ms", type=int, default=18, help="Window dwell time in ms when hopping >74 MHz spans")
    ap.add_argument("--bus", type=int, default=-1, help="USB bus number (-1 = first found)")
    ap.add_argument("--port", default="", help="USB port path (empty = first found)")
    ap.add_argument("--duration", type=float, default=0.0, help="Stop automatically after N seconds (0 = run until q/Ctrl+C)")
    ap.add_argument("--simulate", action="store_true", help="Run with simulated RF fly-bys instead of USB hardware")
    args = ap.parse_args()

    labels = [tok.strip() for tok in args.channels.split(",") if tok.strip()]
    freqs_mhz = [resolve_channel_mhz(lbl) for lbl in labels]

    ant_map = {
        "max": ANTENNA_MAX,
        "mean": ANTENNA_MEAN,
        "a": ANTENNA_A,
        "b": ANTENNA_B,
    }

    if not args.simulate:
        adapters = list_adapters()
        print(f"Detected {len(adapters)} supported Wi-Fi SDR adapter(s):")
        for ad in adapters:
            usb_str = "USB 3 SuperSpeed" if ad["superspeed"] else "USB 2 High-Speed"
            print(f"  * [{ad['bus']}-{ad['port']}] {ad['name']} ({ad['usb_id']}) - {usb_str}")
        if not adapters:
            print(
                "\nERROR: No WinUSB-bound RTL8812BU/8822BU/8812CU/8812EU adapter found.\n"
                "Make sure your TP-Link Archer T4U v3 is plugged in and bound to WinUSB (or pass --simulate)."
            )
            return 1
        print("\nInitializing adapter (loading firmware & calibrating RF tables, ~8-12s on Windows)...")
        sdr = HaloSdr(
            bus=args.bus,
            port=args.port,
            gain_db=args.gain,
            agc=args.agc,
            antenna_mode=ant_map[args.antenna],
            dwell_ms=args.dwell_ms,
        )
    else:
        print("Starting HaloSDR in simulated fly-by mode...")
        sdr = SimulatedHaloSdr(gain_db=args.gain, agc=args.agc)

    cur_gain = args.gain
    cur_agc = args.agc

    with sdr:
        num_win = sdr.set_frequencies_mhz(freqs_mhz)
        st0 = sdr.status()
        print(
            f"Adapter ready: {st0.chip} ({'USB 3' if st0.superspeed else 'USB 2'}) | "
            f"{len(freqs_mhz)} channel(s) packed into {num_win} RF window(s)"
        )
        print("Controls: [-/+] gain_db  [a] apply suggested gain  [g] toggle AGC  [r] reset peaks  [q] quit\n")

        peak_hold_dbfs = [-90.0] * len(freqs_mhz)
        t_start = time.monotonic()

        try:
            while True:
                time.sleep(0.05)
                readings = sdr.read_channels()
                st = sdr.status()

                key = _poll_key()
                if key in ("q", "Q"):
                    break
                elif key in ("-", "_", "["):
                    cur_agc = False
                    cur_gain = max(-19.0, cur_gain - 2.0)
                    sdr.set_gain(cur_gain, agc=False)
                elif key in ("+", "=", "]"):
                    cur_agc = False
                    cur_gain = min(48.0, cur_gain + 2.0)
                    sdr.set_gain(cur_gain, agc=False)
                elif key in ("a", "A"):
                    cur_agc = False
                    cur_gain = float(st.suggested_gain_db)
                    sdr.set_gain(cur_gain, agc=False)
                elif key in ("g", "G"):
                    cur_agc = not cur_agc
                    sdr.set_gain(cur_gain, agc=cur_agc)
                elif key in ("r", "R"):
                    peak_hold_dbfs = [-90.0] * len(freqs_mhz)

                lines = []
                gain_str = "AGC" if st.agc else f"{st.gain_db:+.1f} dB (IGI 0x{st.igi:02X})"
                lines.append(
                    f"HaloSDR [{st.state_name.upper()}] LO={st.centre_hz/1e6:.1f} MHz @ {st.fs_hz/1e6:.0f} MS/s | "
                    f"Win {st.current_window+1}/{max(1, st.active_windows)} | Gain={gain_str} "
                    f"(Suggest {st.suggested_gain_db:+.0f} dB) | Banks={st.banks}"
                )
                for i, (lbl, f_mhz) in enumerate(zip(labels, freqs_mhz)):
                    if i < len(readings):
                        r = readings[i]
                        if r.sample_count > 0 or r.dbfs_combined > -85.0:
                            peak_hold_dbfs[i] = max(peak_hold_dbfs[i], r.peak_dbfs)
                        rssi = dbfs_to_rssi(r.dbfs_combined)
                        pk_rssi = dbfs_to_rssi(peak_hold_dbfs[i])
                        clip_tag = f" CLIP {r.clip_ratio*100:.1f}%!" if r.clip_ratio > 0.002 else ""
                        lines.append(
                            f"  {lbl:<4} ({f_mhz:4.0f} MHz) [{_bar(rssi, pk_rssi)}] "
                            f"RSSI {rssi:3d} (pk {pk_rssi:3d}) | "
                            f"{r.dbfs_combined:5.1f} dBFS (A:{r.dbfs_a:5.1f} B:{r.dbfs_b:5.1f}){clip_tag}"
                        )

                if args.duration > 0:
                    # Non-interactive benchmark output (clean log lines every 0.25s)
                    elapsed = time.monotonic() - t_start
                    if int(elapsed * 20) % 5 == 0:
                        print("\n".join(lines), flush=True)
                    if elapsed >= args.duration:
                        break
                else:
                    # Live in-place terminal redraw
                    sys.stdout.write("\033[H\033[J" if os.name != "nt" else "\r")
                    if len(freqs_mhz) == 1:
                        sys.stdout.write(lines[1] + f" | Gain {gain_str}   ")
                        sys.stdout.flush()
                    else:
                        print("\n".join(lines) + "\n" + "-" * 96, flush=True)

        except KeyboardInterrupt:
            print("\nStopped.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
