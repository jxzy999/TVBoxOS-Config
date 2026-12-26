"""Standalone X3 Python 3.8 Spider for a reviewed public CMS subset.

The ext string is the exact catalogue endpoint. No plugin code, cookies, script
parsers, proxy routes, accounts or other configuration URLs are accepted.
"""
import hashlib
import ipaddress
import json
import re
import socket
import ssl
from contextlib import closing
from http.client import HTTPSConnection
from unicodedata import normalize
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree


MAX_BYTES = 2 * 1024 * 1024
# SHA-256 of complete endpoint -> (format, SHA-256 of reviewed media hostname).
# Empty media pins allow catalogue checks only, never playback.
_ENDPOINTS = {
    # L05-S010 and L05-S013
    "5ae21dcb4b5630faf8f71ff7aa586a7a0effc8bb7f0f8feff7784512afd150b9":
        ("xml", "36fba06b2c96bd20f54d31033583b139e49ba8440f714ffc8ab6ca9000ff720a"),
    "662ecff9666ccdd64ba12d3190e8fbf1d99fda095871232f12f02f08e42299a8":
        ("json", "36fba06b2c96bd20f54d31033583b139e49ba8440f714ffc8ab6ca9000ff720a"),
    # L13-S089, S091, S099, S110, S111
    "471be5031f678b34b7eca52e53cd80b5665f497c33cde36427fef3413893a834":
        ("json", "cff074acf9aaf61111381518287fe4bb46d4f44148e99e54393c7540e07c83e3"),
    "0d8b65c1823e6fd35c12bf36efe885d986b6b4274411eb9a2d53b8a161449afa": ("json", ""),
    "49e0eabdb034c8f3b8cad6f8a2bd1bdf70b46e98e59e3462ec77d8d46cdcc898": ("json", ""),
    "b301db37a2f747106f19aa0f29c987990c03616d3b448bc5843c997987207d6e":
        ("json", "c4a1d766a7c55bee1d43bf9f413bf0b317a6773fec2d05a716e856883071992e"),
    "d86021d825b4a77d7721a554edc0341c0e19d851bbd9fc1f51cae8357d4f53d9":
        ("json", "a72695cc5439a43f7b4d1d9ff1372fcd7a0d723923df145d20014c5baaa4fc5c"),
}
_SKIP = re.compile(
    r"网盘|云盘|盘搜|搜盘|夸克|百度盘|阿里盘|天翼盘|迅雷盘|磁力|授权|登录|代理|"
    r"quark|alipan|baidupan|ucdrive|aliyundrive|proxy|音乐|歌曲|演唱会|写真|成人|伦理|"
    r"music|karaoke|(?<![a-z])mv(?![a-z])|://|[\x00-\x1f\x7f]", re.I)
_RESTRICTED = re.compile(
    r"(?i)(?:^|[./_-])(?:proxy|redirect|login|signin|auth|oauth|token|session|password|"
    r"cookie|signature|secret|private|key|music|audio|drive|pan|quark)(?:[./_-]|$)")


