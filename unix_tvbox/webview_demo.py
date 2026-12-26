"""Loopback-only X3 WebView fixture. No upstream reads. Run python3 -m unix_tvbox.webview_demo."""

import json
import re
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HOST, PORT = "127.0.0.1", 18720
BASE = "http://%s:%s" % (HOST, PORT)
JSON = "application/json; charset=utf-8"


def media():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "pattern.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=24:duration=16",
                "-an",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-preset",
                "ultrafast",
                "-profile:v",
                "baseline",
                "-pix_fmt",
                "yuv420p",
                "-g",
                "48",
                "-sc_threshold",
                "0",
                "-bf",
                "0",
                "-movflags",
                "+faststart",
                str(path),
            ],
            check=True,
            timeout=30,
        )
        return path.read_bytes()


def fixtures(mp4):
    def encoded(value):
        return json.dumps(value, ensure_ascii=False).encode()

    site = dict(
        key="x3_webtest",
        name="X3 WebView",
        type=1,
        api=BASE + "/api",
        searchable=0,
        quickSearch=0,
        filterable=0,
    )
    item = dict(
        vod_id="18720",
        vod_name="X3 WebView 离线测试",
        type_id=1,
        type_name="测试",
        vod_pic="",
        vod_content="无声测试图 320x180 24fps",
        vod_remarks="16s",
        vod_play_from="webtest",
        vod_play_url="测试$" + BASE + "/watch.html",
    )
    cms = {
        "code": 1,
        "msg": "数据列表",
        "class": [{"type_id": "1", "type_name": "测试"}],
        "page": 1,
        "pagecount": 1,
        "limit": 1,
        "total": 1,
        "list": [item],
    }
    html = b"""<!doctype html><html><head><meta charset="utf-8"><title>X3</title>
<link rel="stylesheet" href="/proof.css"></head><body>
<video muted autoplay playsinline controls preload="auto" src="/pattern.mp4"></video>
</body></html>"""
    return {
        "/config.json": ("config", JSON, encoded(dict(sites=[site], lives=[], flags=[], parses=[]))),
        "/api": ("home", JSON, encoded(cms)),
        "/watch.html": ("html", "text/html; charset=utf-8", html),
        "/proof.css": ("css", "text/css", b"body{background:#111}video{width:100%}"),
        "/pattern.mp4": ("mp4", "video/mp4", mp4),
    }


def byte_range(value, size):
    m = re.fullmatch(r"bytes=(\d{0,16})-(\d{0,16})", value.strip())
    if not m or not any(m.groups()):
        return None
    a, b = m.groups()
    start = int(a) if a else max(0, size - int(b))
    end = min(int(b), size - 1) if a and b else size - 1
    return (start, end) if start <= end else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        parts = urlsplit(self.path)
        if parts.netloc or parts.scheme or parts.path not in self.server.assets:
            return self.send_error(404)
        phase, mime, content = self.server.assets[parts.path]
        if parts.path == "/api":
            q = parse_qs(parts.query)
            phase = "detail" if "ids" in q else "category" if "t" in q else "home"
        status, span = 200, None
        if phase == "mp4" and "Range" in self.headers:
            size = len(content)
            pair = byte_range(self.headers["Range"], size)
            if pair:
                start, end = pair
                status, span, content = 206, f"bytes {start}-{end}/{size}", content[start : end + 1]
            else:
                status, span, content = 416, f"bytes */{size}", b""
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        if phase == "mp4":
            self.send_header("Accept-Ranges", "bytes")
        if span:
            self.send_header("Content-Range", span)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        ua = self.headers.get("User-Agent", "").lower()
        client = (
            "WebView"
            if "; wv" in ua or "version/4.0" in ua and "chrome/" in ua
            else next((v for v in ("okhttp", "media3", "exoplayer", "chrome") if v in ua), "other")
        )
        print(
            json.dumps(
                dict(
                    at=time.time(),
                    stage=phase,
                    method=self.command,
                    status=status,
                    size=len(content),
                    span=span,
                    client=client,
                    pageRef=self.headers.get("Referer") == BASE + "/watch.html",
                )
            ),
            flush=True,
        )
        if self.command == "GET":
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                pass

    do_HEAD = do_GET


if __name__ == "__main__":
    assets = fixtures(media())
    with ThreadingHTTPServer((HOST, PORT), Handler) as server:
        server.assets = assets
        print(json.dumps(dict(stage="ready", port=PORT)), flush=True)
        server.serve_forever()
