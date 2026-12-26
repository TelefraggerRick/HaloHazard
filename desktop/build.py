"""Builds RaceTimer.exe with the compiler that comes with Windows (.NET Framework 4.8). Nothing to download.

    python desktop/build.py
"""
import pathlib, shutil, subprocess

HERE = pathlib.Path(__file__).resolve().parent
NET = pathlib.Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319")
MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<assembly manifestVersion="1.0" xmlns="urn:schemas-microsoft-com:asm.v1">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false"/></requestedPrivileges></security></trustInfo>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application><supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/></application></compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings><dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2</dpiAwareness><dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware></windowsSettings></application>
</assembly>"""


def icon(path):
    """The phone app's gate, drawn again."""
    from PIL import Image, ImageDraw
    n = 1024; im = Image.new("RGBA", (n, n)); d = ImageDraw.Draw(im); k = n / 72
    box = lambda *v: [(x - 18) * k for x in v]
    d.rounded_rectangle([0, 0, n - 1, n - 1], n // 5, "#101418")
    d.pieslice(box(32, 28, 76, 72), 180, 360, "white"); d.rectangle(box(32, 50, 76, 76), "white")
    d.pieslice(box(41, 37, 67, 63), 180, 360, "#101418"); d.rectangle(box(41, 50, 67, 77), "#101418")
    d.rectangle(box(47, 66, 61, 76), "#F26B1D")
    im.resize((256, 256), Image.LANCZOS).save(path, sizes=[(s, s) for s in (16, 24, 32, 48, 64, 256)])


def main():
    ico = HERE / "icon.ico"
    if not ico.exists():
        icon(ico)
    build = HERE / "build"; build.mkdir(exist_ok=True); man = build / "app.manifest"; man.write_text(MANIFEST, encoding="utf-8")
    speech = next(pathlib.Path(r"C:\Windows\Microsoft.NET\assembly\GAC_MSIL\System.Speech").rglob("System.Speech.dll"))
    refs = [NET / "WPF" / f for f in ("PresentationFramework.dll", "PresentationCore.dll", "WindowsBase.dll")] + [NET / "System.Xaml.dll", NET / "System.Web.Extensions.dll", speech]
    exe = HERE / "RaceTimer.exe"
    subprocess.run([str(NET / "csc.exe"), "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu", "/codepage:65001", f"/out:{exe}", f"/win32icon:{ico}", f"/win32manifest:{man}",
                    f"/resource:{ico},icon.ico", *[f"/r:{r}" for r in refs], *[str(f) for f in sorted(HERE.glob("*.cs"))]], check=True)
    dll = HERE.parent / "adapter" / "halosdr.dll"
    if dll.exists():
        shutil.copyfile(dll, HERE / "halosdr.dll")      # the USB adapter's driver, loaded only when an adapter is used
    print("built", exe, exe.stat().st_size // 1024, "KB")


main()
