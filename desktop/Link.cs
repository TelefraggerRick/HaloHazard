// What the window talks to, and the link to the phone: Bluetooth serial (RFCOMM) with one JSON object a line. See phoneapp/src/fpv/racetimer/Remote.java.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

static class Bluetooth {
    public static readonly Guid Service = new Guid("7a9c1f0e-5b1d-4f0e-9c56-2f6d0b8e5a11");
    public const AddressFamily Family = (AddressFamily)32;

    public sealed class Device { public string Name; public ulong Address; }

    [StructLayout(LayoutKind.Sequential)] struct SysTime { public ushort a, b, c, d, e, f, g, h; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct Info {
        public int Size; public ulong Address; public uint Class;
        [MarshalAs(UnmanagedType.Bool)] public bool Connected, Remembered, Authenticated;
        public SysTime Seen, Used; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 248)] public string Name;
    }
    [StructLayout(LayoutKind.Sequential)] struct Search {
        public int Size; [MarshalAs(UnmanagedType.Bool)] public bool Authenticated, Remembered, Unknown, Connected, Inquiry; public byte Timeout; public IntPtr Radio;
    }
    [DllImport("BluetoothApis.dll", SetLastError = true)] static extern IntPtr BluetoothFindFirstRadio(ref int size, out IntPtr radio);
    [DllImport("BluetoothApis.dll")] static extern bool BluetoothFindRadioClose(IntPtr h);
    [DllImport("BluetoothApis.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern IntPtr BluetoothFindFirstDevice(ref Search s, ref Info i);
    [DllImport("BluetoothApis.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool BluetoothFindNextDevice(IntPtr h, ref Info i);
    [DllImport("BluetoothApis.dll")] static extern bool BluetoothFindDeviceClose(IntPtr h);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);

    public static bool Present() {
        try {
            int size = 4; IntPtr radio, h = BluetoothFindFirstRadio(ref size, out radio);
            if (h == IntPtr.Zero) return false;
            CloseHandle(radio); BluetoothFindRadioClose(h); return true;
        } catch (DllNotFoundException) { return false; }
    }

    public static List<Device> Paired() {
        var all = new List<Device>();
        var s = new Search { Authenticated = true, Remembered = true, Connected = true }; s.Size = Marshal.SizeOf(typeof(Search));
        var i = new Info(); i.Size = Marshal.SizeOf(typeof(Info));
        IntPtr h = BluetoothFindFirstDevice(ref s, ref i);
        if (h == IntPtr.Zero) return all;
        do { if (i.Authenticated) all.Add(new Device { Name = string.IsNullOrEmpty(i.Name) ? "Unnamed device" : i.Name, Address = i.Address }); i.Size = Marshal.SizeOf(typeof(Info)); }
        while (BluetoothFindNextDevice(h, ref i));
        BluetoothFindDeviceClose(h); return all;
    }

    /// <summary>Port 0 with a service id: Windows asks the phone which channel Race Timer is on.</summary>
    public sealed class Point : EndPoint {
        readonly ulong address;
        public Point(ulong address) { this.address = address; }
        public override AddressFamily AddressFamily { get { return Family; } }
        public override SocketAddress Serialize() {
            var a = new SocketAddress(Family, 30); byte[] b = BitConverter.GetBytes(address), g = Service.ToByteArray();
            for (int i = 0; i < 8; i++) a[2 + i] = b[i];
            for (int i = 0; i < 16; i++) a[10 + i] = g[i];
            return a;
        }
        public override EndPoint Create(SocketAddress a) { return new Point(address); }
    }
}

/// <summary>A timer the window shows and controls: the phone, or an adapter on this laptop (Adapter.cs).</summary>
abstract class Link {
    public enum Stage { Connecting, Connected, Lost }
    public delegate void Answer(string error, object data);

    public event Action<Stage, string> Changed;
    public event Action<Dictionary<string, object>> State;
    public event Action<string> Trouble;
    protected readonly Action<Action> post;            // runs on the window's thread
    protected volatile bool stopped;
    protected Link(Action<Action> post) { this.post = post; }
    public abstract void Start();
    public abstract void Stop();
    public abstract void Send(string what, Dictionary<string, object> with, Answer then);
    protected void Say(Stage s, string why) { post(() => { if (!stopped && Changed != null) Changed(s, why); }); }
    protected void Show(Dictionary<string, object> state) { if (State != null) State(state); }
    protected void Warn(string why) { if (Trouble != null) Trouble(why); }
}

sealed class PhoneLink : Link {
    readonly Func<Socket> open;
    readonly Dictionary<int, Answer> waiting = new Dictionary<int, Answer>();
    readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 16 << 20 };
    BlockingCollection<string> outbox; Socket socket; int next;

    PhoneLink(Action<Action> post, Func<Socket> open) : base(post) { this.open = open; }

    public static Link ToPhone(ulong address, Action<Action> post) {
        return new PhoneLink(post, () => {
            var s = new Socket(Bluetooth.Family, SocketType.Stream, (ProtocolType)3);
            // Ask for encryption. The phone insists on it and on pairing, whatever this side says.
            try { s.SetSocketOption((SocketOptionLevel)3, unchecked((SocketOptionName)0x00000002), 1); } catch (SocketException) { }
            try { s.Connect(new Bluetooth.Point(address)); } catch { s.Close(); throw; }
            return s;
        });
    }
    public static Link ToCable(string host, int port, Action<Action> post) {
        return new PhoneLink(post, () => { var s = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp) { NoDelay = true }; try { s.Connect(host, port); } catch { s.Close(); throw; } return s; });
    }

    public override void Start() { new Thread(Run) { IsBackground = true, Name = "link" }.Start(); }
    public override void Stop() { stopped = true; var s = socket; if (s != null) s.Close(); }

    void Run() {
        Say(Stage.Connecting, "");
        while (!stopped) {
            string why;
            try {
                using (socket = open()) {
                    if (stopped) return;
                    socket.ReceiveTimeout = 6000; socket.SendTimeout = 6000;      // the phone speaks several times a second
                    var box = new BlockingCollection<string>(); lock (waiting) outbox = box;
                    using (var stream = new NetworkStream(socket)) {
                        var writer = new Thread(() => Write(stream, box)) { IsBackground = true }; writer.Start();
                        try { Read(stream); } finally { lock (waiting) outbox = null; box.CompleteAdding(); }
                    }
                }
                why = "The phone closed the connection.";
            } catch (SocketException e) { why = Explain(e); }
            catch (IOException) { why = "The phone went out of range, or Race Timer was closed on it."; }
            catch (ObjectDisposedException) { why = ""; }
            catch (Exception e) { why = e.Message; }
            Fail();
            if (stopped) return;
            Say(Stage.Lost, why); Thread.Sleep(2000);
        }
    }

    static string Explain(SocketException e) {
        switch (e.ErrorCode) {
            case 10108: case 10061: case 10049: return "Race Timer isn't ready on the phone. Open it and switch on Laptop control in Settings.";
            case 10060: case 10064: case 10065: case 10051: case 10054: case 10053: return "The phone isn't answering. Move closer and check its Bluetooth is on.";
            case 10013: return "The phone refused. Remove it from this laptop's Bluetooth devices, then pair again.";
            case 10047: case 10050: return "Bluetooth is off on this laptop.";
            default: return "Bluetooth error " + e.ErrorCode + ". " + e.Message;
        }
    }

    void Read(Stream s) {
        var r = new StreamReader(s, new UTF8Encoding(false)); bool first = true; int queued = 0;
        for (string l; !stopped && (l = r.ReadLine()) != null; ) {
            var o = json.DeserializeObject(l) as Dictionary<string, object>; if (o == null) continue;
            object x;
            if (o.TryGetValue("reply", out x)) {
                int id = Convert.ToInt32(x); Answer a; object err, data;
                lock (waiting) { if (!waiting.TryGetValue(id, out a)) continue; waiting.Remove(id); }
                o.TryGetValue("error", out err); o.TryGetValue("data", out data); post(() => a(err as string, data));
            } else if (o.TryGetValue("state", out x)) {
                if (first) { first = false; Say(Stage.Connected, ""); }
                if (Interlocked.CompareExchange(ref queued, 1, 0) != 0) continue;      // the window is busy; the next one is newer anyway
                var state = (Dictionary<string, object>)x;
                post(() => { Interlocked.Exchange(ref queued, 0); if (!stopped) Show(state); });
            }
        }
    }

    static void Write(Stream s, BlockingCollection<string> box) {
        try { foreach (string l in box.GetConsumingEnumerable()) { byte[] b = Encoding.UTF8.GetBytes(l + "\n"); s.Write(b, 0, b.Length); } }
        catch (IOException) { } catch (ObjectDisposedException) { }
    }

    /// <summary>Asks the phone to do something. Never kept for later: with no connection it fails at once.</summary>
    public override void Send(string what, Dictionary<string, object> with, Answer then) {
        var o = with == null ? new Dictionary<string, object>() : new Dictionary<string, object>(with); int id = ++next; o["id"] = id; o["do"] = what;
        bool sent = false;
        lock (waiting) if (outbox != null) { waiting[id] = then; outbox.Add(json.Serialize(o)); sent = true; }
        if (!sent) then("Not connected to the phone.", null);
    }

    void Fail() {
        List<Answer> lost; lock (waiting) { lost = new List<Answer>(waiting.Values); waiting.Clear(); }
        foreach (Answer a in lost) { Answer b = a; post(() => b("The connection dropped before the phone answered.", null)); }
    }
}
