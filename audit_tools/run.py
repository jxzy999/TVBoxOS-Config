"""Resume the isolated API 23 probe by package. Requires an offline throwaway AVD."""

import argparse
import json
import re
import subprocess
import time
from collections import defaultdict
from pathlib import Path

from discovery.drive import drive_class

COMPONENT = "org.x3.audit/com.github.tvbox.osc.api.Check"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--serial", required=True)
    parser.add_argument(
        "--groups", nargs="+", help="First ID of each JAR to run on this emulator"
    )
    parser.add_argument(
        "--retry", nargs="+", default=[], help="Resume a previously interrupted item"
    )
    parser.add_argument("--batch", type=int, choices=range(1, 9), default=1)
    parser.add_argument(
        "--retry-timeouts",
        action="store_true",
        help="Only repeat the most recent local TIMEOUTs, once per site",
    )
    parser.add_argument("--budget-ms", type=int, default=3000)
    parser.add_argument("--output", default="events.jsonl")
    args = parser.parse_args()
    if not 1000 <= args.budget_ms <= 30000 or (args.retry_timeouts and args.retry):
        parser.error("Use 1000..30000 ms and either --retry or --retry-timeouts")
    if not re.fullmatch(r"emulator-[0-9]+", args.serial):
        raise ValueError("Use only an isolated cloud emulator")

    def adb(*cmd):
        return (
            subprocess.check_output(["adb", "-s", args.serial, *cmd], timeout=80)
            .decode()
            .strip()
        )

    if (
        adb("shell", "getprop", "ro.kernel.qemu") != "1"
        or adb("shell", "ip", "route")
        or adb("shell", "ip", "-6", "route", "show", "default")
    ):
        raise ValueError("Not an offline emulator")
    groups = defaultdict(list)
    for line in (args.work / "probe/assets/items").read_text().splitlines():
        row = json.loads(line)
        if row["state"] == "DEX":
            if drive_class(row["data"]):
                raise ValueError(
                    "Re-stage the offline APK to skip drive entries before running batches"
                )
            groups[row["dep"]].append(row["id"])
    path = args.work / args.output

    def read():
        data = adb("exec-out", "run-as", "org.x3.audit", "cat", "files/events")
        records = [json.loads(line) for line in data.splitlines()]
        if not any(r.get("group") == "config" for r in records):
            raise ValueError("Finish the config run first")
        path.write_text(data + "\n")
        return records

    records = read()
    latest = {r["id"]: r for r in records if r["phase"] == "runtime"}
    for group, ids in groups.items():
        if args.groups and ids[0] not in args.groups:
            continue
        if not re.fullmatch("[a-f0-9]{64}", group):
            raise ValueError("bad package")
        filtered = []
        if args.retry_timeouts:
            ids = [
                sid
                for sid in ids
                if latest.get(sid, {}).get("error") == "TIMEOUT"
                and latest[sid].get("budgetMs", 3000) < args.budget_ms
            ]
            if not ids:
                continue
            filtered = ["--es", "only", ",".join(ids)]
        initial = len(records) if args.retry_timeouts else 0
        while True:
            started = {r["id"] for r in records[initial:] if r["phase"] == "start"}
            offset = next(
                (
                    i
                    for i, sid in enumerate(ids)
                    if sid not in started or sid in args.retry
                ),
                len(ids),
            )
            ended = {r["id"] for r in records[initial:] if r["phase"] == "runtime"}
            if (
                offset >= 2
                and all(sid not in ended for sid in ids[:offset])
                and not args.retry
            ):
                print(
                    "Package failed to start twice, holding remainder",
                    ids[0],
                    flush=True,
                )
                break
            if offset == len(ids):
                break
            print(
                time.strftime("%T"),
                ids[offset],
                len(ids) - offset,
                "pending in package",
                flush=True,
            )
            if adb("shell", "ip", "route"):
                raise ValueError("Emulator went online")
            adb(
                "shell",
                "am",
                "start",
                "-S",
                "--activity-clear-task",
                "-n",
                COMPONENT,
                "--es",
                "group",
                group,
                "--ei",
                "offset",
                str(offset),
                "--ei",
                "batch",
                str(args.batch),
                "--ei",
                "budget",
                str(args.budget_ms),
                *filtered,
            )
            if ids[offset] in args.retry:
                args.retry.remove(ids[offset])
            pending = len(records)
            changed = time.monotonic()
            while True:
                time.sleep(4)
                records = read()
                if len(records) > pending:
                    pending = len(records)
                    changed = time.monotonic()
                    if records[-1].get("group") == group or (
                        args.batch == 1 and records[-1].get("error") == "TIMEOUT"
                    ):
                        break
                if time.monotonic() - changed > 360 or (
                    time.monotonic() - changed > 35
                    and "org.x3.audit" not in adb("shell", "ps")
                ):
                    if not any(
                        r.get("id") == ids[offset] and r["phase"] == "start"
                        for r in records
                    ):
                        raise RuntimeError("No START for " + ids[offset])
                    break
    print("Finished", len(records), "events", flush=True)


if __name__ == "__main__":
    main()
