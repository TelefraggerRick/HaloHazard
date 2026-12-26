// The timer for a USB Wi-Fi adapter plugged into this laptop. It gives the window the same "state" messages as the phone
// and takes the same commands, so the screens are shared. What Timer.java and Remote.java do on the phone happens here.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

/// <summary>Something that measures channel levels.</summary>
abstract class Source {
    /// <summary>Null when it runs, otherwise the reason. May take a few seconds.</summary>
    public abstract string Open(int[] mhz, double gain);
    public abstract void Tune(int[] mhz);
    public abstract void Gain(double db);
    /// <summary>Adds what is new since the last call. True if the signal was too strong to measure.</summary>
    public abstract bool Read(List<Reading> into);
    /// <summary>Why it stopped, or null.</summary>
    public abstract string Fault();
    public abstract void Close();

    static readonly Stopwatch clock = Stopwatch.StartNew();
    public static long Now { get { return (long)(clock.ElapsedTicks * 1e6 / Stopwatch.Frequency); } }
}

/// <summary>The adapter, through adapter/halosdr.dll. It only ever receives.</summary>
sealed class UsbAdapter : Source {
    [StructLayout(LayoutKind.Sequential)] struct Channel { public double Hz; public float A, B, Level, Peak, PeakAge, Low, LowAge, Clip; public uint Count; public float Age; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Ansi)] struct Status {
        public int State, Usb3, Windows, Window; public double Centre, Rate, GainDb; public int Agc, Igi; public ulong Banks, Restarts, Drops; public float Suggested;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string Chip; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 192)] public string Error;
    }
    const string Dll = "halosdr.dll"; const CallingConvention C = CallingConvention.Cdecl;
    [DllImport(Dll, CallingConvention = C)] static extern int halo_list_adapters(byte[] json, int size);
    [DllImport(Dll, CallingConvention = C)] static extern IntPtr halo_open(int bus, [MarshalAs(UnmanagedType.LPStr)] string port, double gain, int agc, byte[] error, int size);
    [DllImport(Dll, CallingConvention = C)] static extern void halo_close(IntPtr h);
    [DllImport(Dll, CallingConvention = C)] static extern int halo_set_frequencies(IntPtr h, double[] hz, int count);
    [DllImport(Dll, CallingConvention = C)] static extern void halo_set_gain(IntPtr h, double gain, int agc);
    [DllImport(Dll, CallingConvention = C)] static extern int halo_read_channels(IntPtr h, [Out] Channel[] all, int max);
    [DllImport(Dll, CallingConvention = C)] static extern int halo_get_status(IntPtr h, out Status s);

    // Full scale to rough dBm, so that a trigger still fits after the gain is changed. From one reference: a video
    // transmitter that the phone read as -40 dBm. Above -7.5 the receiver flattens before it clips.
    const double Offset = -10, TooStrong = -7.5; const long Settle = 400000, Quiet = 3000000;
    IntPtr h; double gain; long skipUntil, heard, looked; readonly Channel[] all = new Channel[16];

    static string Text(byte[] b) { int n = Array.IndexOf(b, (byte)0); return Encoding.UTF8.GetString(b, 0, n < 0 ? b.Length : n); }

    /// <summary>The name of the first adapter plugged in, or null and the reason.</summary>
    public static string Find(out string why) {
        why = null; var b = new byte[8192];
        try {
            if (halo_list_adapters(b, b.Length) > 0) { var l = new JavaScriptSerializer().DeserializeObject(Text(b)) as object[]; return (string)((Dictionary<string, object>)l[0])["name"]; }
            why = "No supported USB Wi-Fi adapter is plugged in.";
        } catch (DllNotFoundException) { why = "The file halosdr.dll is missing. Keep it in the same folder as RaceTimer.exe."; }
        catch (BadImageFormatException) { why = "The USB adapter needs 64-bit Windows."; }
        return null;
    }

    public override string Open(int[] mhz, double gain) {
        string why; if (Find(out why) == null) return why;
        var e = new byte[512]; this.gain = gain; h = halo_open(-1, "", gain, 0, e, e.Length);
        if (h == IntPtr.Zero) {
            string s = Text(e);
            if (s.Contains("not found") || s.Contains("NOT_SUPPORTED") || s.Contains("NOT_FOUND")) return "Windows can't open the adapter. It needs the WinUSB driver.";
            if (s.Contains("busy") || s.Contains("denied") || s.Contains("BUSY")) return "Another program is using the adapter. Close it.";
            return "The adapter did not start: " + s + ".";
        }
        Tune(mhz); return null;
    }
    public override void Tune(int[] mhz) { halo_set_frequencies(h, Array.ConvertAll(mhz, f => f * 1e6), mhz.Length); Wait(); }
    public override void Gain(double db) { gain = db; halo_set_gain(h, db, 0); Wait(); }
    void Wait() { heard = Now; skipUntil = heard + Settle; }

    public override bool Read(List<Reading> into) {
        int n = halo_read_channels(h, all, all.Length); long now = Now; bool strong = false; if (now < skipUntil) return false;
        for (int i = 0; i < n; i++) {
            if (all[i].Count == 0) continue; heard = now; strong |= all[i].Clip > .01 || all[i].Level > TooStrong;
            into.Add(new Reading { Mhz = (int)Math.Round(all[i].Hz / 1e6), Us = now - (long)(all[i].Age * 1000), Dbm = all[i].Level - gain + Offset });
        }
        return strong;
    }
    public override string Fault() {
        long now = Now; if (now - looked < 200000) return null; looked = now; Status s; halo_get_status(h, out s);
        if (s.State == 4) return "The adapter was unplugged or lost power."; if (s.State == 5) return "The adapter stopped: " + s.Error + ".";
        return now - heard > Quiet ? "The adapter stopped sending." : null;
    }
    public override void Close() { if (h != IntPtr.Zero) halo_close(h); h = IntPtr.Zero; }
}

