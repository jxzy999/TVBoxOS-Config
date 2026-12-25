"""Extract playable URLs and crawl candidates without fetching or running site code."""

import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote, urldefrag, urljoin, urlsplit
from xml.etree import ElementTree as ET


@dataclass
class Video:
    title: str
    url: str
    cover: str = ""
    category: str = ""
    description: str = ""


@dataclass
class Page:
    videos: list[Video]
    links: list[str]
    format: str


_VIDEO = (".mp4", ".m4v", ".m3u8", ".mpd", ".webm", ".mov", ".mkv", ".flv", ".avi")
_STATIC = (".jpg", ".jpeg", ".gif", ".png", ".svg", ".webp", ".ico", ".avif", ".mp3",
           ".wav", ".ogg", ".m4a", ".vtt", ".srt", ".css", ".js", ".pdf", ".zip", ".ts")
_HTML_MARKER = re.compile(r"<!doctype\s+html\b|<(?:html|body|head|a|video|title|script|link|div|iframe)\b", re.I)
_FEED_ROOT = re.compile(r"<(?:[\w.-]+:)?(?:rss|feed|rdf|sitemapindex|urlset)\b", re.I)


def _text(value):
    # json.loads can return lone surrogate code points that break UTF-8 storage.
    return re.sub(r"[\ud800-\udfff]", "\ufffd", value.strip()) if isinstance(value, str) else ""


def _first(value):
    return next(iter(value), "") if isinstance(value, list) else value


def _absolute(base, value):
    value = _text(value)
    if not value or value.startswith("#") or re.search(r"[\x00-\x1f\\\ufffd]", value):
        return ""
    try:
        url = urldefrag(urljoin(base, value)).url
        parts = urlsplit(url)
        if (parts.scheme in ("http", "https") and parts.hostname and parts.username is None
                and parts.port != 0 and not any(c.isspace() for c in parts.netloc)):
            return url
    except ValueError:
        pass
    return ""


class _Results:
    def __init__(self, base):
        self.base = base
        self.videos = {}
        self.links = {}

    def add(self, href, title="", cover="", category="", description="", *, video=False, mime=""):
        url = _absolute(self.base, href)
        if not url:
            return
        path = urlsplit(url).path.lower()
        if path.endswith(_STATIC):
            return
        mime = _text(mime).lower()
        if video or path.endswith(_VIDEO) or mime.startswith(("video/", "application/dash+xml")) or "mpegurl" in mime:
            if url not in self.videos:
                name = _text(title) or unquote(urlsplit(url).path.split("/")[-1]) or url
                self.videos[url] = Video(name, url, _absolute(self.base, cover),
                                         _text(category), _text(description))
            self.links.pop(url, None)
        elif url not in self.videos and not mime.startswith(("image/", "audio/")):
            self.links[url] = None


def _jsonld(obj, results):
    """VideoObject can be a root node or nested inside e.g. @graph or an article."""
    todo = [obj]
    found = False
    while todo:
        node = todo.pop()
        if isinstance(node, list):
            todo.extend(reversed(node))
        elif isinstance(node, dict):
            todo.extend(reversed(node.values()))
            types = node.get("@type", [])
            if not any(_text(t).split("/")[-1] == "VideoObject"
                       for t in (types if isinstance(types, list) else [types])):
                continue
            found = True
            urls = node.get("contentUrl")
            for media in urls if isinstance(urls, list) else [urls]:
                results.add(media, node.get("name"), _first(node.get("thumbnailUrl")),
                            _first(node.get("genre")), node.get("description"), video=True)
            results.add(node.get("embedUrl"))
            results.add(node.get("url"))
    return found


def _peertube(obj, results):
    """Pick one public rendition. A master HLS playlist lets the player adapt."""
    privacy = obj.get("privacy")
    if isinstance(privacy, dict):
        privacy = privacy.get("id")
    if privacy not in (None, 1, "1") or obj.get("requiresPassword") or obj.get("blacklisted"):
        return

    def records(values):
        if isinstance(values, list):
            yield from (entry for entry in values if isinstance(entry, dict))

    def add(url):
        category = obj.get("category")
        results.add(url, obj.get("name"), obj.get("thumbnailPath") or obj.get("previewPath"),
                    category.get("label") if isinstance(category, dict) else category,
                    obj.get("description"), video=True)

    files = list(records(obj.get("files")))
    for playlist in records(obj.get("streamingPlaylists")):
        url = _absolute(results.base, playlist.get("playlistUrl"))
        if urlsplit(url).path.lower().endswith(".m3u8"):
            add(url)
            return
        files.extend(records(playlist.get("files")))

    # Some instances only provide progressive MP4 files. Resolution 0 is audio.
    best, height = "", -1
    for media in files:
        resolution = media.get("resolution")
        size = resolution.get("id") if isinstance(resolution, dict) else resolution
        size = size if type(size) is int else 1
        url = _absolute(results.base, media.get("fileUrl"))
        if size > 0 and size > height and urlsplit(url).path.lower().endswith(".mp4"):
            best, height = url, size
    if best:
        add(best)


