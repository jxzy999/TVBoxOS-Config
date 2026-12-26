"""Private bounded cache for configuration documents only. No secrets or media."""

from __future__ import annotations

import concurrent.futures
import gzip
import hashlib
import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from .discover import _AGENT, NoRedirect
from .urls import DATA_HOSTS, canon, public_ip

LIMIT = 3 * 1024 * 1024


class GatewayOutage(ConnectionError):
    """A shared connection failure interrupted the current download batch."""


class CyclePauses(set):
    """Keep explicit service pauses across phases and restarts of one private run."""

    def __init__(self, work, hold=()):
        self.path = work / "paused-hosts.json"
        self.lock = threading.Lock()
        self.recorded = set(json.loads(self.path.read_bytes())) if self.path.exists() else set()
        super().__init__(self.recorded.union(hold))

    def add(self, host):
        with self.lock:
            super().add(host)
            if host not in self.recorded:
                self.recorded.add(host)
                store(self.path, json.dumps(sorted(self.recorded)).encode())


def digest(value):
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest()


def store(path, data):
    tmp = path.with_suffix(".new")
    tmp.write_bytes(data)
    tmp.replace(path)


def resume_gateway(row):
    """One retry on a later pass through a private work directory, never a retry loop."""
    return (
        row["status"] == "GATEWAY_ERROR"
        and row["at"] + 180 <= time.time()
        and not any(p["status"] == "GATEWAY_ERROR" for p in row.get("prior", ()))
    )


def history(row):
    """Preserve timing and outcome only. No response data or arbitrary headers."""
    return [*row.get("prior", ()), dict(status=row["status"], at=row["at"])]


def save_probe(path, new, prior):
    if prior:
        new["prior"] = history(prior)
    store(path, json.dumps(new, sort_keys=True).encode())
    return new


def text(body):
    return bool(
        body
        and len(body) <= LIMIT
        and b"\0" not in body[:128]
        and not body.startswith((b"PK\x03\x04", b"\xff\xd8\xff", b"\x89PNG", b"\x7fELF", b"dex\n"))
    )


class Archive:
    def __init__(self, root):
        self.root = Path(root)
        self.meta = self.root / "records"
        self.data = self.root / "docs"
        self.meta.mkdir(mode=0o700, exist_ok=True, parents=True)
        self.data.mkdir(mode=0o700, exist_ok=True)

    def path(self, url):
        return self.meta / (digest(url) + ".json")

    def save(self, url, status, body=b"", target="", observed=None):
        row = dict(url=url, status=status, at=int(observed or time.time()))
        if self.path(url).is_file():
            row["prior"] = history(self.record(url))
        if target and target != url:
            row["target"] = target
        if status == "OK":
            assert text(body)
            ident = digest(body)
            row.update(sha=ident, size=len(body))
            doc = self.data / (ident + ".gz")
            if not doc.exists():
                # Separate temporary names for identical bytes returned concurrently.
                tmp = self.data / (digest(url) + ".temp")
                tmp.write_bytes(gzip.compress(body, compresslevel=4, mtime=0))
                tmp.replace(doc)
        store(self.path(url), json.dumps(row, ensure_ascii=False, sort_keys=True).encode())
        return row

    def record(self, url):
        row = json.loads(self.path(url).read_bytes())
        if row["url"] != url:
            raise ValueError("cache mismatch")
        return row

    def read(self, row):
        ident = row["sha"]
        if len(ident) != 64 or not all(c in "0123456789abcdef" for c in ident):
            raise ValueError("bad digest")
        with gzip.open(self.data / (ident + ".gz"), "rb") as f:
            data = f.read(LIMIT + 1)
        if len(data) != row["size"] or len(data) > LIMIT or digest(data) != ident:
            raise ValueError("damaged cache")
        return data

    def records(self):
        for file in sorted(self.meta.glob("*.json")):
            yield json.loads(file.read_bytes())


