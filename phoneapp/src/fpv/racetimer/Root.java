package fpv.racetimer;

import android.util.Log;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.TimeUnit;

/** Runs shell scripts as root. */
final class Root {
    private static final String[] SU = {"su", "/system_ext/bin/su", "/system/bin/su"};
    /** The `su` that works, after find(). */
    String su;

    boolean find() throws InterruptedException {
        for (String s : SU) {
            su = s;
            try {
                if (run("id -u", 20).trim().equals("0")) return true;
            } catch (IOException e) {
                Log.i("RaceTimer", s + ": " + e.getMessage());
            }
        }
        return false;
    }

    /** Runs a script and returns everything it prints. */
    String run(String script, int seconds) throws IOException, InterruptedException {
        Process p = new ProcessBuilder(su).redirectErrorStream(true).start();
        StringBuilder text = new StringBuilder();
        Thread reader = new Thread(() -> {
            try (BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream(), StandardCharsets.UTF_8))) {
                for (String l; (l = r.readLine()) != null; ) synchronized (text) { text.append(l).append('\n'); }
            } catch (IOException ignored) { }
        });
        reader.start();
        try (OutputStream o = p.getOutputStream()) {
            o.write((script + "\nexit\n").getBytes(StandardCharsets.UTF_8));
        }
        if (!p.waitFor(seconds, TimeUnit.SECONDS)) { p.destroy(); throw new IOException("the phone took too long to answer"); }
        reader.join(1000);
        synchronized (text) { return text.toString(); }
    }
}
