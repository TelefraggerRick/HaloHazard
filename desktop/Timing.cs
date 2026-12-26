// Lap detection, the same rules as phoneapp/src/fpv/racetimer/Core.java and fpvtimer. Checked against them by test/compare.py.
using System;
using System.Collections.Generic;

/// <summary>The level of one channel at one moment.</summary>
struct Reading { public int Mhz; public long Us; public double Dbm; }

/// <summary>One crossing of the gate, timed at the strongest moment.</summary>
sealed class Pass { public int Mhz; public long Us; public double Peak; }

static class Band {
    public static readonly int[] Race = { 5658, 5695, 5732, 5769, 5806, 5843, 5880, 5917 };
    public const double Floor = -120;
}

/// <summary>Running median of the last few readings: drops bursts that last a reading or two.</summary>
sealed class Median {
    readonly long[] t; readonly double[] v; int n; public long MidUs; public double Mid;
    public Median(int window) { if (window < 1 || window % 2 == 0) throw new ArgumentException("window must be odd"); t = new long[window]; v = new double[window]; }
    public bool Push(long us, double level) {
        if (n == t.Length) { Array.Copy(t, 1, t, 0, n - 1); Array.Copy(v, 1, v, 0, n - 1); n--; }
        t[n] = us; v[n++] = level; if (n < t.Length) return false;
        var s = (double[])v.Clone(); Array.Sort(s); MidUs = t[n / 2]; Mid = s[n / 2]; return true;
    }
}

/// <summary>A pass starts at the enter level and ends at the exit level. Its time is the middle of the strongest moment.</summary>
sealed class Detector {
    readonly double enter, exit, minLapS; bool inside; long first, last, lastPass = long.MinValue; public double Peak;
    public Detector(double enter, double exit, double minLapS) { this.enter = enter; this.exit = exit; this.minLapS = minLapS; }
    /// <summary>Time of the pass that just ended, or MinValue.</summary>
    public long Push(long t, double level) {
        if (!inside) {
            if (level >= enter && (lastPass == long.MinValue || t - lastPass >= minLapS * 1e6)) { inside = true; Peak = level; first = last = t; }
            return long.MinValue;
        }
        if (level > Peak) { Peak = level; first = last = t; } else if (level == Peak) last = t;
        if (level <= exit) { inside = false; return lastPass = first + (last - first) / 2; }
        return long.MinValue;
    }
}

/// <summary>Readings in, gate crossings out. One detector for each frequency.</summary>
sealed class LapEngine {
    sealed class Lane { public Detector Find; public Median Smooth; public double Last = Band.Floor; }
    readonly Dictionary<int, Lane> lanes = new Dictionary<int, Lane>(); readonly int smooth; readonly double shadow;
    public LapEngine(int smooth, double shadowDb) { this.smooth = smooth; shadow = shadowDb; }
    public void Add(int mhz, double enter, double exit, double minLapS) {
        if (exit >= enter) throw new ArgumentException("exit must be below enter");
        lanes[mhz] = new Lane { Find = new Detector(enter, exit, minLapS), Smooth = new Median(smooth) };
    }
    /// <summary>Readings that arrived together, so that the loudest channel is known before any is judged.</summary>
    public List<Pass> Push(List<Reading> all) {
        var done = new List<Pass>(); Lane l;
        foreach (Reading r in all) if (lanes.TryGetValue(r.Mhz, out l)) l.Last = r.Dbm;
        double loudest = Band.Floor; foreach (Lane x in lanes.Values) loudest = Math.Max(loudest, x.Last);
        foreach (Reading r in all) {
            if (!lanes.TryGetValue(r.Mhz, out l)) continue;
            // A very loud transmitter spills a little into other channels.
            if (!l.Smooth.Push(r.Us, r.Dbm > loudest - shadow ? r.Dbm : Band.Floor)) continue;
            long t = l.Find.Push(l.Smooth.MidUs, l.Smooth.Mid); if (t != long.MinValue) done.Add(new Pass { Mhz = r.Mhz, Us = t, Peak = l.Find.Peak });
        }
        return done;
    }
}
