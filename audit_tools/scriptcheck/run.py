"""Run a prebuilt throwaway script checker on an offline API 23 Android emulator."""

import argparse
import json
import re
import subprocess
import time
from collections import Counter
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--preinstalled", action="store_true", help="APK already installed on this fresh AVD")
    args = parser.parse_args()
    if not re.fullmatch(r"emulator-[0-9]+", args.serial):
        raise ValueError("Use only an isolated cloud emulator")
    path = args.work / "scriptcheck"
    package = "org.x3.scriptcheck"

    def adb(*cmd):
        return subprocess.check_output(["adb", "-s", args.serial, *cmd], timeout=300).decode().strip()

    if (
        adb("shell", "getprop", "ro.kernel.qemu") != "1"
        or adb("shell", "ip", "route")
        or adb("shell", "ip", "-6", "route", "show", "default")
        or adb("shell", "getprop", "ro.build.version.sdk") != "23"
    ):
        raise ValueError("Not an offline Android 6 emulator")
    expected = dict(line.split() for line in (path / "assets/items").read_text().splitlines())
    if not args.preinstalled:
        print(adb("install", "-r", str(path / "probe.apk")), flush=True)
    adb("shell", "pm", "clear", package)
    print(adb("shell", "am", "start", "-W", "-n", package + "/.Check"), flush=True)
    for _ in range(90):
        time.sleep(1)
        data = adb("exec-out", "run-as", package, "cat", "files/results")
        if data.endswith("}") and len(data.splitlines()) == len(expected):
            records = list(map(json.loads, data.splitlines()))
            if {r["id"]: r["digest"] for r in records} != expected or any(r["api"] != 23 for r in records):
                raise ValueError("Result mismatch")
            records.extend(map(json.loads, (path / "python.jsonl").read_text().splitlines()))
            (path / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
            print(Counter(r["status"] for r in records))
            return
    raise TimeoutError("Missing Android script checks")


if __name__ == "__main__":
    main()
