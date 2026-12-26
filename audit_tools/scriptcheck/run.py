"""Run a prebuilt throwaway script checker on an offline API 23 Android emulator."""

import argparse
import json
import re
import secrets
import subprocess
import time
from collections import Counter
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--serial", required=True)
    parser.add_argument(
        "--preinstalled",
        action="store_true",
        help="APK already installed on this fresh AVD",
    )
    parser.add_argument(
        "--offline-modules",
        action="store_true",
        help="Run the reviewed private offline graph",
    )
    parser.add_argument(
        "--reverse",
        action="store_true",
        help="Run the offline site list in reverse order",
    )
    parser.add_argument(
        "--diagnose-parsers",
        action="store_true",
        help="Separate test with three throw-only parser bindings",
    )
    args = parser.parse_args()
    if (args.reverse or args.diagnose_parsers) and not args.offline_modules:
        parser.error("--reverse and --diagnose-parsers require --offline-modules")
    if not re.fullmatch(r"emulator-[0-9]+", args.serial):
        raise ValueError("Use only an isolated cloud emulator")
    path = args.work / "scriptcheck"
    package = "org.x3.scriptcheck"

    def adb(*cmd):
        return (
            subprocess.check_output(["adb", "-s", args.serial, *cmd], timeout=300)
            .decode()
            .strip()
        )

    if (
        adb("shell", "getprop", "ro.kernel.qemu") != "1"
        or adb("shell", "ip", "route")
        or adb("shell", "ip", "-6", "route", "show", "default")
        or adb("shell", "getprop", "ro.build.version.sdk") != "23"
    ):
        raise ValueError("Not an offline Android 6 emulator")
    expected = dict(
        line.split() for line in (path / "assets/items").read_text().splitlines()
    )
    if not args.preinstalled:
        print(adb("install", "-r", str(path / "probe.apk")), flush=True)
    if args.offline_modules:
        graph = json.loads((path / "assets/graph").read_text())
        expected = {
            k: r["digest"]
            for k, r in graph.items()
            if not args.diagnose_parsers or r["rule"]
        }
        run = secrets.token_hex(8)
        if (
            not expected
            or adb("shell", "ip", "route")
            or adb("shell", "ip", "-6", "route")
        ):
            raise ValueError("Require a complete module graph and offline emulator")
        print(
            adb(
                "shell",
                "am",
                "startservice",
                "-n",
                package + "/.Offline",
                "--es",
                "runId",
                run,
                "--ez",
                "reverse",
                str(args.reverse).lower(),
                "--ez",
                "diagnostic",
                str(args.diagnose_parsers).lower(),
            ),
            flush=True,
        )
    else:
        run = "results"
        adb("shell", "pm", "clear", package)
        print(adb("shell", "am", "start", "-W", "-n", package + "/.Check"), flush=True)
    completed = 0
    for _ in range(480 if args.offline_modules else 90):
        time.sleep(5 if args.offline_modules else 1)
        try:
            data = adb("exec-out", "run-as", package, "cat", "files/" + run)
        except subprocess.CalledProcessError:
            continue
        if not data.endswith("}"):
            continue
        records = list(map(json.loads, data.splitlines()))
        if len({r["id"] for r in records}) != len(records) or any(
            r["api"] != 23 or expected.get(r["id"]) != r["digest"] for r in records
        ):
            raise ValueError("Result mismatch")
        if any(
            (r.get("mode") == "PARSER_DENIAL_DIAGNOSTIC") != args.diagnose_parsers
            for r in records
        ):
            raise ValueError("Diagnostic/baseline mode mismatch")
        if args.offline_modules and len(records) > completed:
            completed = len(records)
            print(f"Offline checks {completed}/{len(expected)}", flush=True)
            (path / (run + ".partial.jsonl")).write_text(data + "\n")
        if len(records) == len(expected):
            if args.offline_modules:
                if adb("shell", "ip", "route") or adb("shell", "ip", "-6", "route"):
                    raise ValueError("Routing changed")
            else:
                records.extend(
                    map(json.loads, (path / "python.jsonl").read_text().splitlines())
                )
            output = "offline.jsonl" if args.offline_modules else "results.jsonl"
            if args.diagnose_parsers:
                output = "diagnostic.jsonl"
            (path / output).write_text("".join(json.dumps(r) + "\n" for r in records))
            print(Counter(r["status"] for r in records))
            return
    raise TimeoutError("Missing Android script checks")


if __name__ == "__main__":
    main()
