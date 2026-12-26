package fpv.racetimer;

import android.annotation.SuppressLint;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothServerSocket;
import android.bluetooth.BluetoothSocket;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The link to the desktop app: Bluetooth serial (RFCOMM), encrypted, paired computers only.
 *  Both sides send one JSON object a line. The phone sends {"state":...} several times a second and
 *  answers every {"id":n,"do":...} with {"reply":n}, plus "error" or "data". */
final class Remote {
    static final UUID SERVICE = UUID.fromString("7a9c1f0e-5b1d-4f0e-9c56-2f6d0b8e5a11");      // same in desktop/RaceTimer.cs
    static final String PERMISSION = "android.permission.BLUETOOTH_CONNECT";
    private static final String TAG = "RaceTimer";
    private static final int EVERY_MS = 150, MAX_LINE = 8192, MAX_CLIENTS = 4;

    private final Context app;
    private final Timer timer;
    private final SharedPreferences prefs;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final List<Client> clients = new CopyOnWriteArrayList<>();
    private volatile boolean on;
    private volatile Closeable radio, cable;
    private volatile boolean waiting;
    private volatile JSONObject measured; private int measureId;

    Remote(Context app, Timer timer, SharedPreferences prefs) { this.app = app; this.timer = timer; this.prefs = prefs; }

    boolean on() { return on; }
    boolean wanted() { return prefs.getBoolean("remote", false); }
    boolean permitted() { return app.checkSelfPermission(PERMISSION) == PackageManager.PERMISSION_GRANTED; }
    private BluetoothAdapter adapter() { return app.getSystemService(BluetoothManager.class).getAdapter(); }

    /** One line for the screen. */
    String status() {
        StringBuilder s = new StringBuilder();
        for (Client c : clients) s.append(s.length() == 0 ? "Connected to " : ", ").append(c.name);
        if (s.length() > 0) return s.toString();
        if (!permitted()) return "Allow Nearby devices for Race Timer, so a laptop can connect.";
        BluetoothAdapter a = adapter();
        if (a == null || !a.isEnabled()) return "Bluetooth is off. Switch it on.";
        return waiting ? "Ready. Waiting for a laptop." : "Starting";
    }

    // ---- on and off ----

    synchronized void start() {
        if (on) return;
        on = true; prefs.edit().putBoolean("remote", true).apply();
        run("bluetooth link", this::bluetooth); run("cable link", this::cable);
        timer.keepAlive();
    }

    synchronized void stop() {
        if (!on) return;
        on = false; prefs.edit().putBoolean("remote", false).apply();
        close(radio); close(cable); for (Client c : clients) c.close();
        timer.keepAlive();
    }

    private static void run(String name, Runnable r) { Thread t = new Thread(r, name); t.setDaemon(true); t.start(); }
    private static void close(Closeable c) { if (c != null) try { c.close(); } catch (IOException ignored) { } }

    /** Waits for laptops, and starts again when Bluetooth is switched off and on. */
    @SuppressLint("MissingPermission")
    private void bluetooth() {
        while (on) {
            BluetoothAdapter a = adapter();
            if (a != null && a.isEnabled() && permitted()) try (BluetoothServerSocket s = a.listenUsingRfcommWithServiceRecord("Race Timer", SERVICE)) {
                radio = s; waiting = true;
                while (on) {
                    BluetoothSocket c = s.accept(); String n = c.getRemoteDevice().getName();
                    admit(new Client(n == null ? "laptop" : n, c, c.getInputStream(), c.getOutputStream()));
                }
            } catch (IOException | SecurityException e) { if (on) Log.i(TAG, "bluetooth link: " + e.getMessage()); }
            waiting = false; radio = null;
            try { Thread.sleep(2000); } catch (InterruptedException e) { return; }
        }
    }

    /** The same link over a USB cable, for `adb forward tcp:9000 localabstract:racetimer`. Only adb may use it, no other app. */
    private void cable() {
        try (LocalServerSocket s = new LocalServerSocket("racetimer")) {
            cable = () -> { try (LocalSocket wake = new LocalSocket()) { wake.connect(s.getLocalSocketAddress()); } };      // close() alone does not end accept()
            while (on) {
                LocalSocket c = s.accept(); int uid = c.getPeerCredentials().getUid();
                if (on && (uid == 2000 || uid == 0)) admit(new Client("USB cable", c, c.getInputStream(), c.getOutputStream())); else c.close();
            }
        } catch (IOException e) { Log.i(TAG, "cable link: " + e.getMessage()); }
        cable = null;
    }

