import fpv.racetimer.Core;
import java.nio.file.*;
import java.util.*;

/** Prints what the Java engine makes of a scanner log; compare.py checks it against Python.
 *  Args: log file, enter, exit, shadow, freqs... */
public class CoreTest {
    public static void main(String[] a) throws Exception {
        List<Integer> fs = new ArrayList<>();
        for (int i = 4; i < a.length; i++) fs.add(Integer.parseInt(a[i]));
        Map<Integer, int[]> hops = Core.plan(fs);
        System.out.println("PLAN" + Core.specs(hops));
        Core.Engine e = new Core.Engine(3, Double.parseDouble(a[3]));
        for (int f : fs) e.add(f, Double.parseDouble(a[1]), Double.parseDouble(a[2]), 3.0);
        int n = 0, bad = 0;
        for (String l : Files.readAllLines(Paths.get(a[0]))) {
            Core.Reading r = Core.parse(l, hops, -16.0);
            if (r == null) { bad++; continue; }
            n++;
            for (Core.Pass p : e.push(r)) System.out.printf(Locale.ROOT, "PASS %d %d %.4f%n", p.mhz, p.tUs, p.peak);
        }
        System.out.println("READ " + n + " " + bad);
    }
}
