"""Single-flight GETs, limits per host, no account data, no redirects or authenticated links."""

import ipaddress
import json
import re
import socket
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit
from urllib.robotparser import RobotFileParser

from audit_tools.stage import sha
from discovery.drive import drive_class
from discovery.network import _AGENT, _CODE, _address, _request
from discovery.public_urls import public_url


class Failure(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(status)


def allowed(url):
    return (
        public_url(url)
        and not drive_class({"url": url})
        and not _CODE.search(unquote(url))
        and not re.search(
            r"(?i)/(?:login|signin|oauth|auth|captcha|logout|token|admin|register)(?:[/?.]|$)", unquote(url)
        )
    )


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def public_dns(host):
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise Failure("DNS_ERROR") from exc
    if not infos or any(
        not ipaddress.ip_address(x[4][0]).is_global or ipaddress.ip_address(x[4][0]).is_multicast
        for x in infos
    ):
        raise Failure("NON_PUBLIC_DNS")


class Client:
    def __init__(self, cache, online=False, timeout=9, delay=1, transport=_request, dns=public_dns):
        self.cache = cache
        self.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.online = online
        self.timeout = timeout
        self.delay = delay
        self.transport = transport
        self.dns = dns
        self.locks = defaultdict(threading.RLock)
        self.last = {}
        self.observed = {}
        self.limited = set()
        self.errors = Counter()
        self.robots = {}
        self.stats = Counter()
        self.mutex = threading.Lock()

    def add(self, key):
        with self.mutex:
            self.stats[key] += 1

    def _get(self, url, limit, delay, *, prefix=False):
        host = urlsplit(url).hostname
        # A preview is never a complete response, even if it happened to fit.
        key = sha((f"mp4-prefix-v1/{limit}/" + url if prefix else url).encode())
        meta = self.cache / (key + ".json")
        body = self.cache / (key + ".bin")
        if meta.exists():
            try:
                info = json.loads(meta.read_text())
                if (
                    not isinstance(info, dict)
                    or type(info.get("size")) is not int
                    or not isinstance(info.get("status"), str)
                    or not re.fullmatch("[A-Z][A-Z_0-9]{0,39}", info["status"])
                ):
                    raise ValueError()
            except (OSError, ValueError, RecursionError) as exc:
                raise Failure("CACHE_CHANGED") from exc
            if info.get("limit") == limit or (info.get("status") == "OK" and info.get("size", 0) <= limit):
                self.add("cacheHits")
                at = info.get("at")
                if isinstance(at, str) and re.fullmatch(r"[0-9T:+-]{25}", at):
                    with self.mutex:
                        self.observed[key] = at
                if info["status"] != "OK":
                    raise Failure(info["status"])
                try:
                    if body.is_symlink() or body.stat().st_size != info["size"]:
                        raise Failure("CACHE_CHANGED")
                    if body.stat().st_size > limit:
                        raise Failure("SIZE_LIMIT")
                    value = body.read_bytes()
                    if sha(value) != info.get("sha256"):
                        raise Failure("CACHE_CHANGED")
                except OSError as exc:
                    raise Failure("CACHE_CHANGED") from exc
                return value
        if not self.online:
            raise Failure("OFFLINE_MISS")
        if host in self.limited:
            meta.write_text(json.dumps(dict(at=timestamp(), limit=limit, status="HOST_STOPPED", size=0)))
            raise Failure("HOST_STOPPED")
        elapsed = self.last.get(host, 0) + delay - time.monotonic()
        if elapsed > 0:
            time.sleep(elapsed)
        self.last[host] = time.monotonic()
        status = "OK"
        data = b""
        code = None
        try:
            self.add("requests")
            if self.dns is public_dns and self.transport is _request:
                from .request import bounded

                code, _, data = bounded(url, self.timeout, limit, prefix=prefix)
            else:
                self.dns(host)
                if prefix:
                    from .request import read_prefix

                    code, _, data = read_prefix(self.transport, url, self.timeout, limit)
                else:
                    code, _, data = self.transport(url, self.timeout, limit)
            if code != 200 and not (prefix and code == 206):
                status = "HTTP_" + str(code)
            if code in (401, 429, 451):
                self.limited.add(host)
            if len(data) > limit:
                status = "SIZE_LIMIT"
        except Failure as exc:
            status = exc.status
        except TimeoutError:
            status = "TIMEOUT"
        except OSError as e:
            status = "SIZE_LIMIT" if "size limit" in str(e) else "REQUEST_FAILED"
        if status in {"DNS_ERROR", "TIMEOUT", "HTTP_503", "REQUEST_FAILED"}:
            self.errors[host] += 1
            if self.errors[host] >= 3:
                self.limited.add(host)
        else:
            self.errors[host] = 0
        if status == "OK":
            body.write_bytes(data)
            with self.mutex:
                self.stats["bytes"] += len(data)
        info = dict(at=timestamp(), limit=limit, status=status, size=len(data), sha256=sha(data))
        if prefix:
            info.update(requestedPrefix=limit, httpStatus=code, mediaHash=sha(url.encode()))
        tmp = meta.with_suffix(".tmp")
        tmp.write_text(json.dumps(info))
        tmp.replace(meta)
        if status != "OK":
            raise Failure(status)
        return data

    def _policy(self, origin, url):
        if origin not in self.robots:
            try:
                data = self._get(origin + "/robots.txt", 512 * 1024, self.delay)
            except Failure as exc:
                if exc.status not in ("HTTP_404", "HTTP_410"):
                    raise Failure("ROBOTS_" + exc.status) from exc
                data = b""
            if re.search(rb"<(?:html|!doctype)", data, re.I):
                raise Failure("ROBOTS_UNREADABLE")
            rules = RobotFileParser()
            rules.parse(data.decode("utf-8-sig", "replace").splitlines())
            self.robots[origin] = rules
        rules = self.robots[origin]
        if not rules.can_fetch(_AGENT, url):
            raise Failure("ROBOTS_DENIED")
        rate = rules.request_rate(_AGENT)
        delay = max(
            self.delay,
            rules.crawl_delay(_AGENT) or 0,
            rate.seconds / rate.requests if rate and rate.requests else 0,
        )
        if delay > 20:
            raise Failure("ROBOTS_DELAY")
        return delay

    def get(self, url, limit=2 * 1024 * 1024, *, web=False):
        if not allowed(url) or limit < 1 or limit > 16 * 1024 * 1024:
            raise Failure("RESTRICTED")
        origin, url = _address(url)
        host = urlsplit(url).hostname
        with self.locks[host]:
            delay = self._policy(origin, url) if web else self.delay
            return self._get(url, limit, delay)

    def scoped(self, origins, *, web=False):
        approved = frozenset(origins)

        def fetch(url, limit=2 * 1024 * 1024):
            if not allowed(url) or _address(url)[0] not in approved:
                raise Failure("RESTRICTED")
            return self.get(url, limit=limit, web=web)

        return fetch

    def mp4_prefix(self, url, origins, limit):
        """Read a private, independently cached preview for an approved clear MP4."""
        from . import media

        if not allowed(url) or not url.startswith("https://") or not url.lower().endswith(".mp4"):
            raise Failure("RESTRICTED")
        if type(limit) is not int or not 1 <= limit <= media.MEDIA:
            raise Failure("SIZE_LIMIT")
        origin, url = _address(media._safe(url))
        if origin not in origins:
            raise Failure("RESTRICTED")
        with self.locks[urlsplit(url).hostname]:
            data = self._get(url, limit, self.delay, prefix=True)
        if media._kind(data) != "MP4":
            raise Failure("INVALID_MP4")
        return data

    def parser_request(self, item, sample, url):
        from .parsers import request_url

        expected = request_url(item, sample)
        if not expected or expected != url:
            raise Failure("RESTRICTED")
        origin, target = _address(expected)
        with self.locks[urlsplit(target).hostname]:
            delay = self._policy(origin, target)
            return self._get(target, 2 * 1024 * 1024, delay)


class Fixtures(Client):
    def __init__(self, root):
        if not root.is_dir():
            raise ValueError("Missing fixture directory")
        self.cache = root
        self.stats = Counter()
        self.mutex = threading.Lock()
        self.online = False

    def get(self, url, limit=2 * 1024 * 1024, *, web=False):
        path = self.cache / (sha(url.encode()) + ".bin")
        if path.is_symlink() or not path.is_file():
            raise Failure("OFFLINE_MISS")
        if path.stat().st_size > limit:
            raise Failure("SIZE_LIMIT")
        self.add("fixtureHits")
        return path.read_bytes()

    def parser_request(self, item, sample, url):
        return self.get(url)
