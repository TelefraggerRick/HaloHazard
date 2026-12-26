package fpv.racetimer;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.SystemClock;
import android.text.TextPaint;
import android.text.TextUtils;
import android.view.View;

/** One pilot. The whole row is the signal meter: it fills with the pilot's colour, and a
 *  crossing is counted when the fill passes the bold marks and falls back past the small one. */
final class PilotRow extends View {
    static final int[] COLOR = {0xFFD62839, 0xFFF26B1D, 0xFFF2B705, 0xFF1F9D55, 0xFF0E9AA7, 0xFF2563EB, 0xFF7C3AED, 0xFFD12C94};
    private static final double LOW = -80, HIGH = -10;
    private static final Typeface BIG = Typeface.create("sans-serif-condensed", Typeface.BOLD), NAME = Typeface.create("sans-serif-medium", Typeface.NORMAL);

    final Timer.Pilot pilot;
    private final Timer timer;
    private final int ink, soft, track;
    private final float dp;
    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final TextPaint text = new TextPaint(Paint.ANTI_ALIAS_FLAG);
    private double shown = LOW;

    PilotRow(Context c, Timer timer, Timer.Pilot pilot) {
        super(c);
        this.timer = timer; this.pilot = pilot;
        dp = getResources().getDisplayMetrics().density;
        ink = c.getColor(R.color.ink); soft = c.getColor(R.color.soft); track = c.getColor(R.color.track);
        text.setFontFeatureSettings("tnum");
        setFocusable(true); setClickable(true);
        setForeground(new RippleDrawable(ColorStateList.valueOf(0x33000000 | ink & 0xFFFFFF), null, new ColorDrawable(-1)));
        setClipToOutline(true);
        setOutlineProvider(new android.view.ViewOutlineProvider() {
            @Override public void getOutline(View v, android.graphics.Outline o) { o.setRoundRect(0, 0, v.getWidth(), v.getHeight(), 6 * dp); }
        });
    }

    private float sp(float v) { return v * getResources().getDisplayMetrics().scaledDensity; }

    /** Tall when there is room, down to a height that still fits both lines of text. */
    static int height(Context c, int room, int rows, int gap) {
        android.util.DisplayMetrics m = c.getResources().getDisplayMetrics();
        int least = (int) (10 * m.density + 44 * m.scaledDensity), most = (int) Math.max(84 * m.density, 24 * m.density + 56 * m.scaledDensity);
        return rows == 0 ? most : Math.max(least, Math.min(most, room / rows - gap));
    }

    private float x(double dbm, float left, float right) {
        return left + (right - left) * (float) Math.max(0, Math.min(1, (dbm - LOW) / (HIGH - LOW)));
    }

    /** Ink or white, whichever reads better on the pilot's colour. */
    static int on(int c) {
        double l = .2126 * Math.pow((c >> 16 & 255) / 255.0, 2.2) + .7152 * Math.pow((c >> 8 & 255) / 255.0, 2.2) + .0722 * Math.pow((c & 255) / 255.0, 2.2);
        return l > .26 ? 0xFF101418 : 0xFFFFFFFF;
    }

    String sub() {
        if (pilot.laps() > 0) return "Best " + Core.time(pilot.bestLap()) + "   Lap " + pilot.laps();
        if (!pilot.passes.isEmpty()) return "Started, first lap running";
        if (timer.state != Radio.State.LISTENING) return "Counts above " + Math.round(pilot.enter) + " dBm";
        return "Signal " + Math.round(pilot.level) + "   counts above " + Math.round(pilot.enter);
    }

    @Override protected void onDraw(Canvas c) {
        float w = getWidth(), h = getHeight(), tab = 60 * dp; int color = COLOR[pilot.channel - 1];
        c.drawColor(track);
        // Rise at once, fall smoothly, so a short crossing is still seen.
        double target = Math.max(LOW, pilot.level); shown = target > shown ? target : shown + (target - shown) * .35;
        fill.setColor(color & 0xFFFFFF | 0x5A000000);
        c.drawRect(tab, 0, x(shown, tab, w), h, fill);
        long since = SystemClock.uptimeMillis() - pilot.flashAt;
        if (pilot.flashAt != 0 && since < 700) { fill.setColor(color & 0xFFFFFF | (int) (200 * (1 - since / 700.0)) << 24); c.drawRect(tab, 0, w, h, fill); }
        // Trigger marks sit on the edges, clear of the text.
        fill.setColor(ink); float at = x(pilot.enter, tab, w), tick = h * .13f;
        c.drawRect(at - 1.5f * dp, 0, at + 1.5f * dp, tick, fill); c.drawRect(at - 1.5f * dp, h - tick, at + 1.5f * dp, h, fill);
        fill.setColor(soft); at = x(pilot.exit, tab, w); c.drawRect(at - .75f * dp, h - tick / 2, at + .75f * dp, h, fill);

        fill.setColor(color); c.drawRect(0, 0, tab, h, fill);
        text.setTypeface(BIG); text.setTextSize(sp(28)); text.setColor(on(color)); text.setTextAlign(Paint.Align.CENTER);
        c.drawText("R" + pilot.channel, tab / 2, h / 2 + sp(10), text);

        float right = w - 14 * dp;
        String lap = pilot.laps() == 0 ? "" : Core.time(pilot.lastLap());
        text.setTextAlign(Paint.Align.RIGHT); text.setColor(ink); text.setTextSize(sp(36));
        c.drawText(lap, right, h / 2 + sp(13), text);
        float room = right - text.measureText(lap) - tab - 24 * dp;
        text.setTextAlign(Paint.Align.LEFT); text.setTypeface(NAME); text.setTextSize(sp(18));
        c.drawText(TextUtils.ellipsize(pilot.name, text, room, TextUtils.TruncateAt.END).toString(), tab + 14 * dp, h / 2 - sp(4), text);
        text.setTextSize(sp(13)); text.setColor(soft);
        c.drawText(TextUtils.ellipsize(sub(), text, room, TextUtils.TruncateAt.END).toString(), tab + 14 * dp, h / 2 + sp(16), text);
    }

    /** Screen readers get the level of this moment, not of the last redraw. */
    @Override public void onInitializeAccessibilityNodeInfo(android.view.accessibility.AccessibilityNodeInfo i) {
        super.onInitializeAccessibilityNodeInfo(i); i.setContentDescription(words());
    }

    void describe() {
        String s = words();
        if (!s.contentEquals(getContentDescription() == null ? "" : getContentDescription())) setContentDescription(s);
    }

    private String words() {
        return pilot.name + ", Raceband " + pilot.channel + ". " + (pilot.laps() > 0 ? "Last lap " + Core.time(pilot.lastLap()) + ". " : "") + sub();
    }
}
