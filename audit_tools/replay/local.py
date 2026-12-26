"""No network fetching. Serve exact merged config and a separate local-only NOAA test list."""

import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from audit_tools.video.verify import APPROVED

HOST = "127.0.0.1"
PORT = 18776


def fixtures(merged, assets):
    raw = (merged / "config.json").read_bytes()
    conf = json.loads(raw)
    if set(conf) != {"sites", "lives", "parses"} or conf["parses"]:
        raise ValueError("Only reviewed static configs with no parsers")
    if any(r.get("type") not in (0, 1) or r.get("jar") for r in conf["sites"] + conf["lives"]):
        raise ValueError("Only ordinary catalogs and playlists")
    files = {"/config.json": ("application/json", raw)}
    playlist = (merged / "discovery.m3u").read_text()
    if [line for line in playlist.splitlines() if line and not line.startswith("#")] != list(APPROVED):
        raise ValueError("Unexpected clips")
    for i, (url, digest) in enumerate(APPROVED.items()):
        raw = (assets / f"{i}.mp4").read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Unknown clip")
        files[f"/{i}.mp4"] = ("video/mp4", raw)
        playlist = playlist.replace(url, f"http://{HOST}:{PORT}/{i}.mp4")
    files["/offline.m3u"] = ("application/x-mpegURL", playlist.encode())
    return files


class LocalOnly(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path not in self.server.files:
            return self.send_error(404)
        mime, raw = self.server.files[self.path]
        value = self.headers.get("Range")
        start, end = 0, len(raw) - 1
        if value:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", value)
            if not match:
                return self.send_error(416)
            start = int(match[1])
            if match[2]:
                end = min(end, int(match[2]))
            if start > end:
                return self.send_error(416)
        self.send_response(206 if value else 200)
        if value:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(raw)}")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            self.wfile.write(raw[start : end + 1])
        except (BrokenPipeError, ConnectionResetError):
            return
        print(
            json.dumps(
                dict(
                    at=datetime.now(UTC).isoformat(timespec="seconds"),
                    path=self.path,
                    fullSha256=hashlib.sha256(raw).hexdigest(),
                    first=start,
                    last=end,
                    size=len(raw),
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), LocalOnly)
    server.files = fixtures(Path(sys.argv[1]), Path(sys.argv[2]))
    server.serve_forever()
