// Race Timer for Windows: times a race with a USB Wi-Fi adapter, or shows the phone's race live and controls it over Bluetooth.
//     RaceTimer.exe                      choose the adapter or a paired phone
//     RaceTimer.exe --demo               made-up drones, no receiver needed
//     RaceTimer.exe --cable 127.0.0.1:9000   the same over USB, after: adb forward tcp:9000 localabstract:racetimer
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Speech.Synthesis;
using System.Threading;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

[assembly: AssemblyTitle("Race Timer")]
[assembly: AssemblyProduct("Race Timer")]
[assembly: AssemblyVersion("1.2.0.0")]

/// <summary>Small building blocks in the phone app's style.</summary>
static class Ui {
    const string Ns = " xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation' xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml'";
    static readonly ControlTemplate ButtonLook = (ControlTemplate)XamlReader.Parse("<ControlTemplate TargetType='Button'" + Ns + @">
        <Border x:Name='ring' CornerRadius='9' BorderThickness='2' BorderBrush='Transparent' Padding='1'>
          <Border x:Name='face' CornerRadius='6' Background='{TemplateBinding Background}' Padding='{TemplateBinding Padding}'>
            <ContentPresenter HorizontalAlignment='{TemplateBinding HorizontalContentAlignment}' VerticalAlignment='{TemplateBinding VerticalContentAlignment}'/></Border></Border>
        <ControlTemplate.Triggers>
          <Trigger Property='IsMouseOver' Value='True'><Setter TargetName='face' Property='Opacity' Value='.86'/></Trigger>
          <Trigger Property='IsPressed' Value='True'><Setter TargetName='face' Property='Opacity' Value='.7'/></Trigger>
          <Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='ring' Property='BorderBrush' Value='#808B96'/></Trigger>
          <Trigger Property='IsEnabled' Value='False'><Setter TargetName='face' Property='Opacity' Value='.35'/></Trigger>
        </ControlTemplate.Triggers></ControlTemplate>");

    public static Button Button(string s, Brush back, Brush front, Action click) {
        var b = new Button { Content = s, Template = ButtonLook, Background = back, Foreground = front, Padding = new Thickness(18, 0, 18, 0), Height = 46, FontSize = 15, FontWeight = FontWeights.SemiBold, FocusVisualStyle = null, Cursor = System.Windows.Input.Cursors.Hand };
        b.Click += (o, e) => click(); return b;
    }
    public static Button Key(string s, Action click) { return Button(s, Look.Key, Look.Ink, click); }
    public static Button Flat(string s, Action click) { var b = Button(s, Brushes.Transparent, Look.Ink, click); b.Padding = new Thickness(10, 0, 10, 0); return b; }
    public static TextBlock Text(string s, double size, Brush b) { return new TextBlock { Text = s, FontSize = size, Foreground = b, TextWrapping = TextWrapping.Wrap }; }
    public static TextBlock Label(string s) { var t = Text(s, 14, Look.Ink); t.FontWeight = FontWeights.SemiBold; t.Margin = new Thickness(0, 18, 0, 6); return t; }
    public static TextBlock Help(string s) { var t = Text(s, 13, Look.Soft); t.Margin = new Thickness(0, 6, 0, 8); return t; }
    public static CheckBox Check(string s, bool on) { return new CheckBox { Content = s, IsChecked = on, Foreground = Look.Ink, FontSize = 15, Margin = new Thickness(0, 6, 0, 6), VerticalContentAlignment = VerticalAlignment.Center }; }
    public static T At<T>(T e, double l, double t, double r, double b) where T : FrameworkElement { e.Margin = new Thickness(l, t, r, b); return e; }

    public static FrameworkElement Stepper(string name, double start, double lo, double hi, Func<double, string> show, Action<double> set) {
        var g = new DockPanel { LastChildFill = true }; double v = start;
        var t = new TextBlock { Text = show(v), FontFamily = Look.Digits.FontFamily, FontStretch = FontStretches.Condensed, FontWeight = FontWeights.Bold, FontSize = 24, Foreground = Look.Ink, TextAlignment = TextAlignment.Center, VerticalAlignment = VerticalAlignment.Center };
        AutomationProperties.SetLiveSetting(t, AutomationLiveSetting.Polite);
        foreach (int s in new[] { -1, 1 }) {
            int step = s; var b = Key(s < 0 ? "\u2212" : "+", () => { v = Math.Max(lo, Math.Min(hi, v + step)); t.Text = show(v); set(v); }); b.Width = 64; b.FontSize = 20; b.Padding = new Thickness(0);
            AutomationProperties.SetName(b, name + (s < 0 ? ", lower" : ", higher")); DockPanel.SetDock(b, s < 0 ? Dock.Left : Dock.Right); g.Children.Add(b);
        }
        g.Children.Add(t); return g;
    }

    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr h, int what, ref int v, int size);
    public static void DarkTitle(Window w) {
        w.SourceInitialized += (o, e) => { int on = Look.Dark ? 1 : 0; try { DwmSetWindowAttribute(new WindowInteropHelper(w).Handle, 20, ref on, 4); } catch (DllNotFoundException) { } };
    }
}

