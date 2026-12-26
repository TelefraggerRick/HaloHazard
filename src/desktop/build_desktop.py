#!/usr/bin/env python3
"""Build script for HaloHazard Native Windows Desktop Application (HaloHazard.exe).

1. Compiles Win32 resource file (`halohazard.rc` + `halohazard.ico`) via `zig rc`.
2. Compiles native C++20 Win32 + WebView2 desktop shell (`win_main.cpp`) -> `HaloHazard.exe`.
3. With `--package`, freezes the Python server + `HaloInterface` + `halosdr.dll` via PyInstaller into
   a standalone, zero-dependency Windows desktop bundle in `dist/HaloHazard/`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DIST_DIR = ROOT / "dist" / "HaloHazard"


def find_zig_base() -> list[str]:
    zig = shutil.which("zig")
    if zig:
        return [zig]
    uvx_candidates = [
        shutil.which("uvx"),
        str(Path.home() / ".local" / "bin" / ("uvx.exe" if os.name == "nt" else "uvx")),
    ]
    for uvx in uvx_candidates:
        if uvx and Path(uvx).exists():
            return [uvx, "--from", "ziglang", "python-zig"]
    raise RuntimeError("Could not find `zig` or `uvx` to invoke ziglang compiler.")


def build_native_shell(out_exe: Path) -> Path:
    zig_base = find_zig_base()
    build_dir = HERE / "build"
    build_dir.mkdir(parents=True, exist_ok=True)

    res_file = build_dir / "halohazard.res"
    rc_cmd = zig_base + ["rc", "--", str(HERE / "halohazard.rc"), str(res_file)]
    print("Compiling Win32 icon & version resource (halohazard.rc)...")
    rc_res = subprocess.run(rc_cmd, cwd=str(HERE), capture_output=True, text=True)
    if rc_res.returncode != 0:
        raise RuntimeError(f"zig rc failed:\n{rc_res.stderr}\n{rc_res.stdout}")

    out_exe.parent.mkdir(parents=True, exist_ok=True)
    cxx_cmd = zig_base + [
        "c++",
        "-target",
        "x86_64-windows-gnu",
        "-std=c++20",
        "-O2",
        "-Wl,--subsystem,windows",
        f"-I{HERE / 'include'}",
        str(HERE / "win_main.cpp"),
        str(res_file),
        "-luser32",
        "-lshell32",
        "-lole32",
        "-loleaut32",
        "-ladvapi32",
        "-lshlwapi",
        "-lversion",
        "-ldwmapi",
        "-lws2_32",
        "-lgdi32",
        "-o",
        str(out_exe),
    ]
    print(f"Compiling native Win32 + WebView2 desktop shell -> {out_exe} ...")
    res = subprocess.run(cxx_cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Failed compiling HaloHazard.exe:\n{res.stderr}")
    print(f"Built {out_exe} ({out_exe.stat().st_size / 1024:.1f} KiB) successfully!")
    return out_exe


def package_standalone_bundle(make_zip: bool = True) -> Path:
    venv_py = ROOT / ".venv" / "Scripts" / "python.exe"
    if not venv_py.exists():
        raise RuntimeError(f"Expected Python 3.12 virtualenv at {venv_py}")

    halosdr_dll = ROOT / "src" / "halosdr" / "halosdr.dll"
    if not halosdr_dll.exists():
        print("halosdr.dll missing — building native SDR library first...")
        subprocess.run([str(venv_py), str(ROOT / "src" / "halosdr" / "build_halosdr.py")], check=True)

    # Ensure pyinstaller is installed in .venv
    chk = subprocess.run([str(venv_py), "-m", "PyInstaller", "--version"], capture_output=True, text=True)
    if chk.returncode != 0:
        uv = Path.home() / ".local" / "bin" / "uv.exe"
        print("Installing PyInstaller into .venv...")
        subprocess.run(
            [str(uv), "pip", "install", "--python", str(venv_py), "pyinstaller"],
            check=True,
        )

    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Build HaloHazard.exe into dist/HaloHazard/HaloHazard.exe (and update root dev copy)
    dist_exe = DIST_DIR / "HaloHazard.exe"
    build_native_shell(dist_exe)
    shutil.copy2(dist_exe, ROOT / "HaloHazard.exe")
    shutil.copy2(HERE / "halohazard.ico", DIST_DIR / "halohazard.ico")

    # 2. Freeze Python server + HaloInterface + halosdr.dll into dist/HaloHazard/engine/halohazard-engine.exe
    srv_dir = ROOT / "src" / "server"
    intf_dir = ROOT / "src" / "interface"
    src_dir = ROOT / "src"
    pyi_work = HERE / "build" / "pyi_work"
    pyi_spec = HERE / "build" / "pyi_spec"

    # Collect dynamic interface/server modules imported via importlib in server.py
    hidden_imports = [
        "HaloInterface",
        "RHInterface",
        "MockInterface",
        "MockSignal",
        "BaseHardwareInterface",
        "Node",
        "Plugins",
        "Sensors",
        "sensor",
        "i2c_helper",
        "i2c_node",
        "serial_node",
        "bme280_sensor",
        "ina219_sensor",
        "linux_sensor",
        "url_port",
        "halosdr",
        "halosdr.halosdr_wrapper",
        "engineio.async_drivers.gevent",
        "geventwebsocket.handler",
        "sqlalchemy.sql.default_comparator",
        "sqlalchemy.dialects.sqlite",
    ]

    # Collect all server/*.py modules so bundled_plugins importing RHData/RHUI/etc. resolve cleanly
    for py_file in srv_dir.glob("*.py"):
        if py_file.stem not in ("server", "__init__"):
            hidden_imports.append(py_file.stem)
    for py_file in (srv_dir / "util").glob("*.py"):
        if py_file.stem != "__init__":
            hidden_imports.append(f"util.{py_file.stem}")

    sep = ";" if os.name == "nt" else ":"
    add_data = [
        f"{srv_dir / 'templates'}{sep}templates",
        f"{srv_dir / 'static'}{sep}static",
        f"{srv_dir / 'bundled_plugins'}{sep}bundled_plugins",
        f"{srv_dir / 'language.json'}{sep}.",
        f"{ROOT / 'doc'}{sep}doc",
    ]
    add_binaries = [
        f"{halosdr_dll}{sep}halosdr",
    ]

    pyi_cmd = [
        str(venv_py),
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--noconsole",
        "--name",
        "halohazard-engine",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(pyi_work),
        "--specpath",
        str(pyi_spec),
        "--paths",
        str(srv_dir),
        "--paths",
        str(intf_dir),
        "--paths",
        str(src_dir),
    ]
    for hi in hidden_imports:
        pyi_cmd += ["--hidden-import", hi]
    for ad in add_data:
        pyi_cmd += ["--add-data", ad]
    for ab in add_binaries:
        pyi_cmd += ["--add-binary", ab]
    pyi_cmd.append(str(srv_dir / "server.py"))

    print("Freezing HaloHazard backend engine via PyInstaller...")
    res = subprocess.run(pyi_cmd, cwd=str(ROOT))
    if res.returncode != 0:
        raise RuntimeError("PyInstaller failed freezing halohazard-engine")

    # Rename dist/HaloHazard/halohazard-engine -> dist/HaloHazard/engine
    frozen_dir = DIST_DIR / "halohazard-engine"
    engine_dir = DIST_DIR / "engine"
    if engine_dir.exists():
        shutil.rmtree(engine_dir)
    frozen_dir.rename(engine_dir)

    # Also copy templates/static/bundled_plugins/language.json next to halohazard-engine.exe if server.py resolves PROGRAM_DIR
    for item_name in ("templates", "static", "bundled_plugins", "language.json"):
        src_item = srv_dir / item_name
        dst_item = engine_dir / item_name
        if not dst_item.exists():
            if src_item.is_dir():
                shutil.copytree(src_item, dst_item)
            elif src_item.is_file():
                shutil.copy2(src_item, dst_item)

    # Copy LICENSE & README + convenience Desktop shortcut script
    for doc_name in ("LICENSE", "README.md"):
        if (ROOT / doc_name).exists():
            shutil.copy2(ROOT / doc_name, DIST_DIR / doc_name)

    shortcut_script = DIST_DIR / "Create-Desktop-Shortcut.cmd"
    shortcut_script.write_text(
        '@echo off\r\n'
        'setlocal\r\n'
        'set "APPDIR=%~dp0"\r\n'
        'powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; '
        '$s = $ws.CreateShortcut([Environment]::GetFolderPath(\'Desktop\') + \'\\HaloHazard.lnk\'); '
        '$s.TargetPath = \'%\' + \'APPDIR%HaloHazard.exe\'; '
        '$s.WorkingDirectory = \'%\' + \'APPDIR%\'; '
        '$s.IconLocation = \'%\' + \'APPDIR%HaloHazard.exe,0\'; '
        '$s.Description = \'HaloHazard Single-Card Wi-Fi SDR FPV Race Timer\'; '
        '$s.Save()"\r\n'
        'echo Created HaloHazard shortcut on your Desktop!\r\n',
        encoding="utf-8",
    )

    if make_zip:
        zip_path = ROOT / "dist" / "HaloHazard-Win64.zip"
        if zip_path.exists():
            zip_path.unlink()
        print(f"Creating portable release archive {zip_path} ...")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for file_path in DIST_DIR.rglob("*"):
                if file_path.is_file():
                    arcname = Path("HaloHazard") / file_path.relative_to(DIST_DIR)
                    zf.write(file_path, str(arcname))
        print(f"Created {zip_path} ({zip_path.stat().st_size / (1024 * 1024):.1f} MiB)")

    print(f"\nStandalone Windows Desktop Application ready at: {dist_exe}")
    return dist_exe


def main() -> int:
    ap = argparse.ArgumentParser(description="Build HaloHazard native Windows desktop app")
    ap.add_argument("--package", action="store_true", help="Freeze full standalone bundle in dist/HaloHazard/")
    ap.add_argument("--no-zip", action="store_true", help="Skip creating dist/HaloHazard-Win64.zip")
    args = ap.parse_args()

    if args.package:
        package_standalone_bundle(make_zip=not args.no_zip)
    else:
        build_native_shell(ROOT / "HaloHazard.exe")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
