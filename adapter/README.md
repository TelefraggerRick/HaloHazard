# USB adapter receiver

`halosdr.dll` turns a USB Wi-Fi adapter with an RTL8812BU / RTL8822BU chip into a receiver
that measures up to eight 5.8 GHz video channels. The desktop app loads it. It only listens.

Tested on one TP-Link Archer T4U v3. Other adapters with the same chip should work; those
with an RTL8812CU or RTL8812EU chip open, but are slower and are not supported here.

## Driver

The adapter needs the WinUSB driver in place of its Wi-Fi driver. Install it once with
[Zadig](https://zadig.akeo.ie): Options > List All Devices, choose the adapter ("802.11ac
NIC"), choose WinUSB, Replace Driver. Check the name twice: replacing the driver of another
device stops that device. The adapter then no longer works for Wi-Fi on that computer until
the driver is removed in Device Manager.

## How it listens

One tuner position covers 74 MHz, which is three Raceband channels.

| pilots on | tuner positions | checks a second | longest gap |
|---|---|---|---|
| one channel | 1 | 180 | 10 ms |
| neighbours, up to three | 1 | 190 | 9 ms |
| all eight | 3 | 85 | 20 ms |

Measured on a **USB 2** connection, which is what a long cable usually gives.

The version on the `wifi-dongle` branch restarted the adapter at every change of position, so
eight channels gave only 3 checks a second with gaps of 1.8 s. This one moves the tuner
while the stream runs. Changed here:

- `vendor/wifi-sdr/src/stream88xx.*`, `receiver.*`: moving the tuner inside a running stream.
  Samples from before or during a move are thrown away.
- `halosdr_api.cpp`: uses that. The gain setting now also works with several positions, a
  change of channels no longer mixes old readings into the new list, and the loss at the
  edges of the receive filter is made up for.

## Building

Needs Python and [Zig](https://ziglang.org/download/) on the PATH.

```powershell
python adapter/build_halosdr.py
python desktop/build.py      # also copies the DLL next to RaceTimer.exe
```

## Licence

This folder and `halosdr.dll` are under **GPL-2.0-only** (`vendor/LICENSE.GPL-2.0`). They
are built from wifi-sdr and devourer (GPL-2.0), with changes from Play RX and fpvDROID, and
libusb (LGPL-2.1 or later, [licence text](https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html)).
Anyone who is given the DLL must also be able to get this source, and the desktop app that
loads it has to be offered on terms that fit the GPL. Realtek's firmware for the chip is
included as devourer distributes it; it belongs to Realtek and is not under the GPL. See
`vendor/NOTICE.txt`.