/// <summary>A dialog: a title, a body and a row of buttons.</summary>
class Sheet : Window {
    protected readonly StackPanel Body = new StackPanel(); readonly DockPanel foot = new DockPanel { LastChildFill = false }; readonly TextBlock error = Ui.Text("", 14, Look.Ink);
    public Sheet(Window owner, string title, double width) {
        Owner = owner; Title = title; Width = width; SizeToContent = SizeToContent.Height; MaxHeight = Math.Max(400, SystemParameters.WorkArea.Height - 40); ResizeMode = ResizeMode.NoResize; ShowInTaskbar = false;
        WindowStartupLocation = WindowStartupLocation.CenterOwner; Background = Look.Page; FontFamily = Look.Body.FontFamily; Ui.DarkTitle(this);
        var d = new DockPanel { Margin = new Thickness(24, 20, 24, 20) }; DockPanel.SetDock(foot, Dock.Bottom); d.Children.Add(foot); DockPanel.SetDock(error, Dock.Bottom); d.Children.Add(error); error.Visibility = Visibility.Collapsed;
        error.Margin = new Thickness(0, 14, 0, 0); error.FontWeight = FontWeights.SemiBold; AutomationProperties.SetLiveSetting(error, AutomationLiveSetting.Assertive); foot.Margin = new Thickness(0, 18, 0, 0);
        d.Children.Add(new ScrollViewer { Content = Body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto }); Content = d;
        PreviewKeyDown += (o, e) => { if (e.Key == System.Windows.Input.Key.Escape) { e.Handled = true; Close(); } };
    }
    public void Error(string s) { error.Text = s ?? ""; error.Visibility = string.IsNullOrEmpty(s) ? Visibility.Collapsed : Visibility.Visible; }
    public Button Foot(Button b, bool left) { DockPanel.SetDock(b, left ? Dock.Left : Dock.Right); foot.Children.Add(b); return b; }

    public static void Ask(Window owner, string title, string body, string yes, Action then) {
        var s = new Sheet(owner, title, 400); s.Body.Children.Add(Ui.Text(body, 15, Look.Ink));
        s.Foot(Ui.Button(yes, Look.Ink, Look.Page, () => { s.Close(); then(); }), false).IsDefault = true; s.Foot(Ui.Flat("Cancel", s.Close), false); s.ShowDialog();
    }
    public static void Note(Window owner, string title, string body) {
        var s = new Sheet(owner, title, 400); s.Body.Children.Add(Ui.Text(body, 15, Look.Ink)); s.Foot(Ui.Button("OK", Look.Ink, Look.Page, s.Close), false).IsDefault = true; s.ShowDialog();
    }
}

sealed class PilotSheet : Sheet {
    public PilotSheet(Main main, Pilot p) : base(main, "Pilot", 460) {
        bool free = !main.Now.Racing; int picked = p.Channel; double level = Math.Round(p.Enter); string old = p.Name;
        Body.Children.Add(Ui.At(Ui.Label("Name"), 0, 0, 0, 6));
        var name = new TextBox { Text = p.Name, MaxLength = 30, FontSize = 18, Padding = new Thickness(10, 8, 10, 8), Background = Look.Track, Foreground = Look.Ink, CaretBrush = Look.Ink, BorderThickness = new Thickness(0) }; AutomationProperties.SetName(name, "Name"); Body.Children.Add(name);
        if (free) {
            Body.Children.Add(Ui.Label("Raceband channel")); var g = new System.Windows.Controls.Primitives.UniformGrid { Columns = 4 }; var all = new Button[8]; Action paint = null;
            for (int i = 1; i <= 8; i++) {
                int c = i; Pilot owner = main.Now.On(c); var b = all[c - 1] = Ui.Key("R" + c, () => { picked = c; paint(); }); b.IsEnabled = c == p.Channel || owner == null;
                if (!b.IsEnabled) { b.ToolTip = "Used by " + owner.Name; ToolTipService.SetShowOnDisabled(b, true); } g.Children.Add(b);
            }
            paint = () => { for (int i = 0; i < 8; i++) { bool on = i + 1 == picked; all[i].Background = on ? Look.Solid(Look.Channel[i]) : Look.Key; all[i].Foreground = on ? Look.On(Look.Channel[i]) : Look.Ink; AutomationProperties.SetItemStatus(all[i], on ? "Selected" : ""); } };
            paint(); Body.Children.Add(g);
        }
        Body.Children.Add(Ui.Label("Trigger level")); Body.Children.Add(Ui.Stepper("Trigger level", level, -75, -15, v => Snap.Db(v) + " dBm", v => level = v));
        Body.Children.Add(Ui.Help("A lap counts when the signal rises above this and then drops 6 dB below it."));
        Action<Action> save = then => { Error(null); main.Do("pilot", new Dictionary<string, object> { { "channel", p.Channel }, { "newChannel", picked }, { "name", name.Text }, { "enter", level } }, e => { if (e != null) Error(e); else { Close(); if (then != null) then(); } }); };
        Body.Children.Add(Ui.Key("Set it from the drone", () => save(() => new MeasureSheet(main, picked, name.Text.Trim()).ShowDialog())));
        if (p.Passes.Length > 0) {
            Body.Children.Add(Ui.Label("Laps")); var s = new List<string> { "Start to gate   " + Snap.Time(p.Passes[0]) }; for (int i = 1; i < p.Passes.Length; i++) s.Add(i + "   " + Snap.Time(p.Lap(i)) + (p.Lap(i) == p.Best ? "   best" : ""));
            var t = Ui.Text(string.Join("\n", s), 17, Look.Ink); t.LineHeight = 24; t.FontFamily = Look.Digits.FontFamily; Body.Children.Add(t);
        }
        Foot(Ui.Button("Save", Look.Ink, Look.Page, () => save(null)), false).IsDefault = true; Foot(Ui.Flat("Cancel", Close), false);
        if (free && main.Now.Pilots.Count > 1) Foot(Ui.Flat("Remove", () => Ask(this, "Remove " + old + "?", "Saved races are kept.", "Remove", () => main.Do("remove", new Dictionary<string, object> { { "channel", p.Channel } }, e => { if (e != null) Error(e); else Close(); }))), true);
        Loaded += (o, e) => { name.Focus(); name.SelectAll(); };
    }
}

