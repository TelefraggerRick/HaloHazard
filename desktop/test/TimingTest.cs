// Prints what the C# lap code makes of readings on its input; compare.py checks it. Args: enter, exit, shadow, MHz...
using System;
using System.Collections.Generic;
using System.Globalization;

static class TimingTest {
    static double D(string s) { return double.Parse(s, CultureInfo.InvariantCulture); }
    static void Main(string[] a) {
        var e = new LapEngine(3, D(a[2])); for (int i = 3; i < a.Length; i++) e.Add(int.Parse(a[i]), D(a[0]), D(a[1]), 3);
        for (string l; (l = Console.ReadLine()) != null; ) {
            string[] p = l.Split(' '); var r = new List<Reading>();
            for (int i = 1; i < p.Length; i++) { string[] x = p[i].Split(':'); r.Add(new Reading { Us = long.Parse(p[0]), Mhz = int.Parse(x[0]), Dbm = D(x[1]) }); }
            foreach (Pass q in e.Push(r)) Console.WriteLine(string.Format(CultureInfo.InvariantCulture, "{0} {1} {2:0.0000}", q.Mhz, q.Us, q.Peak));
        }
    }
}
