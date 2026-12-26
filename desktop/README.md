# Race Timer for Windows

Shows the race live and controls it, so nobody has to walk to the gate. The receiver at the
gate is a USB Wi-Fi adapter on a long cable, or the phone over Bluetooth. Nothing to install
(Windows 10 or 11). With the adapter, keep `halosdr.dll` next to `RaceTimer.exe`.

It can turn the receiver on and off, start and stop races, add, change and remove pilots, set
triggers from the drone, change every timing setting, and save races as CSV. Laps are read
aloud on the laptop too.

## First time, with a USB adapter

1. Give the adapter the WinUSB driver, once: see [adapter](../adapter/README.md#driver).
2. Copy `RaceTimer.exe` and `halosdr.dll` to the laptop, in the same folder.
3. Lay the adapter under the gate, plug it in, open Race Timer and choose it. Next time it
   starts by itself.
4. For each pilot, set the trigger from the drone, with the adapter lying where it will stay.

A plain USB cable is good for about 5 m. Longer needs an active extension cable. The laptop
does the timing, so keep the program open and the laptop awake during a race. If the adapter
is unplugged, the clock keeps running and the app takes it back within a few seconds;
crossings in between are missed. Races are saved in `%APPDATA%\RaceTimer\races` after every
crossing.

## First time, with the phone

1. Copy `RaceTimer.exe` to the laptop.
2. On the phone: Race Timer > Settings > **Laptop control**, switch it on, tap **Open
   Bluetooth** and stay on that screen.
3. On the laptop: Bluetooth settings, add the phone, accept the pairing on both.
4. Open Race Timer on the laptop and choose the phone. Next time it connects by itself.

The program is not signed, so Windows may warn the first time it is opened.

## When the connection to the phone drops

The phone times the race by itself. The laptop shows the last results, keeps trying, and
fills in the laps it missed. Commands are never saved up for later: with no connection,
the buttons do nothing.

## Security

Only computers paired with the phone can connect, and the link is encrypted. Any device
already paired with this phone counts, so remove old ones in the phone's Bluetooth settings.

## Building and testing

```powershell
python desktop/build.py      # uses the compiler that comes with Windows
```

Without a receiver, or to check the lap code against `fpvtimer`:

```powershell
desktop/RaceTimer.exe --demo         # made-up drones; --demo 20 also pretends to fail after 20 s
python desktop/test/compare.py
```

The phone over USB instead of Bluetooth:

```powershell
adb forward tcp:9000 localabstract:racetimer
desktop/RaceTimer.exe --cable 127.0.0.1:9000
python phoneapp/test/link_test.py      # with the --fake phone build, during a race
```

| file | role |
|---|---|
| `Link.cs` | what the window talks to; Bluetooth, the message format, reconnecting |
| `Adapter.cs` | the USB adapter, the race and its settings when this laptop does the timing |
| `Timing.cs` | lap detection, the same rules as on the phone |
| `Rows.cs` | data from the timer, colours, pilot rows |
| `RaceTimer.cs` | window and dialogs |

The phone's half is `phoneapp/src/fpv/racetimer/Remote.java`.

## Checked with the USB adapter (2026-12-26)

- Archer T4U v3 on a USB 2 connection, still VTX on R8: trigger set from it, eight
  pilots, a short race with no false laps, closing during a race.
- 45 s on all eight channels: 85 checks a second, longest gap 20 ms, no restarts.
- Another program holding the adapter: said so, and took over by itself once it was free.
- Lap code: 569 made-up crossings, the same as `fpvtimer`. In simulated races at the adapter's
  reading rate none of 441 crossings were missed; times were off by 17 ms in the middle case
  and 67 ms or less in 95 %.
- Made-up drones through the app, with a pretended failure in the middle; a race saved as CSV.

**Not checked:** a real pass over the gate, several real transmitters, a long cable, and
pulling the plug during a race (only pretended).

## Checked with the phone (2026-12-26), all over USB

- Made-up drones: eight pilots, a two-minute race, every dialog. 19 bad commands were refused.
- Real receiver and a still VTX on R8: receiver on, race started and stopped, receiver off.
- 14 s of silence during a race: noticed within 8 s, back about 1 s after the silence ended,
  with no laps missing.
- The phone's Bluetooth is waiting for connections, and its search did not disturb timing.
- The link uses about 8 KB/s with eight pilots.

**Not checked:** a real Bluetooth connection (the PC used has no adapter), so also range,
and whether a busy connection disturbs timing.