sealed class MeasureSheet : Sheet {
    public MeasureSheet(Main main, int channel, string who) : base(main, "Set trigger for " + who, 440) {
        var t = Ui.Text("Power the drone on R" + channel + ". Hold it over the " + (main.Usb ? "adapter" : "phone") + " at gate height, then choose Measure and keep it there for 5 seconds.", 15, Look.Ink); AutomationProperties.SetLiveSetting(t, AutomationLiveSetting.Polite); Body.Children.Add(t);
        bool running = false; int before = 0; Button go = null, cancel = null; Action<Snap> watch = null;
        watch = s => {
            if (!running) return;
            if (s.Measuring == channel) { t.Text = "Hold it there." + (s.Top > -119 ? " Strongest so far: " + Snap.Db(s.Top) + " dBm" : ""); return; }
            if (s.MeasuredId == before || s.MeasuredChannel != channel) return;
            running = false; go.Visibility = Visibility.Collapsed; cancel.Content = "Close";
            t.Text = s.MeasuredOk ? "Trigger set. The drone reads " + Snap.Db(s.MeasuredTop) + " dBm at the gate, and laps count above " + Snap.Db(s.MeasuredEnter) + " dBm."
                : "Signal too weak. R" + channel + (s.MeasuredTop <= -119 ? " gave no reading" : " only reached " + Snap.Db(s.MeasuredTop) + " dBm") + ". Check the drone's channel and power, or raise the receiver gain in Settings.";
        };
        go = Foot(Ui.Button("Measure", Look.Ink, Look.Page, () => { Error(null); before = main.Now.MeasuredId; go.IsEnabled = false; main.Do("measure", new Dictionary<string, object> { { "channel", channel } }, e => { if (e != null) { Error(e); go.IsEnabled = true; } else running = true; }); }), false);
        go.IsDefault = true; cancel = Foot(Ui.Flat("Cancel", Close), false);
        main.Seen += watch; Closed += (o, e) => { main.Seen -= watch; if (running) main.Do("cancel_measure", null, x => { }); };
    }
}

