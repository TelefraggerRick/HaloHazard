# fpvtimer

Turn a retired, rooted **Samsung Galaxy S21 (SM-G991W)** into an FPV race-lap
timer by using its internal **Broadcom BCM4375** Wi-Fi chip as a 5.8 GHz RF
energy detector. The phone lies under the start gate; a drone's video
transmitter (VTX) passing overhead spikes the received energy on the tuned
channel, and we time the peak like RotorHazard does with its RX5808 nodes.

The PC drives the phone over USB adb through a tiny on-device ioctl helper
(`wlx`); all timing-critical polling happens **on the phone** so USB latency
doesn't limit the sample rate (about 470 reads/s measured).

The same timer also runs on the phone by itself, with no PC: see `../phoneapp/README.md`.

## Status (2026-12-26)

Two ways to measure:

| | one channel (`run`) | several channels (`race`) |
|---|---|---|
| source | the chip's power meter, `phy_rxiqest` | raw IQ samples, `sample_collect` |
| rate | about 470 readings/s | 20 rounds/s over all of Raceband 1-8, 240/s on one channel |
| tells racers apart | no | yes, by frequency |
| level | dBm | rough dBm, from one reference point |

Tested with a real video transmitter on Raceband 8 (5917 MHz), sitting still near the
phone: -35 dBm on R8, 30 dB less on R7, nothing from it on R1-R6. It read the same at two
gain settings, and stayed at 5917 MHz with the tuner in three different places. 35 s over
all eight channels: 2,064 captures, none frozen or lost, longest gap on R8 0.12 s.

**Not yet tested:** a VTX passing over the phone, two at once, a VTX very close to the
phone, and real lap-time accuracy.

### What made raw IQ work

- `ocl_enable 0`. One-core listen puts the sample path to sleep, and captures then
  repeat one frozen value. No firmware patch is needed.
- `sample_data` must be sent the number of bytes wanted. Sending 0 removes the
  limit in the firmware, the likely cause of two earlier phone crashes.
- `cores` must be 3 (other values hang the firmware). Only modes 0, 1, 2 and 4 are
  allowed by `src/wlx.c`; mode 4 is the one used.
- Samples: 13-bit signed I (low half) and Q (high half) in each 32-bit word, 40 MS/s
  on a 20 MHz channel, 160 MS/s on 80 MHz.

### Receiver gain

At full gain the samples clip at about -50 dBm. `--gain low` (the default) moves
that to roughly -15 dBm and raises the noise level to about -75; `mid` clips near
-30. These are worked out from one -65 dBm signal. `levels` warns when clipping.

### Tuning past the Wi-Fi channels

The firmware refuses channels above 5825 MHz, but the synthesizer goes further. `race`
leaves the chip on one 80 MHz channel (5775) and `src/wlx.c` moves the synthesizer with
the firmware's own registers and calibration steps:

- radio registers are reached through core registers 0x3d8 (address) and 0x3da (data);
- frequency word in 0x854/0x855 = MHz x 4/3 / 74.8 x 2^20, plain MHz in 0x82f;
- 0x851 reads 1 when locked and 7 when calibration failed (reading then dropped).

Checked by moving the tuner 10-20 MHz either way: the home access point stayed at 5540.
**Never sweep radio registers:** reading one that does not exist crashes the firmware, and
the second such crash rebooted the phone. Use only the ones listed in `wlx.c`.

Tried and not usable: `cca` (counters did not change), `rssi_ant` (unsupported).

## Channels

`race` reaches all of Raceband 1-8, and about 5500-5970 MHz with `--mhz`. It uses three
tuner positions for all eight channels. Naming only the channels in use is faster.

`run` uses one 20 MHz Wi-Fi channel. Raceband 1, 2, 4 and 5 are within 5 MHz of one,
Raceband 3 is 12 MHz off and reads low. For Raceband 6, 7 and 8 use `race`.

## Layout

| file | role |
|------|------|
| `chanspec.py` | raceband/frequency ↔ Broadcom chanspec math |
| `phone.py`    | adb + `wlx` control: firmware load, tune, streaming |
| `metric.py`   | single-channel signal metrics |
| `race.py`     | several channels at once from raw IQ: hop plan, gain, per-channel laps |
| `detect.py`   | RotorHazard-style enter/exit lap gating + calibration |
| `timer.py`    | CLI (`python -m fpvtimer ...`) |

## Prerequisites

- Phone on USB, adb authorised; set `FPV_DEVICE` to its serial only if several are
  connected. adb is found under `%LOCALAPPDATA%\Android\Sdk`.
- Root active and `/data/local/tmp/wlx` present. If the phone was rebooted,
  re-root (DFRoot) and re-push `wlx` (build with Zig; `src/wlx.c`), or set
  `WLX_LOCAL` and call `phone.push_tool()`.

## Usage

```powershell
python -m fpvtimer selftest -r 5                      # check adb, root and tool

python -m fpvtimer levels                             # level on all race channels
python -m fpvtimer race -r 1 3 6 8 --enter -45 --exit -51   # use your own numbers

python -m fpvtimer calibrate -r 5                     # one channel, VTX off
python -m fpvtimer calibrate -r 5 --noise -97         # VTX on at the gate
python -m fpvtimer run -r 5 --enter -60 --exit -70 --min-lap 3

python -m fpvtimer restore --yes                      # reboot to normal (clears root)
```

## VTX test plan

1. `levels` with the VTX off, then on at gate height. Its channel should jump.
2. Hold the VTX right over the phone and look for the clipping warning.
3. For `race`, set `--enter` 12 dB and `--exit` 18 dB below the gate level. If one VTX
   counts on two channels, set `--shadow` a little below the spill gap from step 1.
4. Carry the VTX past the phone a few times, then repeat with a second one on another channel.

## Limitations

Two racers must be on different channels. Simulated lap times were typically 17 ms
off at 1 m and 33 ms at 2 m, with a worst case around 0.2 s; real accuracy is untested.
