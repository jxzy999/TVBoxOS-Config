"""Python 3.8-compatible TVBox Spider for bounded public HTML catalogues.

Each real Android rule must be pinned after acceptance. In Linux, the CLI
supplies its own scoped reader. Never evaluate code from a rule or web page.
"""

import hashlib
import ipaddress
import json
import re
import socket
import ssl
from contextlib import closing
from html.parser import HTMLParser
from http.client import HTTPSConnection
from urllib.parse import quote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

MAX_BYTES = 2 * 1024 * 1024
# No Android site has passed this new player path yet.
_ACCEPTED = frozenset()
_DENY = re.compile(
    r"登录|授权|网盘|云盘|夸克|阿里盘|磁力|扫码|演唱|音乐|歌曲|儿歌|听歌|直播点歌|"
    r"(?<![a-z])(?:proxy|auth|login|videochat|music|karaoke|radio|audio|song|mv|quark|pan|drive|token|secret|key|session|cookie|password|private|drm|license)(?![a-z])",
    re.I,
)
_AGENT = "TVBoxOS-Config/1.0"
_ID = r"[1-9][0-9]{0,12}"


def digest(rule):
    return hashlib.sha256(
        json.dumps(rule, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _origin(value):
    return (
        isinstance(value, str)
        and len(value) < 260
        and re.fullmatch(r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,16}", value)
        and not value.endswith((".test", ".local", ".internal", ".localhost", ".lan", ".private", ".home"))
        and not _DENY.search(value)
    )


def _path(value):
    return (
        isinstance(value, str)
        and len(value) <= 200
        and re.fullmatch(r"/[A-Za-z0-9_./\-\u4e00-\u9fff]*", value)
        and ".." not in value
        and "//" not in value
        and not _DENY.search(value)
    )


def _template(value, fields):
    if not isinstance(value, str):
        return False
    for key in fields:
        if value.count("{" + key + "}") != 1:
            return False
        value = value.replace("{" + key + "}", "1")
    return _path(value)


def _label(value):
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if (
        not 1 <= len(text) <= 100
        or any(c in text for c in ("$", "#", "|", "://", "\\", "\x00"))
        or _DENY.search(text)
    ):
        return ""
    return text


def validate(rule):
    if (
        type(rule) is not dict
        or set(rule) != {"version", "family", "origin", "operations"}
        or type(rule["version"]) is not int
        or rule["version"] != 1
        or rule["family"] != "html.public"
        or not _origin(rule["origin"])
    ):
        raise ValueError("Invalid public HTML rule")
    ops = rule["operations"]
    if (
        type(ops) is not dict
        or set(ops) - {"tabs"} != {"home", "category", "item", "search", "detail", "play", "media"}
        or not _path(ops["home"])
        or not _template(ops["item"], ("id",))
        or (
            ops["detail"] != "single"
            and not _template(ops["detail"], ("id", "episode"))
            and not _template(ops["detail"], ("id", "line", "episode"))
        )
        or not isinstance(ops["search"], str)
        or (
            ops["search"] != "disabled"
            and not (
                re.fullmatch(
                    r"/[a-zA-Z0-9_-]{1,40}(?:/[a-zA-Z0-9_-]{1,50}[.]html)?\?(?:q|wd|keyword)=\{word\}",
                    ops["search"],
                )
                and not _DENY.search(ops["search"])
            )
        )
        or ops["play"] not in ("video", "jsonld.free", "webview")
        or type(ops["category"]) is not list
        or len(ops["category"]) > 24
        or type(ops["media"]) is not list
        or len(ops["media"]) > 6
        or not all(_origin(v) for v in ops["media"])
        or ((ops["play"] == "webview") == bool(ops["media"]))
    ):
        raise ValueError("Unsupported operation or media policy")
    if "tabs" in ops:
        tabs = ops["tabs"]
        if (
            "{line}" not in ops["detail"]
            or type(tabs) is not dict
            or set(tabs) != {"layout", "exclude"}
            or tabs["layout"] != "parallel"
            or type(tabs["exclude"]) is not list
            or not 1 <= len(tabs["exclude"]) <= 24
            or any(not _label(v) or len(v) > 40 for v in tabs["exclude"])
        ):
            raise ValueError("Invalid tab selection")
    seen = set()
    for group in ops["category"]:
        if (
            type(group) is not dict
            or set(group) != {"name", "path"}
            or not _label(group["name"])
            or not _path(group["path"])
            or group["path"] in seen
        ):
            raise ValueError("Invalid category")
        seen.add(group["path"])
    return rule


def _https(url, limit):
    p = urlsplit(url)
    if not _origin("https://" + p.netloc) or p.scheme != "https" or p.fragment or len(url) > 1024:
        raise ValueError("Invalid HTTPS origin")
    ips = {v[4][0] for v in socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)}
    if not ips or any(
        not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast for ip in ips
    ):
        raise ValueError("Nonpublic host")
    try:
        import certifi
    except ImportError:
        context = ssl.create_default_context()
    else:
        context = ssl.create_default_context(cafile=certifi.where())
    with closing(HTTPSConnection(p.hostname, timeout=8, context=context)) as conn:
        conn.connect()
        if conn.sock.getpeername()[0] not in ips:
            raise ValueError("Unverified peer")
        conn.request(
            "GET",
            quote(p.path, safe="/_.-") + ("?" + p.query if p.query else ""),
            headers={"User-Agent": _AGENT, "Accept-Encoding": "identity"},
        )
        with conn.getresponse() as resp:
            if resp.status != 200 or resp.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("Unexpected HTTP response")
            data = resp.read(limit + 1)
            if len(data) > limit:
                raise ValueError("Page exceeds limit")
            return data


class _Page(HTMLParser):
    def __init__(self, data):
        super().__init__(convert_charrefs=True)
        if type(data) is not bytes or not data or len(data) > MAX_BYTES:
            raise ValueError("Invalid HTML input")
        self.anchors, self.media, self.documents = [], [], []
        self.title = []
        self._a = None
        self._divs = 0
        self._tab_depth = None
        self._label_depth = None
        self._spans = 0
        self._headings = []
        self._tabs = []
        self._invalid_tabs = False
        self._in_title = self._ld = self._video = False
        self._snippet = []
        self.feed(data.decode("utf-8-sig", errors="replace"))
        self.close()

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "div":
            self._divs += 1
            if "episode-list" in classes:
                if self._tab_depth is not None or len(self._tabs) >= 96:
                    self._invalid_tabs = True
                else:
                    self._tab_depth = self._divs
                    self._tabs.append([])
        elif tag == "span":
            self._spans += 1
            if "source-item-label" in classes:
                if self._label_depth is not None or len(self._headings) >= 96:
                    self._invalid_tabs = True
                else:
                    self._label_depth = self._spans
                    self._headings.append([])
        if tag == "title":
            self._in_title = True
        elif tag == "a" and len(self.anchors) < 6000:
            self._a = [attr.get("href") or "", [attr.get("title") or ""], []]
            self.anchors.append(self._a)
            if self._tab_depth is not None:
                self._tabs[-1].append(self._a)
        elif tag == "img" and self._a:
            self._a[1].append(attr.get("alt") or "")
        elif tag == "script" and attr.get("type") == "application/ld+json":
            self._ld = True
            self._snippet = []
        elif tag == "video":
            self._video = True
            if attr.get("src"):
                self.media.append(attr["src"])
        elif tag == "source" and self._video and attr.get("src"):
            self.media.append(attr["src"])

    def handle_endtag(self, tag):
        if tag == "div":
            if self._tab_depth == self._divs:
                self._tab_depth = None
            self._divs = max(0, self._divs - 1)
        elif tag == "span":
            if self._label_depth == self._spans:
                self._label_depth = None
            self._spans = max(0, self._spans - 1)
        if tag == "title":
            self._in_title = False
        elif tag == "a":
            self._a = None
        elif tag == "video":
            self._video = False
        elif tag == "script" and self._ld:
            self._ld = False
            if len(self.documents) < 8:
                try:
                    doc = json.loads("".join(self._snippet))
                    if isinstance(doc, dict):
                        self.documents.append(doc)
                except (ValueError, RecursionError):
                    pass

    def handle_data(self, data):
        if self._label_depth is not None:
            self._headings[-1].append(data)
        if self._ld:
            self._snippet.append(data)
        elif self._in_title:
            self.title.append(data)
        elif self._a and data.strip():
            self._a[2].append(data.strip())

    def _selected(self, tabs):
        if tabs is None:
            return [(None, item) for item in self.anchors]
        if (
            self._invalid_tabs
            or self._tab_depth is not None
            or self._label_depth is not None
            or not self._headings
            or len(self._tabs) != len(self._headings)
        ):
            return []
        blocked = {v.casefold().strip() for v in tabs["exclude"]}
        groups = []
        omitted = set()
        for tab, (parts, anchors) in enumerate(zip(self._headings, self._tabs), 1):
            label = _label("".join(parts))
            if not label:
                return []
            if any(word in label.casefold() for word in blocked):
                omitted.update(v[0] for v in anchors)
            else:
                groups.extend((str(tab), v) for v in anchors)
        return [(tab, v) for tab, v in groups if v[0] not in omitted]

    def links(self, origin, template, field, tabs=None):
        regex = re.escape(template).replace(re.escape("{" + field + "}"), "(" + _ID + ")")
        multiple = field == "episode" and "{line}" in template
        if multiple:
            regex = regex.replace(re.escape("{line}"), "(?P<line>[1-9][0-9]{0,3})")
            regex = regex.replace("(" + _ID + ")", "(?P<episode>" + _ID + ")")
        seen = set()
        for tab, (link, attrib, text) in self._selected(tabs):
            if not link or len(link) > 512 or "\\" in link or re.search(r"[\s\x00-\x1f]", link):
                continue
            try:
                match = re.fullmatch(re.escape(origin) + regex, urljoin(origin + "/", link))
            except ValueError:
                continue
            if not match:
                continue
            key = (match["line"], match["episode"]) if multiple else match[1]
            if tab is not None:
                key = (*key, tab)
            if key in seen:
                continue
            label = next((v for v in map(_label, attrib + text) if v), "")
            if not label:
                continue
            seen.add(key)
            yield key, label
            if len(seen) >= (4096 if multiple else 256):
                break

    def free(self, url):
        for doc in self.documents:
            if doc.get("@id") != url or not _label(doc.get("title")):
                continue
            obj = doc.get("data")
            records = obj.get("VideoObject") if isinstance(obj, dict) else None
            for row in records[:4] if isinstance(records, list) else ():
                if (
                    isinstance(row, dict)
                    and row.get("isAccessibleForFree") == 1
                    and row.get("isDeleted") == 0
                    and row.get("encodingFormat") == "mp4"
                    and isinstance(row.get("contentUrl"), str)
                ):
                    yield row["contentUrl"]


def _stream(url, base, origins):
    if (
        not isinstance(url, str)
        or len(url) > 1000
        or not re.fullmatch(r"[a-zA-Z0-9._:/-]+", url)
        or ".." in url
        or _DENY.search(url)
    ):
        return ""
    link = urljoin(base, url)
    parts = urlsplit(link)
    if (
        "https://" + parts.netloc not in origins
        or parts.scheme != "https"
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"/(?:[\w.-]+/)*[\w.-]+\.(?:mp4|m3u8)", parts.path, re.ASCII)
    ):
        return ""
    return link


