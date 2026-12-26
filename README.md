![HaloHazard — Built on RotorHazard](/src/server/static/image/HaloHazard%20Logo.svg)

# HaloHazard
**Single-Card Wi-Fi SDR Analog FPV Race Timing & Event Management** *(Fork of [RotorHazard](https://github.com/RotorHazard/RotorHazard))*

HaloHazard adapts RotorHazard to run analog 5.8 GHz FPV lap timing using a **single RTL8812BU / RTL8822BU USB Wi-Fi adapter** (such as the **TP-Link Archer T4U v3**, USB ID `2357:0115`) instead of a custom array of RX5808 modules and microcontrollers.

Built on the raw 12-bit Logic-Analyzer IQ streaming architecture pioneered by [PlayRX](https://github.com/scerstt/PlayRX), [wifi-sdr](https://github.com/gilankpam/wifi-sdr), and [devourer](https://github.com/OpenIPC/devourer).

---

## How Single-Card Analog Gate Timing Works
Standard Wi-Fi packet monitor mode sees zero frames from analog NTSC/PAL FM video transmitters. HaloHazard's native `halosdr` engine drives the RTL8822BU directly over `libusb` / `WinUSB`:

1. **Full 5.3–5.95 GHz Synthesizer Tuning:** Tunes directly on the 5 MHz RF PLL grid across **Raceband R1–R8 (5658–5917 MHz)**, Fatshark F1–F8, Boscam A/B/E, and Lowband L1–L8.
2. **Pinned `IGI` Gain for `<= 250 mW` Analog VTXs:** Disables Wi-Fi CCA/AGC and pins Realtek's 7-bit `IGI` (Initial Gain Index) registers (`0x0C50` / `0x0E50`) from `-18 dB` (`IGI 0x65`, maximum attenuation) to `+48 dB` (`IGI 0x1C`). The default **`+12 dB` (`IGI 0x43`)** puts quiet ambient floor around `-66 dBFS` (`RSSI ~22`) and keeps close `25–250 mW` gate passes below `0 dBFS` ADC saturation for sharp, symmetric bell-curve apex detection.
3. **Dual-Antenna Diversity (`Path A` + `Path B`):** Both RX chains of the adapter stream simultaneously in every 64-bit LA sample word at zero extra USB bandwidth; `Max(A, B)` eliminates polarization nulls as a quad banks through the start/stop gate.
4. **80 MHz Multi-Pilot Window Clustering:**
   * **1 Pilot:** Streams continuous `20 MS/s` offset ~4 MHz from DC (`500 Hz` dBFS updates, zero hopping).
   * **2–3 Neighboring Pilots within `<= 74 MHz`** *(e.g. `R1+R2+R3` or `R4+R5+R6`)*: Captures a single `80 MS/s` wide window and runs a **1024-point Hann FFT** to integrate each pilot's `±8.5 MHz` FM carrier band **simultaneously with zero frequency hopping**!
   * **Wide Spread Heats (`> 74 MHz`, e.g. `R1, R3, R5, R7`)**: Automatically packs active seats into the minimum number of 80 MHz windows (e.g. 2 windows for 4–6 channels across Raceband) and hops between windows.

---

## Quick Start (Windows)

### 1. USB Driver Prerequisite
Bind your RTL8812BU / RTL8822BU adapter (e.g. **TP-Link Archer T4U v3** `2357:0115`) to Windows' generic **WinUSB** driver (via PlayRX's adapter setup or [Zadig](https://zadig.akeo.ie/)) and plug it into a **USB 3.0** port.

### 2. Run the Native Windows Desktop App (`HaloHazard.exe`)
Double-click **`HaloHazard.exe`** (or **`dist\HaloHazard\HaloHazard.exe`** from the standalone zero-dependency bundle):
* Opens a native Win32 + Microsoft Edge WebView2 window (`1440×900`, Windows 11 dark titlebar, Per-Monitor V2 High-DPI) with an animated live hardware bring-up splash screen while the RTL8822BU firmware and RF calibration finish.
* Stores your race database, logs, and settings safely in `%APPDATA%\HaloHazard` (default admin login: `admin` / `rotorhazard`).
* **Right-click the window titlebar** (or press `Alt+Space`) anytime for native desktop actions:
  * **Live RF Spectrum & Gate Monitor** (`/halosdr/monitor`) — real-time 1024-bin 80 MHz FFT spectrum analyzer, dual-antenna RSSI oscilloscope, `EnterAt`/`ExitAt` visualization, ADC clip detector, and live `IGI` gain slider.
  * **Toggle Fullscreen (`F11`)**, **Open in External Browser (OBS / LAN)**, and **Open AppData Folder**.
* Closing the window cleanly terminates the timing engine via a Win32 Job Object and immediately releases the USB Wi-Fi adapter.

### 3. Live RF Spike & Gain Calibration CLI (Optional)
You can also test VTX spikes directly from a terminal:
```powershell
# Solo channel test on Raceband 5 (5806 MHz) at +12 dB fixed gain:
.\run_spike_test.cmd --channels R5 --gain 12

# 3-pilot zero-hop test (single 80 MHz window):
.\run_spike_test.cmd --channels R3,R4,R5 --gain 12

# 4-pilot dual-window test across Raceband:
.\run_spike_test.cmd --channels R1,R3,R5,R7 --gain 12
```

### 4. Building from Source (Native SDR + Desktop Bundle)
```powershell
# Rebuild native single-card SDR library (halosdr.dll):
.venv\Scripts\python.exe src\halosdr\build_halosdr.py

# Rebuild HaloHazard.exe + standalone dist\HaloHazard\ bundle & HaloHazard-Win64.zip:
.venv\Scripts\python.exe src\desktop\build_desktop.py --package
```

---

## Upstream RotorHazard Overview

RotorHazard is an open-source timing and event management system for FPV drone racing. It tracks the video signals broadcast by race drones to trigger lap times, and processes them with a central server (usually a Raspberry Pi). The server's front-end web interface provides race organizer management, pilot/spectator information, and race results. Supports up to 16 simultaneous racers.

> [!TIP]
>Join a community to discuss RotorHazard: [Discord](https://discord.gg/ANKd2pzBKH) | [Facebook](https://www.facebook.com/groups/rotorhazard)
>
> Sponsor RtorHazard's development:[GitHub](https://github.com/sponsors/HazardCreative) | [Patreon](https://www.patreon.com/rotorhazard)


## Features
* Self-contained on local hardware, no internet connection needed
* Server synchronized with user interface for accurate start/end signals; compensates for poor network connectivity
* Connect other systems and extend functionality via [plugins](doc/Plugins.md)
* Server runs on any device supporting Python

### Timing
* Verified accuracy by independent 3rd party testing
* **Never miss a lap**; Recover laps with full accuracy by reviewing race history (marshaling)
* Accurately tracks analog and digital (HD) video transmitters
* Simple visual system calibration before or after a race has completed
* Learns which calibration values work for each pilot and automatically applies them to new races (adaptive calibration)
* Advanced signal filtering allows accurate reading both indoors and outdoors, even in difficult multipathing environments

### Event Management
* Run events with hundreds of pilots and race heats
* Manage pilots, heats, classes, and race formats before or after races are run
* Supports common event/race formats and ranking structures; extensible by plugin
* Statistics broken out by event, class, heat, and round
* Generates overlay displays and results pages for use with live streaming software such as OBS
* LED and audio support indicate race staging, starts, lap times, and other events
* Send live updates of lap times and split times to external systems such as pilot OSD

<br />

## Getting Started

RotorHazard consists of three primary components: Timing hardware, server, and frontend interface. **Most users will begin with RotorHazard by building or buying timing hardware and then installing the server software on it.**

> [!IMPORTANT]
> Live documentation may contain information that does not apply to the current release. For documentation relating to the *current stable version only*, follow the [Documentation](https://github.com/RotorHazard/RotorHazard/releases/latest#documentation) link on the [latest-release page](https://github.com/RotorHazard/RotorHazard/releases/latest).

### Timing Hardware

RotorHazard makes use of a collection of RX5808 video receiver modules. Receivers are tuned to active FPV race channels and monitor their signal strength. A small but dedicated processor (Arduino or STM32) is used to monitor the modules and communicate with the server. Timer builds generally include hardware to run the server as well, making a self-contained unit.

- Choose a style from the available [Build Resources](resources/README.md). Build styles include circuit boards, BOM, and 3D-printable cases.
- [Delta5 Race Timer](https://github.com/scottgchin/delta5_race_timer) hardware is still supported and runs with full accuracy. Replace the Delta5 server software using the current RotorHazard server [setup instructions](doc/Software%20Setup.md), ensuring that you complete a [re-flash of the Arduinos](doc/Software%20Setup.md#rotorhazard-node-code).

### Server

The RotorHazard server aggregates timing signals, handles event structure, calculates results, provides the management interface, and communicates with external timers and systems. It can be run on most systems where Python can be installed, but the recommended and best supported installation is to a **Raspberry Pi**.

> [!NOTE]
> The [RotorHazard Install Manager](https://github.com/RotorHazard/RH_Install-Manager) can greatly simplify installation. Once you have installed the operating system to your SD card, download and run the Install Manager.

> [!IMPORTANT]
> The 'main' branch in the GitHub repository will usually contain the latest development code, which may not be stable. To install or upgrade to the latest stable release, please visit the [latest-release page](https://github.com/RotorHazard/RotorHazard/releases/latest).

### Frontend (Event Management) Interface

The frontend interface is used for event management and viewing results. The server can be accessed by any device (laptop, phone, tablet) with a modern web browser (Firefox, Chrome, Safari) on any operating system (Windows, MacOS, Android, iOS).

- Once the server is running, connect to the server's address using standard IP-based networking.
- All event management is done through the interface.
- No dedicated software or app is necessary to access the interface.

<br />

## Additional Resources

RotorHazard's features and functionality can be greatly extended beyond the core system.

### Plugins

Plugins allow 3rd parties to develop code which runs on the RotorHazard server.
- "Community Plugins" may be found within RotorHazard's interface. From here, plugins are easily downloaded, installed, and upgraded.
- See [Plugins](doc/Plugins.md) for information on manual installation.
- Individual plugins may have specific setup requirements. Read each plugin's documentation before use.

### Wiki

Many additional resources are available from the [Wiki](https://github.com/RotorHazard/RotorHazard/wiki), including extended tutorials, build tools, SD card images, and video content. Browsing these resources is strongly recommended for new users.

<br />

## Feedback

To report bugs or request features, please [post a GitHub issue](https://github.com/RotorHazard/RotorHazard/issues). When reporting issues, use the "Download Logs" button and include the generated '.zip' file.

Community contributions are welcome and encouraged; see [Development](doc/Development.md) for more information.
