"""Run the trusted offline APK on an isolated API 23 emulator and record screenshots."""

import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

PACKAGE = "dev.x3.offlinevideo"


def adb(*args):
    serial = os.environ["ANDROID_SERIAL"]
    if not re.fullmatch(r"emulator-[0-9]+", serial):
        raise SystemExit("Use an isolated emulator only.")
    return subprocess.check_output(["adb", "-s", serial, *args], timeout=24)


def capture(out, idx, j):
    if PACKAGE not in adb("shell", "dumpsys window windows | grep mCurrentFocus").decode():
        raise RuntimeError("Unexpected foreground activity")
    raw = adb("exec-out", "screencap")
    if len(raw) != 640 * 360 * 2 + 12:
        raise RuntimeError("Expected 640x360 RGB565 emulator")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb565le",
            "-s",
            "640x360",
            "-skip_initial_bytes",
            "12",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-pix_fmt",
            "rgb24",
            out / f"{idx}-{j}.png",
        ],
        input=raw,
        check=True,
    )


def record(out):
    if adb("shell", "getprop", "ro.build.version.sdk").strip() != b"23":
        raise RuntimeError("Expected an Android 6.0 emulator")
    if adb("shell", "ip route").strip():
        raise RuntimeError("Use the offline emulator")
    apk_path = adb("shell", "pm", "path", PACKAGE).decode().strip().removeprefix("package:")
    if not re.fullmatch(r"/data/app/dev\.x3\.offlinevideo-[0-9]+/base\.apk", apk_path):
        raise RuntimeError("Probe APK not installed")
    if sha256(adb("exec-out", "cat", apk_path)).digest() != sha256((out / "probe.apk").read_bytes()).digest():
        raise RuntimeError("Installed probe differs from this run")
    adb("shell", "am", "force-stop", PACKAGE)
    log = out / "trace.log"
    with log.open("xb") as fp:
        stream = subprocess.Popen(
            [
                "adb",
                "-s",
                os.environ["ANDROID_SERIAL"],
                "logcat",
                "-T",
                "1",
                "-v",
                "raw",
                "-s",
                "X3Offline:I",
                "*:S",
            ],
            stdout=fp,
        )
        try:
            time.sleep(1)
            (out / "clock.txt").write_text(datetime.now(UTC).isoformat())
            adb("shell", "am", "start", "-n", PACKAGE + "/.Probe")
            start = time.monotonic()
            for idx in range(2):
                while f"BEGIN {idx}" not in log.read_text().splitlines():
                    if time.monotonic() - start > 100:
                        raise TimeoutError("No video start")
                    time.sleep(0.25)
                for j in range(2):
                    time.sleep(2)
                    capture(out, idx, j)
            while "END" not in log.read_text().splitlines():
                if time.monotonic() - start > 125:
                    raise TimeoutError("No video end")
                time.sleep(0.25)
        finally:
            stream.terminate()
            stream.wait(timeout=10)
            adb("shell", "am", "force-stop", PACKAGE)


if __name__ == "__main__":
    record(Path(sys.argv[1]).resolve())
