"""Loopback-only, read-only view of disposable Android lab screens and event counts."""

import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

work = Path(sys.argv[1])
here = Path(__file__).parent
screens = {}
devices = sys.argv[2:]
if not devices or not all(p.isdigit() for p in devices):
    raise ValueError("Enter the port numbers of disposable emulators only")


def screen(port):
    while not (work / "monitor-finished").exists():
        try:
            data = subprocess.check_output(
                ["adb", "-s", "emulator-" + port, "exec-out", "screencap", "-p"],
                stderr=subprocess.DEVNULL,
                timeout=25,
            )
            if data.startswith(b"\x89PNG") and data.endswith(b"IEND\xaeB\x60\x82"):
                screens[port] = (data, time.strftime("%H:%M:%S"))
                (work / ("screen-" + port + ".png")).write_bytes(data)
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(10)


def state():
    ports = {}
    ids = set()
    for port in devices:
        try:
            rows = [json.loads(line) for line in (work / f"events-{port}.jsonl").read_text().splitlines()]
            active = [e["id"] for e in rows if e["phase"] == "start"]
            ids.update(active)
        except (OSError, ValueError):
            active = []
        ports[port] = [screens.get(port, (None, ""))[1], len(active), active[-1] if active else "正在准备"]
    return dict(
        ports=ports,
        started=len(ids),
        now=time.strftime("%H:%M:%S"),
        done=(work / "monitor-finished").exists(),
    )


class Viewer(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") not in {"127.0.0.1:18767", "localhost:18767"}:
            return self.send_error(403)
        key = self.path.split("?")[0]
        if key == "/":
            data, kind = (here / "monitor.html").read_bytes(), "text/html; charset=utf-8"
        elif key == "/state":
            data, kind = json.dumps(state()).encode(), "application/json"
        elif key == "/app":
            data, kind = (here / "replay/evidence/loaded.png").read_bytes(), "image/png"
        elif key[1:] in screens:
            data, kind = screens[key[1:]][0], "image/png"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 18767), Viewer)
    for dev in devices:
        threading.Thread(target=screen, args=(dev,), daemon=True).start()
    server.serve_forever()
