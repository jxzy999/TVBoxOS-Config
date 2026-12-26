"""Static checks and an opt-in, single-GET subset of PlayFragment.doParse.

Only pass an explicitly approved, publicly shareable sample that you control.
Never pass a provider's playback page, a subscription URL, or a signed URL.
The caller checks request approval, DNS, robots, size, redirects and deadlines.
The returned URLs are private candidates. Never request them automatically.
"""

import json
import re
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import quote_plus, unquote, urljoin, urlsplit

from discovery.drive import drive_class
from discovery.public_urls import public_label

from .cms import _allowed, _error
from .http import allowed

_TYPES = {"2": "JSON_EXTENSION_REQUIRED", "3": "AGGREGATOR_REQUIRED", "4": "MIXED_PARSER_REQUIRED"}
_FIELDS = {"type", "name", "url", "ext"}
_MEDIA = (".mp4", ".m3u8", ".webm", ".mpd", ".mov", ".mkv", ".flv", ".ts")
_PRIVATE = re.compile(
    r"(?i)(?:^|[./_=-])(?:session|auth|sign|cookie|token|key|login|pay|vip|password|"
    r"account|private|oauth|license|drm|music|song|audio)(?:$|[./_=-])|授权|登录|网盘|音乐|歌曲"
)
# Accept only a single final input field. Embedded URLs and keys are never copied.
_INPUT = re.compile(r"(?:id=[0-9]{1,3}&)?(?:url|v|id)=")
_PATH = re.compile(r"/[A-Za-z0-9._~/-]{1,1024}")


def _public(value):
    return allowed(value) and not _PRIVATE.search(unquote(urlsplit(value).path))


def _validate(item):
    if not isinstance(item, dict) or type(item.get("type")) not in (str, int):
        return "UNSUPPORTED"
    kind = str(item["type"])
    if drive_class(item) or not _allowed(str(item.get("name", ""))):
        return "EXCLUDED"
    if kind not in ("0", "1"):
        return _TYPES.get(kind, "UNSUPPORTED")
    if set(item) - _FIELDS:
        return "RESTRICTED_FIELDS"
    prefix = item.get("url")
    if not isinstance(prefix, str) or not prefix.startswith(("http://", "https://")):
        return "NO_PUBLIC_ENDPOINT"
    if not _public(prefix):
        return "RESTRICTED_ENDPOINT"
    parts = urlsplit(prefix)
    if not _INPUT.fullmatch(parts.query) or not prefix.endswith("="):
        return "UNSUPPORTED_TEMPLATE"
    ext = item.get("ext", {})
    if not isinstance(ext, dict) or set(ext) - {"header", "headers", "flag"}:
        return "RESTRICTED_FIELDS"
    flags = ext.get("flag", [])
    if not isinstance(flags, list) or not all(public_label(flag) and _allowed(flag) for flag in flags):
        return "RESTRICTED_FIELDS"
    for name in ("header", "headers"):
        headers = ext.get(name, {})
        # A configured User-Agent is never replayed; the transport identifies itself.
        if not isinstance(headers, dict) or any(
            str(key).lower() != "user-agent" or not public_label(value) or len(value) > 512
            for key, value in headers.items()
        ):
            return "RESTRICTED_HEADERS"
    return ""


def _sample(value):
    if not isinstance(value, str) or not _public(value) or "?" in value or "#" in value:
        return False
    parts = urlsplit(value)
    return (
        parts.scheme == "https"
        and parts.port in (None, 443)
        and bool(_PATH.fullmatch(parts.path))
        and all(p not in ("", ".", "..") for p in parts.path[1:].split("/"))
        and not parts.path.lower().endswith((".mp3", ".aac", ".flac", ".wav", ".ogg", ".m4a"))
    )


def request_url(item: dict, sample: str = "") -> str:
    """Exact, approved request only. An empty string means never fetch."""
    if _validate(item) or not _sample(sample):
        return ""
    # Android passes the URL as text to WebView, Java URLEncoder to OkGo.
    value = sample if str(item["type"]) == "0" else quote_plus(sample, safe="*").replace("~", "%7E")
    return item["url"] + value


def _candidate(url):
    return (
        isinstance(url, str)
        and _public(url)
        and "?" not in url
        and "#" not in url
        and not urlsplit(url).path.lower().endswith((".mp3", ".aac", ".flac", ".wav", ".ogg", ".m4a"))
    )