class Pull:
    # Only the optional public TXT/M3U reader consumes a bounded prefix.
    prefix = 0

    def __init__(self, folder, *, workers=10, timeout=11, hold=()):
        self.archive = Archive(folder)
        self.guard = threading.Lock()
        self.locks = defaultdict(threading.Lock)
        self.stop = hold if isinstance(hold, CyclePauses) else set(hold)
        self.retry_after = {}
        self.dns = {}
        self.last = {}
        self.count = Counter()
        self.errors = Counter()
        self.outage = threading.Event()
        self.unreachable = set()
        self.gateway_until = 0.0
        self.gateway_pauses = 0
        self.workers = workers
        self.timeout = timeout
        self.local = threading.local()

    def approved(self, host):
        if host not in self.dns:
            try:
                addrs = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
                self.dns[host] = "" if addrs and all(public_ip(r[4][0]) for r in addrs) else "NON_PUBLIC_DNS"
            except (ValueError, OSError):
                self.dns[host] = "DNS_ERROR"
        return self.dns[host]

    def observe(self, host, response):
        # One unreachable origin is normal. The same proxy connection failure
        # across many unrelated origins means this runner needs to back off.
        with self.guard:
            if response[0] == "GATEWAY_ERROR":
                self.unreachable.add(host)
                if len(self.unreachable) >= 12 and time.monotonic() >= self.gateway_until:
                    if self.gateway_pauses >= 2:
                        self.outage.set()
                        raise GatewayOutage("persistent runner gateway outage; previous feed preserved")
                    self.gateway_pauses += 1
                    self.gateway_until = time.monotonic() + 180
                    self.unreachable.clear()
                    print("Cloud gateway unavailable across hosts. Pausing this batch for 180 s.", flush=True)
            elif response[0] not in ("REQUEST_FAILED", "TIMEOUT"):
                self.unreachable.clear()
                if time.monotonic() >= self.gateway_until:
                    self.gateway_pauses = 0
        return response

    def read(self, url):
        host = urlsplit(url).hostname
        with self.guard:
            lock = self.locks[host]
        # Normal public file services accept concurrent data downloads.
        common = host in DATA_HOSTS
        with lock:
            if self.outage.is_set():
                raise GatewayOutage("public file service unavailable; resume with the same work directory")
            if host in self.stop:
                return "HOST_PAUSED", b""
            if host != "raw.githubusercontent.com":
                with self.guard:
                    remaining = self.gateway_until - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
                if self.outage.is_set():
                    raise GatewayOutage("gateway outage; resume with the same work directory")
            if not common:
                reason = self.approved(host)
                if reason:
                    return reason, b""
            wait = (
                self.last.get(host, 0)
                + (0.25 if host == "raw.githubusercontent.com" else 1.1)
                - time.monotonic()
            )
            if wait > 0:
                time.sleep(wait)
            self.last[host] = time.monotonic()
            if not common:
                return self.observe(host, self.http(url, host))
        response = self.http(url, host)
        if host != "raw.githubusercontent.com":
            return self.observe(host, response)
        with self.guard:
            self.errors[host] = (
                self.errors[host] + 1
                if response[0] in {"GATEWAY_ERROR", "HTTP_503", "HTTP_502", "HTTP_504"}
                else 0
            )
            if self.errors[host] >= 8:
                self.outage.set()
                raise GatewayOutage("repeated GitHub Raw gateway failures; no publication")
        return response

    def http(self, url, host):
        if not hasattr(self.local, "opener"):
            self.local.opener = urllib.request.build_opener(NoRedirect)
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": _AGENT,
                "Accept-Encoding": "identity",
                "Accept": "application/json,text/plain,*/*;q=0.2",
            },
        )
        if self.prefix:
            req.add_header("Range", f"bytes=0-{self.prefix - 1}")
        try:
            with self.local.opener.open(req, timeout=self.timeout) as res:
                mime = res.headers.get_content_type()
                if res.status != 200 and not (self.prefix and res.status == 206):
                    return "HTTP_" + str(res.status), b""
                if res.getheader("Content-Encoding", "identity").lower() != "identity":
                    return "ENCODING", b""
                if mime.startswith(("audio/", "video/", "image/")) or mime in (
                    "application/zip",
                    "application/java-archive",
                    "application/vnd.android.package-archive",
                ):
                    return "NOT_CONFIG", b""
                if self.prefix:
                    if mime not in {
                        "text/plain",
                        "application/x-mpegurl",
                        "application/vnd.apple.mpegurl",
                        "text/x-mpegurl",
                        "application/mpegurl",
                    }:
                        return "NOT_LIST_TEXT", b""
                    body = res.read(self.prefix)
                    return ("OK", body) if text(body) else ("NOT_TEXT", b"")
                if int(res.getheader("Content-Length", "0")) > LIMIT:
                    return "TOO_LARGE", b""
                body = res.read(LIMIT + 1)
                if len(body) > LIMIT:
                    return "TOO_LARGE", b""
                if not text(body):
                    return "NOT_TEXT", b""
                if (
                    body.lstrip()[:120]
                    .lower()
                    .startswith((b"<!doctype html", b"<html", b"<head", b"#extm3u"))
                ):
                    return "NOT_CONFIG", b""
                return "OK", body
        except urllib.error.HTTPError as e:
            if (
                e.code == 429
                or e.headers.get("Retry-After")
                or (e.code in (401, 451) and host not in DATA_HOSTS)
            ):
                self.stop.add(host)
                if e.headers.get("Retry-After"):
                    self.retry_after[host] = e.headers["Retry-After"]
            if e.code in (301, 302, 303, 307, 308):
                to = canon(e.headers.get("Location", ""), url)
                if to and not (url.startswith("https:") and to.startswith("http:")):
                    return "REDIRECT", to
            if (
                e.code == 503
                and e.headers.get("Server", "").lower() == "envoy"
                and not e.headers.get("Retry-After")
            ):
                try:
                    if e.read(160).startswith(b"upstream connect error"):
                        return "GATEWAY_ERROR", b""
                except (OSError, http.client.HTTPException):
                    pass
            return "HTTP_" + str(e.code), b""
        except (TimeoutError, socket.timeout):
            return "TIMEOUT", b""
        except (OSError, http.client.HTTPException, ValueError):
            return "REQUEST_FAILED", b""

    def cached(self, url):
        if not self.archive.path(url).is_file():
            return False
        return not resume_gateway(self.archive.record(url))

    def one(self, url):
        if not url or canon(url, readme=True) != url:
            return "INVALID"
        if self.cached(url):
            return "CACHED"
        path = url
        seen = set()
        for hop in range(3):
            if path in seen:
                return self.archive.save(url, "REDIRECT_LOOP")["status"]
            seen.add(path)
            status, body = self.read(path)
            if status != "REDIRECT":
                break
            path = body
        if status == "REDIRECT":
            status = "REDIRECT_LIMIT"
        if status == "HOST_PAUSED":
            return status
        self.archive.save(url, status, body if status == "OK" else b"", path)
        return status

    def fetch(self, items):
        # Distribute distinct hosts across workers instead of filling all slots
        # with the same host waiting on a cooldown.
        groups = defaultdict(list)
        for url in dict.fromkeys(items):
            if self.cached(url):
                self.count["CACHED"] += 1
                continue
            if url and canon(url, readme=True) == url:
                groups[urlsplit(url).hostname].append(url)
        batch = []
        while groups:
            for host in list(groups):
                batch.append(groups[host].pop())
                if not groups[host]:
                    del groups[host]
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.workers) as pool:
            for i, status in enumerate(pool.map(self.one, batch), 1):
                self.count[status] += 1
                if i % 100 == 0 or i == len(batch):
                    print(i, len(batch), self.count.most_common(9), flush=True)
        return self.count
