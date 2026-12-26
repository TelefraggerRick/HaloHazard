#!/usr/bin/env python3
"""Build script for halosdr native shared library (halosdr.dll / libhalosdr.so / libhalosdr.dylib).

Uses `zig c++` / `zig cc` (via `uvx --from ziglang python-zig` or `zig` on PATH) or system GCC/Clang.
Statically embeds the WinUSB RAW_IO-patched libusb on Windows so halosdr.dll has zero external DLL dependencies.
"""

import concurrent.futures
import os
import platform
import re
import shutil
import subprocess
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor"
BUILD_DIR = HERE / "build"


def find_compiler():
    """Locate zig compiler (preferred on Windows) or system clang++/g++."""
    zig = shutil.which("zig")
    if zig:
        return [zig, "cc"], [zig, "c++"], True

    uvx_candidates = [
        shutil.which("uvx"),
        str(Path.home() / ".local" / "bin" / ("uvx.exe" if os.name == "nt" else "uvx")),
    ]
    for uvx in uvx_candidates:
        if uvx and Path(uvx).exists():
            base = [uvx, "--from", "ziglang", "python-zig"]
            return base + ["cc"], base + ["c++"], True

    cxx = shutil.which("g++") or shutil.which("clang++")
    cc = shutil.which("gcc") or shutil.which("clang")
    if cxx and cc:
        return [cc], [cxx], False

    raise RuntimeError(
        "No C/C++20 compiler found. Install zig (`uv tool install ziglang`) or GCC/Clang."
    )