class SearchUnsupported(ValueError):
    status = "SEARCH_UNSUPPORTED"


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fetch(url):
    """Bounded GET with TLS hostname verification and no redirect handling."""
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.netloc != parsed.hostname
            or parsed.fragment or re.search(r"[\s\x00-\x1f\x7f\\]", url)
            or not any(_sha(parsed._replace(query=q).geturl()) in _ENDPOINTS
                       for q in ("", "ac=list"))):
        raise ValueError("Expected a public HTTPS endpoint")
    try:
        import certifi
    except ImportError:
        context = ssl.create_default_context()
    else:
        context = ssl.create_default_context(cafile=certifi.where())
    addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
    for addr in addresses:
        ip = ipaddress.ip_address(addr[4][0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError("Non-public address")
    if not addresses:
        raise ValueError("No public address")
    path = parsed.path + ("?" + parsed.query if parsed.query else "")
    with closing(HTTPSConnection(parsed.hostname, timeout=8, context=context)) as conn:
        conn.connect()
        if conn.sock.getpeername()[0] not in {addr[4][0] for addr in addresses}:
            raise ValueError("Unverified peer")
        conn.request("GET", path, headers={"Accept-Encoding": "identity"})
        with conn.getresponse() as response:
            if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("Unexpected catalogue reply")
            size = response.getheader("Content-Length")
            if size is not None and not 0 <= int(size) <= MAX_BYTES:
                raise ValueError("Catalogue response too large")
            data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES or (size is not None and len(data) != int(size)):
                raise ValueError("Invalid catalogue size")
            return data


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _number(value):
    return str(value) if re.fullmatch(r"[0-9]{1,16}", str(value)) else ""


def _media(value, pin):
    if not pin or not isinstance(value, str) or len(value) > 4096:
        return False
    if not re.fullmatch(r"https://[a-z0-9.-]+/[A-Za-z0-9_./-]+\.(?:m3u8|mp4)", value):
        return False
    parts = urlsplit(value)
    if not parts.hostname or _sha(parts.hostname) != pin:
        return False
    return not (".." in parts.path or "//" in parts.path or _RESTRICTED.search(value))


def _parse(raw, xml, search=False):
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise ValueError("Invalid catalogue response")
    text = raw.decode("utf-8-sig")
    if search and text.strip().rstrip("。！!") in ("暂不支持搜索", "不支持搜索", "搜索已关闭"):
        raise SearchUnsupported()
    if xml:
        if re.search(r"<!DOCTYPE|<!ENTITY", text, re.I):
            raise ValueError("Unsupported XML declaration")
        root = ElementTree.fromstring(text)
        node = root.find("list")
        if root.tag != "rss" or (node is None and root.find("class") is None):
            raise ValueError("Missing XML catalogue")
        classes = [(x.get("id"), x.text, x.get("pid", x.get("type_pid")))
                   for x in root.findall("class/ty")]
        rows = [(x.findtext("id"), x.findtext("name"), x.findtext("type"),
                 [(dd.get("flag"), dd.text) for dd in x.findall("dl/dd")])
                for x in root.findall("list/video")]
        page = dict(node.attrib) if node is not None else {}
        page.update(limit=page.get("pagesize"), total=page.get("recordcount"))
    else:
        page = json.loads(text)
        if not isinstance(page, dict) or not any(isinstance(page.get(k), list) for k in ("class", "list")):
            raise ValueError("Missing JSON catalogue")
        classes = [(x.get("type_id"), x.get("type_name"), x.get("type_pid", x.get("pid")))
                   for x in (page.get("class") or []) if isinstance(x, dict)]
        rows = []
        for item in page.get("list") or []:
            if not isinstance(item, dict):
                continue
            groups = list(zip(_text(item.get("vod_play_from")).split("$$$"),
                              _text(item.get("vod_play_url")).split("$$$")))
            rows.append((item.get("vod_id"), item.get("vod_name"), item.get("type_name"), groups))
    categories = []
    for tid, name, parent in classes:
        if _number(tid) and _text(name) and not _SKIP.search(name):
            category = {"type_id": str(tid), "type_name": name.strip()}
            if _number(parent):
                category["type_pid"] = str(parent)
            categories.append(category)
    videos = [(_number(i), _text(n), _text(t), g) for i, n, t, g in rows
              if _number(i) and _text(n) and not _SKIP.search(_text(n) + " " + _text(t))]
    metadata = {k: int(page[k]) for k in ("page", "pagecount", "limit", "total") if _number(page.get(k))}
    return categories, videos, metadata


class Spider:
    def __init__(self):
        self._serial = 0
        self.destroy()

    def getName(self):
        return "X3 公开 CMS"

    def getDependence(self):
        return []

    def init(self, extend=""):
        self.destroy()
        if not isinstance(extend, str) or len(extend) > 2048 or not extend.startswith("https://"):
            raise ValueError("Expected an approved HTTPS catalogue")
        binding = _ENDPOINTS.get(_sha(extend))
        if binding is None:
            raise ValueError("Unapproved catalogue endpoint")
        self._api = extend
        self._xml = binding[0] == "xml"
        self._pin = binding[1]
        self._action = "videolist" if self._xml else "detail"

    def _read(self, **params):
        if not self._api:
            raise RuntimeError("Spider is not initialized")
        url = self._api
        if params:
            url = urlsplit(url)._replace(query=urlencode(params)).geturl()
        return _parse(_fetch(url), self._xml, "wd" in params)

    def _listing(self, rows, page):
        items = []
        for vid, name, category, _ in rows:
            self._known.setdefault(vid, set()).add(name)
            items.append({"vod_id": vid, "vod_name": name, "type_name": category})
        return dict(page, list=items)

    def homeContent(self, filter):
        if self._home is None:
            self._home = self._read()
        classes, rows, page = self._home
        result = self._listing(rows, page)
        result["class"] = [dict(item) for item in classes]
        return result

    def homeVideoContent(self):
        result = self.homeContent(False)
        del result["class"]
        return result

    def categoryContent(self, tid, pg, filter, extend):
        if not self._home or not any(c["type_id"] == _number(tid) for c in self._home[0]):
            raise ValueError("Unknown catalogue category")
        if not _number(pg) or not 1 <= int(pg) <= 999999 or extend not in (None, "", {}):
            raise ValueError("Unsupported page or filters")
        _, rows, page = self._read(ac=self._action, t=str(tid), pg=int(pg))
        return self._listing(rows, page)

    def searchContent(self, key, quick, pg="1"):
        if not isinstance(key, str) or not re.fullmatch(r"[\w -]{1,64}", key) or not key.strip() or _SKIP.search(key):
            raise ValueError("Unsupported search term")
        if not _number(pg) or not 1 <= int(pg) <= 999999:
            raise ValueError("Invalid page")
        params = {"wd": key}
        if not self._xml:
            params["ac"] = self._action
        if int(pg) > 1:
            params["pg"] = int(pg)
        _, rows, page = self._read(**params)
        term = normalize("NFKC", key.strip()).casefold()
        hits = [row for row in rows if term in normalize("NFKC", row[1]).casefold()]
        return dict(self._listing(hits, page), count=len(rows), matched=len(hits))

    def _detail(self, row):
        item = self._listing([row], {})["list"][0]
        lines, flags = [], []
        for i, (flag, group) in enumerate(row[3], 1):
            if (not self._xml and not _text(flag)) or _SKIP.search(_text(flag)):
                continue
            group_id = "line_%d" % i
            episodes = []
            for part in _text(group).split("#"):
                label, sep, value = part.partition("$")
                url = (value if sep else label).strip()
                if (sep and _SKIP.search(label)) or not _media(url, self._pin):
                    continue
                self._serial += 1
                ref = "episode_%d" % self._serial
                self._urls[ref] = (group_id, url)
                episodes.append("%d$%s" % (len(episodes) + 1, ref))
            if episodes:
                lines.append("#".join(episodes))
                flags.append(group_id)
        item.update(vod_play_from="$$$".join(flags), vod_play_url="$$$".join(lines))
        return item

    def detailContent(self, ids):
        if not isinstance(ids, (list, tuple)) or len(ids) > 16:
            raise ValueError("Expected a short list of catalogue IDs")
        result = []
        for vid in dict.fromkeys(_number(value) for value in ids):
            if vid not in self._known:
                continue
            _, rows, _ = self._read(ac=self._action, ids=vid)
            if len(rows) == 1 and rows[0][0] == vid and rows[0][1] in self._known[vid]:
                result.append(self._detail(rows[0]))
        return {"list": result}

    def playerContent(self, flag, id, vipFlags):
        pair = self._urls.get(id) if isinstance(id, str) else None
        if pair is None or pair[0] != flag or not _media(pair[1], self._pin):
            raise ValueError("Unknown or unapproved episode")
        return {"parse": 0, "jx": 0, "url": pair[1]}

    def localProxy(self, param):
        return None

    def destroy(self):
        self._api = None
        self._home = None
        self._pin = ""
        self._xml = False
        self._known = {}
        self._urls = {}
