"""Bounded requests to explicitly approved origins, plus opt-in search APIs."""

import ipaddress
import json
import math
import os
import re
import time
from http.client import HTTPException
from urllib.parse import quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import HTTPErrorProcessor, Request, build_opener
from urllib.robotparser import RobotFileParser

_AGENT = "TVBoxDiscovery/1.0"
_PAGE_LIMIT = 2 * 1024 * 1024
_ROBOTS_LIMIT = 512 * 1024
_PROBE_LIMIT = 4096
_REDIRECTS = {301, 302, 303, 307, 308}
_UNSAFE = re.compile(r"[\s\x00-\x1f\x7f\\]|%(?![0-9a-fA-F]{2})")
_CODE = re.compile(r"\.(?:js|mjs|py|pyc|jar|dex|apk|so|zip)(?:$|[/?;#&])", re.I)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _address(url: str, *, origin_only=False) -> tuple[str, str]:
    if not isinstance(url, str) or _UNSAFE.search(url):
        raise ValueError("Invalid URL")
    parts = urlsplit(url)
    host, port = parts.hostname, parts.port
    if (parts.scheme not in ("http", "https") or not host or port == 0
            or not parts.netloc.isascii() or "%" in parts.netloc or parts.username is not None):
        raise ValueError("Expected an HTTP(S) address without credentials")
    if origin_only and (parts.path not in ("", "/") or "?" in url or "#" in url):
        raise ValueError("Expected an origin without a path, query or fragment")
    ip = None
    if ":" in host:
        ip = ipaddress.IPv6Address(host)
        host = f"[{host}]"
    elif re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host):
        ip = ipaddress.IPv4Address(host)  # Reject shortened, octal and integer address forms.
    elif len(host) > 253 or not all(_LABEL.fullmatch(label) for label in host.split(".")):
        raise ValueError("Invalid host")
    if ip and (ip.is_unspecified or ip.is_multicast or host == "255.255.255.255"):
        raise ValueError("Expected a unicast address")
    suffix = f":{port}" if port is not None else ""
    if parts.netloc.lower() != host + suffix:
        raise ValueError("Ambiguous authority")
    if port == (443 if parts.scheme == "https" else 80):
        suffix = ""
    origin = f"{parts.scheme}://{host}{suffix}"
    target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    return origin, origin + quote(target, safe="/%?:@!$&'()*+,;=[]~")


class _NoRedirect(HTTPErrorProcessor):
    """Expose all HTTP statuses, including redirects, without reading their bodies."""

    def http_response(self, request, response):
        return response

    https_response = http_response


_opener = build_opener(_NoRedirect())


def _request(url, timeout, limit, headers=None, *, probe=False):
    request = Request(url, headers={"User-Agent": _AGENT, "Accept-Encoding": "identity"})
    for name, value in (headers or {}).items():
        request.add_unredirected_header(name, value)
    try:
        with _opener.open(request, timeout=timeout) as response:
            data = b""
            if response.status == 200 or (probe and response.status == 206):
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise OSError("Unsupported response encoding")
                data = response.read(limit if probe else limit + 1)
                if len(data) > limit:
                    raise OSError("Response exceeds the size limit")
            return response.status, response.headers, data
    except (HTTPException, OverflowError) as exc:
        raise OSError("Failed to read HTTP response") from exc


