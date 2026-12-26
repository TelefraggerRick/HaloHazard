package fpv.racetimer;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.ToneGenerator;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import android.util.Log;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Everything the app knows: pilots, settings, the race, and the receiver. Lives as long as the process. */
final class Timer implements Radio.Listener {
    static final class Pilot {
        String name; int channel;                  // Raceband 1-8
        double enter = -45, exit = -51;
        final List<Core.Pass> passes = new ArrayList<>();
        volatile double level = Core.FLOOR;
        volatile long flashAt;                     // uptime ms of the last crossing
        int mhz() { return Core.RACEBAND[channel - 1]; }
        int laps() { return Math.max(0, passes.size() - 1); }
        long lap(int i) { return passes.get(i).tUs - passes.get(i - 1).tUs; }
        long lastLap() { return laps() == 0 ? 0 : lap(passes.size() - 1); }
        long bestLap() { long b = 0; for (int i = 1; i < passes.size(); i++) if (b == 0 || lap(i) < b) b = lap(i); return b; }
    }
    enum Race { IDLE, COUNTDOWN, RUNNING, DONE }
    interface Measured { void done(double highest, boolean set); }

    private static Timer instance;
    static synchronized Timer get(Context c) { return instance == null ? instance = new Timer(c.getApplicationContext()) : instance; }

    private final Context app;
    private final SharedPreferences prefs;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final TextToSpeech tts;
    private ToneGenerator tone;
    private boolean ttsReady;
    Runnable changed = () -> { };                  // the screen, while it is open

    // Settings
    boolean voice, countdown;
    double minLap, shadow;
    Radio.Gain gain;

    final List<Pilot> pilots = new ArrayList<>();
    volatile Radio.State state = Radio.State.OFF;
    volatile String detail = "";
    volatile Race race = Race.IDLE;
    volatile long goUs, endUs;
    private long startedAt;                        // wall clock, names the saved race
    volatile int secondsLeft;
    volatile double rate;                          // full rounds a second
    volatile long clippedAt;
    private Radio radio;
    private boolean service;
    final Remote remote;
    private Core.Engine engine;
    private volatile int hopCount = 1;
    private long rateFrom; private int rateN;
    private Pilot measuring; private double measured; private final double[] recent = new double[3]; private int recentN;

    private Timer(Context app) {
        this.app = app;
        prefs = app.getSharedPreferences("timer", Context.MODE_PRIVATE);
        load();
        remote = new Remote(app, this, prefs);
        tts = new TextToSpeech(app, status -> {
            ttsReady = status == TextToSpeech.SUCCESS;
            if (!ttsReady) Log.w("RaceTimer", "no speech engine");
        });
        tts.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
    }

    // ---- settings ----

    private void load() {
        voice = prefs.getBoolean("voice", true);
        countdown = prefs.getBoolean("countdown", true);
        minLap = prefs.getFloat("minLap", 3f);
        shadow = prefs.getFloat("shadow", 20f);
        try { gain = Radio.Gain.valueOf(prefs.getString("gain", "LOW")); } catch (IllegalArgumentException e) { gain = Radio.Gain.LOW; }
        try {
            JSONArray a = new JSONArray(prefs.getString("pilots", "[]"));
            for (int i = 0; i < a.length(); i++) {
                JSONObject o = a.getJSONObject(i); Pilot p = new Pilot();
                p.name = o.getString("name"); p.channel = o.getInt("channel"); p.enter = o.getDouble("enter"); p.exit = o.getDouble("exit");
                pilots.add(p);
            }
        } catch (JSONException e) { Log.w("RaceTimer", "saved pilots unreadable", e); }
        if (pilots.isEmpty()) { Pilot p = new Pilot(); p.name = "Pilot 1"; p.channel = 8; pilots.add(p); }
    }

    /** Saves, and applies the change to the receiver at once. */
    synchronized void save(boolean retune) {
        JSONArray a = new JSONArray();
        try {
            for (Pilot p : pilots) a.put(new JSONObject().put("name", p.name).put("channel", p.channel).put("enter", p.enter).put("exit", p.exit));
        } catch (JSONException e) { throw new IllegalStateException(e); }
        prefs.edit().putBoolean("voice", voice).putBoolean("countdown", countdown).putFloat("minLap", (float) minLap)
                .putFloat("shadow", (float) shadow).putString("gain", gain.name()).putString("pilots", a.toString()).apply();
        if (!racing()) resetEngine();
        if (retune && radio != null) radio.restart();
        ui.post(changed);
    }