/// <summary>Made-up drones, for trying the app without an adapter: RaceTimer.exe --demo [seconds until it "fails"].</summary>
sealed class Demo : Source {
    readonly Random rnd = new Random(1); readonly double failAfter; static int failures; int[] mhz; long next, opened; int turn;
    public Demo(double failAfter) { this.failAfter = failAfter; }
    public override string Open(int[] f, double gain) { Thread.Sleep(600); if (failures > 0 && failures < 3) { failures++; return "Pretend fault, still unplugged."; } mhz = f; opened = next = Now; return null; }
    public override void Tune(int[] f) { mhz = f; }
    public override void Gain(double db) { }
    double Noise() { return Math.Sqrt(-2 * Math.Log(1 - rnd.NextDouble())) * Math.Cos(2 * Math.PI * rnd.NextDouble()); }
    /// <summary>Drones circle at their own speed and pass 1.5 m above the gate.</summary>
    public override bool Read(List<Reading> into) {
        for (long now = Now; next <= now; next += 3800) {
            double s = next / 1e6; int part = turn++ % 3;
            foreach (int f in mhz) {
                int c = Array.IndexOf(Band.Race, f); if (mhz.Length > 3 && c * 3 / 8 != part) continue;
                double lap = 5.2 + c * .37, dt = (s + c * 1.3) % lap - lap / 2, away = Math.Min(60, Math.Abs(dt) * (14 + c));
                double p = Math.Pow(10, (-38 - 20 * Math.Log10(Math.Sqrt(away * away + 1.5 * 1.5)) + Noise() * 1.2) / 10) + Math.Pow(10, -7.6);
                into.Add(new Reading { Mhz = f, Us = next, Dbm = 10 * Math.Log10(p) });
            }
        }
        return false;
    }
    public override string Fault() { if (failAfter > 0 && failures == 0 && Now - opened > failAfter * 1e6) { failures = 1; return "Pretend fault."; } return null; }
    public override void Close() { }
}

sealed class AdapterLink : Link {
    sealed class Racer { public string Name; public int Channel; public double Enter = -45, Exit = -51, Level = Band.Floor; public long Flash; public List<Pass> Passes = new List<Pass>(); public int Mhz { get { return Band.Race[Channel - 1]; } } }
    sealed class Refused : Exception { public Refused(string why) : base(why) { } }
    sealed class Step { public double Db, Noise; }
    // Noise with a transmitter running next to the adapter, in the rough dBm above.
    static readonly Dictionary<string, Step> Gains = new Dictionary<string, Step> { { "LOW", new Step { Db = 0, Noise = -73 } }, { "MID", new Step { Db = 12, Noise = -82 } }, { "HIGH", new Step { Db = 24, Noise = -89 } } };
    const long Retry = 3000000, Every = 100000;