    private void admit(Client c) {
        if (!on) { c.close(); return; }
        if (clients.size() >= MAX_CLIENTS) clients.get(0).close();      // most likely one that went out of range
        clients.add(c); Log.i(TAG, "link open"); run("link in", c::listen); run("link out", c::tell);
    }

    // ---- one connected computer ----

    private final class Client {
        final String name; private final Closeable socket; private final InputStream in; private final OutputStream out;
        private volatile boolean open = true;
        Client(String name, Closeable socket, InputStream in, OutputStream out) { this.name = name; this.socket = socket; this.in = new BufferedInputStream(in); this.out = out; }

        void close() { open = false; clients.remove(this); Remote.close(socket); }

        private void send(JSONObject o) throws IOException {
            byte[] b = (o + "\n").getBytes(StandardCharsets.UTF_8);
            synchronized (out) { out.write(b); out.flush(); }
        }

        void tell() {
            try {
                while (open) { send(new JSONObject().put("state", state())); Thread.sleep(EVERY_MS); }
            } catch (IOException | InterruptedException ignored) {      // out of range, or the laptop closed the app
            } catch (Exception e) { Log.e(TAG, "link", e); }
            close();
        }

        void listen() {
            try {
                for (String l; open && (l = line()) != null; ) {
                    JSONObject o, r = new JSONObject();
                    try { o = new JSONObject(l); r.put("reply", o.getInt("id")); } catch (JSONException e) { Log.w(TAG, "link: not understood"); continue; }
                    try { Object d = answer(o); if (d != null) r.put("data", d); }
                    catch (Refused e) { r.put("error", e.getMessage()); }
                    catch (JSONException e) { r.put("error", "The phone did not understand that. Use the same version on both sides."); }
                    send(r);
                }
            } catch (IOException ignored) {
            } catch (Exception e) { Log.e(TAG, "link", e); }
            close();
        }

