package fpv.racetimer;

import android.util.Log;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Map;

/** Drives the Wi-Fi chip as a receiver, through the bundled `wlx` tool run as root. Receive only. */
final class Radio implements Runnable {
    enum State { OFF, STARTING, LOADING, LISTENING, RESTORING, NO_ROOT, FAILED }

    interface Listener {
        void onState(State s, String detail);
        void onReading(Core.Reading r);
        /** What to listen for now; asked again after restart(). */
        Map<Integer, int[]> hops();
        Gain gain();
    }

    enum Gain {
        LOW(0xda, 0, 0xE, -16.0, -67), MID(0x1b5, 0, 0xE, -30.5, -80), HIGH(0x7df, 0x11, 0, -51.0, -90);
        final int stages, r734, override; final double offset; final double noise;
        Gain(int stages, int r734, int override, double offset, double noise) {
            this.stages = stages; this.r734 = r734; this.override = override; this.offset = offset; this.noise = noise;
        }
    }

    static final String NO_WIFI = "no wifi";      // detail of OFF: the normal firmware did not load
    private static final String TAG = "RaceTimer";
    private final String wlx;
    private final Listener out;
    private volatile boolean stop, restart;
    private volatile Process scan;
    private final Root shell = new Root();
    private String su;
    private Boolean wifiWasOn;

    Radio(String nativeDir, Listener out) { this.wlx = nativeDir + "/libwlx.so"; this.out = out; }

    /** Ends listening and gives normal Wi-Fi back. Called before run(), it only does the second part. */
    void stop() { stop = true; kill(); }

    /** Channels or gain changed. */
    void restart() { restart = true; kill(); }

    private void kill() { Process p = scan; if (p != null) p.destroy(); }

    @Override public void run() {
        try {
            loop();
        } catch (InterruptedException e) {
            out.onState(State.OFF, "");
        } catch (Exception e) {
            Log.e(TAG, "receiver", e);
            out.onState(State.FAILED, String.valueOf(e.getMessage()));
        }
    }

    private void loop() throws Exception {
        out.onState(State.STARTING, "");
        if (!findRoot()) { out.onState(State.NO_ROOT, ""); return; }
        int failures = 0;
        boolean reload = !root("cat /sys/module/dhd/parameters/info_string", 10).contains("WLTEST");
        while (!stop) {
            if (reload) {
                out.onState(State.LOADING, "");
                load();
                reload = false;
            }
            restart = false;
            String problem;
            long began = System.nanoTime();
            try {
                Gain g = out.gain();
                prepare(g);
                problem = stream(out.hops(), g);
            } catch (IOException e) {
                problem = e.getMessage();
            }
            if (stop) break;
            if (restart) continue;
            if (System.nanoTime() - began > 60_000_000_000L) failures = 0;
            Log.w(TAG, "scan ended: " + problem);
            if (++failures > 3) throw new IOException(problem);
            out.onState(State.STARTING, "");
            reload = !root(wlx + " magic", 10).contains("14e46c77");    // no answer: the chip needs loading again
            Thread.sleep(500);
        }
        out.onState(State.RESTORING, "");
        boolean ok = false;
        try { ok = restore(); } catch (IOException e) { Log.w(TAG, "restore", e); }
        out.onState(State.OFF, ok ? "" : NO_WIFI);
    }

    private boolean findRoot() throws InterruptedException { boolean ok = shell.find(); su = shell.su; return ok; }
    private String root(String script, int seconds) throws IOException, InterruptedException { return shell.run(script, seconds); }

    /** Back to the normal Wi-Fi firmware. Loading it also resets every gain and tuner setting. */
    private boolean restore() throws IOException, InterruptedException {
        String o = root("pkill -f '^" + wlx + " bands '\n" + su + " 2000 -c 'cmd wifi set-wifi-enabled disabled'\nsleep 3\nip link set wlan0 down\nsleep 1\n"
                + "echo -n bcmdhd_sta.bin > /sys/module/dhd/parameters/firmware_path\nip link set wlan0 up\nsleep 2\n"
                + (Boolean.FALSE.equals(wifiWasOn) ? "" : su + " 2000 -c 'cmd wifi set-wifi-enabled enabled'\n")
                + "echo \"FW $(cat /sys/module/dhd/parameters/info_string)\"", 45);
        boolean ok = o.contains("FW ") && !o.contains("WLTEST");
        if (!ok) Log.w(TAG, "restore: " + o);
        return ok;
    }

