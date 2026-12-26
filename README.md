# HaloHazard

An FPV race timer made from Wi-Fi hardware. A receiver lies under the start gate and listens
to the drones' analog 5.8 GHz video, telling pilots apart by Raceband channel. Two receivers
work, and the same Windows app shows the race live and controls it with either:

- **an old Samsung Galaxy S21**, using its own Wi-Fi chip. It times races by itself; the
  laptop connects over Bluetooth. While it listens, the phone's normal Wi-Fi is off.
- **a USB Wi-Fi adapter** (TP-Link Archer T4U v3) on a long cable to the laptop, which does
  the timing.

Both only listen.

| folder | what it is |
|---|---|
| [phoneapp](phoneapp/README.md) | Android app: the timer itself, works without a laptop |
| [desktop](desktop/README.md) | Windows app: live results and full control, with the phone or the USB adapter |
| [adapter](adapter/README.md) | the USB adapter's receiver code (GPL-2.0) and its driver setup |
| [fpvtimer](fpvtimer/README.md) | the receiver tool, and a command line version for testing over USB |

## What you need

- Either a Galaxy S21 (tested on one SM-G991W with Android 15), rooted; root is cleared by a
  restart. Or a USB adapter with the WinUSB driver and a cable that reaches the gate.
- Windows 10 or 11 laptop: needed with the adapter, optional with the phone (over Bluetooth).
- Pilots on different Raceband channels, up to eight.

Ready-built: `phoneapp/racetimer.apk`, and `desktop/RaceTimer.exe` with `desktop/halosdr.dll`
(the DLL is only needed for the USB adapter).

## Status (2026-12-26)

Works with a real video transmitter sitting still, and with made-up drones for whole races.

**Not tested yet:** a drone flying over either receiver, two at once, lap accuracy with real
drones, a real Bluetooth connection (the phone link was tested over USB), and the adapter on
a long cable.

An earlier version of HaloHazard, built on RotorHazard, is kept on the `wifi-dongle` branch.

Lap detection follows the enter and exit levels used by
[RotorHazard](https://github.com/RotorHazard/RotorHazard). This project is not affiliated
with it.
