"""UI driver for an already provisioned, offline X3 Android 6 test emulator.

No physical devices, installation, account changes, log files or screenshots.
The caller verifies Bundle.events and the returned performance records.
"""

import json
import os
import re
import subprocess
from contextlib import ExitStack
from hashlib import md5
from threading import Thread
from time import monotonic, sleep
from xml.etree import ElementTree

_PACKAGE = "com.github.tvbox.osc.jun.x3"
_HOME = _PACKAGE + "/com.github.tvbox.osc.ui.activity.HomeActivity"
_BASE = "http://127.0.0.1:18710"
_SUBSCRIPTION = "http://127.0.0.1:18685/config.json"
# This is ApiConfig.loadConfig's existing local filename, not a security check.
_CACHE = f"/data/data/{_PACKAGE}/files/" + md5(_SUBSCRIPTION.encode(), usedforsecurity=False).hexdigest()
_LOG = f"/data/data/{_PACKAGE}/no_backup/performance.jsonl"
_PORTS = ("tcp:18685", "tcp:18710")
_TARGET = "tcp:18710"
# The pipe gives the XML writer an openable stdout, even under adb exec-out.
# Never persist the UI hierarchy, which includes private titles and links.
_DUMP = "uiautomator dump --compressed /proc/self/fd/1 | cat"