    /** Lowest free Raceband channel, or 0. */
    synchronized int freeChannel() {
        for (int c = 1; c <= 8; c++) if (byChannel(c) == null) return c;
        return 0;
    }
    /** On the lowest free channel; null when all are used. */
    Pilot addPilot() {
        Pilot p = new Pilot(); p.channel = freeChannel(); if (p.channel == 0) return null;
        synchronized (this) {
            int n = pilots.size() + 1; p.name = "Pilot " + n;
            for (boolean taken = true; taken; ) { taken = false; for (Pilot q : pilots) if (q.name.equals(p.name)) { taken = true; p.name = "Pilot " + ++n; break; } }
            pilots.add(p);
        }
        save(true); return p;
    }
    synchronized Pilot byChannel(int c) { for (Pilot p : pilots) if (p.channel == c) return p; return null; }

    // ---- receiver ----

    void receiverOn() { launch(true); }

    /** For when the app was closed while listening and Wi-Fi is still off. */
    void wifiBack() { launch(false); }

    private synchronized void launch(boolean listen) {
        if (radio != null) return;
        resetEngine();
        state = Radio.State.STARTING; detail = "";
        radio = new Radio(app.getApplicationInfo().nativeLibraryDir, this);
        if (!listen) radio.stop();
        new Thread(radio, "radio").start();
        ui.post(changed);
    }

    synchronized void receiverOff() { if (radio != null) radio.stop(); }

    @Override public void onState(Radio.State s, String d) {
        synchronized (this) {
            state = s; detail = d;
            if (s != Radio.State.LISTENING) for (Pilot p : pilots) p.level = Core.FLOOR;
            if (s == Radio.State.OFF || s == Radio.State.NO_ROOT || s == Radio.State.FAILED) {
                radio = null;
                if (s == Radio.State.FAILED && race == Race.RUNNING) say("Timer stopped. Check the phone.");
            }
            keepAlive();
        }
        ui.post(changed);
    }

    boolean receiving() { return state == Radio.State.LOADING || state == Radio.State.LISTENING || radio != null && service; }

    /** Runs the foreground service while the receiver or the remote control is on. */
    synchronized void keepAlive() {
        boolean need = receiving() || remote.on();
        if (need && !service) try {
            app.startForegroundService(new Intent(app, TimerService.class)); service = true;
        } catch (IllegalStateException e) { Log.w("RaceTimer", "app already in the background", e); }
        else if (need) TimerService.refresh(app);
        else if (service) {
            service = false;
            // A service must show its notification before it may be stopped, so leave it a moment.
            ui.postDelayed(() -> { if (!service) app.stopService(new Intent(app, TimerService.class)); }, 1500);
        }
    }

    @Override public synchronized Map<Integer, int[]> hops() {
        List<Integer> f = new ArrayList<>();
        for (Pilot p : pilots) f.add(p.mhz());
        Map<Integer, int[]> h = Core.plan(f);
        hopCount = h.size(); rateFrom = 0;
        return h;
    }
    @Override public synchronized Radio.Gain gain() { return gain; }

    @Override public synchronized void onReading(Core.Reading r) {
        if (rateFrom == 0) { rateFrom = r.tUs; rateN = 0; }
        else if (++rateN >= 100) { rate = rateN * 1e6 / (r.tUs - rateFrom) / hopCount; rateFrom = r.tUs; rateN = 0; }
        if (r.stale) return;
        if (r.peak >= 4000) clippedAt = r.tUs;
        for (int i = 0; i < r.freqs.length; i++) for (Pilot p : pilots) if (p.mhz() == r.freqs[i]) {
            p.level = r.dbm[i];
            if (p == measuring) {
                recent[recentN++ % 3] = r.dbm[i];
                if (recentN >= 3) { double[] s = recent.clone(); Arrays.sort(s); measured = Math.max(measured, s[1]); }
            }
        }
        for (Core.Pass x : engine.push(r)) ui.post(() -> crossed(x));
    }

    private void resetEngine() {
        engine = new Core.Engine(3, shadow);
        for (Pilot p : pilots) engine.add(p.mhz(), p.enter, p.exit, minLap);
    }

    /** Sets a pilot's trigger from the strongest signal of the next few seconds. */
    void measure(Pilot p, int seconds, Measured then) {
        synchronized (this) { measuring = p; measured = Core.FLOOR; recentN = 0; }
        ui.postDelayed(() -> {
            double top; boolean ok;
            synchronized (this) {
                if (measuring != p) return;
                top = measured; measuring = null;
                ok = top - 18 >= gain.noise + 6;       // same rule as fpvtimer: 12 and 18 dB below the gate level
                if (ok) { p.enter = Math.round(top - 12); p.exit = Math.round(top - 18); save(false); }
            }
            then.done(top, ok);
        }, seconds * 1000L);
    }
    synchronized Pilot measuring() { return measuring; }
    long startedAt() { return startedAt; }
    synchronized double measuredSoFar() { return measured; }
    synchronized void cancelMeasure() { measuring = null; }

    // ---- race ----

    boolean racing() { return race == Race.COUNTDOWN || race == Race.RUNNING; }