class Spider:
    """One instance per site. The injected Linux reader must enforce scope and robots."""

    def __init__(self, fetch=None):
        self._reader = fetch
        self.destroy()

    def getName(self):
        return "X3 公开网页"

    def getDependence(self):
        return []

    def init(self, extend=""):
        self.destroy()
        if not isinstance(extend, str) or len(extend) > 16384:
            raise ValueError("Expected JSON in ext")
        obj = validate(json.loads(extend))
        if self._reader is None and digest(obj) not in _ACCEPTED:
            raise ValueError("Rule has not passed Android acceptance")
        self.base = obj["origin"]
        self.ops = obj["operations"]

    def _get(self, path):
        if not self.base:
            raise ValueError("Call init first")
        url = self.base + path
        if self._reader is not None:
            return _Page(self._reader(url))
        if self._robots is None:
            robots = RobotFileParser()
            robots.parse(_https(self.base + "/robots.txt", 131072).decode("utf-8").splitlines())
            if robots.crawl_delay(_AGENT) or robots.request_rate(_AGENT):
                raise ValueError("Requires host scheduler")
            self._robots = robots
        if not self._robots.can_fetch(_AGENT, url):
            raise ValueError("Robots policy")
        return _Page(_https(url, MAX_BYTES))

    def _list(self, path):
        page = self._get(path)
        result = []
        for ident, name in page.links(self.base, self.ops["item"], "id"):
            self._seen.setdefault(ident, name)
            result.append(dict(vod_id=ident, vod_name=name, vod_pic=""))
        return result

    def homeContent(self, filter):
        if self._home is None:
            self._home = self._list(self.ops["home"])
        return {
            "class": [
                {"type_id": str(i), "type_name": g["name"]} for i, g in enumerate(self.ops["category"], 1)
            ],
            "list": [dict(row) for row in self._home],
        }

    def homeVideoContent(self):
        return {"list": self.homeContent(False)["list"]}

    def categoryContent(self, tid, pg, filter, extend):
        if (
            str(pg) != "1"
            or extend not in (None, {}, "")
            or not re.fullmatch("[1-9][0-9]?", str(tid))
            or int(tid) > len(self.ops["category"])
        ):
            raise ValueError("Unknown category or page")
        return {"page": 1, "list": self._list(self.ops["category"][int(tid) - 1]["path"])}

    def searchContent(self, key, quick, pg="1"):
        if self.ops["search"] == "disabled":
            return {"page": 1, "list": []}
        if (
            str(pg) != "1"
            or not isinstance(key, str)
            or not re.fullmatch(r"[\w ·-]{1,40}", key)
            or not _label(key)
        ):
            raise ValueError("Invalid search")
        cards = self._list(self.ops["search"].format(word=quote(key, safe="")))
        # Some result pages append an unrelated list of daily recommendations.
        # For the reviewed multi-line catalogue only retain actual title matches.
        if "{line}" in self.ops["detail"]:
            cards = [v for v in cards if key.casefold() in v["vod_name"].casefold()]
        return {"page": 1, "list": cards}

    def detailContent(self, ids):
        if (
            not isinstance(ids, (list, tuple))
            or len(ids) != 1
            or not isinstance(ids[0], str)
            or ids[0] not in self._seen
        ):
            raise ValueError("Choose a listed item")
        ident = ids[0]
        # Never keep stale choices when a detail page changes or fails to load.
        self._episodes = {k: v for k, v in self._episodes.items() if not k[1].startswith(ident + "_")}
        path = self.ops["item"].format(id=ident)
        page = self._get(path)
        if not _label(" ".join(page.title)):
            return {"list": []}
        lines = {}
        if self.ops["detail"] == "single":
            items = [("1", "播放", path)]
        else:
            pattern = self.ops["detail"].replace("{id}", ident)
            items = []
            for key, label in page.links(self.base, pattern, "episode", self.ops.get("tabs")):
                if isinstance(key, tuple):
                    link = pattern.format(line=key[0], episode=key[1])
                else:
                    link = pattern.format(episode=key)
                items.append((key, label, link))
        for key, label, link in items:
            flag = "x3_public"
            if isinstance(key, tuple):
                flag += "_" + key[0]
                if len(key) == 3:
                    flag += "_" + key[2]
                ref = ident + "_" + "_".join(key)
            else:
                ref = ident + "_" + key
            if flag not in lines and len(lines) >= 32:
                continue
            self._episodes[(flag, ref)] = link
            lines.setdefault(flag, []).append(label + "$" + ref)
        return {
            "list": [
                dict(
                    vod_id=ident,
                    vod_name=self._seen[ident],
                    vod_play_from="$$$".join(lines),
                    vod_play_url="$$$".join("#".join(line) for line in lines.values()),
                )
            ]
        }

    def playerContent(self, flag, id, vipFlags):
        if not isinstance(flag, str) or not isinstance(id, str) or (flag, id) not in self._episodes:
            raise ValueError("Unknown episode")
        path = self._episodes[(flag, id)]
        url = self.base + path
        if self.ops["play"] == "webview":
            return {"parse": 1, "jx": 0, "flag": flag, "url": url, "playUrl": ""}
        page = self._get(path)
        paths = page.free(url) if self.ops["play"] == "jsonld.free" else page.media
        for raw in paths:
            link = _stream(raw, url, self.ops["media"])
            if link:
                return {"parse": 0, "jx": 0, "url": link}
        return {}

    def localProxy(self, param):
        return None

    def destroy(self):
        self.ops = {}
        self.base = ""
        self._seen = {}
        self._episodes = {}
        self._home = None
        self._robots = None