def _adb(serial, *args, timeout=15):
    env = os.environ.copy()
    for key in (
        "ANDROID_SERIAL",
        "ADB_SERVER_SOCKET",
        "ANDROID_ADB_SERVER_ADDRESS",
        "ANDROID_ADB_SERVER_PORT",
        "ADB_SERVER_PORT",
    ):
        env.pop(key, None)
    try:
        job = subprocess.run(
            ["adb", "-s", serial, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError("ADB_TIMEOUT") from None
    except OSError:
        raise ValueError("ADB_UNAVAILABLE") from None
    if job.returncode:
        raise ValueError("ADB_FAILED")
    return job.stdout


def _offline(serial):
    for command in (("ip", "route"), ("ip", "-6", "route")):
        if _adb(serial, "shell", *command).strip():
            raise ValueError("NETWORK_ROUTE")


def _verify(serial):
    if not isinstance(serial, str) or not re.fullmatch(r"emulator-[0-9]{4}", serial):
        raise ValueError("EMULATOR_REQUIRED")
    for prop, expected in (("ro.kernel.qemu", b"1"), ("ro.build.version.sdk", b"23")):
        if _adb(serial, "shell", "getprop", prop).strip() != expected:
            raise ValueError("WRONG_EMULATOR")
    _offline(serial)
    package = _adb(serial, "shell", "dumpsys", "package", _PACKAGE)
    if not re.search(rb"Package \[" + re.escape(_PACKAGE.encode()) + rb"\]", package) or set(
        re.findall(rb"(?m)^\s*versionName=([^\s]+)", package)
    ) != {b"1.1.5"}:
        raise ValueError("WRONG_X3_PACKAGE")
    if _adb(serial, "shell", "ls", _CACHE).strip() != _CACHE.encode():
        raise ValueError("DEDICATED_CONFIG_REQUIRED")


def _mappings(serial):
    ports = {}
    for line in _adb(serial, "reverse", "--list").splitlines():
        fields = line.decode("ascii", "replace").split()
        if not fields:
            continue
        if len(fields) not in (2, 3):
            raise ValueError("UNKNOWN_REVERSE_MAPPING")
        source, target = fields[-2:]
        if source in ports:
            raise ValueError("AMBIGUOUS_REVERSE_MAPPING")
        ports[source] = target
    return ports


def _remove(serial, port):
    if _mappings(serial).get(port) == _TARGET:
        _adb(serial, "reverse", "--remove", port)


def _position(data, title=None):
    """Read only exact X3 resource IDs. Never interpolate a title into a command."""
    start = data.find(b"<hierarchy")
    end = data.find(b"</hierarchy>")
    if start < 0 or end < start:
        return None
    if len(data) > 4 * 1024 * 1024 or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("INVALID_UI_DUMP")
    try:
        tree = ElementTree.fromstring(data[start : end + 12])
    except ElementTree.ParseError:
        raise ValueError("INVALID_UI_DUMP") from None
    wanted = _PACKAGE + ":id/" + ("tvName" if title is not None else "tvPlay")
    hits = []
    for n in tree.iter("node"):
        if n.get("package") != _PACKAGE or n.get("resource-id") != wanted or n.get("enabled") != "true":
            continue
        if title is not None and n.get("text", "").strip() != title:
            continue
        if title is None and n.get("clickable") != "true":
            continue
        bounds = re.fullmatch(r"\[(\d{1,5}),(\d{1,5})\]\[(\d{1,5}),(\d{1,5})\]", n.get("bounds", ""))
        if bounds:
            x, y, right, bottom = map(int, bounds.groups())
            if x < right and y < bottom:
                hits.append(((x + right) // 2, (y + bottom) // 2))
    if len(hits) > 1:
        raise ValueError("AMBIGUOUS_UI_TARGET")
    return hits[0] if hits else None


def _tap(serial, title=None):
    end = monotonic() + 40
    while monotonic() < end:
        raw = _adb(serial, "exec-out", "sh", "-c", _DUMP, timeout=20)
        position = _position(raw, title)
        if position:
            _adb(serial, "shell", "input", "tap", *map(str, position))
            return
        sleep(1)
    raise TimeoutError("TITLE_NOT_FOUND" if title is not None else "PLAY_NOT_FOUND")


def _records(serial):
    data = _adb(serial, "exec-out", "cat", _LOG)
    if len(data) > 4 * 1024 * 1024:
        raise ValueError("LOG_TOO_LARGE")
    # The append-only store repairs incomplete tails on the next process launch.
    lines = data.splitlines()
    records = []
    for index, line in enumerate(lines):
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            if index == len(lines) - 1 and not data.endswith(b"\n"):
                break
            raise ValueError("MALFORMED_PERFORMANCE_LOG") from None
        if not isinstance(record, dict):
            raise ValueError("MALFORMED_PERFORMANCE_LOG")
        records.append(record)
    return records


def _session(records, previous):
    for index in range(len(records) - 1, -1, -1):
        first = records[index]
        if first.get("type") != "session":
            continue
        run = first.get("run")
        if (
            not isinstance(run, str)
            or not run
            or run in previous
            or first.get("api") != 23
            or first.get("app") != "1.1.5"
        ):
            break
        if any(r.get("run") != run for r in records[index:]):
            raise ValueError("MIXED_SESSION")
        return records[index:]
    raise ValueError("NO_FRESH_SESSION")


def _wait(bundle, offset, stage, timeout):
    end = monotonic() + timeout
    while monotonic() < end:
        if any(event.get("stage") == stage for event in bundle.events[offset:]):
            return
        sleep(0.5)
    raise TimeoutError("WAIT_" + stage.upper())


def run(bundle, serial, *, observation_seconds=45):
    """Keep the HTTP replay alive through startup and any player handoff."""
    if type(observation_seconds) is not int or not 17 <= observation_seconds <= 120:
        raise ValueError("INVALID_OBSERVATION_WINDOW")
    if (
        bundle.base != _BASE
        or not isinstance(bundle.title, str)
        or not bundle.title.strip()
        or any(c.online for c in bundle.fetchers)
    ):
        raise ValueError("OFFLINE_BUNDLE_REQUIRED")
    _verify(serial)
    existing = _mappings(serial)
    if any(existing.get(port, _TARGET) != _TARGET for port in _PORTS):
        raise ValueError("REVERSE_PORT_BUSY")
    previous = {r["run"] for r in _records(serial) if isinstance(r.get("run"), str)}
    offset = len(bundle.events)
    with ExitStack() as cleanup:
        try:
            server = bundle.server()
        except OSError:
            raise ValueError("LOCAL_SERVER_UNAVAILABLE") from None
        cleanup.callback(server.server_close)
        if server.server_address != ("127.0.0.1", 18710):
            raise ValueError("LOCAL_SERVER_REQUIRED")
        # Verify the actual subscription via the Host header, independently
        # from a previously cached file. Serve media only on the other port.
        handler = server.RequestHandlerClass

        class LocalOnly(handler):
            def do_GET(self):
                port = "18685" if self.path == "/config.json" else "18710"
                if self.headers.get("Host") != "127.0.0.1:" + port:
                    self.send_error(403)
                    return
                super().do_GET()

        server.RequestHandlerClass = LocalOnly
        server.handle_error = lambda *args: None
        _adb(serial, "shell", "am", "force-stop", _PACKAGE)
        for port in _PORTS:
            if port not in existing:
                _adb(serial, "reverse", "--no-rebind", port, _TARGET)
                cleanup.callback(_remove, serial, port)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cleanup.callback(thread.join, 3)
        cleanup.callback(server.shutdown)
        _adb(
            serial,
            "shell",
            "am",
            "start",
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
            "-n",
            _HOME,
            "-f",
            "0x10200000",
        )
        _wait(bundle, offset, "config", 45)
        _wait(bundle, offset, "home", 45)
        _offline(serial)
        _tap(serial, bundle.title.strip())
        _tap(serial)
        _wait(bundle, offset, "segment", 55)
        # ARM software decoding may take over 20 s to produce a first frame.
        # Closing the server at 17 s turns later retries into artificial I/O errors.
        sleep(observation_seconds)
        _offline(serial)
        return _session(_records(serial), previous)
