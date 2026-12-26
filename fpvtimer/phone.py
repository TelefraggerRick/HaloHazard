"""Phone control layer: drive the rooted S21's Wi-Fi chip over adb via the
on-device `wlx` ioctl helper. Everything here assumes:
  - the phone is connected by USB with adb authorised,
  - DFRoot/KernelSU root is active (su works),
  - /data/local/tmp/wlx is present (push_tool() installs it).

Nothing here is destructive except enter_mfg() (swaps to factory firmware,
drops normal Wi-Fi) and restore_reboot() (reboots, which also clears root).
"""
from __future__ import annotations
import os
import subprocess
import time
from typing import Iterator, Sequence

ADB = os.environ.get(
    "ADB",
    os.path.join(os.environ.get("LOCALAPPDATA", ""),
                 "Android", "Sdk", "platform-tools", "adb.exe"),
)
# Phone serial from `adb devices`. Only needed when more than one is connected.
DEVICE = os.environ.get("FPV_DEVICE", "")
ADB_CMD = [ADB, "-s", DEVICE] if DEVICE else [ADB]
WLX = "/data/local/tmp/wlx"
# Local path to a freshly built wlx binary, used only by push_tool().
WLX_LOCAL = os.environ.get("WLX_LOCAL", "")


class PhoneError(RuntimeError):
    pass


def _adb(args: Sequence[str], timeout: float = 20.0) -> str:
    p = subprocess.run([*ADB_CMD, *args],
                       capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise PhoneError(f"adb {' '.join(args)} -> rc={p.returncode}: "
                         f"{(p.stderr or p.stdout).strip()}")
    return p.stdout


def sh(cmd: str, root: bool = True, timeout: float = 20.0) -> str:
    """Run a shell command on the phone (as root by default)."""
    if root:
        return _adb(["exec-out", "su", "-c", cmd], timeout=timeout)
    return _adb(["exec-out", cmd], timeout=timeout)


def have_device() -> bool:
    try:
        out = _adb(["get-state"])
        return out.strip() == "device"
    except Exception:
        return False


def push_tool() -> None:
    if not WLX_LOCAL or not os.path.exists(WLX_LOCAL):
        raise PhoneError("set WLX_LOCAL to the built wlx binary to push it")
    _adb(["push", WLX_LOCAL, WLX])
    sh(f"chmod 755 {WLX}")


def tool_ok() -> bool:
    try:
        return "0x14e46c77" in sh(f"{WLX} magic")
    except Exception:
        return False


# ---- raw ioctl wrappers -------------------------------------------------

def getint(iovar: str) -> int:
    out = sh(f"{WLX} getint {iovar}").strip()
    return int(out.split()[0])


def setint(iovar: str, val: int) -> None:
    sh(f"{WLX} setint {iovar} {val}")


def getio(iovar: str, inhex: str = "-", outlen: int = 64) -> bytes:
    out = sh(f"{WLX} getio {iovar} {inhex} {outlen}").strip().split()[-1]
    return bytes.fromhex(out)


def wl_up() -> None:
    sh(f"{WLX} up")


def wl_down() -> None:
    sh(f"{WLX} down")


# ---- firmware / tuning --------------------------------------------------

def firmware() -> str:
    return sh("cat /sys/module/dhd/parameters/info_string").strip()


def is_mfg() -> bool:
    return "WLTEST" in firmware()


def enter_mfg(verify: bool = True) -> None:
    """Load the factory (WLTEST) firmware. Drops normal Wi-Fi.

    Sequence proven on SM-G991W: disable framework Wi-Fi, bring wlan0 down so
    the dhd module releases it, then run Samsung's mfgloader to reload with
    bcmdhd_mfg.bin.
    """
    # Must run as the plain shell user: `svc wifi disable` as root silently did
    # nothing, so Android kept scanning and moved the chip off its channel.
    _adb(["shell", "cmd wifi set-wifi-enabled disabled"])
    time.sleep(3)
    sh("ip link set wlan0 down; sleep 1; /vendor/bin/hw/mfgloader; sleep 2; "
       "ip link set wlan0 up; sleep 1", timeout=40)
    if verify and not is_mfg():
        raise PhoneError(f"mfg firmware not loaded; info_string={firmware()!r}")


def tune(chanspec: int) -> int:
    """Set a 5 GHz chanspec in factory mode and return the read-back value."""
    wl_down()
    setint("chanspec", chanspec)
    try:
        setint("mpc", 0)          # keep radio on; harmless if unsupported
    except PhoneError:
        pass
    wl_up()
    # WLC_SET_SCANSUPPRESS: Android keeps asking for scans, which would retune us.
    sh(f"{WLX} cmdsetint 116 1")
    return getint("chanspec") & 0xFFFF


def set_country_all() -> bool:
    """Best-effort: open all channels for factory testing. Returns success."""
    for val in ("#a", "#a/0", "ALL"):
        try:
            sh(f"{WLX} setstr country {val}")
            return True
        except PhoneError:
            continue
    return False


def restore_reboot() -> None:
    """Reboot: reloads STA firmware, restores SELinux enforcing, clears root."""
    try:
        sh("reboot", timeout=10)
    except Exception:
        pass


# ---- streaming ----------------------------------------------------------

def stream(poll_args: Sequence[str], chunk: int, delay_us: int,
           forever: bool = True) -> Iterator[tuple[int, str]]:
    """Yield (t_us, hexfield) by running wlx poll* on-device.

    poll_args is the wlx sub-command + fixed args WITHOUT the trailing
    count/delay (those are supplied here). The on-device loop keeps per-call
    overhead off the USB link. Reconnecting costs a gap of about 0.2 s, so use a
    very large chunk while timing. Raises PhoneError if readings stop coming.
    """
    empty = 0
    while True:
        got = 0
        cmd = [*ADB_CMD, "exec-out", "su", "-c",
               f"{WLX} " + " ".join([*poll_args, str(chunk), str(delay_us)])]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True,
                                bufsize=1)
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line or line.startswith("err") or line.startswith("usage"):
                    continue
                parts = line.split()
                if len(parts) < 2:
                    continue
                try:
                    t = int(parts[0])
                except ValueError:
                    continue
                got += 1
                yield t, parts[1]
        finally:
            proc.terminate()
            proc.stdout.close()
            proc.wait()
            try:              # only ever matches our own reader
                sh(f"pkill -f '^{WLX} {poll_args[0]} '; true")
            except Exception:
                pass
        if not forever:
            return
        empty = 0 if got else empty + 1
        if empty >= 3:
            raise PhoneError("the phone stopped sending readings")
