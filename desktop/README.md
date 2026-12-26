# Race Timer for Windows

Shows the phone's race live and controls it over Bluetooth, so nobody has to walk to the
gate. `RaceTimer.exe` is one file and needs nothing installed (Windows 10 or 11).

It can turn the receiver on and off, start and stop races, add, change and remove pilots, set
triggers from the drone, change every timing setting, and save races as CSV. Laps are read
aloud on the laptop too.

## First time

1. Copy `RaceTimer.exe` to the laptop.
2. On the phone: Race Timer > Settings > **Laptop control**, switch it on, tap **Open
   Bluetooth** and stay on that screen.
3. On the laptop: Bluetooth settings, add the phone, accept the pairing on both.
4. Open Race Timer on the laptop and choose the phone. Next time it connects by itself.

The program is not signed, so Windows may warn the first time it is opened.

## When the connection drops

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

Over USB instead of Bluetooth, for testing:

```powershell
adb forward tcp:9000 localabstract:racetimer
desktop/RaceTimer.exe --cable 127.0.0.1:9000
python phoneapp/test/link_test.py      # with the --fake phone build, during a race
```

| file | role |
|---|---|
| `Link.cs` | Bluetooth, the message format, reconnecting |
| `Rows.cs` | data from the phone, colours, pilot rows |
| `RaceTimer.cs` | window and dialogs |

The phone's half is `phoneapp/src/fpv/racetimer/Remote.java`.

## Checked (2026-12-26), all over USB

- Made-up drones: eight pilots, a two-minute race, every dialog. 19 bad commands were refused.
- Real receiver and a still VTX on R8: receiver on, race started and stopped, receiver off.
- 14 s of silence during a race: noticed within 8 s, back about 1 s after the silence ended,
  with no laps missing.
- The phone's Bluetooth is waiting for connections, and its search did not disturb timing.
- The link uses about 8 KB/s with eight pilots.

**Not checked:** a real Bluetooth connection (the PC used has no adapter), so also range,
and whether a busy connection disturbs timing. Saving a CSV was checked up to the phone
sending it, not the Windows save window.
