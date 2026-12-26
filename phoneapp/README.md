# Race Timer (Android app)

Runs the whole lap timer on the S21: no PC and no cable at the gate. It uses the same
receiver tool (`wlx`) and the same lap rules as `fpvtimer`.

## Using it

1. After a phone restart, open DFRoot and run it again. Race Timer must be switched on
   under Superuser in KernelSU.
2. Open Race Timer and tap **Turn on receiver** (about 10 s). Wi-Fi is off while it listens.
3. Tap a pilot to set the name, channel and trigger. **Set it from the drone** measures the
   drone at gate height for 5 s and sets the trigger 12 dB below that.
4. **Start race.** The first crossing starts a pilot's clock, each later one is a lap. Laps
   are spoken aloud, so turn the media volume up.
5. **Races** lists saved races and shares them as CSV. A race is saved after every crossing.
6. **Settings > Turn off, bring Wi-Fi back** loads the normal Wi-Fi firmware again (about
   10 s, no restart). If the app was closed while listening, use **Bring Wi-Fi back**.

**Settings > Laptop control** lets a paired laptop do all of this over Bluetooth, see
`../desktop/README.md`. It keeps the phone awake while it is on.

Changing the receiver gain moves the levels a little, so set the triggers again after it.

## Building

```powershell
python phoneapp/build.py --install    # build racetimer.apk and put it on the phone
python phoneapp/build.py --fake       # test build: eight made-up drones, no radio
python phoneapp/test/compare.py       # same input through the PC and phone lap code
```

Uses the installed Android SDK and Android Studio's Java, nothing is downloaded. The two
native tools are built with Zig (`-s` also keeps your folder names out of them):

```powershell
zig cc -target aarch64-linux-musl -O2 -static -s -o fpvtimer/src/wlx fpvtimer/src/wlx.c -lm
zig cc -target aarch64-linux-musl -O2 -static -s -o phoneapp/test/fake_wlx phoneapp/test/fake_wlx.c -lm
```

`debug.keystore` signs the app and is not in the repo; the build makes one if it is missing.
Keep yours, or updates will need an uninstall first.

## Files

| file | role |
|---|---|
| `Core.java` | hop plan, reading parser, lap detection; port of `race.py` and `detect.py` |
| `Radio.java` | loads the firmware, runs `wlx` as root, restarts it if readings stop, gives Wi-Fi back |
| `Timer.java` | pilots, settings, race, voice, saved races |
| `Remote.java` | the Bluetooth link to the desktop app |
| `Root.java` | runs scripts as root |
| `TimerService.java` | keeps it running with the screen off |
| `MainActivity.java`, `PilotRow.java` | the screen |

## Checked on the phone (2026-12-26)

- Made-up drones, six pilots: 13 laps, worst error 57 ms against the known lap times. This
  checks the app and not the radio.
- Receiver killed during a race: timing carried on after about a second. Laps kept counting
  with the screen off.
- Real VTX on R8, sitting still: about -40 dBm, R7 30 dB lower, no crossing counted in a
  14 s race.
- Receiver on and off, twice in a row: Wi-Fi reconnected 8 to 10 s after turning off.

**Not checked:** a real drone passing over, two at once, lap accuracy with a real drone,
whether the callouts are loud enough at a gate, and battery life.
