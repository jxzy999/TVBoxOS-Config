"""Collect metadata counters for a single fresh offline Android replay."""

import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path


def adb(*args):
    return subprocess.check_output(["adb", *args], text=True, timeout=60).strip()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(live, parser, defaults, gson, out):
    rows = json.loads((live / "results.json").read_text())
    expected = {r["id"]: r["sha256"] for r in rows if r["status"] == "PLAYLIST"}
    if not expected or expected != {f.stem: sha(f) for f in live.glob("*.body")}:
        raise ValueError("Playlist inventory mismatch")
    with tempfile.TemporaryFile() as stream:
        run = secrets.token_hex(8)
        reader = subprocess.Popen(["adb", "logcat", "-v", "raw", "X3Replay:I", "*:S"], stdout=stream)
        try:
            adb("shell", "am", "start", "-n", "org.x3.playlists/.Replay", "--es", "run", run)
            end = time.monotonic() + 600
            while time.monotonic() < end:
                time.sleep(3)
                log = os.pread(stream.fileno(), 1 << 20, 0).decode("utf-8")
                lines = [line[len(run) + 1 :] for line in log.splitlines() if line.startswith(run + " ")]
                if lines and lines[-1] == "done":
                    break
            else:
                raise TimeoutError("Replay unfinished")
        finally:
            reader.terminate()
            reader.wait(timeout=15)
    write_results(lines, expected, parser, defaults, gson, out)


def write_results(lines, expected, parser, defaults, gson, out):
    if not lines or lines[-1] != "done":
        raise ValueError("Replay incomplete")
    results = [json.loads(line) for line in lines[:-1]]
    if len(results) != len(expected) or {r["id"]: r["sha256"] for r in results} != expected:
        raise ValueError("Missing, duplicate, or mismatched records")
    if adb("shell", "ip route; ip -6 route"):
        raise ValueError("Unexpected network routes")
    doc = dict(
        checkedAt=datetime.now(UTC).isoformat(timespec="seconds"),
        api=int(adb("shell", "getprop", "ro.build.version.sdk")),
        abi=adb("shell", "getprop", "ro.product.cpu.abi"),
        test="TxtSubscribe.parseToJsonArray",
        playback=False,
        parserSha256=sha(parser),
        defaultConfigSha256=sha(defaults),
        gsonSha256=sha(gson),
        results=sorted(results, key=lambda r: r["id"]),
    )
    out.write_text(json.dumps(doc, indent=2) + "\n")
    print(len(results), "records collected")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