    void startRace() {
        if (racing()) return;
        synchronized (this) { for (Pilot p : pilots) p.passes.clear(); }
        if (!countdown) { go(); return; }
        race = Race.COUNTDOWN; secondsLeft = 6; tick();
    }

    private void tick() {
        if (race != Race.COUNTDOWN) return;
        if (--secondsLeft == 0) { go(); return; }
        if (secondsLeft <= 3) beep(ToneGenerator.TONE_PROP_BEEP, 120);
        changed.run();
        ui.postDelayed(this::tick, 1000);
    }

    private void go() {
        synchronized (this) {
            resetEngine();
            goUs = System.nanoTime() / 1000; startedAt = System.currentTimeMillis();     // same clock as the scanner
            race = Race.RUNNING;
        }
        beep(ToneGenerator.TONE_DTMF_D, 700);
        changed.run();
    }

    void stopRace() {
        if (race == Race.COUNTDOWN) { race = Race.IDLE; changed.run(); return; }
        if (race != Race.RUNNING) return;
        endUs = System.nanoTime() / 1000; race = Race.DONE;
        synchronized (this) { resetEngine(); }
        saveRace();
        beep(ToneGenerator.TONE_PROP_BEEP2, 300);
        changed.run();
    }

    private void crossed(Core.Pass x) {
        Pilot p = null;
        synchronized (this) { for (Pilot q : pilots) if (q.mhz() == x.mhz) p = q; }
        if (p == null) return;
        p.flashAt = android.os.SystemClock.uptimeMillis();
        if (race == Race.RUNNING && x.tUs >= goUs) {
            synchronized (this) { p.passes.add(x); }
            beep(ToneGenerator.TONE_PROP_ACK, 120);
            say(p.laps() == 0 ? p.name : p.name + ", " + spoken(p.lastLap()));
            saveRace();
        }
        changed.run();
    }

    private static String spoken(long us) {
        double s = Math.round(us / 1e5) / 10.0; int m = (int) (s / 60);
        return m == 0 ? String.format(Locale.ROOT, "%.1f", s) : String.format(Locale.ROOT, "%d minute%s %.1f", m, m == 1 ? "" : "s", s - 60 * m);
    }

    boolean silent() { return app.getSystemService(AudioManager.class).getStreamVolume(AudioManager.STREAM_MUSIC) == 0; }

    private void say(String s) { if (voice && ttsReady) tts.speak(s, TextToSpeech.QUEUE_ADD, null, s); }

    private void beep(int kind, int ms) {
        try {
            if (tone == null) tone = new ToneGenerator(AudioManager.STREAM_MUSIC, 100);
            tone.startTone(kind, ms);
        } catch (RuntimeException e) { Log.w("RaceTimer", "no tone", e); tone = null; }
    }

    // ---- saved races ----

    private File folder() { File f = new File(app.getFilesDir(), "races"); f.mkdirs(); return f; }

    /** Written again after every crossing, so a dead battery loses nothing. */
    private synchronized void saveRace() {
        try {
            JSONArray ps = new JSONArray(); int n = 0;
            for (Pilot p : pilots) {
                JSONArray t = new JSONArray(); JSONArray k = new JSONArray();
                for (Core.Pass x : p.passes) { t.put(x.tUs - goUs); k.put(Math.round(x.peak * 10) / 10.0); n++; }
                ps.put(new JSONObject().put("name", p.name).put("channel", p.channel).put("passes_us", t).put("peaks", k));
            }
            if (n == 0) return;
            Files.write(new File(folder(), startedAt + ".json").toPath(),
                    new JSONObject().put("started", startedAt).put("pilots", ps).toString().getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) { Log.e("RaceTimer", "could not save the race", e); }
    }

    List<File> races() {
        File[] f = folder().listFiles((d, n) -> n.endsWith(".json"));
        if (f == null) return new ArrayList<>();
        Arrays.sort(f, (a, b) -> b.getName().compareTo(a.getName()));
        return new ArrayList<>(Arrays.asList(f));
    }

    /** One line for each crossing, for a spreadsheet. */
    static String csv(JSONObject race) throws JSONException {
        StringBuilder s = new StringBuilder("pilot,channel,lap,lap_s,since_start_s,peak_dbm\n");
        JSONArray ps = race.getJSONArray("pilots");
        for (int i = 0; i < ps.length(); i++) {
            JSONObject p = ps.getJSONObject(i); JSONArray t = p.getJSONArray("passes_us"), k = p.getJSONArray("peaks");
            for (int j = 0; j < t.length(); j++)
                s.append(String.format(Locale.ROOT, "\"%s\",R%d,%d,%s,%.3f,%.1f\n", p.getString("name").replace("\"", "\"\""), p.getInt("channel"), j,
                        j == 0 ? "" : String.format(Locale.ROOT, "%.3f", (t.getLong(j) - t.getLong(j - 1)) / 1e6), t.getLong(j) / 1e6, k.getDouble(j)));
        }
        return s.toString();
    }
}