        private String line() throws IOException {
            ByteArrayOutputStream b = new ByteArrayOutputStream();
            for (int c; (c = in.read()) != '\n'; ) {
                if (c < 0) return null;
                if (b.size() >= MAX_LINE) throw new IOException("line too long");
                b.write(c);
            }
            return new String(b.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    // ---- what the desktop app shows ----

    private JSONObject state() throws JSONException {
        synchronized (timer) {
            long now = System.nanoTime() / 1000, up = android.os.SystemClock.uptimeMillis();
            JSONArray ps = new JSONArray();
            for (Timer.Pilot p : timer.pilots) {
                JSONArray t = new JSONArray(); for (Core.Pass x : p.passes) t.put((x.tUs - timer.goUs) / 1000);
                ps.put(new JSONObject().put("name", p.name).put("channel", p.channel).put("enter", p.enter).put("exit", p.exit)
                        .put("level", Math.round(p.level * 10) / 10.0).put("flash", p.flashAt == 0 ? -1 : up - p.flashAt).put("passes", t));
            }
            Timer.Race r = timer.race; Timer.Pilot m = timer.measuring();
            JSONObject o = new JSONObject().put("receiver", timer.state.name()).put("detail", timer.detail).put("rate", Math.round(timer.rate))
                    .put("clipped", timer.clippedAt != 0 && now - timer.clippedAt < 3_000_000).put("race", r.name()).put("left", timer.secondsLeft)
                    .put("elapsed", r == Timer.Race.RUNNING ? (now - timer.goUs) / 1000 : r == Timer.Race.DONE ? (timer.endUs - timer.goUs) / 1000 : 0)
                    .put("started", timer.startedAt()).put("pilots", ps).put("voice", timer.voice).put("countdown", timer.countdown)
                    .put("minLap", timer.minLap).put("shadow", timer.shadow).put("gain", timer.gain.name());
            if (m != null) o.put("measuring", new JSONObject().put("channel", m.channel).put("top", timer.measuredSoFar()));
            if (measured != null) o.put("measured", measured);
            return o;
        }
    }

    private JSONArray races() throws JSONException {
        JSONArray a = new JSONArray();
        for (File f : timer.races()) try {
            JSONObject o = read(f); JSONArray ps = o.getJSONArray("pilots"); int laps = 0;
            for (int i = 0; i < ps.length(); i++) laps += Math.max(0, ps.getJSONObject(i).getJSONArray("passes_us").length() - 1);
            a.put(new JSONObject().put("race", f.getName().replace(".json", "")).put("started", o.getLong("started")).put("pilots", ps.length()).put("laps", laps));
        } catch (IOException | JSONException e) { Log.w(TAG, "skipping " + f, e); }
        return a;
    }
    private static JSONObject read(File f) throws IOException, JSONException { return new JSONObject(new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8)); }

    // ---- what the desktop app may do ----

    private static final class Refused extends Exception { Refused(String why) { super(why); } }

    private Object answer(JSONObject o) throws JSONException, Refused {
        String what = o.getString("do");
        if (what.equals("races")) return races();
        if (what.equals("csv")) {
            for (File f : timer.races()) if (f.getName().equals(o.getString("race") + ".json"))
                try { return Timer.csv(read(f)); } catch (IOException e) { throw new Refused("That race can't be read."); }
            throw new Refused("That race is gone.");
        }
        onScreenThread(() -> { act(what, o); return null; });
        return null;
    }

    private void onScreenThread(Callable<Void> job) throws Refused, JSONException {
        FutureTask<Void> f = new FutureTask<>(job); ui.post(f);
        try { f.get(5, TimeUnit.SECONDS); }
        catch (ExecutionException e) {
            if (e.getCause() instanceof Refused) throw (Refused) e.getCause();
            if (e.getCause() instanceof JSONException) throw (JSONException) e.getCause();
            Log.e(TAG, "remote action", e.getCause()); throw new Refused("The phone could not do that.");
        } catch (Exception e) { throw new Refused("The phone is too busy. Try again."); }
    }

    private static double within(JSONObject o, String key, String name, double lo, double hi) throws JSONException, Refused {
        double v = o.getDouble(key);
        if (!(v >= lo && v <= hi)) throw new Refused(name + " must be between " + Math.round(lo) + " and " + Math.round(hi) + ".");
        return Math.round(v);
    }
    private Timer.Pilot pilot(JSONObject o) throws JSONException, Refused {
        Timer.Pilot p = timer.byChannel(o.getInt("channel"));
        if (p == null) throw new Refused("That pilot was changed on the phone.");
        return p;
    }
    private void idle() throws Refused { if (timer.racing()) throw new Refused("Stop the race first."); }
    private void listening() throws Refused { if (timer.state != Radio.State.LISTENING) throw new Refused("Turn on the receiver first."); }

    private void act(String what, JSONObject o) throws JSONException, Refused {
        switch (what) {
            case "receiver_on": timer.receiverOn(); break;
            case "receiver_off": idle(); timer.receiverOff(); break;
            case "start": idle(); listening(); timer.startRace(); break;
            case "stop": timer.stopRace(); break;
            case "add": idle(); if (timer.addPilot() == null) throw new Refused("All eight channels are in use."); break;
            case "remove": { idle(); Timer.Pilot p = pilot(o);
                if (timer.pilots.size() < 2) throw new Refused("Keep at least one pilot.");
                synchronized (timer) { timer.pilots.remove(p); } timer.save(true); break; }
            case "pilot": { Timer.Pilot p = pilot(o); String n = o.getString("name").trim();
                double enter = within(o, "enter", "The trigger level", -75, -15); int c = (int) within(o, "newChannel", "The channel", 1, 8);
                if (n.isEmpty() || n.length() > 30) throw new Refused("The name must be 1 to 30 characters.");
                boolean moved = c != p.channel;
                if (moved) { idle(); if (timer.byChannel(c) != null) throw new Refused("R" + c + " is already in use."); }
                synchronized (timer) { p.name = n; p.channel = c; if (enter != Math.round(p.enter)) { p.enter = enter; p.exit = enter - 6; } }
                timer.save(moved); break; }
            case "measure": { Timer.Pilot p = pilot(o); listening();
                if (timer.measuring() != null) throw new Refused("The phone is already measuring.");
                int id = ++measureId, c = p.channel;
                timer.measure(p, 5, (top, ok) -> {
                    try { measured = new JSONObject().put("id", id).put("channel", c).put("top", top).put("ok", ok).put("enter", p.enter); } catch (JSONException e) { Log.w(TAG, "measure", e); }
                });
                break; }
            case "cancel_measure": timer.cancelMeasure(); break;
            case "settings": {
                double lap = within(o, "minLap", "The shortest lap", 1, 60), sh = within(o, "shadow", "The spill setting", 5, 40);
                boolean v = o.getBoolean("voice"), cd = o.getBoolean("countdown"); Radio.Gain g;
                try { g = Radio.Gain.valueOf(o.getString("gain")); } catch (IllegalArgumentException e) { throw new Refused("Unknown gain."); }
                boolean retune = g != timer.gain; if (retune) idle();
                synchronized (timer) { timer.minLap = lap; timer.shadow = sh; timer.voice = v; timer.countdown = cd; timer.gain = g; }
                timer.save(retune); break; }
            default: throw new Refused("The phone does not know that command. Use the same version on both sides.");
        }
    }
}
