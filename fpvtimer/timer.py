"""Command-line entry point for the FPV S21 timer.

Commands:
  table        show raceband -> channel -> chanspec mapping (no phone needed)
  selftest     check adb/root/tool and prove the streaming path
  setup        load factory firmware + tune to a raceband channel
  calibrate    tune, stream a metric for N s, print baseline + suggested thresholds
  run          tune, stream a metric, detect laps live (one channel)
  levels       show the level on several race channels at once (raw IQ)
  race         time laps on several race channels at once (raw IQ)
  restore      reboot the phone (restores Wi-Fi + security, clears root)

Run from this folder, e.g.:
  python -m fpvtimer table
  python -m fpvtimer selftest -r 5
  python -m fpvtimer calibrate -r 5                 (VTX off)
  python -m fpvtimer calibrate -r 5 --noise -97     (VTX on, at the gate)
  python -m fpvtimer run -r 5 --enter -60 --exit -70 --min-lap 3
  python -m fpvtimer levels
  python -m fpvtimer race -r 1 3 6 8 --enter -45 --exit -51
"""
from __future__ import annotations
import argparse
import threading
import time
from typing import Optional

from . import chanspec, phone, detect, race
from . import metric as metricmod


def _resolve_chanspec(args) -> int:
    if getattr(args, "chanspec", None):
        return int(args.chanspec, 0)
    if getattr(args, "mhz", None):
        return chanspec.encode_mhz(args.mhz)
    if getattr(args, "raceband", None):
        return chanspec.raceband_chanspec(args.raceband)
    return chanspec.raceband_chanspec(5)  # default R5 / 5806 MHz


def cmd_table(args) -> int:
    print(chanspec.table())
    return 0


def cmd_selftest(args) -> int:
    print("adb device present:", phone.have_device())
    print("wlx magic ok      :", phone.tool_ok())
    try:
        print("firmware          :", phone.firmware())
    except Exception as e:
        print("firmware          : ERROR", e)
    try:
        print("current chanspec  :", chanspec.decode(phone.getint("chanspec")))
    except Exception as e:
        print("current chanspec  : ERROR", e)
    m = metricmod.get("chanspec")  # debug plumbing metric
    try:
        cur = phone.getint("chanspec")
    except Exception:
        cur = chanspec.raceband_chanspec(5)
    n, t0, tN = 0, None, None
    for t, hx in phone.stream(m.poll_args(cur), chunk=200, delay_us=0,
                              forever=False):
        if m.parse(hx) is not None:
            n += 1
            t0 = t if t0 is None else t0
            tN = t
    if n > 1 and tN and tN > t0:
        print(f"stream            : OK, {n} samples @ {(n-1)*1e6/(tN-t0):.0f}/s")
    else:
        print(f"stream            : {n} samples (insufficient)")
    return 0


def _ensure_mfg_tuned(args) -> int:
    if not phone.is_mfg():
        print("loading factory (WLTEST) firmware ...")
        phone.enter_mfg()
    if getattr(args, "country_all", False):
        print("set all-channels country:", phone.set_country_all())
    cs = _resolve_chanspec(args)
    got = phone.tune(cs)
    print("tuned ->", chanspec.decode(got))
    if (got & 0xFFFF) != (cs & 0xFFFF):
        raise phone.PhoneError(f"chip refused 0x{cs:04X} and stayed on 0x{got:04X}")
    return cs


def cmd_setup(args) -> int:
    _ensure_mfg_tuned(args)
    print("firmware:", phone.firmware())
    return 0


def _watch_channel(cs: int, stop: threading.Event) -> None:
    """Say so, and retune, if anything on the phone moves the chip."""
    while not stop.wait(5):
        try:
            now = phone.getint("chanspec") & 0xFFFF
            if now != cs and not stop.is_set():
                print(f"WARNING: chip moved to 0x{now:04X}, retuning; "
                      f"passes in the last 5 s may be missed")
                phone.tune(cs)
        except Exception as e:
            print("WARNING: channel check failed:", e)