sealed class SettingsSheet : Sheet {
    public SettingsSheet(Main main) : base(main, "Settings", 480) {
        Snap s = main.Now; bool free = !s.Racing; double lap = s.MinLap, spill = s.Shadow; string gain = s.Gain;
        Body.Children.Add(Ui.At(Ui.Label("This laptop"), 0, 0, 0, 2)); var sound = Ui.Check("Read lap times aloud and sound the countdown", main.Sound); Body.Children.Add(sound);
        Body.Children.Add(Ui.At(Ui.Label(main.Usb ? "Race" : "The phone"), 0, 14, 0, 2)); var voice = Ui.Check("Read lap times aloud", s.Voice); var count = Ui.Check("5 second countdown", s.Countdown); if (!main.Usb) Body.Children.Add(voice); Body.Children.Add(count);
        Body.Children.Add(Ui.Label("Shortest lap")); Body.Children.Add(Ui.Stepper("Shortest lap", lap, 1, 60, v => v + " s", v => lap = v));
        Body.Children.Add(Ui.Label("Receiver gain")); var g = new System.Windows.Controls.Primitives.UniformGrid { Columns = 3 }; var keys = new Dictionary<string, Button>(); Action paint = null;
        foreach (var k in new[] { new[] { "LOW", "Low" }, new[] { "MID", "Medium" }, new[] { "HIGH", "High" } }) { string id = k[0]; var b = keys[id] = Ui.Key(k[1], () => { gain = id; paint(); }); b.IsEnabled = free; g.Children.Add(b); }
        paint = () => { foreach (var k in keys) { bool on = k.Key == gain; k.Value.Background = on ? Look.Ink : Look.Key; k.Value.Foreground = on ? Look.Page : Look.Ink; AutomationProperties.SetItemStatus(k.Value, on ? "Selected" : ""); } }; paint(); Body.Children.Add(g);
        Body.Children.Add(Ui.Help("Low suits a " + (main.Usb ? "receiver" : "phone") + " lying under the gate. Raise it if drones pass far away. Set the triggers again after a change."));
        Body.Children.Add(Ui.At(Ui.Label("Ignore spill weaker than the loudest drone by"), 0, 6, 0, 6)); Body.Children.Add(Ui.Stepper("Spill", spill, 5, 40, v => v + " dB", v => spill = v));
        Body.Children.Add(Ui.Help("Lower this if one drone is counted on two channels." + (free ? "" : " Lap settings apply from the next race.")));
        if (free && s.Listening) { var off = Ui.Key("Turn receiver off", () => { Close(); main.Do("receiver_off", null, main.Oops); }); Body.Children.Add(off); }
        Foot(Ui.Button("Save", Look.Ink, Look.Page, () => {
            Error(null); main.Sound = sound.IsChecked == true; main.Keep();
            main.Do("settings", new Dictionary<string, object> { { "voice", voice.IsChecked == true }, { "countdown", count.IsChecked == true }, { "minLap", lap }, { "shadow", spill }, { "gain", gain } }, e => { if (e != null) Error(e); else Close(); });
        }), false).IsDefault = true; Foot(Ui.Flat("Cancel", Close), false);
    }
}

sealed class RacesSheet : Sheet {
    public RacesSheet(Main main) : base(main, "Races", 520) {
        var wait = Ui.Text(main.Usb ? "Reading races" : "Reading races from the phone", 15, Look.Soft); Body.Children.Add(wait); Foot(Ui.Flat("Close", Close), false).IsDefault = true;
        main.Ask("races", null, (e, data) => {
            if (e != null) { wait.Text = e; return; }
            var all = (object[])data; if (all.Length == 0) { wait.Text = "No races yet. Every race with at least one crossing is saved on " + (main.Usb ? "this laptop." : "the phone."); return; }
            Body.Children.Clear();
            foreach (Dictionary<string, object> r in all) {
                string id = (string)r["race"]; DateTime when = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddMilliseconds(Convert.ToDouble(r["started"])).ToLocalTime(); int pilots = Convert.ToInt32(r["pilots"]), laps = Convert.ToInt32(r["laps"]);
                var d = new DockPanel { Margin = new Thickness(0, 0, 0, 10) }; Button b = null; b = Ui.Key("Save CSV", () => Save(main, id, when, b)); AutomationProperties.SetName(b, "Save CSV, " + when.ToString("g")); DockPanel.SetDock(b, Dock.Right); d.Children.Add(b);
                var t = new StackPanel { VerticalAlignment = VerticalAlignment.Center }; t.Children.Add(Ui.Text(when.ToString("ddd d MMM, ") + when.ToShortTimeString(), 16, Look.Ink)); t.Children.Add(Ui.Text(pilots + (pilots == 1 ? " pilot, " : " pilots, ") + laps + (laps == 1 ? " lap" : " laps"), 13, Look.Soft)); d.Children.Add(t); Body.Children.Add(d);
            }
        });
    }
    void Save(Main main, string id, DateTime when, Button b) {
        var f = new Microsoft.Win32.SaveFileDialog { FileName = "Race " + when.ToString("yyyy-MM-dd HH.mm") + ".csv", Filter = "Spreadsheet (*.csv)|*.csv" }; if (f.ShowDialog(this) != true) return;
        main.Ask("csv", new Dictionary<string, object> { { "race", id } }, (e, data) => {
            if (e == null) try { File.WriteAllText(f.FileName, (string)data, new System.Text.UTF8Encoding(true)); b.Content = "Saved"; } catch (Exception x) { if (!(x is IOException || x is UnauthorizedAccessException)) throw; e = "The file could not be saved. " + x.Message; }
            Error(e);
        });
    }
}

