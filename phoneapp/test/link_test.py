"""Checks the laptop link against a running app, over USB. Use the --fake build: it changes pilots and settings.

    adb forward tcp:9000 localabstract:racetimer
    python phoneapp/test/link_test.py          the phone must be in a running race with at least two pilots
"""
import json, socket, statistics, time


class Link:
    def __init__(self):
        self.s = socket.create_connection(("127.0.0.1", 9000), 5); self.f = self.s.makefile("rb"); self.n = 0; self.state = None; self.sizes = []; self.times = []

    def line(self):
        l = self.f.readline(); assert l, "phone closed the link"
        o = json.loads(l)
        if "state" in o:
            self.state = o["state"]; self.sizes.append(len(l)); self.times.append(time.perf_counter())
        return o

    def ask(self, do, **k):
        self.n += 1; self.s.sendall((json.dumps(dict(k, id=self.n, do=do)) + "\n").encode())
        while True:
            o = self.line()
            if o.get("reply") == self.n: return o


def main():
    a = Link(); a.line(); s = a.state; assert s["race"] == "RUNNING" and len(s["pilots"]) > 1, "start a race first"
    c, other = s["pilots"][0]["channel"], s["pilots"][1]["channel"]
    ok = dict(channel=c, newChannel=c, name=s["pilots"][0]["name"], enter=s["pilots"][0]["enter"]); good = {k: s[k] for k in ("minLap", "shadow", "voice", "countdown", "gain")}
    refused = [("start", {}), ("receiver_off", {}), ("add", {}), ("remove", dict(channel=c)), ("nonsense", {}), ("pilot", {}), ("pilot", dict(ok, name="")), ("pilot", dict(ok, name="x" * 31)),
               ("pilot", dict(ok, enter=-200)), ("pilot", dict(ok, enter="NaN")), ("pilot", dict(ok, newChannel=9)), ("pilot", dict(ok, newChannel=other)), ("pilot", dict(ok, channel=77)),
               ("settings", dict(good, minLap=0)), ("settings", dict(good, shadow=99)), ("settings", dict(good, gain="LOUD")), ("settings", dict(good, gain="HIGH")), ("csv", dict(race="../../shared_prefs/timer")), ("csv", {})]
    for do, k in refused:
        r = a.ask(do, **k); assert "error" in r, (do, k, r); print(f"refused  {do:12} {r['error']}")
    before = s["pilots"][0]["name"]; assert "error" not in a.ask("pilot", **dict(ok, name='Zo\u00eb "Z" <b>')); a.line(); assert a.state["pilots"][0]["name"] == 'Zo\u00eb "Z" <b>'
    assert "error" not in a.ask("pilot", **dict(ok, name=before)); assert a.state["race"] == "RUNNING"
    a.s.sendall(b"not json\n{}\n[1,2]\n"); assert "error" not in a.ask("cancel_measure"); print("junk lines ignored")
    b = Link(); b.s.sendall(b"x" * 20000)
    try:
        while b.f.readline(): pass
    except OSError: pass
    print("endless line: phone closed that link; first link still works:", "error" not in a.ask("cancel_measure"))
    races = a.ask("races")["data"]; csv = a.ask("csv", race=races[0]["race"])["data"]; print(len(races), "saved;", len(csv.splitlines()) - 1, "crossings in the newest CSV;", csv.splitlines()[1])
    t = [];
    for _ in range(30): x = time.perf_counter(); a.ask("cancel_measure"); t.append((time.perf_counter() - x) * 1000)
    a.sizes.clear(); a.times.clear(); end = time.time() + 5
    while time.time() < end: a.line()
    g = [(y - x) * 1000 for x, y in zip(a.times, a.times[1:])]
    print(f"command answered in {statistics.median(t):.0f} ms (worst {max(t):.0f}); update every {statistics.median(g):.0f} ms (worst {max(g):.0f}); {statistics.mean(a.sizes):.0f} bytes each, {sum(a.sizes)/5/1024:.1f} KB/s")
    print("all passed")


main()