def _json(text, results):
    obj = json.loads(text)
    if (isinstance(obj, dict) and _text(obj.get("name"))
            and ("files" in obj or "streamingPlaylists" in obj)
            and (obj.get("uuid") or re.search(r"/api/v1/videos/[^/]+/?$", urlsplit(results.base).path))):
        _peertube(obj, results)
        return "peertube"
    if not isinstance(obj, dict) or not isinstance(obj.get("items"), list):
        return "jsonld" if _jsonld(obj, results) else "unknown"
    for item in obj["items"]:
        if not isinstance(item, dict):
            continue
        attachments = item.get("attachments")
        if isinstance(attachments, list):
            for media in attachments:
                if isinstance(media, dict):
                    results.add(media.get("url"), item.get("title") or media.get("title"),
                                item.get("image") or item.get("banner_image"), _first(item.get("tags")),
                                item.get("summary") or item.get("content_text"), mime=media.get("mime_type"))
        results.add(item.get("url"), item.get("title"))
        results.add(item.get("external_url"), item.get("title"))
    results.add(obj.get("next_url"))
    return "jsonfeed"


class _HTML(HTMLParser):
    def __init__(self, results):
        super().__init__()
        self.results = results
        self.title = ""
        self.in_title = False
        self.anchor = None
        self.anchor_text = []
        self.video = None
        self.ld = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "base":
            self.results.base = _absolute(self.results.base, a.get("href")) or self.results.base
        elif tag == "title":
            self.in_title = True
        elif tag == "a":
            self.anchor = a
            self.anchor_text = []
        elif tag == "link" and {"alternate", "next", "sitemap"} & set(_text(a.get("rel")).lower().split()):
            self.results.add(a.get("href"))
        elif tag == "iframe":
            self.results.add(a.get("src"))
        elif tag == "video":
            self.video = (a.get("title") or self.title, a.get("poster"))
            self.results.add(a.get("src"), *self.video, video=True)
        elif tag == "source" and self.video:
            self.results.add(a.get("src"), *self.video, video=True)
        elif tag == "script" and _text(a.get("type")).lower().startswith("application/ld+json"):
            self.ld = ""

    def handle_data(self, data):
        if self.ld is not None:
            self.ld += data
        elif self.in_title:
            self.title += data
        elif self.anchor:
            self.anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "video":
            self.video = None
        elif tag == "a" and self.anchor:
            title = self.anchor.get("title") or "".join(self.anchor_text).strip() or self.title
            self.results.add(self.anchor.get("href"), title, mime=self.anchor.get("type"))
            self.anchor = None
        elif tag == "script" and self.ld is not None:
            try:
                _jsonld(json.loads(self.ld), self.results)
            except (ValueError, RecursionError):
                pass  # A bad script should not discard other videos on this page.
            self.ld = None


def _tag(element):
    return element.tag.rsplit("}", 1)[-1].lower()


def _xml(text, results):
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        return "unknown"
    root = ET.fromstring(text)
    kind = _tag(root)
    if kind in ("sitemapindex", "urlset"):
        for entry in root:
            for child in entry:
                if _tag(child) == "loc":
                    results.add(child.text)
                elif _tag(child) == "video":
                    fields = {_tag(field): field.text for field in child}
                    results.add(fields.get("content_loc"), fields.get("title"), fields.get("thumbnail_loc"),
                                fields.get("category"), fields.get("description"), video=True)
                    results.add(fields.get("player_loc"))
        return "sitemap"
    if kind not in ("rss", "feed", "rdf"):
        return "unknown"
    for item in root.iter():
        if _tag(item) == "link" and item.get("rel") == "next":
            results.add(item.get("href"))
        if _tag(item) not in ("item", "entry"):
            continue
        fields = {}
        media = []
        for part in item.iter():
            tag = _tag(part)
            if tag == "thumbnail":
                fields["cover"] = part.get("url")
            elif tag == "link":
                if part.get("rel") != "next":
                    media.append((part.get("href") or part.text, part.get("type"), False))
            elif tag in ("enclosure", "content"):
                media.append((part.get("url") or part.get("src"), part.get("type"), part.get("medium") == "video"))
            elif tag in ("title", "category", "description", "summary"):
                fields.setdefault(tag, part.get("term") or part.text)
        for href, mime, video in media:
            results.add(href, fields.get("title"), fields.get("cover"), fields.get("category"),
                        fields.get("description") or fields.get("summary"), video=video, mime=mime)
    return "atom" if kind == "feed" else "rss"


def parse(data: bytes, url: str, content_type: str = "") -> Page:
    """Prefer sniffing over Content-Type, since feeds are often served as plain text."""
    match = re.search(r"""charset\s*=\s*["']?([\w.-]+)""", _text(content_type), re.I)
    # Ignore transformation codecs such as unicode_escape, even if advertised.
    charset = match[1].lower() if match else ""
    if not re.fullmatch(r"(?:utf[-_]?(?:8|16|32)(?:le|be)?|gb(?:k|2312|18030)|big5|euc[-_]\w+|"
                        r"shift[-_]jis|(?:iso[-_]?8859[-_]?|cp|windows-|latin)\d+|ascii)", charset):
        charset = "utf-8-sig"
    try:
        text = data.decode(charset, errors="replace")
    except (LookupError, ValueError):
        text = data.decode("utf-8-sig", errors="replace")
    text = text.lstrip("\ufeff \r\n\t")
    results = _Results(url)
    kind = "unknown"
    try:
        if text.startswith(("{", "[")):
            kind = _json(text, results)
        elif text.startswith("<"):
            prefix = text[:2048]
            if _HTML_MARKER.search(prefix) and not _FEED_ROOT.search(prefix):
                parser = _HTML(results)
                parser.feed(text)
                parser.close()
                kind = "html"
            else:
                kind = _xml(text, results)
    except (LookupError, ValueError, OverflowError, RecursionError, AssertionError, ET.ParseError):
        return Page([], [], "unknown")
    return Page(list(results.videos.values()), list(results.links), kind)