def cmd_calibrate(args) -> int:
    m = metricmod.get(args.metric)
    cs = _ensure_mfg_tuned(args)
    m.prepare()
    tag = "verified" if m.verified else "UNVERIFIED"
    print(f"metric={m.name} [{tag}] {m.units}; "
          f"collecting {args.secs}s, "
          + ("VTX should be OFF" if args.noise is None else "VTX should be ON"))
    med = detect.Median(args.smooth)
    levels: list[float] = []
    deadline = time.time() + args.secs
    gen = phone.stream(m.poll_args(cs), chunk=10**7, delay_us=args.delay_us)
    try:
        for t, hx in gen:
            v = m.parse(hx)
            if v is not None:
                s = med.push(t, v)
                if s:
                    levels.append(s[1])
            if time.time() >= deadline:
                break
    finally:
        gen.close()
    st = detect.summarize(levels)
    print(f"level: n={st.n} mean={st.mean:.4f} std={st.std:.4f} "
          f"range=[{st.lo:.4f}, {st.hi:.4f}] {m.units}")
    if st.n:
        # dBm is in 1 dB steps, so a quiet channel has almost no spread
        bump = 10.0 if m.units == "dBm" else 0.0
        if args.noise is None:
            en, ex = detect.suggest_thresholds(st, min_bump=bump)
            print(f"starting thresholds: --enter {en:.1f} --exit {ex:.1f}")
            print(f"these only clear the noise. For the real ones, turn the VTX on "
                  f"at the gate and run again with --noise {st.mean:.1f}")
        else:
            th = detect.thresholds_from_signal(args.noise, st.mean)
            if th:
                print(f"suggested thresholds: --enter {th[0]:.1f} --exit {th[1]:.1f}")
            else:
                print("the VTX is too close to the noise level: no thresholds given")
    return 0


def cmd_run(args) -> int:
    m = metricmod.get(args.metric)
    if args.enter is None or args.exit is None:
        print("need --enter and --exit (run 'calibrate' first)")
        return 2
    cs = _ensure_mfg_tuned(args)
    m.prepare()
    det = detect.LapDetector(args.enter, args.exit, args.min_lap)
    print(f"RUN metric={m.name} enter={args.enter} exit={args.exit} "
          f"min_lap={args.min_lap}s -- Ctrl-C to stop")
    gen = phone.stream(m.poll_args(cs), chunk=10**7, delay_us=args.delay_us)
    med = detect.Median(args.smooth)
    stop = threading.Event()
    threading.Thread(target=_watch_channel, args=(cs, stop), daemon=True).start()
    end = time.time() + args.secs if args.secs else None
    n = 0
    try:
        for t, hx in gen:
            v = m.parse(hx)
            if v is None:
                continue
            n += 1
            if end and time.time() >= end:
                break
            s = med.push(t, v)
            lap = det.push(*s) if s else None
            if lap:
                lt = "--" if lap.lap_time_s is None else f"{lap.lap_time_s:.3f}s"
                print(f"LAP {lap.number:3d}  {lt:>9}  peak={lap.peak_level:.4f}")
    except KeyboardInterrupt:
        print("\nstopped.")
    finally:
        stop.set()
        gen.close()
    print(f"{n} readings")
    return 0


def _race_setup(args) -> tuple[dict[int, list[int]], dict[int, str]]:
    name = {chanspec.RACEBAND_MHZ[r]: f"R{r}" for r in args.raceband or []}
    name.update({f: f"{f} MHz" for f in args.mhz or [] if f not in name})
    if not name:
        name = {chanspec.RACEBAND_MHZ[r]: f"R{r}" for r in chanspec.RACEBAND_MHZ}
    hops = race.plan(sorted(name))
    if not phone.is_mfg():
        print("loading factory (WLTEST) firmware ...")
        phone.enter_mfg()
    if phone.tune(race.BASE) != race.BASE:
        raise phone.PhoneError(f"chip refused 0x{race.BASE:04X}")
    return hops, name


def cmd_levels(args) -> int:
    hops, name = _race_setup(args)
    got: dict[int, list[float]] = {f: [] for f in name}
    peak = n = stale = 0
    for r in race.stream(hops, args.gain, args.secs):
        n += 1
        stale += r.stale
        if not r.stale:
            peak = max(peak, r.peak)
            for f, v in r.dbm.items():
                got[f].append(v)
    print(f"{n / args.secs:.0f} captures/s, {stale} frozen, gain {args.gain}")
    for f, v in got.items():
        v.sort()
        if v:
            print(f"{name[f]:>8}  {f} MHz  typical {v[len(v) // 2]:6.1f}  highest {v[-1]:6.1f}  (rough dBm)")
    if peak >= 4000:
        print("WARNING: the receiver clipped. Use a lower --gain or move the VTX away.")
    return 0