    [DllImport("winmm.dll")] static extern uint timeBeginPeriod(uint ms);
    [DllImport("winmm.dll")] static extern uint timeEndPeriod(uint ms);

    public static string Folder { get { return Environment.GetEnvironmentVariable("RACETIMER_DATA") ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "RaceTimer"); } }

    readonly Func<Source> make; readonly ConcurrentQueue<Action> jobs = new ConcurrentQueue<Action>(); readonly BlockingCollection<Action> disk = new BlockingCollection<Action>();
    Thread worker, opener; Source source; LapEngine engine; int queued;      // everything below belongs to the worker thread
    readonly List<Racer> racers = new List<Racer>(); double minLap = 3, shadow = 20; bool countdown = true; string gain = "LOW";
    string receiver = "OFF", detail = "", race = "IDLE"; bool wanted = true, opening, dirty; long retryAt, clippedAt = -1, goUs, endUs, tickAt, startedAt, rateFrom; int left, rateN; double rate;
    Racer measuring; double top; long measureUntil; readonly double[] recent = new double[3]; int recentN, measureId; Dictionary<string, object> measured;

    public AdapterLink(Func<Source> make, Action<Action> post) : base(post) { this.make = make; }
    public override void Start() { worker = new Thread(Run) { IsBackground = true, Name = "timer", Priority = ThreadPriority.AboveNormal }; worker.Start(); }
    /// <summary>Waits for the adapter to be let go, so that the next program can open it.</summary>
    public override void Stop() { stopped = true; if (worker != null) worker.Join(6000); }

    public override void Send(string what, Dictionary<string, object> with, Answer then) {
        var o = with ?? new Dictionary<string, object>();
        if (what == "races" || what == "csv") { disk.Add(() => Reply(then, () => what == "races" ? (object)Races() : Csv((string)o["race"]))); return; }
        jobs.Enqueue(() => { Reply(then, () => { Act(what, o); return null; }); dirty = true; });
    }
    void Reply(Answer then, Func<object> job) {
        string error = null; object data = null;
        try { data = job(); } catch (Refused e) { error = e.Message; } catch (IOException e) { error = "That can't be read. " + e.Message; } catch (UnauthorizedAccessException e) { error = "That can't be read. " + e.Message; }
        post(() => then(error, data));
    }

    // ---- the worker ----

    void Run() {
        timeBeginPeriod(1); var writer = new Thread(() => { foreach (Action a in disk.GetConsumingEnumerable()) a(); }) { IsBackground = true, Name = "disk" }; writer.Start();
        try {
            Load(); Reset(); Say(Stage.Connected, ""); long told = 0; var got = new List<Reading>();
            while (!stopped) {
                Action a; while (jobs.TryDequeue(out a)) a();
                long now = Source.Now; Receiver(now); got.Clear(); if (source != null) Listen(got, now); Clock(now);
                if (dirty || now - told >= Every) { told = now; dirty = false; Tell(now); }
                Thread.Sleep(2);
            }
        } finally {
            if (opener != null) opener.Join(); Action a; while (jobs.TryDequeue(out a)) a(); if (source != null) source.Close();
            disk.CompleteAdding(); writer.Join(3000); timeEndPeriod(1);
        }
    }

    void Receiver(long now) {
        if (!wanted) { if (source != null) { source.Close(); source = null; } if (!opening && receiver != "OFF") { receiver = "OFF"; detail = ""; Quiet(); } return; }
        if (source != null) { string why = source.Fault(); if (why != null) { source.Close(); source = null; Lost(why, now); } return; }
        if (opening || now < retryAt) return;
        opening = true; if (receiver == "OFF") receiver = "STARTING"; dirty = true; Source s = make(); int[] f = Tuned(); double g = Gains[gain].Db;
        opener = new Thread(() => {
            string why; try { why = s.Open(f, g); } catch (Exception e) { why = e.Message; }
            jobs.Enqueue(() => { opening = false; if (why != null) Lost(why, Source.Now); else { source = s; s.Tune(Tuned()); s.Gain(Gains[gain].Db); } });
        }) { IsBackground = true, Name = "open" }; opener.Start();
    }
    void Lost(string why, long now) { receiver = "LOST"; detail = why; retryAt = now + Retry; Quiet(); }
    void Quiet() { foreach (Racer p in racers) p.Level = Band.Floor; rate = 0; rateFrom = 0; measuring = null; dirty = true; }
    int[] Tuned() { return racers.ConvertAll(p => p.Mhz).ToArray(); }

    void Listen(List<Reading> got, long now) {
        if (source.Read(got)) clippedAt = now; if (got.Count == 0) return;
        if (receiver != "LISTENING") { receiver = "LISTENING"; detail = ""; dirty = true; }
        if (rateFrom == 0) { rateFrom = now; rateN = 0; } else { rateN += got.Count; if (now - rateFrom > 1000000) { rate = rateN * 1e6 / (now - rateFrom) / racers.Count; rateFrom = now; rateN = 0; } }
        foreach (Reading r in got) {
            Racer p = racers.Find(x => x.Mhz == r.Mhz); if (p == null) continue; p.Level = r.Dbm; if (p != measuring) continue;
            recent[recentN++ % 3] = r.Dbm; if (recentN >= 3) { var s = (double[])recent.Clone(); Array.Sort(s); top = Math.Max(top, s[1]); }
        }
        foreach (Pass x in engine.Push(got)) {
            Racer p = racers.Find(q => q.Mhz == x.Mhz); if (p == null) continue; p.Flash = now; dirty = true;
            if (race == "RUNNING" && x.Us >= goUs) { p.Passes.Add(x); SaveRace(); }
        }
    }

    void Clock(long now) {
        if (race == "COUNTDOWN" && now >= tickAt) { tickAt += 1000000; dirty = true; if (--left == 0) Go(now); }
        if (measuring == null || now < measureUntil) return;
        Racer p = measuring; measuring = null; bool ok = top - 18 >= Gains[gain].Noise + 6;      // same rule as the phone: 12 and 18 dB below the gate level
        if (ok) { p.Enter = Whole(top - 12); p.Exit = Whole(top - 18); Save(); }
        measured = new Dictionary<string, object> { { "id", measureId }, { "channel", p.Channel }, { "top", top }, { "ok", ok }, { "enter", p.Enter } }; dirty = true;
    }

    void Reset() { engine = new LapEngine(3, shadow); foreach (Racer p in racers) engine.Add(p.Mhz, p.Enter, p.Exit, minLap); }
    void Go(long now) { Reset(); goUs = now; startedAt = (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds; race = "RUNNING"; }
    bool Racing { get { return race == "COUNTDOWN" || race == "RUNNING"; } }

    void Tell(long now) {
        if (Interlocked.CompareExchange(ref queued, 1, 0) != 0) { dirty = true; return; }      // the window is busy; a newer one follows
        var o = new Dictionary<string, object> { { "receiver", receiver }, { "detail", detail }, { "rate", Math.Round(rate) }, { "clipped", clippedAt >= 0 && now - clippedAt < 3000000 }, { "race", race }, { "left", left },
            { "elapsed", race == "RUNNING" ? (now - goUs) / 1000 : race == "DONE" ? (endUs - goUs) / 1000 : 0 }, { "started", startedAt }, { "voice", false }, { "countdown", countdown }, { "minLap", minLap }, { "shadow", shadow }, { "gain", gain },
            { "pilots", racers.ConvertAll(p => (object)new Dictionary<string, object> { { "name", p.Name }, { "channel", p.Channel }, { "enter", p.Enter }, { "exit", p.Exit }, { "level", Math.Round(p.Level, 1) }, { "flash", p.Flash == 0 ? -1 : (now - p.Flash) / 1000 }, { "passes", p.Passes.ConvertAll(x => (object)((x.Us - goUs) / 1000)).ToArray() } }).ToArray() } };
        if (measuring != null) o["measuring"] = new Dictionary<string, object> { { "channel", measuring.Channel }, { "top", top } };
        if (measured != null) o["measured"] = measured;
        post(() => { Interlocked.Exchange(ref queued, 0); if (!stopped) Show(o); });
    }

    // ---- commands ----

    static double Whole(double v) { return Math.Floor(v + .5); }
    static double Num(object v) { return Convert.ToDouble(v, CultureInfo.InvariantCulture); }
    static double Within(Dictionary<string, object> o, string key, string name, double lo, double hi) {
        double v = Num(o[key]); if (!(v >= lo && v <= hi)) throw new Refused(name + " must be between " + lo + " and " + hi + "."); return Whole(v);
    }
    Racer On(double channel) { return racers.Find(p => p.Channel == (int)channel); }
    Racer Who(Dictionary<string, object> o) { Racer p = On(Num(o["channel"])); if (p == null) throw new Refused("That pilot has changed."); return p; }
    void Idle() { if (Racing) throw new Refused("Stop the race first."); }
    void Listening() { if (receiver != "LISTENING") throw new Refused(wanted ? "Wait for the receiver first." : "Turn on the receiver first."); }

    void Act(string what, Dictionary<string, object> o) {
        switch (what) {
            case "receiver_on": wanted = true; retryAt = 0; break;
            case "receiver_off": Idle(); wanted = false; break;
            case "start": Idle(); Listening(); foreach (Racer p in racers) p.Passes = new List<Pass>(); if (!countdown) Go(Source.Now); else { race = "COUNTDOWN"; left = 5; tickAt = Source.Now + 1000000; } break;
            case "stop": if (race == "COUNTDOWN") race = "IDLE"; else if (race == "RUNNING") { endUs = Source.Now; race = "DONE"; Reset(); SaveRace(); } break;
            case "add": { Idle(); int c = 1; while (c <= 8 && On(c) != null) c++; if (c > 8) throw new Refused("All eight channels are in use.");
                int n = racers.Count + 1; while (racers.Exists(q => q.Name == "Pilot " + n)) n++; racers.Add(new Racer { Name = "Pilot " + n, Channel = c }); Edited(true); break; }
            case "remove": { Idle(); Racer p = Who(o); if (racers.Count < 2) throw new Refused("Keep at least one pilot."); racers.Remove(p); Edited(true); break; }
            case "pilot": { Racer p = Who(o); string n = ((string)o["name"]).Trim(); double enter = Within(o, "enter", "The trigger level", -75, -15); int c = (int)Within(o, "newChannel", "The channel", 1, 8);
                if (n.Length == 0 || n.Length > 30) throw new Refused("The name must be 1 to 30 characters."); bool moved = c != p.Channel;
                if (moved) { Idle(); if (On(c) != null) throw new Refused("R" + c + " is already in use."); }
                p.Name = n; p.Channel = c; if (enter != Whole(p.Enter)) { p.Enter = enter; p.Exit = enter - 6; } Edited(moved); break; }
            case "measure": { Racer p = Who(o); Listening(); if (measuring != null) throw new Refused("A measurement is already running."); measuring = p; top = Band.Floor; recentN = 0; measureId++; measureUntil = Source.Now + 5000000; break; }
            case "cancel_measure": measuring = null; break;
            case "settings": { double lap = Within(o, "minLap", "The shortest lap", 1, 60), spill = Within(o, "shadow", "The spill setting", 5, 40); var g = (string)o["gain"]; if (!Gains.ContainsKey(g)) throw new Refused("Unknown gain."); if (g != gain) Idle();
                bool louder = g != gain; minLap = lap; shadow = spill; countdown = (bool)o["countdown"]; gain = g; Edited(false); if (louder && source != null) source.Gain(Gains[g].Db); break; }
            default: throw new Refused("Unknown command.");
        }
    }
    void Edited(bool retune) { Save(); if (!Racing) Reset(); if (retune && source != null) { source.Tune(Tuned()); rateFrom = 0; } }

    // ---- kept on disk ----

    static JavaScriptSerializer Json { get { return new JavaScriptSerializer { MaxJsonLength = 16 << 20 }; } }
    static string RaceFolder { get { return Path.Combine(Folder, "races"); } }
    static string PilotFile { get { return Path.Combine(Folder, "adapter.json"); } }

    /// <summary>Written beside the old file first, so that a crash never leaves half a file.</summary>
    void Write(string file, object o) {
        string s = Json.Serialize(o);
        disk.Add(() => {
            try { Directory.CreateDirectory(Path.GetDirectoryName(file)); File.WriteAllText(file + ".new", s, new UTF8Encoding(false)); if (File.Exists(file)) File.Replace(file + ".new", file, null); else File.Move(file + ".new", file); }
            catch (IOException e) { NotSaved(e); } catch (UnauthorizedAccessException e) { NotSaved(e); }
        });
    }
    void NotSaved(Exception e) { jobs.Enqueue(() => { if (unsaved) return; unsaved = true; post(() => { if (!stopped) Warn("Races can't be saved on this laptop. " + e.Message); }); }); }
    bool unsaved;

    void Load() {
        try {
            var o = (Dictionary<string, object>)Json.DeserializeObject(File.ReadAllText(PilotFile)); minLap = Num(o["minLap"]); shadow = Num(o["shadow"]); countdown = (bool)o["countdown"]; if (Gains.ContainsKey((string)o["gain"])) gain = (string)o["gain"];
            foreach (Dictionary<string, object> p in (object[])o["pilots"]) { var r = new Racer { Name = (string)p["name"], Channel = (int)Num(p["channel"]), Enter = Num(p["enter"]), Exit = Num(p["exit"]) }; if (r.Channel >= 1 && r.Channel <= 8 && r.Exit < r.Enter && On(r.Channel) == null) racers.Add(r); }
        } catch (IOException) { } catch (UnauthorizedAccessException) { } catch (ArgumentException) { } catch (InvalidOperationException) { } catch (KeyNotFoundException) { } catch (InvalidCastException) { } catch (NullReferenceException) { } catch (FormatException) { }      // not there yet, or not readable: start fresh
        if (racers.Count == 0) racers.Add(new Racer { Name = "Pilot 1", Channel = 8 });
    }
    void Save() {
        Write(PilotFile, new Dictionary<string, object> { { "minLap", minLap }, { "shadow", shadow }, { "countdown", countdown }, { "gain", gain }, { "pilots", racers.ConvertAll(p => new Dictionary<string, object> { { "name", p.Name }, { "channel", p.Channel }, { "enter", p.Enter }, { "exit", p.Exit } }) } });
    }
    /// <summary>Written again after every crossing, in the phone's format.</summary>
    void SaveRace() {
        if (racers.TrueForAll(p => p.Passes.Count == 0)) return;
        Write(Path.Combine(RaceFolder, startedAt + ".json"), new Dictionary<string, object> { { "started", startedAt }, { "pilots", racers.ConvertAll(p => new Dictionary<string, object> { { "name", p.Name }, { "channel", p.Channel }, { "passes_us", p.Passes.ConvertAll(x => x.Us - goUs) }, { "peaks", p.Passes.ConvertAll(x => Math.Round(x.Peak, 1)) } }) } });
    }

    static Dictionary<string, object> Saved(string file) { return (Dictionary<string, object>)Json.DeserializeObject(File.ReadAllText(file)); }
    static object[] Races() {
        var all = new List<object>(); if (!Directory.Exists(RaceFolder)) return all.ToArray(); var files = Directory.GetFiles(RaceFolder, "*.json"); Array.Sort(files, StringComparer.Ordinal); Array.Reverse(files);
        foreach (string f in files) try {
            var o = Saved(f); int laps = 0; var ps = (object[])o["pilots"]; foreach (Dictionary<string, object> p in ps) laps += Math.Max(0, ((object[])p["passes_us"]).Length - 1);
            all.Add(new Dictionary<string, object> { { "race", Path.GetFileNameWithoutExtension(f) }, { "started", o["started"] }, { "pilots", ps.Length }, { "laps", laps } });
        } catch (Exception e) { if (e is OutOfMemoryException) throw; }      // skip a file that can't be read
        return all.ToArray();
    }
    /// <summary>One line for each crossing, for a spreadsheet. The same columns as the phone's.</summary>
    static string Csv(string id) {
        string file = Path.Combine(RaceFolder, Path.GetFileName(id) + ".json"); if (!File.Exists(file)) throw new Refused("That race is gone."); var s = new StringBuilder("pilot,channel,lap,lap_s,since_start_s,peak_dbm\n");
        foreach (Dictionary<string, object> p in (object[])Saved(file)["pilots"]) {
            double[] t = Array.ConvertAll((object[])p["passes_us"], Num), k = Array.ConvertAll((object[])p["peaks"], Num);
            for (int i = 0; i < t.Length; i++) s.AppendFormat(CultureInfo.InvariantCulture, "\"{0}\",R{1},{2},{3},{4:0.000},{5:0.0}\n", ((string)p["name"]).Replace("\"", "\"\""), p["channel"], i, i == 0 ? "" : ((t[i] - t[i - 1]) / 1e6).ToString("0.000", CultureInfo.InvariantCulture), t[i] / 1e6, k[i]);
        }
        return s.ToString();
    }
}
