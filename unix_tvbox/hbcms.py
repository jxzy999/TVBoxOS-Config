"""Unix Python Spider for XML, JSON, type 4 and the public csp_HBcms10CAT subset.

The signatures follow player/py_discovery.py. This is a catalogue adapter, not
the Android binary or a drop-in Android install. Inject a scoped, bounded fetch
callback or an offline fixture reader. No HTTP client, fallback transport,
player, authentication or script execution is provided here.
"""

import json
import re
from time import monotonic
from unicodedata import normalize
from urllib.parse import quote_plus, urlsplit

from discovery.public_urls import public_label

from . import cms, proxy
from .http import Failure, allowed

MAX_BYTES = 2 * 1024 * 1024


def _page(value):
    if not re.fullmatch(r"[1-9][0-9]{0,5}", str(value)):
        raise ValueError("Expected a positive page number")
    return int(value)


def _summary(row):
    vid, title, category, _ = row
    return {"vod_id": vid, "vod_name": title, "type_name": category}


class Spider:
    """Use one instance per site. Only previously listed IDs are accepted."""

    def __init__(self, fetch=None):
        self._fetch = fetch
        self._serial = 0
        self.destroy()

    def getName(self):
        return "公开 CMS"

    def getDependence(self):
        return []

    def init(self, extend=""):
        self.init_site({"type": 3, "api": "csp_HBcms10CAT", "ext": extend})

    def init_site(self, site):
        self.destroy()
        if not callable(self._fetch):
            raise ValueError("Pass an offline or origin-scoped fetch to Spider")
        if not cms.supports(site):
            raise ValueError("Expected a public standard CMS endpoint")
        self._api = site["ext"] if site["type"] == 3 else site["api"]
        self._kind = 1 if site["type"] == 3 else site["type"]
        self._action = "videolist" if self._kind == 0 else "detail"
        self._extend = self._kind == 4 and site.get("ext") in ("{}", {})
        self._searchable = site.get("searchable", 1) not in (0, "0", False)
        self._parse = bool(site.get("playUrl"))

    def _request(self, **params):
        if not self._api:
            raise RuntimeError("Initialize the Spider first")
        if self._extend:
            params["extend"] = "{}"
        url = cms._url(self._api, params)
        if not allowed(url):
            raise Failure("RESTRICTED")
        raw = self._fetch(url)
        if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
            raise ValueError("Invalid catalogue response")
        return raw

    def _read(self, **params):
        raw = self._request(**params)
        classes, rows = cms._parse(raw, self._kind, search="wd" in params)
        # cms._parse checks titles, IDs and play groups. Copy only numeric page
        # metadata from the original response, never headers or other settings.
        doc = {} if self._kind == 0 else json.loads(raw)
        page = {}
        for field in ("page", "pagecount", "limit", "total"):
            value = str(doc.get(field, ""))
            if re.fullmatch("[0-9]{1,10}", value):
                page[field] = int(value)
        return classes, rows, page

    def _listing(self, rows, page):
        for vid, title, _, _ in rows:
            self._known.setdefault(vid, set()).add(title)
        return {**page, "list": [_summary(row) for row in rows]}

    def homeContent(self, filter):
        if self._home is None:
            self._home = self._read(filter="true") if self._kind == 4 else self._read()
        classes, rows, page = self._home
        result = self._listing(rows, page)
        result["class"] = [
            {"type_id": tid, "type_name": title, **({"type_pid": parent} if parent else {})}
            for tid, title, parent in classes
        ]
        return result

    def homeVideoContent(self):
        result = self.homeContent(False)
        del result["class"]
        return result

    def categoryContent(self, tid, pg, filter, extend):
        if extend not in (None, "", {}):
            raise ValueError("Category filters are not supported")
        tid = cms._id(tid)
        if not self._home or not any(row[0] == tid for row in self._home[0]):
            raise ValueError("Choose a category returned by homeContent")
        params = dict(ac=self._action, t=tid, pg=_page(pg))
        if self._kind == 4:
            params.update(filter="true", ext="e30=")
        _, rows, page = self._read(**params)
        return self._listing(rows, page)

    def searchContent(self, key, quick, pg="1"):
        if not self._searchable:
            return {"list": [], "count": 0, "matched": 0}
        if not public_label(key) or len(key) > 64 or not cms._allowed(key):
            raise ValueError("Invalid search term")
        number = _page(pg)
        params = {"wd": key}
        if self._kind != 0:
            params.update(ac=self._action)
        if self._kind == 4:
            params.update(quick="true" if quick else "false", wd=quote_plus(key))
        if number > 1:
            params["pg"] = number
        _, rows, page = self._read(**params)
        term = normalize("NFKC", key.strip()).casefold()
        hits = [row for row in rows if term in normalize("NFKC", row[1]).casefold()]
        return {**self._listing(hits, page), "count": len(rows), "matched": len(hits)}

    def _detail(self, row):
        item = _summary(row)
        flags, lines = [], []
        for index, (flag, episodes) in enumerate(row[3], 1):
            flag = cms._text(flag)
            # Never expose third-party flags or episode values in the listing.
            # Retain the two fixed labels used by the original public adapter.
            group_id = flag if flag in ("web", "hls") else f"line_{index}"
            line = []
            for episode in cms._text(episodes).split("#"):
                # Check every episode, instead of sampling just the first per line.
                if self._kind != 4 and proxy._proxy(episode.split("$", 1)[-1]):
                    self._proxied += 1
                    continue
                _, picks = cms._episodes([(flag, episode)], self._kind)
                if not picks:
                    continue
                _, url = picks[0]
                if not (self._kind == 4 and cms._id(url)) and not allowed(url):
                    continue
                # Never let an arbitrary incoming URL become a playable ID.
                self._serial += 1
                ref = f"episode_{self._serial}"
                self._urls[ref] = (group_id, flag, url)
                line.append(f"{len(line) + 1}${ref}")
            if line:
                flags.append(group_id)
                lines.append("#".join(line))
        item.update(vod_play_from="$$$".join(flags), vod_play_url="$$$".join(lines))
        return item

    def detailContent(self, ids):
        if not isinstance(ids, (list, tuple)) or len(ids) > 16:
            raise ValueError("Expected a short list of catalogue IDs")
        result = []
        self._detail_count = 0
        for vid in dict.fromkeys(cms._id(value) for value in ids):
            if vid not in self._known:
                continue
            _, rows, _ = self._read(ac=self._action, ids=vid)
            self._detail_count += len(rows)
            if len(rows) == 1 and rows[0][0] == vid and rows[0][1] in self._known[vid]:
                result.append(self._detail(rows[0]))
        return {"list": result}

    def playerContent(self, flag, id, vipFlags):
        entry = self._urls.get(id) if isinstance(id, str) else None
        if entry is None or entry[0] != flag:
            raise ValueError("Unknown episode or line")
        _, source_flag, url = entry
        if self._kind == 4:
            if not cms._id(source_flag):
                raise Failure("UNSUPPORTED_FLAG")
            payload = self._request(play=url, flag=source_flag)
            self._proxied += proxy.inspect({}, player=payload)["proxied"]
            links, parse = cms._player(payload)
            result = {"parse": int(parse), "jx": 0, "url": links[0] if links else ""}
            if len(links) > 1:
                result["urls"] = links
            return result
        direct = urlsplit(url).path.lower().endswith(cms._DIRECT)
        return {"parse": int(self._parse or not direct), "jx": 0, "url": url}

    def localProxy(self, param):
        return None

    def destroy(self):
        self._proxied = 0
        self._api = None
        self._kind = None
        self._searchable = False
        self._detail_count = 0
        self._home = None
        self._known = {}
        self._urls = {}