sealed class Main : Window {
    public Snap Now; public event Action<Snap> Seen; public bool Sound = true;
    readonly string file = Path.Combine(AdapterLink.Folder, "settings.txt"); ulong last; string lastName = "";
    Link link; bool live, lastUsb; string phone = ""; double demo = -1; public bool Usb;
    readonly Grid race = new Grid(); readonly ScrollViewer pick = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto }; readonly StackPanel picks = new StackPanel { MaxWidth = 560, Margin = new Thickness(24, 48, 24, 24) };
    readonly TextBlock status = Ui.Text("", 14, Look.Soft), clock, title = Ui.Text("", 22, Look.Ink), text = Ui.Text("", 15, Look.Soft); readonly Button go, fix, add, races, settings, change;
    readonly StackPanel problem = new StackPanel { Margin = new Thickness(8, 4, 8, 20) }, rows = new StackPanel(); readonly ScrollViewer scroll; readonly Headings heads = new Headings();
    readonly Stopwatch since = new Stopwatch(); double offset; readonly Dictionary<int, int> heard = new Dictionary<int, int>(); double heardRace = -1; int beeped = -1; string raceWas = ""; string rateText = ""; DateTime rateAt; SpeechSynthesizer speech;

    public Main(string[] args) {
        Title = "Race Timer"; Width = 1160; Height = 760; MinWidth = 720; MinHeight = 480; Background = Look.Page; FontFamily = Look.Body.FontFamily; WindowStartupLocation = WindowStartupLocation.CenterScreen; Ui.DarkTitle(this);
        clock = new TextBlock { Text = "0:00.0", FontFamily = Look.Digits.FontFamily, FontWeight = FontWeights.Bold, FontStretch = FontStretches.Condensed, FontSize = 104, Foreground = Look.Faint, Margin = new Thickness(8, -8, 0, 0), VerticalAlignment = VerticalAlignment.Center };
        var head = new DockPanel(); var nav = new StackPanel { Orientation = Orientation.Horizontal }; DockPanel.SetDock(nav, Dock.Right); head.Children.Add(nav); status.VerticalAlignment = VerticalAlignment.Center; status.Margin = new Thickness(8, 0, 0, 0); head.Children.Add(status);
        nav.Children.Add(races = Ui.Flat("Races", () => new RacesSheet(this).ShowDialog())); nav.Children.Add(settings = Ui.Flat("Settings", () => { if (Now != null) new SettingsSheet(this).ShowDialog(); })); nav.Children.Add(change = Ui.Flat("Change receiver", () => { if (Usb && Now != null && Now.Racing) Sheet.Ask(this, "Stop the race?", "This laptop is timing it. The laps so far are saved.", "Stop race", Choose); else Choose(); }));
        go = Ui.Button("Start race", Look.Go, Look.OnGo, StartStop); go.Height = 78; go.Width = 260; go.FontSize = 21; go.VerticalAlignment = VerticalAlignment.Center;
        var top = new DockPanel { Margin = new Thickness(0, 0, 0, 10) }; DockPanel.SetDock(go, Dock.Right); top.Children.Add(go); top.Children.Add(clock);
        title.FontWeight = FontWeights.SemiBold; text.Margin = new Thickness(0, 6, 0, 12); text.MaxWidth = 640; text.HorizontalAlignment = HorizontalAlignment.Left; fix = Ui.Button("", Look.Ink, Look.Page, () => Do("receiver_on", null, Oops)); fix.HorizontalAlignment = HorizontalAlignment.Left; problem.Children.Add(title); problem.Children.Add(text); problem.Children.Add(fix);
        var body = new StackPanel(); body.Children.Add(rows); add = Ui.Flat("Add pilot", () => Do("add", null, Oops)); add.HorizontalAlignment = HorizontalAlignment.Left; body.Children.Add(add); scroll = new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false }; scroll.SizeChanged += (o, e) => Fit();
        FrameworkElement[] parts = { head, top, problem, heads, scroll }; race.Margin = new Thickness(20, 12, 20, 16); heads.Margin = new Thickness(3, 0, 3, 2);
        for (int i = 0; i < parts.Length; i++) { race.RowDefinitions.Add(new RowDefinition { Height = i == 4 ? new GridLength(1, GridUnitType.Star) : GridLength.Auto }); Grid.SetRow(parts[i], i); race.Children.Add(parts[i]); }
        pick.Content = picks; var all = new Grid(); all.Children.Add(race); all.Children.Add(pick); Content = all; AutomationProperties.SetLiveSetting(title, AutomationLiveSetting.Polite);
        Load(); var frame = new DispatcherTimer(DispatcherPriority.Render) { Interval = TimeSpan.FromMilliseconds(33) }; frame.Tick += (o, e) => Frame(); frame.Start();
        bool sure = false; Closing += (o, e) => {
            if (sure || !Usb || Now == null || !Now.Racing) return; e.Cancel = true;
            Dispatcher.BeginInvoke(new Action(() => Sheet.Ask(this, "Stop the race?", "This laptop is timing it. The laps so far are saved.", "Stop and close", () => { sure = true; Close(); })));
        };
        Closed += (o, e) => { if (link != null) link.Stop(); if (speech != null) speech.Dispose(); };
        int k = Array.IndexOf(args, "--cable"), m = Array.IndexOf(args, "--demo");
        if (m >= 0) { demo = 0; if (m + 1 < args.Length) double.TryParse(args[m + 1], NumberStyles.Float, CultureInfo.InvariantCulture, out demo); }
        if (k >= 0 && k + 1 < args.Length) { string[] w = args[k + 1].Split(':'); Open(PhoneLink.ToCable(w[0], int.Parse(w[1]), Post), "USB cable"); }
        else if (demo >= 0 || lastUsb) OpenUsb();
        else if (last != 0 && Bluetooth.Present()) Open(PhoneLink.ToPhone(last, Post), lastName); else Choose();
    }

    void Post(Action a) { Dispatcher.BeginInvoke(a); }
    public void Do(string what, Dictionary<string, object> with, Action<string> then) { Ask(what, with, (e, d) => then(e)); }
    public void Ask(string what, Dictionary<string, object> with, Link.Answer then) { if (link == null) then("No receiver is connected.", null); else link.Send(what, with, then); }
    public void Oops(string error) { if (error != null) Sheet.Note(this, "That didn't work", error); }

    // ---- remembered between runs ----

    void Load() {
        try { foreach (string l in File.ReadAllLines(file)) { int i = l.IndexOf('='); if (i < 0) continue; string v = l.Substring(i + 1);
            if (l.StartsWith("phone=")) ulong.TryParse(v, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out last); else if (l.StartsWith("name=")) lastName = v; else if (l.StartsWith("sound=")) Sound = v != "off"; else if (l.StartsWith("source=")) lastUsb = v == "usb"; } }
        catch (IOException) { } catch (UnauthorizedAccessException) { }
    }
    public void Keep() {
        try { Directory.CreateDirectory(Path.GetDirectoryName(file)); File.WriteAllLines(file, new[] { "phone=" + last.ToString("X"), "name=" + lastName, "sound=" + (Sound ? "on" : "off"), "source=" + (lastUsb ? "usb" : "phone") }); }
        catch (IOException) { } catch (UnauthorizedAccessException) { }
    }

    // ---- choosing a receiver ----

    void OpenUsb() { Open(new AdapterLink(() => demo >= 0 ? (Source)new Demo(demo) : new UsbAdapter(), Post), demo >= 0 ? "made-up drones" : "USB adapter"); }

    void Choose() {
        if (link != null) { link.Stop(); link = null; } live = false; Now = null; rows.Children.Clear(); race.Visibility = Visibility.Collapsed; pick.Visibility = Visibility.Visible; picks.Children.Clear();
        var h = Ui.Text("Choose the receiver at the gate", 28, Look.Ink); h.FontWeight = FontWeights.SemiBold; picks.Children.Add(h);
        string why, usb = UsbAdapter.Find(out why); picks.Children.Add(Ui.At(Ui.Label("USB adapter"), 0, 22, 0, 4)); picks.Children.Add(Ui.At(Ui.Text(usb != null ? "Plugged into this laptop, with a cable long enough to lie at the gate." : why, 15, Look.Soft), 0, 0, 0, 10));
        if (usb != null) { var u = Pick(usb, () => { lastUsb = true; Keep(); OpenUsb(); }); picks.Children.Add(u); }
        picks.Children.Add(Ui.At(Ui.Label("Phone, over Bluetooth"), 0, 22, 0, 4)); bool radio = Bluetooth.Present(); var found = radio ? Bluetooth.Paired() : new List<Bluetooth.Device>();
        picks.Children.Add(Ui.At(Ui.Text(!radio ? "Bluetooth is off, or this computer doesn't have it. Switch it on and look again." : found.Count == 0 ? "No Bluetooth devices are paired with this laptop yet." : "Choose the phone that runs Race Timer.", 15, Look.Soft), 0, 0, 0, 10));
        foreach (var f in found) { var d = f; picks.Children.Add(Pick(d.Name, () => { last = d.Address; lastName = d.Name; lastUsb = false; Keep(); Open(PhoneLink.ToPhone(d.Address, Post), d.Name); })); }
        if (radio) { picks.Children.Add(Ui.Label("First time")); picks.Children.Add(Ui.At(Ui.Text("1. On the phone, open Race Timer, then Settings, Laptop control, and switch it on.\n2. Tap Open Bluetooth there, and stay on that screen.\n3. On this laptop, open Bluetooth settings, add the phone and accept the pairing on both.\n4. Come back here and look again.", 15, Look.Soft), 0, 0, 0, 16)); }
        var line = new StackPanel { Orientation = Orientation.Horizontal }; line.Children.Add(Ui.Key("Open Bluetooth settings", () => { try { Process.Start("ms-settings:bluetooth"); } catch (System.ComponentModel.Win32Exception) { } })); line.Children.Add(Ui.At(Ui.Flat("Look again", Choose), 8, 0, 0, 0)); picks.Children.Add(line);
    }

    static Button Pick(string name, Action open) { var b = Ui.Key(name, open); b.HorizontalContentAlignment = HorizontalAlignment.Left; b.Height = 56; b.FontSize = 17; b.Margin = new Thickness(0, 0, 0, 6); return b; }

    void Open(Link l, string name) {
        if (link != null) link.Stop(); link = l; phone = name; Usb = l is AdapterLink; live = false; Now = null; heard.Clear(); heardRace = -1; raceWas = ""; pick.Visibility = Visibility.Collapsed; race.Visibility = Visibility.Visible;
        l.Changed += (s, why) => {
            if (l != link) return; live = s == Link.Stage.Connected;
            if (s != Link.Stage.Connected) { title.Text = s == Link.Stage.Lost ? "Trying to reach the phone" : "Connecting to " + name; text.Text = s == Link.Stage.Lost ? why + (Now != null && Now.Racing ? " The race keeps running on the phone." : "") : "This can take a few seconds."; fix.Visibility = Visibility.Collapsed; }
            Refresh();
        };
        l.Trouble += w => { if (l == link) Oops(w); }; l.State += o => { if (l == link && live) Take(new Snap(o)); }; title.Text = "Connecting to " + name; text.Text = "This can take a few seconds."; fix.Visibility = Visibility.Collapsed; Refresh(); l.Start();
    }

    // ---- the race ----

    void StartStop() {
        if (Now == null) return;
        if (Now.Race == "RUNNING") Sheet.Ask(this, "Stop the race?", "The laps so far are saved.", "Stop race", () => Do("stop", null, Oops)); else Do(Now.Race == "COUNTDOWN" ? "stop" : "start", null, Oops);
    }

    void Take(Snap s) {
        bool first = Now == null, was = !first && Now.Listening; Now = s; if (Sound && Usb && was && !s.Listening && s.Race == "RUNNING") Say("Receiver lost. Check the adapter.");
        double mine = offset + since.ElapsedMilliseconds; if (s.Race != raceWas || Math.Abs(mine - s.Elapsed) > 200) { offset = s.Elapsed; since.Restart(); }
        if (Sound && !first) {
            if (s.Race == "COUNTDOWN" && s.Left <= 3 && s.Left != beeped) Beep(880, 120); else if (s.Race == "RUNNING" && raceWas == "COUNTDOWN") Beep(1320, 600);
        }
        beeped = s.Race == "COUNTDOWN" ? s.Left : -1; raceWas = s.Race;
        bool same = heardRace == s.Started && !first; heardRace = s.Started; if (!same) heard.Clear();
        foreach (Pilot p in s.Pilots) {
            int had; if (!heard.TryGetValue(p.Channel, out had)) had = first ? p.Passes.Length : 0;
            if (Sound && s.Race == "RUNNING" && p.Passes.Length > had) Say(p.Laps == 0 ? p.Name : p.Name + ", " + Spoken(p.Last)); heard[p.Channel] = p.Passes.Length;
        }
        Refresh(); if (Seen != null) Seen(s);
    }

    static void Beep(int hz, int ms) { ThreadPool.QueueUserWorkItem(o => { try { Console.Beep(hz, ms); } catch (Exception) { }      // no speaker
        }); }
    void Say(string s) {
        try { if (speech == null) { speech = new SpeechSynthesizer(); speech.SetOutputToDefaultAudioDevice(); } speech.SpeakAsync(s); }
        catch (Exception) { Sound = false; }      // no voice or no speaker on this computer
    }
    static string Spoken(double ms) {
        double s = Math.Round(ms / 100) / 10; int m = (int)(s / 60);
        return m == 0 ? s.ToString("0.0", CultureInfo.InvariantCulture) : m + (m == 1 ? " minute " : " minutes ") + (s - 60 * m).ToString("0.0", CultureInfo.InvariantCulture);
    }

    void Refresh() {
        bool ready = live && Now != null; Snap s = Now;
        if (ready) {
            string t = null, b = "", f = null;
            switch (s.Receiver) {
                case "OFF": t = "Turn on the receiver"; b = Usb ? "The adapter is free for other programs while the receiver is off." : "The phone listens through its Wi-Fi chip. Its Wi-Fi is off while it listens and comes back when you turn the receiver off."; f = "Turn on receiver"; break;
                case "STARTING": t = "Starting the receiver"; b = "This takes a few seconds."; break;
                case "LOST": t = "Waiting for the USB adapter"; b = s.Detail + " Trying again every few seconds." + (s.Race == "RUNNING" ? " The race clock keeps running, but crossings are missed until it is back." : ""); break;
                case "LOADING": t = "Preparing the Wi-Fi chip"; b = "This takes about 10 seconds."; break;
                case "RESTORING": t = "Turning the receiver off"; b = "This takes about 10 seconds."; break;
                case "NO_ROOT": t = "The phone needs root access"; b = "This has to be done on the phone. Open DFRoot and run it again, then tap Try again in Race Timer."; break;
                case "FAILED": t = "The receiver stopped"; b = "Reason: " + s.Detail + ". If it keeps happening, restart the phone and run DFRoot."; f = "Try again"; break;
            }
            problem.Visibility = t == null ? Visibility.Collapsed : Visibility.Visible;
            if (t != null) { title.Text = t; text.Text = b; fix.Visibility = f == null ? Visibility.Collapsed : Visibility.Visible; fix.Content = f; }
            if (s.Listening && (DateTime.UtcNow - rateAt).TotalSeconds > 3) { rateAt = DateTime.UtcNow; rateText = s.Rate == 0 ? "" : ", " + Math.Round(s.Rate / 5) * 5 + " checks/s"; }
            status.Text = (Usb ? char.ToUpper(phone[0]) + phone.Substring(1) : "Connected to " + phone) + ". " + (s.Clipped ? "Signal too strong. Lower the receiver gain." : s.Listening ? "Listening" + rateText : s.Receiver == "LOST" ? "No signal from it" : s.Receiver == "RESTORING" ? "Turning off" : s.Receiver == "LOADING" || s.Receiver == "STARTING" ? "Starting receiver" : "Receiver off");
        } else { problem.Visibility = Visibility.Visible; status.Text = "Not connected"; }
        races.IsEnabled = settings.IsEnabled = ready; bool racing = s != null && s.Racing; go.IsEnabled = ready && (racing || s.Listening); go.Content = s == null ? "Start race" : s.Race == "RUNNING" ? "Stop race" : s.Race == "COUNTDOWN" ? "Cancel" : s.Race == "DONE" ? "Start new race" : "Start race";
        go.Background = racing ? Look.Ink : Look.Go; go.Foreground = racing ? Look.Page : Look.OnGo; int n = s == null ? 0 : s.Pilots.Count; heads.Visibility = n > 0 ? Visibility.Visible : Visibility.Collapsed; add.Visibility = ready && !racing && n < 8 ? Visibility.Visible : Visibility.Collapsed;
        if (rows.Children.Count != n) { rows.Children.Clear(); for (int i = 0; i < n; i++) rows.Children.Add(NewRow()); Fit(); }
        for (int i = 0; i < n; i++) {
            var b = (Button)rows.Children[i]; var r = (Row)b.Content; Pilot p = s.Pilots[i]; bool crossed = r.P != null && r.P.Channel == p.Channel && p.Flash >= 0 && p.Flash < 400 && (DateTime.UtcNow - r.Flashed).TotalMilliseconds > 450;
            r.P = p; r.Live = ready && s.Listening; if (crossed && r.Live) r.Flashed = DateTime.UtcNow; AutomationProperties.SetName(b, r.Describe());
        }
    }

    Button NewRow() {
        var r = new Row(); var b = Ui.Button("", Brushes.Transparent, Look.Ink, () => { if (live) new PilotSheet(this, r.P).ShowDialog(); }); b.Content = r; b.Padding = new Thickness(0); b.HorizontalContentAlignment = HorizontalAlignment.Stretch; b.VerticalContentAlignment = VerticalAlignment.Stretch; return b;
    }

    /// <summary>All pilots on one screen, up to eight, unless the window is very low.</summary>
    void Fit() { int n = rows.Children.Count; if (n == 0) return; double h = Math.Max(48, Math.Min(92, (scroll.ActualHeight - (n < 8 ? 48 : 2)) / n)); foreach (Button b in rows.Children) b.Height = h; }

    void Frame() {
        if (Now != null) {
            double ms = Now.Race == "RUNNING" ? offset + since.ElapsedMilliseconds : Now.Elapsed; long t = (long)(ms / 100);
            string c = Now.Race == "COUNTDOWN" ? Now.Left.ToString() : string.Format(CultureInfo.InvariantCulture, "{0}:{1:00}.{2}", t / 600, t / 10 % 60, t % 10); if (c != clock.Text) clock.Text = c; clock.Foreground = Now.Race == "IDLE" ? Look.Faint : Look.Ink;
        } else { clock.Text = "0:00.0"; clock.Foreground = Look.Faint; }
        foreach (Button b in rows.Children) ((Row)b.Content).InvalidateVisual();
    }
}

static class Program {
    [STAThread] static int Main(string[] args) {
        var app = new Application(); app.DispatcherUnhandledException += (o, e) => { e.Handled = true; MessageBox.Show(e.Exception.Message, "Race Timer", MessageBoxButton.OK, MessageBoxImage.Warning); };
        var w = new Main(args); using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream("icon.ico")) if (s != null) w.Icon = BitmapFrame.Create(s, BitmapCreateOptions.None, BitmapCacheOption.OnLoad);
        return app.Run(w);
    }
}
