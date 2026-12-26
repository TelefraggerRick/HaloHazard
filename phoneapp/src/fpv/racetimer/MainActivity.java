package fpv.racetimer;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Bundle;
import android.os.PowerManager;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.DateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.function.DoubleConsumer;
import java.util.function.DoubleFunction;
import org.json.JSONArray;
import org.json.JSONObject;

public final class MainActivity extends Activity {
    private static final String ROOT_APP = "df.root", KSU = "me.weishu.kernelsu", TURN_ON = "turn_on";
    private Timer timer;
    private float dp;
    private TextView status, clock, problemTitle, problemText;
    private Button problemButton, problemButton2, main, add;
    private LinearLayout problem, rows;
    private ScrollView scroll;
    private boolean visible;
    private long statusAt;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        timer = Timer.get(this);
        dp = getResources().getDisplayMetrics().density;
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        LinearLayout page = column(); page.setBackgroundColor(getColor(R.color.page));
        page.setOnApplyWindowInsetsListener((v, in) -> {
            android.graphics.Insets i = in.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            v.setPadding(i.left, i.top, i.right, i.bottom); return WindowInsets.CONSUMED;
        });

        LinearLayout head = new LinearLayout(this); head.setGravity(Gravity.CENTER_VERTICAL); head.setPadding(px(20), px(8), px(8), 0);
        status = text(14, R.color.soft, false); head.addView(status, weight());
        head.addView(flat("Races", v -> races())); head.addView(flat("Settings", v -> settings()));
        page.addView(head);