def _resolve(spider, detail, stages):
    start = monotonic()
    pairs = []
    total = 0
    for flag, episodes in cms._groups(detail):
        if flag and episodes:
            total += 1 + episodes.count("#")
            pairs.append((flag, episodes.split("#", 1)[0].split("$", 1)[1]))
    stages["detail"]["episodes"] = total
    links = {}
    direct = set()
    limit = 1 if spider._kind == 4 else cms._MAX_LINKS
    for flag, ref in pairs[:limit]:
        try:
            result = spider.playerContent(flag, ref, [])
        except Exception as exc:
            status = cms._error(exc)
            stages["resolve"] = {"status": status}
            if status != "UNSUPPORTED_FLAG":
                stages["resolve"]["ms"] = cms._elapsed(start)
            return []
        for url in result.get("urls", [result["url"]]):
            if not url:
                continue
            links[url] = None
            if not result["parse"] and urlsplit(url).path.lower().endswith(cms._DIRECT):
                direct.add(url)
    status = "OK" if direct else ("NEEDS_PARSE" if links else "EMPTY")
    stages["resolve"] = dict(status=status, count=len(links), direct=len(direct), ms=cms._elapsed(start))
    return list(links)


def _probe(spider, site, keyword):
    stages = {}
    stopped = False

    def listing(name, method, *args):
        nonlocal stopped
        if stopped:
            stages[name] = {"status": "SKIPPED"}
            return {}
        start = monotonic()
        doc = {}
        count = 0
        try:
            doc = method(*args)
            count = doc.get("count", len(doc["list"]))
            if name == "detail":
                count = spider._detail_count
            status = "OK" if count or (name == "home" and doc.get("class")) else "EMPTY"
        except Exception as exc:
            status = cms._error(exc)
            stopped = status in {
                "HTTP_401",
                "HTTP_403",
                "HTTP_429",
                "HTTP_451",
                "CHALLENGE",
                "AUTH_REQUIRED",
                "BLOCKED",
                "REDIRECT",
            }
        stages[name] = dict(status=status, count=count, ms=cms._elapsed(start))
        return doc

    home = listing("home", spider.homeContent, True)
    classes = [(c["type_id"], c["type_name"], c.get("type_pid", "")) for c in home.get("class", [])]
    stages["home"]["classes"] = len(classes)
    category = {}
    if classes:
        names = {name: tid for tid, name, _ in classes}
        choices = site.get("categories")
        if not isinstance(choices, list):
            choices = []
        tid = next((names[cms._text(c)] for c in choices if cms._text(c) in names), classes[0][0])
        category = listing("category", spider.categoryContent, tid, "1", True, {})
        first = stages["category"]
        if first["status"] == "EMPTY" and (child := cms._leaf(classes, tid)):
            category = listing("category", spider.categoryContent, child, "1", True, {})
            current = stages["category"]
            current.update(
                attempts=2, initialStatus=first["status"], initialCount=first["count"], initialMs=first["ms"]
            )
            current["ms"] += first["ms"]
    else:
        stages["category"] = {"status": "NO_ID"}
    search = {}
    if not spider._searchable or not cms._text(keyword):
        stages["search"] = {"status": "DISABLED"}
    elif not public_label(keyword) or len(keyword) > 64 or not cms._allowed(keyword):
        stages["search"] = {"status": "SKIPPED"}
    else:
        search = listing("search", spider.searchContent, keyword, False)
        if "matched" in search:
            stages["search"]["matched"] = search["matched"]
            if search["count"] and not search["matched"]:
                stages["search"]["status"] = "NO_MATCH"

    rows = [
        (r["vod_id"], r["vod_name"], r["type_name"])
        for doc in (home, category, search)
        for r in doc.get("list", [])
    ]
    stages.update(detail={"status": "NO_ID"}, resolve={"status": "NO_ID"})
    if not rows:
        return stages, []
    selected = cms.choose(rows) or rows[0]
    detail = listing("detail", spider.detailContent, [selected[0]])
    if not stages["detail"].get("count"):
        return stages, []
    if not detail["list"] or detail["list"][0]["vod_name"] != selected[1]:
        stages["detail"]["status"] = "DETAIL_MISMATCH"
        return stages, []
    return stages, _resolve(spider, detail["list"][0], stages)


def probe(site: dict, fetch, keyword: str) -> tuple[dict, list[str]]:
    """Run the Python Spider contract and return CMS-compatible evidence and links."""
    if not cms.supports(site):
        return {key: {"status": "UNSUPPORTED"} for key in cms._STAGES}, []
    spider = Spider(fetch)
    try:
        spider.init_site(site)
        stages, links = _probe(spider, site, keyword)
        if spider._proxied:
            stages["resolve"]["proxy"] = spider._proxied
            if not links:
                stages["resolve"]["status"] = "PROXY_REQUIRED"
        return stages, links
    finally:
        spider.destroy()
