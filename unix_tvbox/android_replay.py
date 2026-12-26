"""Android 6 native JSON replay. Bind cached raw catalogue, episode and video to a compiled site."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from audit_tools.stage import sha
from discovery.static_feed import encode

from . import cms, media
from .http import Failure, timestamp
from .player import CDN
from .universal import compile_site, fingerprint
from .x3_wire import _wire


class Bundle:
    """Serve exact captured catalogue replies. Remap only the endpoint and chosen media URL."""

    def __init__(self, rule, proof, clients, port=18710):
        self.site = site = compile_site(rule, search_ok=proof["stages"]["search"].get("matched", 0) > 0)
        if site["type"] != 1 or site["searchable"]:
            raise ValueError("Only native browse-only JSON is implemented by this emulator scenario")
        self.events = []
        self.base = f"http://127.0.0.1:{port}"
        self.api = site["api"]
        self.local_api = (
            self.base + "/api" + ("?" + urlsplit(self.api).query if urlsplit(self.api).query else "")
        )
        self.doc = encode(dict(sites=[dict(site, api=self.local_api)], lives=[], parses=[]))
        self.fetchers = clients
        self.home = self.read(self.api)
        _, rows = cms._parse(self.home, 1)
        row = cms.choose(rows) or rows[0]
        self.vid, self.title = row[:2]
        self.ids = ",".join(r[0] for r in rows)
        self.detail = self.read(_wire(self.api, ac="detail", ids=self.vid))
        data = cms._parse(self.detail, 1)[1]
        if len(data) != 1 or data[0][:2] != row[:2]:
            raise ValueError("Mismatched detail")
        proof_sample = next(s for s in proof["samples"] if s["play"]["status"] == "OK")
        self.media_hash = proof_sample["mediaHash"]
        urls = cms._episodes(data[0][3], 1)[1]
        url = next(url for _, url in urls if sha(url.encode()) == self.media_hash)
        doc = json.loads(self.detail)
        if doc.get("msg") not in (None, "", "数据列表"):
            raise ValueError("X3 rejects an unexpected detail message")
        episode = doc["list"][0]["vod_play_url"]
        if not url.endswith(".m3u8") or episode.count(url) != 1:
            raise ValueError("Unsupported test episode")
        doc["list"][0]["vod_play_url"] = episode.replace(url, self.base + "/trial.m3u8")
        self.playable = encode(doc)
        master, entries, _ = media._playlist(self.read(url), url)
        if master:
            url = min(entries, key=lambda x: x[0])[1]
            master, entries, _ = media._playlist(self.read(url), url, CDN.get(urlsplit(url).hostname, ()))
        if master:
            raise ValueError("Unsupported playlist")
        self.segment = self.read(entries[0][1], media.MEDIA)
        self.playlist = (
            b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:0\n"
            b"#EXTINF:2.0,\npart.ts\n#EXT-X-ENDLIST\n"
        )

    def read(self, url, limit=2 * 1024 * 1024):
        for c in self.fetchers:
            if c.online:
                raise ValueError("Replay must be offline")
            try:
                return c.get(url, limit=limit)
            except Failure as e:
                if e.status != "OFFLINE_MISS":
                    raise
        raise ValueError("Missing cached response")

    def respond(self, path):
        if path == "/config.json":
            return "config", self.doc
        if path == "/trial.m3u8":
            return "playlist", self.playlist
        if path == "/part.ts":
            return "segment", self.segment
        if not path.startswith("/api"):
            return "unexpected", b""
        query = parse_qs(urlsplit(path).query, keep_blank_values=True)
        if query == parse_qs(urlsplit(self.api).query):
            return "home", self.home
        ids = query.get("ids", [""])[0]
        if ids and ids in (self.vid, self.ids):
            expected = _wire(self.api, ac="detail", ids=ids)
            if query != parse_qs(urlsplit(expected).query):
                return "badQuery", b""
            if ids == self.vid:
                return "detail", self.playable
            return "batch", self.read(expected)
        return "unexpected", b""

    def server(self):
        bundle = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                stage, raw = bundle.respond(self.path)
                event = dict(stage=stage, at=timestamp(), bytes=len(raw), sha256=sha(raw))
                bundle.events.append(event)
                if not raw:
                    return self.send_error(404)
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    {"playlist": "application/vnd.apple.mpegurl", "segment": "video/mp2t"}.get(
                        stage, "application/json"
                    ),
                )
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        return ThreadingHTTPServer(("127.0.0.1", urlsplit(self.base).port), Handler)


def summarize(rule, proof, events, log):
    """Accept only the final session and same-player rendered frames with positive progress."""
    from datetime import datetime, timezone

    start = max(i for i, r in enumerate(log) if r.get("type") == "session")
    log = log[start:]
    info = log[0]
    frames = [r for r in log if r.get("type") == "first_frame" and r.get("run") == info.get("run")]
    first = frames[0] if frames else {}
    samples = [
        r
        for r in log
        if r.get("type") == "video_sample"
        and r.get("playing") is True
        and r.get("run") == info.get("run")
        and r.get("player") == first.get("player")
        and r["t"] >= first.get("t", float("inf"))
        and r.get("rendered", 0) > 0
        and r.get("positionMs", 0) > 0
    ]
    last = samples[-1] if samples else {}
    app = info.get("app")
    phases = [e["stage"] for e in events]
    wanted = ["config", "home", "batch", "detail", "playlist", "segment"]
    values = iter(phases)
    ordered = all(v in values for v in wanted)

    def at(ms):
        return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds")

    errors = [r["type"] for r in log if r["type"] in {"player_error", "codec_error", "fatal"}]
    site = compile_site(rule, search_ok=proof["stages"]["search"].get("matched", 0) > 0)
    success = (
        ordered
        and app == "1.1.5"
        and info.get("api") == 23
        and info.get("model", "").startswith("sdk")
        and not errors
        and samples
        and first.get("decoder") == last.get("decoder")
        and last.get("rendered", 0) >= 2
        and first["t"] + 2000
        >= datetime.fromisoformat(events[phases.index("segment")]["at"]).timestamp() * 1000
        and datetime.fromisoformat(events[0]["at"]).timestamp() * 1000 >= info["t"] - 2000
    )
    return dict(
        id=proof["id"],
        hash=proof["hash"],
        at=at(log[-1]["t"]),
        startedAt=at(info["t"]),
        app=app,
        api=info.get("api"),
        scenario="native-json-browse-hls-v1",
        ruleHash=fingerprint(rule),
        siteHash=fingerprint(site),
        mediaHash=next(s["mediaHash"] for s in proof["samples"] if s["play"]["status"] == "OK"),
        status="PASS" if success else "INCOMPLETE",
        stages=phases,
        firstFrameMs=first.get("firstFrameMs"),
        decoder=first.get("decoder"),
        positionMs=last.get("positionMs"),
        rendered=last.get("rendered"),
        dropped=last.get("dropped"),
        renderFps=last.get("renderFps"),
        errors=errors,
        events=events,
    )