def build():
    cc_cmd, cxx_cmd, is_zig = find_compiler()
    sys_name = platform.system()
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    obj_dir = BUILD_DIR / "obj"
    obj_dir.mkdir(parents=True, exist_ok=True)

    target_flags = []
    if is_zig and sys_name == "Windows":
        target_flags = ["-target", "x86_64-windows-gnu"]

    dvr = VENDOR / "devourer"
    wsdr = VENDOR / "wifi-sdr"
    lu = VENDOR / "libusb"

    common_includes = [
        f"-I{HERE}",
        f"-I{lu}",
        f"-I{lu / 'libusb'}",
        f"-I{lu / 'libusb' / 'os'}",
        f"-I{wsdr / 'src'}",
        f"-I{wsdr / 'fw'}",
        f"-I{dvr / 'src'}",
        f"-I{dvr / 'hal'}",
        f"-I{dvr / 'hal' / 'phydm' / 'rtl8822b'}",
        f"-I{dvr / 'hal' / 'phydm' / 'rtl8822c'}",
        f"-I{dvr / 'hal' / 'phydm' / 'rtl8822e'}",
        f"-I{dvr / 'examples' / 'common'}",
    ]

    defines = [
        "-DNDEBUG",
        "-D_USE_MATH_DEFINES",
        "-DDEVOURER_HAVE_JAGUAR2=1",
        "-DDEVOURER_HAVE_JAGUAR2_8822B=1",
        "-DDEVOURER_HAVE_JAGUAR3=1",
        "-DDEVOURER_HAVE_JAGUAR3_8822C=1",
        "-DDEVOURER_HAVE_JAGUAR3_8822E=1",
    ]
    if sys_name == "Windows":
        defines += ["-DWIN32_LEAN_AND_MEAN", "-D_WIN32_WINNT=0x0601"]
    cpp_extra_defines = ["-DNOMINMAX"] if sys_name == "Windows" else []

    # Collect C and C++ sources
    c_sources = []
    if sys_name == "Windows":
        c_sources += [
            lu / "libusb" / "core.c",
            lu / "libusb" / "descriptor.c",
            lu / "libusb" / "hotplug.c",
            lu / "libusb" / "io.c",
            lu / "libusb" / "strerror.c",
            lu / "libusb" / "sync.c",
            lu / "libusb" / "os" / "events_windows.c",
            lu / "libusb" / "os" / "threads_windows.c",
            lu / "libusb" / "os" / "windows_common.c",
            lu / "libusb" / "os" / "windows_usbdk.c",
            lu / "libusb" / "os" / "windows_winusb.c",
        ]

    c_sources += [
        dvr / "src" / "Radiotap.c",
        dvr / "hal" / "hal8822b_fw.c",
        dvr / "hal" / "phydm" / "rtl8822b" / "Hal8822b_PhyTables.c",
        dvr / "hal" / "hal8822c_fw.c",
        dvr / "hal" / "phydm" / "rtl8822c" / "Hal8822c_PhyTables.c",
        dvr / "hal" / "phydm" / "rtl8822c" / "Hal8822c_IqkNctl.c",
        dvr / "hal" / "hal8822e_fw.c",
        dvr / "hal" / "phydm" / "rtl8822e" / "Hal8822e_PhyTables.c",
    ]

    cpp_sources = [
        # devourer core
        dvr / "src" / "HalmacCfgParam.cpp",
        dvr / "src" / "ParsedRadioPacket.cpp",
        dvr / "src" / "RadiotapBuilder.cpp",
        dvr / "src" / "RtlAdapter.cpp",
        dvr / "src" / "UsbTransport.cpp",
        dvr / "src" / "UsbDeviceLock.cpp",
        dvr / "src" / "UsbOpen.cpp",
        dvr / "src" / "TxMode.cpp",
        dvr / "src" / "TxPower.cpp",
        dvr / "src" / "LinkHealth.cpp",
        dvr / "src" / "chanmig" / "ChannelScore.cpp",
        dvr / "src" / "chanmig" / "MigGate.cpp",
        dvr / "src" / "sensing" / "SenseWindow.cpp",
        dvr / "src" / "SignalStop.cpp",
        dvr / "src" / "WiFiDriver.cpp",
        dvr / "src" / "LaCapture.cpp",
        dvr / "src" / "PhyTableLoader.cpp",
        # devourer Jaguar2 (8822B)
        dvr / "src" / "jaguar2" / "RtlJaguar2Device.cpp",
        dvr / "src" / "jaguar2" / "HalJaguar2.cpp",
        dvr / "src" / "jaguar2" / "HalmacJaguar2Fw.cpp",
        dvr / "src" / "jaguar2" / "HalmacJaguar2MacInit.cpp",
        dvr / "src" / "jaguar2" / "Phy8822bTables.cpp",
        dvr / "src" / "jaguar2" / "Halrf8822b.cpp",
        # devourer Jaguar3 (8822C / 8822E)
        dvr / "src" / "jaguar3" / "RtlJaguar3Device.cpp",
        dvr / "src" / "jaguar3" / "HalJaguar3.cpp",
        dvr / "src" / "jaguar3" / "HalmacJaguar3Fw.cpp",
        dvr / "src" / "jaguar3" / "HalmacJaguar3MacInit.cpp",
        dvr / "src" / "jaguar3" / "RadioManagementJaguar3.cpp",
        dvr / "src" / "jaguar3" / "PhydmRuntimeJaguar3.cpp",
        dvr / "src" / "jaguar3" / "PhyTableLoaderJaguar3.cpp",
        dvr / "src" / "jaguar3" / "Phy8822cTables.cpp",
        dvr / "src" / "jaguar3" / "Halrf8822c.cpp",
        dvr / "src" / "jaguar3" / "Phy8822eTables.cpp",
        dvr / "src" / "jaguar3" / "Halrf8822e.cpp",
        # wifi-sdr core
        wsdr / "src" / "rtlreg.cpp",
        wsdr / "src" / "session.cpp",
        wsdr / "src" / "la88xx.cpp",
        wsdr / "src" / "cpu88xx.cpp",
        wsdr / "src" / "c2h88xx.cpp",
        wsdr / "src" / "stream88xx.cpp",
        wsdr / "src" / "cpu8822c.cpp",
        wsdr / "src" / "stream_cu.cpp",
        wsdr / "src" / "receiver.cpp",
        wsdr / "src" / "usbmode.cpp",
        wsdr / "src" / "iqdsp.cpp",
        # HaloHazard C API & Multi-Channel RF Engine
        HERE / "halosdr_api.cpp",
    ]

    pic_flag = [] if sys_name == "Windows" else ["-fPIC"]

    tasks = []
    objects = []
    for src in c_sources:
        obj = obj_dir / f"{src.stem}_{zlib.crc32(str(src).encode()):08x}.o"
        objects.append(obj)
        cmd = (
            cc_cmd
            + target_flags
            + ["-O2", "-w", "-MD", "-MF", str(obj.with_suffix(".d"))]
            + pic_flag
            + defines
            + common_includes
            + ["-c", str(src), "-o", str(obj)]
        )
        tasks.append((src, obj, cmd))

    for src in cpp_sources:
        obj = obj_dir / f"{src.stem}_{zlib.crc32(str(src).encode()):08x}.o"
        objects.append(obj)
        cmd = (
            cxx_cmd
            + target_flags
            + ["-std=c++20", "-O3", "-w", "-MD", "-MF", str(obj.with_suffix(".d"))]
            + pic_flag
            + defines
            + cpp_extra_defines
            + common_includes
            + ["-c", str(src), "-o", str(obj)]
        )
        tasks.append((src, obj, cmd))

    def up_to_date(obj):
        """No source or header the object was made from has changed since."""
        dep = obj.with_suffix(".d")
        if not obj.exists() or not dep.exists():
            return False
        text = dep.read_text(encoding="utf-8", errors="replace").replace("\\\n", " ").replace("\\\r\n", " ")
        names = re.split(r"(?<!\\)\s+", text.split(": ", 1)[1].strip())
        made = obj.stat().st_mtime
        try:
            return all(os.stat(n.replace("\\ ", " ")).st_mtime <= made for n in names if n)
        except OSError:
            return False

    def compile_one(item):
        src, obj, cmd = item
        if up_to_date(obj):
            return None
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Failed compiling {src.name}:\n{res.stderr}")
        return src.name

    print(f"Compiling {len(tasks)} source files into halosdr shared library...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
        futures = [ex.submit(compile_one, t) for t in tasks]
        for f in concurrent.futures.as_completed(futures):
            name = f.result()
            if name:
                print(f"  [OK] {name}")

    if sys_name == "Windows":
        out_lib = HERE / "halosdr.dll"
        link_libs = ["-lsetupapi", "-lole32", "-ladvapi32", "-lcfgmgr32", "-lws2_32"]
    elif sys_name == "Darwin":
        out_lib = HERE / "libhalosdr.dylib"
        link_libs = ["-lusb-1.0", "-lpthread"]
    else:
        out_lib = HERE / "libhalosdr.so"
        link_libs = ["-lusb-1.0", "-lpthread"]

    link_cmd = (
        cxx_cmd
        + target_flags
        + ["-shared", "-O3", "-s"]
        + [str(o) for o in objects]
        + link_libs
        + ["-o", str(out_lib)]
    )
    print(f"Linking {out_lib.name}...")
    res = subprocess.run(link_cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Linking failed:\n{res.stderr}")

    print(f"Built {out_lib} ({out_lib.stat().st_size / 1024:.1f} KiB) successfully!")
    return out_lib


if __name__ == "__main__":
    build()
