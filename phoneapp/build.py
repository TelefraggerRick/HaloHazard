"""Builds racetimer.apk with the Android SDK tools alone (no Gradle, no downloads).

    python phoneapp/build.py             build
    python phoneapp/build.py --install   build and put it on the phone
    python phoneapp/build.py --fake      test build with made-up drones instead of the radio
"""
import os, pathlib, shutil, subprocess, sys, zipfile

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "build"
SDK = pathlib.Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk"
JBIN = pathlib.Path(r"C:\Program Files\Android\Android Studio\jbr\bin")
BT = sorted((SDK / "build-tools").iterdir())[-1]
JAR = sorted((SDK / "platforms").iterdir())[-1] / "android.jar"
FAKE = "--fake" in sys.argv
WLX = HERE / "test" / "fake_wlx" if FAKE else HERE.parent / "fpvtimer" / "src" / "wlx"      # both built with Zig, see README


def run(*cmd):
    subprocess.run([str(c) for c in cmd], check=True)


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "gen").mkdir(parents=True); (OUT / "classes").mkdir()
    run(BT / "aapt2.exe", "compile", "--dir", HERE / "res", "-o", OUT / "res.zip")
    run(BT / "aapt2.exe", "link", "-I", JAR, "--manifest", HERE / "AndroidManifest.xml", "--java", OUT / "gen", "-o", OUT / "app.apk", OUT / "res.zip")
    src = [*(HERE / "src").rglob("*.java"), *(OUT / "gen").rglob("*.java")]
    run(JBIN / "javac.exe", "-nowarn", "-encoding", "UTF-8", "--release", "17", "-cp", JAR, "-d", OUT / "classes", *src)
    run(JBIN / "jar.exe", "cf", OUT / "classes.jar", "-C", OUT / "classes", ".")
    run(JBIN / "java.exe", "-cp", BT / "lib" / "d8.jar", "com.android.tools.r8.D8", "--release", "--min-api", "31", "--lib", JAR, "--output", OUT, OUT / "classes.jar")
    with zipfile.ZipFile(OUT / "app.apk", "a", zipfile.ZIP_DEFLATED) as z:
        z.write(OUT / "classes.dex", "classes.dex")
        z.write(WLX, "lib/arm64-v8a/libwlx.so")
    run(BT / "zipalign.exe", "-f", "4", OUT / "app.apk", OUT / "aligned.apk")
    key = HERE / "debug.keystore"
    if not key.exists():
        run(JBIN / "keytool.exe", "-genkeypair", "-keystore", key, "-storepass", "android", "-keypass", "android", "-alias", "debug",
            "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000", "-dname", "CN=Race Timer debug")
    apk = OUT / "racetimer-fake.apk" if FAKE else HERE / "racetimer.apk"; signer = [JBIN / "java.exe", "-jar", BT / "lib" / "apksigner.jar"]
    run(*signer, "sign", "--ks", key, "--ks-pass", "pass:android", "--key-pass", "pass:android", "--out", apk, OUT / "aligned.apk")
    run(*signer, "verify", apk)
    print("built", apk, apk.stat().st_size // 1024, "KB")
    if "--install" in sys.argv:
        dev = os.environ.get("FPV_DEVICE")      # only needed when more than one phone is connected
        run(SDK / "platform-tools" / "adb.exe", *(["-s", dev] if dev else []), "install", "-r", apk)


main()
