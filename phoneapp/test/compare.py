"""Feed the same made-up races to the Python and the Java engine; every pass must match.
Run from the folder that holds fpvtimer and phoneapp."""
import math, os, pathlib, random, subprocess, sys, tempfile
sys.path.insert(0, os.getcwd())
from fpvtimer import race

JBR = pathlib.Path(r"C:\Program Files\Android\Android Studio\jbr\bin")
HERE = pathlib.Path(__file__).parent
RB = [5658, 5695, 5732, 5769, 5806, 5843, 5880, 5917]


def scanner_log(seed, freqs, shuffle_junk=True):
    """Lines as `wlx bands` prints them, for drones circling at different speeds."""
    rnd = random.Random(seed); hops = race.plan(freqs); t = 10_000_000_000; out = []
    par = {f: (rnd.uniform(6, 28), rnd.uniform(5, 11), rnd.uniform(1, 5)) for f in freqs}
    t0 = t
    while t - t0 < 60e6:
        for c, fs in hops.items():
            t += rnd.randint(15500, 17500); s = (t - t0) / 1e6; p = {}
            for f, (v, lap, phase) in par.items():
                dt = (s - phase + lap / 2) % lap - lap / 2
                p[f] = -34 - 20 * math.log10(math.hypot(min(abs(v * dt), 60), 1.0)) + rnd.gauss(0, 1.5)
            top = max(p.values())
            v = [10 * math.log10(10 ** (min(p[f], -16) / 10) + 10 ** -8 + 10 ** ((top - 30) / 10)) + 16 for f in fs]
            state = "STALE" if rnd.random() < .01 else "ok"
            out.append(f"{t} e09b@{c} " + " ".join("%.1f" % x for x in v) + f" {rnd.randint(50, 4096)} {state}")
            if shuffle_junk and rnd.random() < .01:
                out.append(rnd.choice([f"{t} e09b err lo {c} status 7", "", "garbage", out[-1][:20], f"{t} e08a@{c} -1 -2 5 ok"]))
    return out


def main():
    tmp = pathlib.Path(tempfile.mkdtemp())
    subprocess.run([JBR / "javac.exe", "-d", tmp, HERE.parent / "src/fpv/racetimer/Core.java", HERE / "CoreTest.java"], check=True)
    total = 0
    cases = [(RB, -45, -51, 20), ([5917], -45, -51, 20), ([5658, 5732, 5843, 5917], -40, -52, 8), ([5880, 5917], -50, -56, 20),
             ([5945, 5500, 5740], -45, -51, 20), (RB, -45, -51, 5)]
    for seed, (freqs, enter, exit_, shadow) in enumerate(cases):
        log = scanner_log(seed, freqs); f = tmp / "log.txt"; f.write_text("\n".join(log))
        hops = race.plan(freqs); rc = race.Race(hops, enter, exit_, 3.0, 3, shadow)
        want = ["PLAN " + " ".join(f"{race.BASE:#x}:{c}:160:" + ",".join(map(str, fs)) for c, fs in hops.items())]; n = bad = 0
        for line in log:
            r = race.parse(line, hops, race.GAINS["low"][1])
            if not r:
                bad += 1; continue
            n += 1
            want += ["PASS %d %d %.4f" % (mhz, lap.t_peak_us, lap.peak_level) for mhz, lap in rc.push(r)]
        want.append(f"READ {n} {bad}")
        got = subprocess.run([JBR / "java.exe", "-cp", tmp, "CoreTest", f, *map(str, (enter, exit_, shadow, *freqs))],
                             capture_output=True, text=True, check=True).stdout.split("\n")
        got = [g.strip() for g in got if g.strip()]
        same = got == want; total += len(want) - 2
        print(f"case {seed}: {len(want) - 2} passes, {n} readings, {bad} junk lines:", "same" if same else "DIFFERENT")
        if not same:
            print([x for x in zip(want, got) if x[0] != x[1]][:3], len(want), len(got)); sys.exit(1)
    print(total, "passes, all the same in both")


main()