def _media(url):
    return urlsplit(url).path.lower().endswith(_MEDIA)


class _Videos(HTMLParser):
    """Only video[src] and its source[src] children. Never run JS or follow frames."""

    def __init__(self):
        super().__init__()
        self.elements = []
        self.depth = 0
        self.redirect = False
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("template", "noscript", "textarea", "iframe", "object", "audio"):
            self.ignored += 1
        if self.ignored:
            return
        if tag == "base" or (tag == "meta" and (attrs.get("http-equiv") or "").lower() == "refresh"):
            self.redirect = True
        if tag == "video":
            self.depth += 1
        if self.depth and tag in ("video", "source") and attrs.get("src") and len(self.elements) < 32:
            self.elements.append(attrs["src"])

    def handle_endtag(self, tag):
        if tag in ("template", "noscript", "textarea", "iframe", "object", "audio"):
            self.ignored = max(0, self.ignored - 1)
        elif not self.ignored and tag == "video":
            self.depth = max(0, self.depth - 1)


def _web(text, endpoint, sample):
    html = _Videos()
    html.feed(text)
    html.close()
    if html.redirect:
        return "REDIRECT_OR_BASE", []
    if not html.elements:
        return "WEBVIEW_REQUIRED", []
    urls = list(dict.fromkeys(urljoin(endpoint, src) for src in html.elements))
    links = [url for url in urls if _candidate(url) and _media(url) and url != sample][:8]
    if links:
        return "STATIC_MEDIA", links
    return ("ECHO_ONLY" if sample in urls else "NO_PUBLIC_MEDIA"), []


def _json(text, sample):
    root = json.loads(text)
    if not isinstance(root, dict):
        return "INVALID_DATA", []
    data = root.get("data")
    data = data if isinstance(data, dict) else root
    # PlayFragment merges both sets of headers. Do not replay or expose them.
    for obj in (root, data):
        if any(
            key.lower()
            in {
                "header",
                "headers",
                "user-agent",
                "referer",
                "cookie",
                "authorization",
                "token",
                "password",
                "key",
                "sign",
                "secret",
                "auth",
                "needlogin",
                "vip",
            }
            and value not in (None, 0, "", {}, "0", "{}")
            for key, value in obj.items()
        ):
            return "RESTRICTED_RESPONSE", []
    link = data.get("url", root.get("url"))
    if not isinstance(link, str) or not link:
        return "NO_URL", []
    if link.startswith("//"):
        link = "http:" + link  # PlayFragment.jsonParse
    parse = data.get("parse", root.get("parse", 0))
    if str(parse) not in ("0", "1"):
        return "UNSUPPORTED_PARSE", []
    needs_page = str(parse) == "1" or link.startswith("video://")
    link = link.removeprefix("video://")
    if not _candidate(link):
        return "RESTRICTED_RESPONSE", []
    if link == sample:
        return "ECHO_ONLY", []
    if needs_page or not _media(link):
        return "NEEDS_PARSE", [link]
    return "OK", [link]


def probe(sid: str, item: dict, fetch, sample: str = "") -> tuple[dict, list[str]]:
    """Check structure without a sample. Never feed a returned page to another parser."""
    start = monotonic()
    links, requested = [], 0
    status = _validate(item)
    if not status:
        web = str(item["type"]) == "0"
        if not sample:
            status = "WEBVIEW_TEMPLATE_ONLY" if web else "JSON_TEMPLATE_ONLY"
        elif not (url := request_url(item, sample)):
            status = "RESTRICTED_SAMPLE"
        else:
            requested = 1
            try:
                raw = fetch(url)
                if not isinstance(raw, bytes) or len(raw) > 2 * 1024 * 1024:
                    raise ValueError
                text = raw.decode("utf-8-sig")
                status, links = _web(text, url, sample) if web else _json(text, sample)
            except Exception as exc:
                status = _error(exc)
                if status in {"OK", "STATIC_MEDIA", "NEEDS_PARSE"}:
                    status = "FETCH_FAILED"
    result = dict(
        status=status,
        count=len(links),
        direct=len(links) if status in ("OK", "STATIC_MEDIA") else 0,
        requests=requested,
        ms=int((monotonic() - start) * 1000),
    )
    return {"resolve": result}, links
