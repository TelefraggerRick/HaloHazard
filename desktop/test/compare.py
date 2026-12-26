"""Feed the same made-up races to the Python and the C# lap code; every pass must match. Then see how far the
lap times are off at the USB adapter's reading rate. Run from the folder that holds fpvtimer and desktop."""
import math, os, pathlib, random, statistics, subprocess, sys, tempfile
sys.path.insert(0, os.getcwd())
from fpvtimer import race

HERE = pathlib.Path(__file__).resolve().parent
CSC = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
RB = [5658, 5695, 5732, 5769, 5806, 5843, 5880, 5917]


def level(d, rnd, noise):
    return 10 * math.log10(10 ** ((-34 - 20 * math.log10(d) + rnd.gauss(0, noise)) / 10) + 10 ** -7.4)


def rounds(seed, freqs, step_us, secs=60, noise=1.5):
    """Groups of (time, {MHz: dBm}) for drones circling at different speeds, and when each really crossed."""
    rnd = random.Random(seed); f = sorted(freqs); wins = []
    for x in f:
        if wins and x - wins[-1][0] <= 74: wins[-1].append(x)
        else: wins.append([x])
    par = {x: (rnd.uniform(8, 28), rnd.uniform(5, 11), rnd.uniform(1, 5), rnd.uniform(1, 2)) for x in f}; out = []; t = 0
    while t < secs * 1e6:
        for w in wins:
            t += int(step_us * rnd.uniform(.9, 1.1)); p = {}
            for x in w:
                v, lap, phase, high = par[x]; dt = (t / 1e6 - phase + lap / 2) % lap - lap / 2; p[x] = level(math.hypot(min(abs(v * dt), 60), high), rnd, noise)
            out.append((t, p))
    true = {x: [phase + k * lap for k in range(20) if phase + k * lap < secs - 2] for x, (_, lap, phase, _) in par.items()}
    return wins, out, true


def main():
    tmp = pathlib.Path(tempfile.mkdtemp()); exe = tmp / "t.exe"
    subprocess.run([CSC, "/nologo", f"/out:{exe}", str(HERE.parent / "Timing.cs"), str(HERE / "TimingTest.cs")], check=True); total = 0; err = []; lost = extra = 0
    cases = [(RB, -45, -51, 20, 3800), ([5917], -45, -51, 20, 5500), ([5658, 5732, 5843, 5917], -40, -52, 8, 3800), ([5880, 5917], -50, -56, 20, 5300), (RB, -45, -51, 5, 3800)] + [(RB, -46, -52, 20, 3800)] * 6
    for seed, (freqs, enter, exit_, shadow, step) in enumerate(cases):
        wins, log, true = rounds(seed, freqs, step); rc = race.Race({w[0]: w for w in wins}, enter, exit_, 3.0, 3, shadow); want = []; got_t = {x: [] for x in freqs}
        for t, p in log:
            for mhz, lap in rc.push(race.Reading(t, p, 0, False)): want.append("%d %d %.4f" % (mhz, lap.t_peak_us, lap.peak_level)); got_t[mhz].append(lap.t_peak_us / 1e6)
        text = "\n".join(f"{t} " + " ".join(f"{x}:{v!r}" for x, v in p.items()) for t, p in log)
        got = subprocess.run([exe, *map(str, (enter, exit_, shadow, *freqs))], input=text, capture_output=True, text=True, check=True).stdout.split("\n"); got = [g.strip() for g in got if g.strip()]
        print(f"case {seed}: {len(want)} passes, {len(log)} readings:", "same" if got == want else "DIFFERENT"); total += len(want)
        if got != want: print([x for x in zip(want, got) if x[0] != x[1]][:3], len(want), len(got)); sys.exit(1)
        if shadow == 20 and enter > -50:
            for x in freqs:
                near = [min(got_t[x], key=lambda g: abs(g - w)) - w if got_t[x] else 9 for w in true[x]]; hit = [n for n in near if abs(n) < .5]; lost += len(near) - len(hit); extra += max(0, len([g for g in got_t[x] if g < 58]) - len(true[x])); err += hit
    print(total, "passes, all the same in both")
    err = sorted(abs(e) * 1000 for e in err); print(f"against the true moment: {len(err)} crossings, {lost} missed, {extra} extra; off by {statistics.median(err):.0f} ms (middle), {err[int(len(err) * .95)]:.0f} ms (95 %), {err[-1]:.0f} ms (worst)")


main()
