# HaloHazard

An FPV race timer made from an old Samsung Galaxy S21. The phone lies under the start gate
and its own Wi-Fi chip listens to the drones' analog 5.8 GHz video, telling pilots apart by
Raceband channel. A Windows laptop shows the race live and controls it over Bluetooth.

The receiver only listens. While it is on, the phone's normal Wi-Fi is off.

| folder | what it is |
|---|---|
| [phoneapp](phoneapp/README.md) | Android app: the timer itself, works without a laptop |
| [desktop](desktop/README.md) | Windows app: live results and full control over Bluetooth |
| [fpvtimer](fpvtimer/README.md) | the receiver tool, and a command line version for testing over USB |

## What you need

- Galaxy S21 (tested on one SM-G991W with Android 15), rooted. Root is cleared by a restart.
- Windows 10 or 11 laptop with Bluetooth, if you want the desktop app.
- Pilots on different Raceband channels, up to eight.

Ready-built: `phoneapp/racetimer.apk` and `desktop/RaceTimer.exe`.

## Status (2026-12-26)

Works with a real video transmitter sitting still, and with made-up drones for whole races.

**Not tested yet:** a drone flying over the phone, two at once, lap accuracy with real
drones, and a real Bluetooth connection (the desktop app was tested over USB).

## Later

Support for a USB Wi-Fi adapter (RTL8812BU / RTL8822BU, such as the TP-Link Archer T4U v3)
plugged into the laptop with a long cable, as an alternative to the phone. An earlier version
of HaloHazard, built on RotorHazard, was made for that and is kept on the `wifi-dongle`
branch. Its receiver code is under GPL-2.0.

Lap detection follows the enter and exit levels used by
[RotorHazard](https://github.com/RotorHazard/RotorHazard). This project is not affiliated
with it.
