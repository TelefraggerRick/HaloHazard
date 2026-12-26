package fpv.racetimer;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;

/** Timing logic with no Android in it, the same as fpvtimer/race.py and detect.py. */
public final class Core {
    private Core() {}

    public static final int[] RACEBAND = {5658, 5695, 5732, 5769, 5806, 5843, 5880, 5917};
    public static final int BASE = 0xE09B, PARK = 0xD0A1;
    public static final int MIN_CENTRE = 5530, MAX_CENTRE = 5935, MAX_OFFSET = 37, DC_GUARD = 10;
    public static final double FLOOR = -120.0;
    private static final double[][] EDGE = {{0, 0}, {25, .5}, {31, 2.3}, {32, 3.3}, {42, 8.1}, {43, 8.5}};

    /** Loss towards the edge of the receive filter. */
    public static double edgeLoss(double offset) {
        double x = Math.abs(offset);
        for (int i = 1; i < EDGE.length; i++) {
            double a = EDGE[i - 1][0], b = EDGE[i][0], la = EDGE[i - 1][1], lb = EDGE[i][1];
            if (x <= b) return la + (lb - la) * (x - a) / (b - a);
        }
        return EDGE[EDGE.length - 1][1];
    }

    /** Fewest tuner positions covering the frequencies: centre MHz -> frequencies. */
    public static Map<Integer, int[]> plan(Iterable<Integer> freqs) {
        TreeSet<Integer> sorted = new TreeSet<>();
        for (int f : freqs) {
            if (f < MIN_CENTRE - MAX_OFFSET || f > MAX_CENTRE + MAX_OFFSET)
                throw new IllegalArgumentException(f + " MHz is out of reach of this phone");
            sorted.add(f);
        }
        List<List<Integer>> groups = new ArrayList<>();
        for (int f : sorted) {
            List<Integer> g = groups.isEmpty() ? null : groups.get(groups.size() - 1);
            if (g == null || f - g.get(0) > 2 * MAX_OFFSET) groups.add(g = new ArrayList<>());
            g.add(f);
        }
        Map<Integer, int[]> out = new LinkedHashMap<>();
        for (List<Integer> g : groups) {
            int lo = g.get(0), hi = g.get(g.size() - 1), best = 0, bestCost = Integer.MAX_VALUE;
            for (int c = Math.max(MIN_CENTRE, hi - MAX_OFFSET); c <= Math.min(MAX_CENTRE, lo + MAX_OFFSET); c++) {
                int cost = 0;
                for (int f : g) cost = Math.max(cost, Math.abs(f - c));
                for (int f : g) if (Math.abs(f - c) < DC_GUARD) { cost += 1000; break; }
                if (cost < bestCost) { bestCost = cost; best = c; }
            }
            int[] a = new int[g.size()];
            for (int i = 0; i < a.length; i++) a[i] = g.get(i);
            out.put(best, a);
        }
        return out;
    }

    /** Arguments for `wlx bands`, one per tuner position. */
    public static String specs(Map<Integer, int[]> hops) {
        StringBuilder s = new StringBuilder();
        for (Map.Entry<Integer, int[]> e : hops.entrySet()) {
            s.append(String.format(" 0x%x:%d:160:", BASE, e.getKey()));
            for (int i = 0; i < e.getValue().length; i++) s.append(i == 0 ? "" : ",").append(e.getValue()[i]);
        }
        return s.toString();
    }

    public static final class Reading {
        public long tUs;
        public int[] freqs;
        public double[] dbm;
        public int peak;
        public boolean stale;
    }

    /** One scanner line to a reading, or null if it is something else. */
    public static Reading parse(String line, Map<Integer, int[]> hops, double offset) {
        String[] p = line.trim().split("\\s+");
        if (p.length < 5) return null;
        String last = p[p.length - 1];
        if (!last.equals("ok") && !last.equals("STALE")) return null;
        int at = p[1].indexOf('@');
        if (at < 0) return null;
        try {
            if (Integer.parseInt(p[1].substring(0, at), 16) != BASE) return null;
            int centre = Integer.parseInt(p[1].substring(at + 1));
            int[] fs = hops.get(centre);
            if (fs == null || p.length != fs.length + 4) return null;
            Reading r = new Reading();
            r.tUs = Long.parseLong(p[0]);
            r.freqs = fs;
            r.dbm = new double[fs.length];
            for (int i = 0; i < fs.length; i++)
                r.dbm[i] = Double.parseDouble(p[2 + i]) + offset + edgeLoss(fs[i] - centre);
            r.peak = Integer.parseInt(p[p.length - 2]);
            r.stale = last.equals("STALE");
            return r;
        } catch (NumberFormatException e) {
            return null;      // a line cut short when the scanner stops
        }
    }

