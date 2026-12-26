// Data from the phone, colours, and the pilot rows.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Windows;
using System.Windows.Media;
using Microsoft.Win32;

static class Look {
    public static readonly bool Dark = IsDark();
    public static readonly Color[] Channel = { C(0xD62839), C(0xF26B1D), C(0xF2B705), C(0x1F9D55), C(0x0E9AA7), C(0x2563EB), C(0x7C3AED), C(0xD12C94) };
    public static readonly Brush Page = B(0xFFFFFF, 0x0C0F12), Track = B(0xE7EAEE, 0x20262D), Key = B(0xE1E5EA, 0x3D4650), Ink = B(0x101418, 0xF3F5F7),
        Soft = B(0x4C5661, 0xAAB4BE), Faint = B(0x8A939D, 0x6C7782), Go = B(0x0B7A3E, 0x3CCB7A), OnGo = B(0xFFFFFF, 0x07150D);
    public static readonly Typeface Digits = new Typeface(new FontFamily("Bahnschrift, Arial Narrow, Segoe UI"), FontStyles.Normal, FontWeights.Bold, FontStretches.Condensed);
    public static readonly Typeface Name = new Typeface(new FontFamily("Segoe UI"), FontStyles.Normal, FontWeights.SemiBold, FontStretches.Normal), Body = new Typeface("Segoe UI");

    static bool IsDark() { string s = Environment.GetEnvironmentVariable("RACETIMER_THEME"); if (s != null) return s == "dark"; object v = Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1); return v is int && (int)v == 0; }
    static Color C(int rgb) { return Color.FromRgb((byte)(rgb >> 16), (byte)(rgb >> 8), (byte)rgb); }
    static Brush B(int light, int dark) { return Solid(C(Dark ? dark : light)); }
    public static Brush Solid(Color c) { var b = new SolidColorBrush(c); b.Freeze(); return b; }
    public static Brush See(Color c, double a) { c.A = (byte)(255 * a); return Solid(c); }
    /// <summary>Ink or white, whichever reads better on a channel colour.</summary>
    public static Brush On(Color c) { return .2126 * c.ScR + .7152 * c.ScG + .0722 * c.ScB > .26 ? Solid(C(0x101418)) : Brushes.White; }
}

sealed class Pilot {
    public string Name; public int Channel, Flash; public double Enter, Exit, Level; public double[] Passes;
    public int Laps { get { return Math.Max(0, Passes.Length - 1); } }
    public double Lap(int i) { return Passes[i] - Passes[i - 1]; }
    public double Last { get { return Lap(Passes.Length - 1); } }
    public double Best { get { double b = double.MaxValue; for (int i = 1; i < Passes.Length; i++) b = Math.Min(b, Lap(i)); return b; } }
}

/// <summary>One "state" message.</summary>
sealed class Snap {
    public string Receiver, Detail, Race, Gain; public double Rate, Elapsed, MinLap, Shadow, Started; public int Left; public bool Clipped, Voice, Countdown;
    public readonly List<Pilot> Pilots = new List<Pilot>();
    public int Measuring; public double Top; public int MeasuredId, MeasuredChannel; public double MeasuredTop, MeasuredEnter; public bool MeasuredOk;
    public bool Racing { get { return Race == "COUNTDOWN" || Race == "RUNNING"; } }
    public bool Listening { get { return Receiver == "LISTENING"; } }

    static double N(object v) { return Convert.ToDouble(v, CultureInfo.InvariantCulture); }
    public Snap(Dictionary<string, object> o) {
        Receiver = (string)o["receiver"]; Detail = (string)o["detail"]; Race = (string)o["race"]; Gain = (string)o["gain"]; Rate = N(o["rate"]); Elapsed = N(o["elapsed"]);
        MinLap = N(o["minLap"]); Shadow = N(o["shadow"]); Started = N(o["started"]); Left = (int)N(o["left"]); Clipped = (bool)o["clipped"]; Voice = (bool)o["voice"]; Countdown = (bool)o["countdown"];
        foreach (Dictionary<string, object> p in (object[])o["pilots"])
            Pilots.Add(new Pilot { Name = (string)p["name"], Channel = (int)N(p["channel"]), Enter = N(p["enter"]), Exit = N(p["exit"]), Level = N(p["level"]),
                Flash = (int)Math.Min(1e6, N(p["flash"])), Passes = Array.ConvertAll((object[])p["passes"], N) });
        object x;
        if (o.TryGetValue("measuring", out x)) { var m = (Dictionary<string, object>)x; Measuring = (int)N(m["channel"]); Top = N(m["top"]); }
        if (o.TryGetValue("measured", out x)) { var m = (Dictionary<string, object>)x; MeasuredId = (int)N(m["id"]); MeasuredChannel = (int)N(m["channel"]); MeasuredTop = N(m["top"]); MeasuredEnter = N(m["enter"]); MeasuredOk = (bool)m["ok"]; }
    }
    public Pilot On(int channel) { return Pilots.Find(p => p.Channel == channel); }

    public static string Time(double ms) {
        long t = (long)Math.Round(ms); return t < 60000 ? string.Format(CultureInfo.InvariantCulture, "{0}.{1:000}", t / 1000, t % 1000)
            : string.Format(CultureInfo.InvariantCulture, "{0}:{1:00}.{2:000}", t / 60000, t / 1000 % 60, t % 1000);
    }
    public static string Db(double v) { return Math.Round(v).ToString(CultureInfo.InvariantCulture).Replace('-', '\u2212'); }
}

/// <summary>Column positions, shared by the rows and their headings.</summary>
struct Columns {
    public const double Tab = 76, NameEnd = 400, Cell = 82;
    public double Last, Best, Laps; public int Earlier;
    public Columns(double w) { Last = w - 22; Best = w - 200; Laps = w - 325; Earlier = (int)Math.Max(0, Math.Min(12, (Laps - 60 - NameEnd) / Cell)); }
}

