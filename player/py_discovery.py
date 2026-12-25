"""Optional, standalone X3 Python 3.8 Spider for a static discovery catalog."""

import json
import re
import ssl
from contextlib import closing
from http.client import HTTPSConnection
from urllib.parse import urlsplit


MAX_BYTES = 4 * 1024 * 1024
PAGE_SIZE = 20
HOST = "raw.githubusercontent.com"


def _catalog(url):
    if not isinstance(url, str) or len(url) > 2048 or not url.startswith("https://" + HOST + "/"):
        raise ValueError("Expected a GitHub raw HTTPS catalog")
    path = url[len("https://" + HOST):]
    if not re.fullmatch(r"(/[A-Za-z0-9._-]+){3,}/catalog[.]json", path) or "/../" in path or "/./" in path:
        raise ValueError("Expected /owner/repository/ref/.../catalog.json")

    # Chaquopy ships certifi with requests. Use a fixed host and read a bounded
    # body directly, without redirects or X3's alternate Java HTTP transport.
    try:
        import certifi
    except ImportError:
        context = ssl.create_default_context()
    else:
        context = ssl.create_default_context(cafile=certifi.where())
    with closing(HTTPSConnection(HOST, timeout=8, context=context)) as connection:
        connection.request("GET", path, headers={"Accept-Encoding": "identity"})
        with connection.getresponse() as response:
            if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("Invalid catalog response")
            size = response.getheader("Content-Length")
            if size is not None and not 0 <= int(size) <= MAX_BYTES:
                raise ValueError("Invalid catalog length")
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES or (size is not None and len(body) != int(size)):
                raise ValueError("Oversized or truncated catalog")
    data = json.loads(body.decode("utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("list"), list):
        raise ValueError("Missing catalog list")
    return data["list"]


def _web_url(url, media=False):
    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\s\x00-\x1f\x7f\\|#]", url):
        return False
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
                or not parts.netloc.isascii() or "%" in parts.netloc or parts.port == 0):
            return False
        return not media or ("$" not in url and parts.path.lower().endswith((".mp4", ".m3u8")))
    except ValueError:
        return False


def _page(rows, pg=1):
    try:
        page = min(max(int(pg), 1), 1000000)
    except (ValueError, TypeError):
        page = 1
    start = (page - 1) * PAGE_SIZE
    return {"page": page, "pagecount": (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE,
            "limit": PAGE_SIZE, "total": len(rows), "list": rows[start:start + PAGE_SIZE]}


class Spider:
    def __init__(self):
        self._items = {}
        self._urls = {}
        self._categories = {}

    def getName(self):
        return "发现片库"

    def getDependence(self):
        return []

    def init(self, extend=""):
        # X3 passes the site's ext string directly when getDependence is empty.
        items, urls, categories = {}, {}, {}
        for row in _catalog(extend):
            if not isinstance(row, dict):
                continue
            key, tid = row.get("vod_id"), str(row.get("type_id", ""))
            name, category = row.get("vod_name"), row.get("type_name")
            play = row.get("vod_play_url")
            if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key) or key in items
                    or not re.fullmatch(r"[0-9]{1,10}", tid) or not 0 < int(tid) <= 2147483647
                    or not isinstance(name, str) or not name.strip()
                    or not isinstance(category, str) or not category.strip()
                    or not isinstance(play, str) or not play.startswith("播放$")):
                continue
            url = play.split("$", 1)[1]
            if not _web_url(url, media=True):
                continue
            # Never expose an incoming URL as the episode ID. X3 otherwise
            # falls back to opening that URL if the player lookup fails.
            item = {"vod_id": key, "vod_name": name, "type_id": tid,
                    "type_name": categories.setdefault(tid, category),
                    "vod_play_from": "直连", "vod_play_url": "播放$" + key}
            for field in ("vod_content", "vod_remarks", "vod_pic"):
                value = row.get(field)
                if isinstance(value, str) and (field != "vod_pic" or _web_url(value)):
                    item[field] = value
            items[key], urls[key] = item, url
        self._items, self._urls, self._categories = items, urls, categories

    def homeContent(self, filter):
        result = self.homeVideoContent()
        result["class"] = [{"type_id": key, "type_name": name} for key, name in self._categories.items()]
        return result

    def homeVideoContent(self):
        return _page(list(self._items.values()))

    def categoryContent(self, tid, pg, filter, extend):
        return _page([item for item in self._items.values() if item["type_id"] == str(tid)], pg)

    def searchContent(self, key, quick, pg="1"):
        term = key.strip().casefold()
        return _page([item for item in self._items.values() if term and term in item["vod_name"].casefold()], pg)

    def detailContent(self, ids):
        return {"list": [self._items[key] for key in ids if isinstance(key, str) and key in self._items]}

    def playerContent(self, flag, id, vipFlags):
        if not isinstance(id, str) or id not in self._urls:
            raise ValueError("Unknown video ID")
        return {"parse": 0, "jx": 0, "url": self._urls[id]}

    def localProxy(self, param):
        return None

    def destroy(self):
        self._items.clear()
        self._urls.clear()
        self._categories.clear()