    /** Swap to the factory test firmware. Normal Wi-Fi is off until restore(). */
    private void load() throws IOException, InterruptedException {
        if (wifiWasOn == null) { String w = root("settings get global wifi_on", 10).trim(); wifiWasOn = !w.equals("0") && !w.equals("3"); }
        // Turning Wi-Fi off only sticks when asked as the shell user, not as root.
        String o = root(su + " 2000 -c 'cmd wifi set-wifi-enabled disabled'\nsleep 3\nip link set wlan0 down\nsleep 1\n"
                + "/vendor/bin/hw/mfgloader\nsleep 2\nip link set wlan0 up\nsleep 1\ncat /sys/module/dhd/parameters/info_string", 45);
        if (!o.contains("WLTEST")) throw new IOException("the Wi-Fi chip would not load its test firmware");
    }

    private String gain(Gain g) {
        StringBuilder s = new StringBuilder();
        for (int core = 0; core <= 0x200; core += 0x200)
            s.append(String.format("%s phywr 0x%x 0x%x\n%s phywr 0x%x 0x%x\n%s phywr 0x%x 0x%x\n",
                    wlx, 0x730 + core, g.stages, wlx, 0x734 + core, g.r734, wlx, 0x722 + core, g.override));
        return s.toString();
    }

    private void prepare(Gain g) throws IOException, InterruptedException {
        String o = root("pkill -f '^" + wlx + " bands '\n" + wlx + " down\n" + wlx + " setint chanspec " + Core.BASE + "\n" + wlx + " setint mpc 0\n"
                + wlx + " up\n" + wlx + " cmdsetint 116 1\n" + wlx + " setint ocl_enable 0\n" + gain(g)
                + "echo \"CHAN $(" + wlx + " getint chanspec)\"\necho \"OCL $(" + wlx + " getint ocl_enable)\"\n"
                + "echo \"GAIN $(" + wlx + " phyrd 0x730 0x930 | tr '\\n' ' ')\"", 20);
        String chan = "", ocl = "", gain = "";
        for (String l : o.split("\n")) {
            if (l.startsWith("CHAN ")) chan = l.substring(5);
            if (l.startsWith("OCL ")) ocl = l.substring(4);
            if (l.startsWith("GAIN ")) gain = l.substring(5);
        }
        String[] c = gain.trim().split("\\s+");      // register value value, twice
        String want = Integer.toHexString(g.stages);
        if (!chan.startsWith(Core.BASE + " ") || !ocl.startsWith("0 ") || c.length != 6 || !c[1].equals(want) || !c[4].equals(want)) {
            Log.w(TAG, "prepare: " + o);
            throw new IOException("the Wi-Fi chip did not accept the receiver settings");
        }
    }

    /** Reads until stopped; returns why it ended. */
    private String stream(Map<Integer, int[]> hops, Gain g) throws IOException, InterruptedException {
        Process p = new ProcessBuilder(su, "-c", "exec " + wlx + " bands 4 86400 8 1" + Core.specs(hops)).redirectErrorStream(true).start();
        scan = p;
        int good = 0, lost = 0;
        String odd = "the receiver stopped sending readings";
        Thread dog = watchdog(p);
        try (BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream(), StandardCharsets.UTF_8))) {
            if (stop || restart) return "";
            for (String l; (l = r.readLine()) != null; ) {
                Core.Reading x = Core.parse(l, hops, g.offset);
                if (x != null) {
                    beat = System.nanoTime();
                    if (good++ == 0) out.onState(State.LISTENING, "");
                    out.onReading(x);
                } else if (l.contains("err lo")) {       // one step did not lock and gave no reading
                    if (++lost > 20 + good / 10) return "the tuner keeps failing to lock";
                } else if (l.contains("err")) {
                    odd = l;
                }
            }
        } catch (IOException e) {
            if (!stop && !restart) odd = "the receiver was cut off";
        } finally {
            dog.interrupt();
            p.destroy();
            scan = null;
        }
        return odd;
    }

    private volatile long beat;

    /** Ends the scan if readings dry up, so it gets restarted. */
    private Thread watchdog(Process p) {
        beat = System.nanoTime();
        Thread t = new Thread(() -> {
            try {
                while (System.nanoTime() - beat < 3_000_000_000L) Thread.sleep(500);
                Log.w(TAG, "no readings for 3 s");
                p.destroy();
            } catch (InterruptedException ignored) { }
        });
        t.setDaemon(true); t.start();
        return t;
    }
}