        clock = text(76, R.color.ink, true); clock.setPadding(px(20), 0, px(20), px(4)); clock.setIncludeFontPadding(false);
        clock.setAutoSizeTextTypeUniformWithConfiguration(40, 76, 2, android.util.TypedValue.COMPLEX_UNIT_SP); clock.setMaxLines(1);
        clock.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);      // changes ten times a second
        page.addView(clock, new LinearLayout.LayoutParams(-1, px(96)));

        scroll = new ScrollView(this); LinearLayout body = column(); body.setPadding(px(12), 0, px(12), 0); scroll.addView(body);
        scroll.addOnLayoutChangeListener((v, l, top, right, bottom, ol, ot, or, ob) -> { if (bottom - top != ob - ot) v.post(this::fit); });
        problem = column(); problem.setPadding(px(8), px(4), px(8), px(20));
        problemTitle = text(22, R.color.ink, false); problemTitle.setTypeface(Typeface.create("sans-serif-medium", 0));
        problemText = text(16, R.color.soft, false); problemText.setPadding(0, px(6), 0, px(14)); problemText.setLineSpacing(0, 1.15f);
        problemButton = solid(R.color.ink, R.color.page); problemButton2 = solid(R.color.track, R.color.ink);
        problem.addView(problemTitle); problem.addView(problemText); problem.addView(problemButton, new LinearLayout.LayoutParams(-1, px(56)));
        LinearLayout.LayoutParams l2 = new LinearLayout.LayoutParams(-1, px(56)); l2.topMargin = px(8); problem.addView(problemButton2, l2);
        body.addView(problem);
        rows = column(); body.addView(rows);
        add = flat("Add pilot", v -> addPilot()); body.addView(add, new LinearLayout.LayoutParams(-2, px(48)));
        page.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));

        main = solid(R.color.go, R.color.on_go); main.setTextSize(20);
        LinearLayout.LayoutParams m = new LinearLayout.LayoutParams(-1, px(68)); m.setMargins(px(12), px(8), px(12), px(12)); page.addView(main, m);
        main.setOnClickListener(v -> {
            if (timer.race == Timer.Race.RUNNING) confirm("Stop the race?", "The laps so far are saved.", "Stop race", timer::stopRace);
            else if (timer.race == Timer.Race.COUNTDOWN) timer.stopRace();
            else { if (timer.silent()) Toast.makeText(this, "Media volume is at 0, so laps won't be heard", Toast.LENGTH_LONG).show(); timer.startRace(); }
        });
        setContentView(page);
        buildRows();
        if (getPreferences(MODE_PRIVATE).getBoolean(TURN_ON, false)) {
            getPreferences(MODE_PRIVATE).edit().remove(TURN_ON).commit(); timer.receiverOn();
        }
        if (timer.remote.wanted()) timer.remote.start();
    }

    @Override protected void onStart() {
        super.onStart(); visible = true;
        timer.changed = this::refresh; refresh(); frame.run();
    }
    @Override protected void onStop() { visible = false; timer.changed = () -> { }; super.onStop(); }

    private final Runnable frame = new Runnable() {
        @Override public void run() {
            if (!visible) return;
            getWindow().getDecorView().removeCallbacks(this);
            drawClock();
            for (int i = 0; i < rows.getChildCount(); i++) rows.getChildAt(i).invalidate();
            getWindow().getDecorView().postDelayed(this, 50);
        }
    };

    private void drawClock() {
        String s = "0:00.0";
        if (timer.race == Timer.Race.COUNTDOWN) s = String.valueOf(timer.secondsLeft);
        else if (timer.race != Timer.Race.IDLE) {
            long t = ((timer.race == Timer.Race.RUNNING ? System.nanoTime() / 1000 : timer.endUs) - timer.goUs) / 100_000;
            s = String.format(Locale.ROOT, "%d:%02d.%d", t / 600, t / 10 % 60, t % 10);
        }
        if (!s.contentEquals(clock.getText())) clock.setText(s);
        clock.setTextColor(getColor(timer.race == Timer.Race.IDLE ? R.color.faint : R.color.ink));
        boolean on = timer.state == Radio.State.LISTENING;
        String now = !on ? "Receiver off" : System.nanoTime() / 1000 - timer.clippedAt < 3_000_000 && timer.clippedAt != 0 ? "Signal too strong. Lower the receiver gain."
                : timer.rate == 0 ? "Listening" : "Listening, " + Math.round(timer.rate / 5) * 5 + " checks/s";
        if (timer.state == Radio.State.LOADING || timer.state == Radio.State.STARTING) now = "Starting receiver";
        if (timer.state == Radio.State.RESTORING) now = "Turning off";
        long t = android.os.SystemClock.uptimeMillis();      // the rate wobbles; do not flicker
        if (!now.contentEquals(status.getText()) && (!now.startsWith("Listening,") || t - statusAt > 3000)) { status.setText(now); statusAt = t; }
    }

    private void refresh() {
        boolean off = timer.state != Radio.State.LISTENING;
        problem.setVisibility(off ? View.VISIBLE : View.GONE);
        problemButton.setVisibility(View.VISIBLE); problemButton2.setVisibility(View.GONE);
        switch (timer.state) {
            case OFF: ask("Turn on the receiver", timer.detail.equals(Radio.NO_WIFI) ? "Normal Wi-Fi did not come back. Restart the phone if you need it, then run DFRoot again before the next race."
                    : "The timer listens through this phone's Wi-Fi chip. Wi-Fi is off while it listens and comes back when you turn the receiver off.",
                    "Turn on receiver", v -> turnOn()); break;
            case RESTORING: ask("Bringing Wi-Fi back", "This takes about 10 seconds.", null, null); break;
            case STARTING: ask("Starting the receiver", "This takes a few seconds.", null, null); break;
            case LOADING: ask("Preparing the Wi-Fi chip", "This takes about 10 seconds.", null, null); break;
            case NO_ROOT:
                ask("Root access needed", "Restarting the phone clears root. Open DFRoot and run it again. If it is already running, open KernelSU, "
                        + "find Race Timer under Superuser and switch it on.", "Try again", v -> startFresh());
                Intent i = getPackageManager().getLaunchIntentForPackage(ROOT_APP), k = getPackageManager().getLaunchIntentForPackage(KSU);
                if (i != null || k != null) {
                    problemButton2.setVisibility(View.VISIBLE); problemButton2.setText(k != null ? "Open KernelSU" : "Open DFRoot");
                    problemButton2.setOnClickListener(v -> startActivity(k != null ? k : i));
                }
                break;
            case FAILED: ask("The receiver stopped", "Reason: " + timer.detail + ". Try again. If it keeps happening, restart the phone and run DFRoot.",
                    "Try again", v -> turnOn()); break;
            default:
        }
        setShowWhenLocked(timer.racing());      // a bumped side button must not hide a running race
        Timer.Race r = timer.race;
        main.setText(r == Timer.Race.RUNNING ? "Stop race" : r == Timer.Race.COUNTDOWN ? "Cancel" : r == Timer.Race.DONE ? "Start new race" : "Start race");
        boolean stop = timer.racing();
        main.setBackgroundTintList(ColorStateList.valueOf(getColor(stop ? R.color.ink : R.color.go))); main.setTextColor(getColor(stop ? R.color.page : R.color.on_go));
        boolean can = stop || !off; main.setEnabled(can); main.setAlpha(can ? 1 : .35f);
        add.setVisibility(!timer.racing() && timer.freeChannel() != 0 ? View.VISIBLE : View.GONE);
        boolean same = rows.getChildCount() == timer.pilots.size();
        for (int i = 0; same && i < timer.pilots.size(); i++) same = ((PilotRow) rows.getChildAt(i)).pilot == timer.pilots.get(i);
        if (!same) buildRows();
        for (int i = 0; i < rows.getChildCount(); i++) ((PilotRow) rows.getChildAt(i)).describe();
        drawClock();
    }

    private void ask(String title, String body, String action, View.OnClickListener l) {
        problemTitle.setText(title); problemText.setText(body);
        if (action == null) problemButton.setVisibility(View.GONE); else { problemButton.setText(action); problemButton.setOnClickListener(l); }
    }

    private void turnOn() { askNotifications(); timer.receiverOn(); }

    private void askNotifications() {
        if (android.os.Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != android.content.pm.PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[] {"android.permission.POST_NOTIFICATIONS"}, 1);
    }

    /** Root given in KernelSU only reaches an app when it starts, so start again. */
    private void startFresh() {
        getPreferences(MODE_PRIVATE).edit().putBoolean(TURN_ON, true).commit();
        startActivity(Intent.makeRestartActivityTask(getComponentName()));
        Runtime.getRuntime().exit(0);
    }

    private void buildRows() {
        rows.removeAllViews();
        for (Timer.Pilot p : timer.pilots) {
            PilotRow r = new PilotRow(this, timer, p); r.describe();
            rows.addView(r, new LinearLayout.LayoutParams(-1, px(84)));
            r.setOnClickListener(v -> pilot(p));
        }
        fit();
    }

    /** All pilots on one screen, up to eight. */
    private void fit() {
        int n = rows.getChildCount(), gap = px(n > 5 ? 4 : 8), h = PilotRow.height(this, scroll.getHeight() - px(4), n, gap);
        for (int i = 0; i < n; i++) {
            LinearLayout.LayoutParams l = (LinearLayout.LayoutParams) rows.getChildAt(i).getLayoutParams();
            if (l.height != h || l.bottomMargin != gap) { l.height = h; l.bottomMargin = gap; rows.getChildAt(i).setLayoutParams(l); }
        }
    }

    private void addPilot() {
        Timer.Pilot p = timer.addPilot(); if (p == null) return;
        refresh(); pilot(p);
    }

    // ---- one pilot ----

    private void pilot(Timer.Pilot p) {
        LinearLayout box = column(); box.setPadding(px(24), px(8), px(24), 0);
        boolean free = !timer.racing();
        EditText name = new EditText(this); name.setText(p.name); name.setSingleLine(); name.setHint("Name"); name.setTextSize(20);
        name.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_WORDS); box.addView(name);

        int[] picked = {p.channel}; Button[] ch = new Button[8];
        if (free) {
            box.addView(label("Raceband channel"));
            for (int row = 0; row < 2; row++) {
                LinearLayout line = new LinearLayout(this);
                for (int k = 0; k < 4; k++) {
                    int c = row * 4 + k + 1; Button t = solid(R.color.key, R.color.ink); ch[c - 1] = t; t.setText("R" + c);
                    Timer.Pilot owner = timer.byChannel(c); boolean mine = owner == null || owner == p;
                    t.setEnabled(mine); t.setAlpha(mine ? 1 : .3f);
                    if (!mine) t.setContentDescription("R" + c + ", used by " + owner.name);
                    LinearLayout.LayoutParams l = new LinearLayout.LayoutParams(0, px(52), 1); l.setMargins(px(3), px(3), px(3), px(3)); line.addView(t, l);
                    t.setOnClickListener(v -> { picked[0] = c; paint(ch, c); });
                }
                box.addView(line);
            }
            paint(ch, picked[0]);
        }
        box.addView(label("Trigger level"));
        double[] level = {p.enter};
        box.addView(stepper(level[0], -75, -15, 1, v -> Math.round(v) + " dBm", v -> level[0] = v));
        TextView help = text(14, R.color.soft, false); help.setPadding(0, px(4), 0, px(8));
        help.setText("A lap counts when the signal rises above this and then drops 6 dB below it."); box.addView(help);
        Button set = solid(R.color.key, R.color.ink); set.setText("Set it from the drone");
        box.addView(set, new LinearLayout.LayoutParams(-1, px(52)));

        if (!p.passes.isEmpty()) {
            box.addView(label("Laps"));
            StringBuilder s = new StringBuilder("Start to gate   " + Core.time(p.passes.get(0).tUs - timer.goUs));
            for (int i = 1; i < p.passes.size(); i++) s.append(String.format(Locale.ROOT, "\n%d   %s", i, Core.time(p.lap(i)))).append(p.lap(i) == p.bestLap() ? "   best" : "");
            TextView laps = text(18, R.color.ink, true); laps.setText(s); laps.setLineSpacing(0, 1.25f); box.addView(laps);
        }
        ScrollView sv = new ScrollView(this); sv.addView(box);
        Runnable keep = () -> {
            String n = name.getText().toString().trim(); if (!n.isEmpty()) p.name = n;
            boolean moved = free && !timer.racing() && picked[0] != p.channel && timer.byChannel(picked[0]) == null;
            synchronized (timer) { if (moved) p.channel = picked[0]; if (level[0] != p.enter) { p.enter = level[0]; p.exit = level[0] - 6; } }
            timer.save(moved); refresh();
        };
        AlertDialog.Builder b = new AlertDialog.Builder(this).setTitle("Pilot").setView(sv).setPositiveButton("Save", (d, w) -> keep.run()).setNegativeButton("Cancel", null);
        if (free && timer.pilots.size() > 1) b.setNeutralButton("Remove", (d, w) -> confirm("Remove " + p.name + "?", "Saved races are kept.", "Remove", () -> {
            synchronized (timer) { timer.pilots.remove(p); } timer.save(true); refresh();
        }));
        AlertDialog d = b.show();
        set.setOnClickListener(v -> { keep.run(); d.dismiss(); measure(p); });
    }

    private void paint(Button[] ch, int on) {
        for (int i = 0; i < 8; i++) {
            boolean s = i + 1 == on; int c = PilotRow.COLOR[i]; ch[i].setSelected(s);
            ch[i].setBackgroundTintList(ColorStateList.valueOf(s ? c : getColor(R.color.key))); ch[i].setTextColor(s ? PilotRow.on(c) : getColor(R.color.ink));
        }
    }

    private void measure(Timer.Pilot p) {
        if (timer.state != Radio.State.LISTENING) { note("Turn on the receiver first", "The trigger is set from the drone's live signal."); return; }
        if (timer.measuring() != null) { note("Already measuring", "The laptop is setting a trigger. Try again in a few seconds."); return; }
        new AlertDialog.Builder(this).setTitle("Set trigger for " + p.name)
                .setMessage("Power the drone on R" + p.channel + ". Hold it over the phone at gate height, then tap Measure and keep it there for 5 seconds.")
                .setNegativeButton("Cancel", null).setPositiveButton("Measure", (d, w) -> {
                    AlertDialog live = new AlertDialog.Builder(this).setTitle("Hold it there").setMessage("Listening on R" + p.channel).setCancelable(false)
                            .setNegativeButton("Cancel", (x, y) -> timer.cancelMeasure()).show();
                    Runnable tick = new Runnable() { @Override public void run() {
                        if (!live.isShowing()) return;
                        double m = timer.measuredSoFar(); if (m > Core.FLOOR) live.setMessage("Strongest so far: " + Math.round(m) + " dBm");
                        main.postDelayed(this, 200); } };
                    tick.run();
                    timer.measure(p, 5, (top, ok) -> {
                        if (isFinishing() || isDestroyed()) return;
                        live.dismiss(); refresh();
                        if (ok) note("Trigger set", "The drone reads " + Math.round(top) + " dBm at the gate. Laps count above " + Math.round(p.enter) + " dBm.");
                        else note("Signal too weak", "R" + p.channel + (top <= Core.FLOOR ? " gave no reading" : " only reached " + Math.round(top) + " dBm")
                                + ". Check the drone's channel and power, or raise the receiver gain in Settings.");
                    });
                }).show();
    }

    // ---- settings ----

    private void settings() {
        LinearLayout box = column(); box.setPadding(px(24), px(8), px(24), px(8));
        Switch voice = new Switch(this); voice.setText("Read lap times aloud"); voice.setChecked(timer.voice); voice.setTextSize(16); voice.setMinHeight(px(52)); box.addView(voice);
        Switch count = new Switch(this); count.setText("5 second countdown"); count.setChecked(timer.countdown); count.setTextSize(16); count.setMinHeight(px(52)); box.addView(count);
        double[] v = {timer.minLap, timer.shadow}; Radio.Gain[] g = {timer.gain};
        box.addView(label("Shortest lap")); box.addView(stepper(v[0], 1, 60, 1, x -> Math.round(x) + " s", x -> v[0] = x));
        box.addView(label("Receiver gain"));
        LinearLayout line = new LinearLayout(this); Button[] gb = new Button[3]; String[] gn = {"Low", "Medium", "High"};
        Runnable show = () -> { for (int i = 0; i < 3; i++) { boolean s = g[0].ordinal() == i; gb[i].setSelected(s);
            gb[i].setBackgroundTintList(ColorStateList.valueOf(getColor(s ? R.color.ink : R.color.key))); gb[i].setTextColor(getColor(s ? R.color.page : R.color.ink)); } };
        for (int i = 0; i < 3; i++) {
            int k = i; gb[i] = solid(R.color.key, R.color.ink); gb[i].setText(gn[i]); gb[i].setEnabled(!timer.racing());
            gb[i].setOnClickListener(x -> { g[0] = Radio.Gain.values()[k]; show.run(); });
            LinearLayout.LayoutParams l = new LinearLayout.LayoutParams(0, px(52), 1); l.setMargins(px(3), 0, px(3), 0); line.addView(gb[i], l);
        }
        show.run(); box.addView(line);
        TextView gh = text(14, R.color.soft, false); gh.setPadding(0, px(6), 0, 0); gh.setText("Low suits a phone lying under the gate. Raise it if drones pass far away. Set the triggers again after a change."); box.addView(gh);
        box.addView(label("Ignore spill weaker than the loudest drone by")); box.addView(stepper(v[1], 5, 40, 1, x -> Math.round(x) + " dB", x -> v[1] = x));
        TextView sh = text(14, R.color.soft, false); sh.setPadding(0, px(6), 0, px(12)); sh.setText("Lower this if one drone is counted on two channels."); box.addView(sh);
        AlertDialog[] me = new AlertDialog[1];
        Button rc = solid(R.color.key, R.color.ink); rc.setText(timer.remote.on() ? "Laptop control (on)" : "Laptop control"); rc.setOnClickListener(x -> { me[0].dismiss(); remote(); });
        LinearLayout.LayoutParams rl = new LinearLayout.LayoutParams(-1, px(52)); rl.bottomMargin = px(8); box.addView(rc, rl);
        if (timer.state == Radio.State.LISTENING && !timer.racing()) {
            Button off = solid(R.color.key, R.color.ink); off.setText("Turn off, bring Wi-Fi back"); off.setOnClickListener(x -> { me[0].dismiss(); timer.receiverOff(); });
            box.addView(off, new LinearLayout.LayoutParams(-1, px(52)));
        }
        if (timer.state == Radio.State.OFF || timer.state == Radio.State.FAILED) {
            Button re = solid(R.color.key, R.color.ink); re.setText("Bring Wi-Fi back"); re.setOnClickListener(x -> { me[0].dismiss(); timer.wifiBack(); });
            box.addView(re, new LinearLayout.LayoutParams(-1, px(52)));
        }
        ScrollView sv = new ScrollView(this); sv.addView(box);
        me[0] = new AlertDialog.Builder(this).setTitle("Settings").setView(sv).setNegativeButton("Cancel", null).setPositiveButton("Save", (d, w) -> {
            boolean retune = g[0] != timer.gain && !timer.racing();
            synchronized (timer) { timer.voice = voice.isChecked(); timer.countdown = count.isChecked(); timer.minLap = v[0]; timer.shadow = v[1]; if (retune) timer.gain = g[0]; }
            timer.save(retune);
            if (timer.racing()) Toast.makeText(this, "Lap settings apply from the next race", Toast.LENGTH_SHORT).show();
        }).show();
    }

    // ---- remote control ----

    private void remote() {
        LinearLayout box = column(); box.setPadding(px(24), px(8), px(24), 0); Remote r = timer.remote;
        Switch on = new Switch(this); on.setText("Let a laptop control this phone"); on.setTextSize(16); on.setMinHeight(px(52)); on.setChecked(r.on()); box.addView(on);
        LinearLayout more = column(); box.addView(more);
        TextView state = text(16, R.color.ink, false); state.setPadding(0, px(4), 0, 0); more.addView(state);
        more.addView(label("First time with this laptop"));
        TextView how = text(15, R.color.soft, false); how.setLineSpacing(0, 1.2f);
        how.setText("1. Tap Open Bluetooth and stay on that screen.\n2. On the laptop, add this phone as a Bluetooth device and accept the pairing on both.\n3. Open Race Timer on the laptop and choose this phone."); more.addView(how);
        Button bt = solid(R.color.key, R.color.ink); bt.setText("Open Bluetooth"); bt.setOnClickListener(v -> startActivity(new Intent(android.provider.Settings.ACTION_BLUETOOTH_SETTINGS)));
        LinearLayout.LayoutParams l = new LinearLayout.LayoutParams(-1, px(52)); l.topMargin = px(12); more.addView(bt, l);
        ScrollView sv = new ScrollView(this); sv.addView(box);
        AlertDialog d = new AlertDialog.Builder(this).setTitle("Laptop control").setView(sv).setPositiveButton("Close", null).show();
        Runnable tick = new Runnable() { @Override public void run() {
            if (!d.isShowing()) return;
            more.setVisibility(r.on() ? View.VISIBLE : View.GONE); on.setChecked(r.on());
            String s = r.status(); if (!s.contentEquals(state.getText())) state.setText(s);
            on.postDelayed(this, 500); } };
        tick.run();
        on.setOnClickListener(v -> {
            if (!on.isChecked()) r.stop();
            else {
                r.start(); List<String> ask = new ArrayList<>();
                for (String p : new String[] {Remote.PERMISSION, "android.permission.POST_NOTIFICATIONS"}) if (checkSelfPermission(p) != android.content.pm.PackageManager.PERMISSION_GRANTED) ask.add(p);
                if (!ask.isEmpty()) requestPermissions(ask.toArray(new String[0]), 2);
            }
            on.removeCallbacks(tick); tick.run();
        });
    }

    // ---- saved races ----

    private void races() {
        List<File> files = timer.races();
        if (files.isEmpty()) { note("No races yet", "Every race with at least one crossing is saved here."); return; }
        List<String> names = new ArrayList<>(); List<JSONObject> data = new ArrayList<>();
        for (File f : files) try {
            JSONObject o = new JSONObject(new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8)); JSONArray ps = o.getJSONArray("pilots"); int laps = 0;
            for (int i = 0; i < ps.length(); i++) laps += Math.max(0, ps.getJSONObject(i).getJSONArray("passes_us").length() - 1);
            names.add(when(o) + "\n" + ps.length() + (ps.length() == 1 ? " pilot, " : " pilots, ") + laps + (laps == 1 ? " lap" : " laps")); data.add(o);
        } catch (Exception e) { android.util.Log.w("RaceTimer", "skipping " + f, e); }
        new AlertDialog.Builder(this).setTitle("Races").setItems(names.toArray(new String[0]), (d, i) -> race(data.get(i))).setNegativeButton("Close", null).show();
    }

    private static String when(JSONObject o) throws org.json.JSONException { return DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(new Date(o.getLong("started"))); }

    private void race(JSONObject o) {
        try {
            StringBuilder s = new StringBuilder(); JSONArray ps = o.getJSONArray("pilots");
            for (int i = 0; i < ps.length(); i++) {
                JSONObject p = ps.getJSONObject(i); JSONArray t = p.getJSONArray("passes_us"); long best = 0;
                for (int j = 1; j < t.length(); j++) { long l = t.getLong(j) - t.getLong(j - 1); if (best == 0 || l < best) best = l; }
                s.append(p.getString("name")).append(", R").append(p.getInt("channel")).append(best == 0 ? "\nNo full laps\n" : "\nBest " + Core.time(best) + "\n");
                for (int j = 1; j < t.length(); j++) s.append(j).append("   ").append(Core.time(t.getLong(j) - t.getLong(j - 1))).append('\n');
                s.append('\n');
            }
            String csv = Timer.csv(o), title = when(o);
            new AlertDialog.Builder(this).setTitle(title).setMessage(s.toString().trim()).setNegativeButton("Close", null).setPositiveButton("Share", (d, w) ->
                    startActivity(Intent.createChooser(new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_SUBJECT, "Race " + title).putExtra(Intent.EXTRA_TEXT, csv), null))).show();
        } catch (org.json.JSONException e) { note("This race can't be read", "Its file is damaged."); }
    }

    // ---- small pieces ----

    private int px(float v) { return Math.round(v * dp); }
    private LinearLayout column() { LinearLayout l = new LinearLayout(this); l.setOrientation(LinearLayout.VERTICAL); return l; }
    private LinearLayout.LayoutParams weight() { return new LinearLayout.LayoutParams(0, -2, 1); }
    private TextView text(float size, int color, boolean digits) {
        TextView t = new TextView(this); t.setTextSize(size); t.setTextColor(getColor(color));
        if (digits) { t.setTypeface(Typeface.create("sans-serif-condensed", Typeface.BOLD)); t.setFontFeatureSettings("tnum"); }
        return t;
    }
    private TextView label(String s) { TextView t = text(14, R.color.ink, false); t.setTypeface(Typeface.create("sans-serif-medium", 0)); t.setText(s); t.setPadding(0, px(16), 0, px(6)); return t; }
    private Button solid(int back, int front) {
        Button b = new Button(this); b.setAllCaps(false); b.setTextSize(16); b.setTextColor(getColor(front)); b.setStateListAnimator(null); b.setMinWidth(0); b.setMinimumWidth(0); b.setPadding(px(8), 0, px(8), 0);
        GradientDrawable g = new GradientDrawable(); g.setCornerRadius(6 * dp); g.setColor(0xFFFFFFFF);
        b.setBackground(new RippleDrawable(ColorStateList.valueOf(0x30808080), g, null)); b.setBackgroundTintList(ColorStateList.valueOf(getColor(back)));
        b.setTypeface(Typeface.create("sans-serif-medium", 0)); return b;
    }
    private Button flat(String s, View.OnClickListener l) {
        Button b = new Button(this, null, android.R.attr.borderlessButtonStyle); b.setAllCaps(false); b.setText(s); b.setTextSize(16); b.setTextColor(getColor(R.color.ink));
        b.setMinWidth(0); b.setMinimumWidth(0); b.setPadding(px(12), 0, px(12), 0); b.setOnClickListener(l); return b;
    }
    private View stepper(double start, double lo, double hi, double step, DoubleFunction<String> show, DoubleConsumer set) {
        LinearLayout l = new LinearLayout(this); l.setGravity(Gravity.CENTER_VERTICAL); double[] v = {start};
        TextView t = text(24, R.color.ink, true); t.setGravity(Gravity.CENTER); t.setText(show.apply(start)); t.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        for (int s : new int[] {-1, 1}) {
            Button b = solid(R.color.key, R.color.ink); b.setText(s < 0 ? "\u2212" : "+"); b.setTextSize(24); b.setContentDescription(s < 0 ? "Lower" : "Higher");
            b.setOnClickListener(x -> { v[0] = Math.max(lo, Math.min(hi, v[0] + s * step)); t.setText(show.apply(v[0])); set.accept(v[0]); });
            if (s > 0) l.addView(t, weight());
            l.addView(b, new LinearLayout.LayoutParams(px(64), px(52)));
        }
        return l;
    }
    private void note(String title, String body) { new AlertDialog.Builder(this).setTitle(title).setMessage(body).setPositiveButton("OK", null).show(); }
    private void confirm(String title, String body, String yes, Runnable r) {
        new AlertDialog.Builder(this).setTitle(title).setMessage(body).setNegativeButton("Cancel", null).setPositiveButton(yes, (d, w) -> r.run()).show();
    }
}