    /** Running median of the last few readings. */
    static final class Median {
        private final long[] t;
        private final double[] v;
        private int n;
        Median(int window) {
            if (window < 1 || window % 2 == 0) throw new IllegalArgumentException("window must be odd");
            t = new long[window]; v = new double[window];
        }
        long tMid; double mid;
        boolean push(long tUs, double level) {
            if (n == t.length) {
                System.arraycopy(t, 1, t, 0, n - 1); System.arraycopy(v, 1, v, 0, n - 1); n--;
            }
            t[n] = tUs; v[n++] = level;
            if (n < t.length) return false;
            double[] s = v.clone(); Arrays.sort(s);
            tMid = t[n / 2]; mid = s[n / 2];
            return true;
        }
    }

    /** One crossing of the gate, timed at the strongest moment. */
    public static final class Pass {
        public final int mhz; public final long tUs; public final double peak;
        Pass(int mhz, long tUs, double peak) { this.mhz = mhz; this.tUs = tUs; this.peak = peak; }
    }

    static final class Detector {
        double enter, exit, minLapS;
        private boolean inside;
        private double peak;
        private long first, last;
        private long lastPass = Long.MIN_VALUE;
        Detector(double enter, double exit, double minLapS) { this.enter = enter; this.exit = exit; this.minLapS = minLapS; }
        /** Time of the pass that just ended, or MIN_VALUE. */
        long push(long t, double level) {
            if (!inside) {
                if (level >= enter && (lastPass == Long.MIN_VALUE || t - lastPass >= minLapS * 1e6)) {
                    inside = true; peak = level; first = last = t;
                }
                return Long.MIN_VALUE;
            }
            if (level > peak) { peak = level; first = last = t; }
            else if (level == peak) last = t;
            if (level <= exit) { inside = false; return lastPass = Math.floorDiv(first + last, 2L); }
            return Long.MIN_VALUE;
        }
    }

    /** Readings in, gate crossings out. One detector for each frequency. */
    public static final class Engine {
        private final Map<Integer, Detector> det = new TreeMap<>();
        private final Map<Integer, Median> med = new TreeMap<>();
        private final Map<Integer, Double> last = new TreeMap<>();
        private final int smooth;
        public double shadowDb;
        public Engine(int smooth, double shadowDb) { this.smooth = smooth; this.shadowDb = shadowDb; }
        public void add(int mhz, double enter, double exit, double minLapS) {
            if (exit >= enter) throw new IllegalArgumentException("exit must be below enter");
            det.put(mhz, new Detector(enter, exit, minLapS));
            med.put(mhz, new Median(smooth));
            last.put(mhz, FLOOR);
        }
        public List<Pass> push(Reading r) {
            List<Pass> out = new ArrayList<>();
            if (r.stale) return out;
            for (int i = 0; i < r.freqs.length; i++) if (last.containsKey(r.freqs[i])) last.put(r.freqs[i], r.dbm[i]);
            double loudest = FLOOR;
            for (double v : last.values()) loudest = Math.max(loudest, v);
            for (int i = 0; i < r.freqs.length; i++) {
                int f = r.freqs[i]; Detector d = det.get(f); Median m = med.get(f);
                if (d == null) continue;
                // A very loud transmitter spills a little into other channels.
                if (!m.push(r.tUs, r.dbm[i] > loudest - shadowDb ? r.dbm[i] : FLOOR)) continue;
                long t = d.push(m.tMid, m.mid);
                if (t != Long.MIN_VALUE) out.add(new Pass(f, t, d.peak));
            }
            return out;
        }
    }

    /** 23.456 or 1:03.456 */
    public static String time(long us) {
        long ms = Math.round(us / 1000.0);
        return ms < 60000 ? String.format(java.util.Locale.ROOT, "%d.%03d", ms / 1000, ms % 1000)
                : String.format(java.util.Locale.ROOT, "%d:%02d.%03d", ms / 60000, ms / 1000 % 60, ms % 1000);
    }
}