def cmd_race(args) -> int:
    if args.exit >= args.enter:
        print("--exit must be below --enter")
        return 2
    hops, name = _race_setup(args)
    rc = race.Race(hops, args.enter, args.exit, args.min_lap, args.smooth, args.shadow)
    print("RACE " + ", ".join(name[f] for f in rc.freqs)
          + f"  enter={args.enter} exit={args.exit} gain={args.gain} -- Ctrl-C to stop")
    gen = race.stream(hops, args.gain, args.secs or 86400)
    try:
        for r in gen:
            for f, lap in rc.push(r):
                lt = "--" if lap.lap_time_s is None else f"{lap.lap_time_s:.3f}s"
                print(f"{name[f]:>8}  LAP {lap.number:3d}  {lt:>9}  peak={lap.peak_level:.1f}", flush=True)
    except KeyboardInterrupt:
        print("\nstopped.")
    finally:
        gen.close()
    print(f"{rc.n} captures, {rc.stale} frozen, {rc.clipped} clipped")
    return 0


def cmd_restore(args) -> int:
    if not args.yes:
        print("refusing to reboot without --yes (reboot clears root).")
        return 2
    phone.restore_reboot()
    print("reboot sent.")
    return 0


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("-r", "--raceband", type=int, choices=range(1, 9),
                   help="raceband channel 1..8 (default 5)")
    p.add_argument("--mhz", type=int, help="VTX frequency, e.g. 5800")
    p.add_argument("--chanspec", help="raw chanspec, e.g. 0xD0A1 (overrides -r)")
    p.add_argument("-m", "--metric", default="iqest",
                   choices=metricmod.names(), help="signal metric")
    p.add_argument("--smooth", type=int, default=15,
                   help="median filter length, odd (default 15, about 32 ms)")
    p.add_argument("--delay-us", type=int, default=0, dest="delay_us")
    p.add_argument("--country-all", action="store_true", dest="country_all",
                   help="try to open all channels (did not help on this phone)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="fpvtimer")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("table").set_defaults(func=cmd_table)

    sp = sub.add_parser("selftest"); _add_common(sp); sp.set_defaults(func=cmd_selftest)
    sp = sub.add_parser("setup"); _add_common(sp); sp.set_defaults(func=cmd_setup)

    sp = sub.add_parser("calibrate"); _add_common(sp)
    sp.add_argument("--secs", type=float, default=5.0)
    sp.add_argument("--noise", type=float,
                    help="level from the VTX-off run; use when the VTX is on")
    sp.set_defaults(func=cmd_calibrate)

    sp = sub.add_parser("run"); _add_common(sp)
    sp.add_argument("--enter", type=float)
    sp.add_argument("--exit", dest="exit", type=float)
    sp.add_argument("--min-lap", type=float, default=3.0, dest="min_lap")
    sp.add_argument("--secs", type=float, help="stop after this long")
    sp.set_defaults(func=cmd_run)

    for cmd, fn in (("levels", cmd_levels), ("race", cmd_race)):
        sp = sub.add_parser(cmd)
        sp.add_argument("-r", "--raceband", type=int, nargs="+", choices=range(1, 9),
                        help="raceband channels (default all; fewer is faster)")
        sp.add_argument("--mhz", type=int, nargs="+", help="other frequencies")
        sp.add_argument("--gain", choices=list(race.GAINS), default="low",
                        help="receiver gain; low suits a VTX at the gate")
        sp.set_defaults(func=fn)
        if cmd == "levels":
            sp.add_argument("--secs", type=float, default=5.0)
        else:
            sp.add_argument("--secs", type=float, help="stop after this long")
            sp.add_argument("--enter", type=float, required=True)
            sp.add_argument("--exit", dest="exit", type=float, required=True)
            sp.add_argument("--min-lap", type=float, default=3.0, dest="min_lap")
            sp.add_argument("--smooth", type=int, default=3,
                            help="median filter length, odd (default 3 rounds)")
            sp.add_argument("--shadow", type=float, default=race.SHADOW_DB,
                            help="ignore a channel this many dB below the loudest "
                                 "(default 20; lower it if one VTX counts on two channels)")

    sp = sub.add_parser("restore")
    sp.add_argument("--yes", action="store_true")
    sp.set_defaults(func=cmd_restore)

    args = ap.parse_args(argv)
    try:
        return args.func(args) or 0
    except (phone.PhoneError, ValueError) as e:
        print("ERROR:", e)
        return 1