class Client:
    """Sequential crawler. Checking a candidate with allowed() never contacts its host."""

    def __init__(self, origins: list[str], delay: float = 1.0, timeout: float = 10):
        if not math.isfinite(delay) or delay < 0 or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Expected a nonnegative delay and a positive timeout")
        self.origins = {_address(value, origin_only=True)[0] for value in origins}
        self.delay, self.timeout = delay, timeout
        self._rules = {}
        self._last = {}

    def allowed(self, url: str) -> bool:
        try:
            return _address(url)[0] in self.origins
        except ValueError:
            return False

    def _policy(self, origin):
        now = time.monotonic()
        if origin not in self._rules or self._rules[origin][0] <= now:
            # An unreadable policy blocks requests for five minutes before retrying.
            self._rules[origin] = (now + 300, RobotFileParser())
            data, _, _ = self._fetch(origin + "/robots.txt", robots=True)
            rules = RobotFileParser()
            rules.parse(data.decode("utf-8-sig", errors="replace").splitlines())
            self._rules[origin] = (now + 3600, rules)
        return self._rules[origin][1]

    def _fetch(self, url, *, robots=False, probe=False):
        limit = _ROBOTS_LIMIT if robots else _PROBE_LIMIT if probe else _PAGE_LIMIT
        headers = {"Range": f"bytes=0-{limit - 1}"} if probe else {}
        for _ in range(6):
            origin, url = _address(url)
            if _CODE.search(unquote(url)):
                raise ValueError("Not a document or media endpoint")
            if origin not in self.origins:
                raise ValueError("Origin not approved")
            delay = self.delay
            if not robots:
                rules = self._policy(origin)
                if not rules.can_fetch(_AGENT, url):
                    raise OSError("Blocked by robots.txt")
                delay = max(delay, rules.crawl_delay(_AGENT) or 0)
                rate = rules.request_rate(_AGENT)
                if rate and rate.requests:
                    delay = max(delay, rate.seconds / rate.requests)
                if delay > max(60, self.delay):
                    raise OSError("Site requires a slower crawl than supported")
            if origin in self._last:
                wait = self._last[origin] + delay - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
            self._last[origin] = time.monotonic()
            status, meta, data = _request(url, self.timeout, limit, headers, probe=probe)
            if status in _REDIRECTS:
                location = meta.get("Location")
                if not location or _UNSAFE.search(location):
                    raise ValueError("Invalid redirect")
                url = urljoin(url, location)
                if robots and _address(url)[0] != origin:
                    raise ValueError("Cross-origin robots.txt redirect")
                continue
            if robots and status in (404, 410):
                return b"", url, ""
            if status != 200 and not (probe and status == 206):
                raise OSError(f"HTTP {status}")
            return data, url, meta.get("Content-Type", "")
        raise OSError("Too many redirects")

    def get(self, url: str) -> tuple[bytes, str, str]:
        return self._fetch(url)

    def probe(self, url: str) -> bool:
        try:
            data, _, _ = self._fetch(url, probe=True)
        except (ValueError, OSError):
            return False
        path = urlsplit(url).path.lower()
        if path.endswith(".mp4"):
            return len(data) >= 12 and data[4:8] == b"ftyp"
        lines = data.removeprefix(b"\xef\xbb\xbf").splitlines()
        return (path.endswith(".m3u8") and lines[:1] == [b"#EXTM3U"]
                and any(line.startswith(b"#EXT-X-") for line in lines))


def search(query: str, provider: str = "peertube") -> list[str]:
    """Return page candidates only. Search results do not grant permission to crawl."""
    headers = {"Accept": "application/json"}
    if provider == "peertube":
        endpoint = "https://sepiasearch.org/api/v1/search/videos"
        params = {"search": query, "count": 20}
    elif provider == "brave":
        endpoint = "https://api.search.brave.com/res/v1/web/search"
        params = {"q": query, "count": 20}
        key = os.environ.get("BRAVE_API_KEY", "").strip()
        if not key:
            raise ValueError("Set BRAVE_API_KEY to use Brave Search")
        headers["X-Subscription-Token"] = key
    else:
        raise ValueError("Expected peertube or brave")
    status, _, data = _request(endpoint + "?" + urlencode(params), 10, _PAGE_LIMIT, headers)
    if status != 200:  # Search APIs never follow redirects, even to another approved origin.
        raise OSError(f"Search API HTTP {status}")
    try:
        result = json.loads(data)
    except RecursionError as exc:
        raise ValueError("Invalid search response") from exc
    if provider == "brave" and isinstance(result, dict):
        result = result.get("web", {})
    items = result.get("results" if provider == "brave" else "data", []) if isinstance(result, dict) else None
    if not isinstance(items, list):
        raise ValueError("Invalid search response")
    urls = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not url and provider == "peertube":
            channel = item.get("channel") or item.get("account")
            if isinstance(channel, dict) and channel.get("host") and item.get("uuid"):
                url = "https://{}/videos/watch/{}".format(channel["host"], item["uuid"])
        try:
            urls[_address(url)[1]] = None
        except ValueError:
            continue
    return list(urls)