abstract class Drawn : FrameworkElement {
    protected FormattedText Text(string s, Typeface f, double size, Brush b, double room) {
        var t = new FormattedText(s, CultureInfo.CurrentUICulture, FlowDirection.LeftToRight, f, size, b, VisualTreeHelper.GetDpi(this).PixelsPerDip) { MaxLineCount = 1, Trimming = TextTrimming.CharacterEllipsis };
        if (room > 0) t.MaxTextWidth = room; return t;
    }
    /// <summary>Right-aligned at x, with the text's middle at y.</summary>
    protected void Right(DrawingContext dc, string s, Typeface f, double size, Brush b, double x, double y) { var t = Text(s, f, size, b, 0); dc.DrawText(t, new Point(x - t.Width, y - t.Height / 2)); }
    protected override Size MeasureOverride(Size s) { return new Size(double.IsInfinity(s.Width) ? 800 : s.Width, double.IsInfinity(s.Height) ? 0 : s.Height); }
}

sealed class Headings : Drawn {
    public Headings() { Height = 24; }
    protected override void OnRender(DrawingContext dc) {
        var c = new Columns(ActualWidth);
        Right(dc, "Last lap", Look.Body, 13, Look.Soft, c.Last, 12); Right(dc, "Best", Look.Body, 13, Look.Soft, c.Best, 12); Right(dc, "Laps", Look.Body, 13, Look.Soft, c.Laps, 12);
        if (c.Earlier > 0) Right(dc, "Earlier laps", Look.Body, 13, Look.Soft, c.Laps - 60, 12);
    }
}

/// <summary>One pilot. As on the phone, the row itself is the signal meter: a crossing counts when
/// the fill passes the bold marks and falls back past the small one.</summary>
sealed class Row : Drawn {
    const double Low = -80, High = -10;
    public Pilot P; public bool Live; public DateTime Flashed; double shown = Low;

    static double X(double dbm, double w) { return Columns.Tab + (w - Columns.Tab) * Math.Max(0, Math.Min(1, (dbm - Low) / (High - Low))); }

    public string Describe() {
        return P.Name + ", Raceband " + P.Channel + ". " + (P.Laps > 0 ? P.Laps + (P.Laps == 1 ? " lap" : " laps") + ". Last " + Snap.Time(P.Last) + ". Best " + Snap.Time(P.Best) + ". " : "") + Sub();
    }
    string Sub() {
        string above = "counts above " + Snap.Db(P.Enter);
        return (P.Passes.Length == 1 ? "First lap running. " : "") + (Live ? "Signal " + Snap.Db(P.Level) + ", " + above : char.ToUpper(above[0]) + above.Substring(1) + " dBm");
    }

    protected override void OnRender(DrawingContext dc) {
        double w = ActualWidth, h = ActualHeight, mid = h / 2; if (P == null || w < 200) return;
        Color color = Look.Channel[P.Channel - 1]; var c = new Columns(w); var clip = new RectangleGeometry(new Rect(0, 0, w, h), 6, 6);
        dc.PushClip(clip); dc.DrawRectangle(Look.Track, null, new Rect(0, 0, w, h));
        double target = Live ? Math.Max(Low, P.Level) : Low; shown = target > shown ? target : shown + (target - shown) * .3;
        dc.DrawRectangle(Look.See(color, .35), null, new Rect(Columns.Tab, 0, X(shown, w) - Columns.Tab, h));
        double since = (DateTime.UtcNow - Flashed).TotalMilliseconds; if (since < 700) dc.DrawRectangle(Look.See(color, .78 * (1 - since / 700)), null, new Rect(Columns.Tab, 0, w - Columns.Tab, h));
        double at = X(P.Enter, w), tick = h * .13; dc.DrawRectangle(Look.Ink, null, new Rect(at - 1.5, 0, 3, tick)); dc.DrawRectangle(Look.Ink, null, new Rect(at - 1.5, h - tick, 3, tick));
        at = X(P.Exit, w); dc.DrawRectangle(Look.Soft, null, new Rect(at - .75, h - tick / 2, 1.5, tick / 2));

        dc.DrawRectangle(Look.Solid(color), null, new Rect(0, 0, Columns.Tab, h));
        var r = Text("R" + P.Channel, Look.Digits, 30, Look.On(color), 0); dc.DrawText(r, new Point((Columns.Tab - r.Width) / 2, mid - r.Height / 2));
        double room = Math.Max(60, Math.Min(Columns.NameEnd, c.Laps - 50) - Columns.Tab - 18);
        var n = Text(P.Name, Look.Name, 19, Look.Ink, room); dc.DrawText(n, new Point(Columns.Tab + 18, mid - n.Height + 2));
        dc.DrawText(Text(Sub(), Look.Body, 13, Look.Soft, room), new Point(Columns.Tab + 18, mid + 3));

        if (P.Laps > 0) {
            Right(dc, Snap.Time(P.Last), Look.Digits, Math.Min(40, h * .58), Look.Ink, c.Last, mid);
            Right(dc, Snap.Time(P.Best), Look.Digits, 24, Look.Ink, c.Best, mid);
            Right(dc, P.Laps.ToString(), Look.Digits, 24, Look.Ink, c.Laps, mid);
            for (int k = 0; k < c.Earlier && P.Laps - 1 - k >= 1; k++) Right(dc, Snap.Time(P.Lap(P.Laps - 1 - k)), Look.Digits, 18, Look.Soft, c.Laps - 60 - k * Columns.Cell, mid);
        }
        dc.Pop();
    }
}
