"""Read-only translations of the reviewed X3 JavaScript snapshot, page 1 only.

Node parses declarations via the pinned menu.cjs AST audit. It never evaluates
input. The Python records below are hand translations of the corresponding
public GET selectors, not a generic JS interpreter. Only the caller can do I/O.
Callbacks must enforce DNS, redirects, response limits and deadlines themselves.
"""

import json
import os
import re
import subprocess
from hashlib import sha256
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

from discovery.drive import drive_class
from discovery.public_urls import public_label, public_url

from .cms import _allowed, _error, _link

_MENU = Path(__file__).resolve().parents[1] / "audit_tools/scriptcheck/menu.cjs"
_STAGES = ("home", "category", "search", "detail", "resolve")
# Bind both the upstream API/ext and the executable/rule bytes (via menu.cjs).
# A new URL at the same index must not inherit an old entry's results.
_SITES = {
    "L05-S005": ("signed", "77eedb978081af9dd0fd694612c321cce3ea670491742100f8cf1795b68ebb71"),
    "L05-S016": ("iqiyi", "25aad0e1eaf1b6f97b181d676fefe694745b505e0ca5cb617ff39540cbe3abb6"),
    "L05-S017": ("youku", "a218bced650cc5baddb553868d2199ab41354f737a8300c7f09e47f79e935732"),
    "L05-S018": ("qq", "30e3332e1931d310f306973784801269095626f31cd34cfe6dabee4036c7d1df"),
    "L05-S019": ("mgtv", "3b881875234fddb899f5a6f509036ba1c3686ab18646de06485dabd79855fc95"),
    "L07-S033": ("huya", "ef916d6ef43d5e51252cedb18039108c3471bfc2ae08976b9bd18e5fda10fa47"),
    "L07-S034": ("douyu", "8d42d63cad4aebff6866e79f8e9ee9c17708ddf43091f7ca9f14ee1d6b97b31c"),
    "L07-S043": ("txb", "37a747c2a58eee45fed0dd38b15e1fdcad2d6e510fcf3b0b6e512ad924e451be"),
    "L13-S100": ("qq_post", "faa09ce074891184015f908602d858a10a66c3296efbd32d7e65cdad52da5f60"),
    "L13-S101": ("youku", "9a0408cf8f1799b7941cfdf90f964d29f3a9a431366b03219bcd41fb878fbc6d"),
    "L13-S102": ("iqiyi", "ef2986bedc34a6bfd077af86aeb5f55300f16b70b9dcf805f366823b2f0efe1a"),
    "L13-S103": ("mgtv", "da9d9a238469b3fd9620bcafbe43a0fe6c6f6921fda58dac17b20c09d1154a2b"),
    "L13-S108": ("btime", "c2d4c3012106ddb18722659759bb550525c58a94b2a0a0151202d29fd09c0a1b"),
    "L14-S092": ("missing", "baab5aaf033fabdef4a4eb248ddce9f13089c1bb7ca0b434b3ba6a28ba8c3293"),
}
# All substitutions are public IDs or the explicitly supplied search term.
# A status in place of a template means no transport call is allowed.
_GET = {
    "iqiyi": {
        "category": "https://pcw-api.iqiyi.com/search/recommend/list?channel_id=1&data_type=1&page_id=1&ret_num=48",
        "search": "PRIVATE_QUERY_FIELD",  # key= is blocked by public_url
        "detail": "AUTH_QUERY_FIELD",  # authcookie and subscribe
    },
    "youku": {
        "category": "https://www.youku.com/category/data?optionRefresh=1&pageNo=1&params="
        + quote('{"type":"电视剧"}'),
        "search": "https://search.youku.com/api/search?pg=1&keyword={}",
        "detail": "https://search.youku.com/api/search?appScene=show_episode&showIds={}",
    },
    "qq": {
        "home": "https://v.qq.com/x/bu/pagesheet/list?_all=1&append=1&channel=cartoon&listpage=1&offset=0&pagesize=21&iarea=-1&sort=18",
        "category": "https://v.qq.com/x/bu/pagesheet/list?_all=1&append=1&channel=choice&listpage=1&offset=0&pagesize=21&iarea=-1",
        "search": "POST_REQUIRED",
        "detail": "https://node.video.qq.com/x/api/float_vinfo2?cid={}",
    },
    "mgtv": {
        "category": "https://pianku.api.mgtv.com/rider/list/pcweb/v3?platform=pcweb&channelId=2&pn=1&pc=80&hudong=1&_support=10000000&kind=a1&area=a1",
        "search": "https://mobileso.bz.mgtv.com/msite/search/v2?q={}&pn=1&pc=10",
        "detail": "https://pcweb.api.mgtv.com/episode/list?page=1&size=50&video_id={}",
    },
    "huya": {
        "home": "https://www.huya.com/cache.php?m=LiveList&do=getLiveListByPage&gameId=2168&tagAll=0&page=1",
        "category": "https://www.huya.com/cache.php?m=LiveList&do=getLiveListByPage&gameId=2135&tagAll=0&page=1",
        "search": "PRIVATE_QUERY_FIELD",  # uid
    },
    "douyu": {
        "home": "https://m.douyu.com/api/home/mix",
        "category": "https://m.douyu.com/api/room/list?page=1&type=yqk",
        "search": "POST_REQUIRED",
    },
    "txb": {  # Use the second declared category (stories), skip nursery songs.
        "home": "https://www.tuxiaobei.com/",
        "category": "https://www.tuxiaobei.com/list/mip-data?typeId=3&page=1&callback=",
        "search": "DISABLED",
        "resolve": "https://www.tuxiaobei.com/play/{}",
    },
    "btime": {
        "category": "https://pc.api.btime.com/btimeweb/infoFlow?list_id=btv_983ba33ce3932fcdf206f0d5bf7cfce1_s0_2025&refresh=1&count=20&expands=pageinfo&_=1747972444421",
        "search": "DISABLED",
        "resolve": "https://app.api.btime.com/video/play?id={}",
    },
    "qq_post": {"category": "POST_REQUIRED", "search": "POST_REQUIRED"},
    "signed": {"category": "SIGNED_REQUEST_REQUIRED", "search": "SIGNED_REQUEST_REQUIRED"},
    "missing": {},
}
HOSTS_BY_SID = {
    sid: frozenset(urlsplit(v).hostname for v in _GET[kind].values() if v.startswith("https://"))
    for sid, (kind, _) in _SITES.items()
}
PUBLIC_HOSTS = frozenset().union(*HOSTS_BY_SID.values())


# The fallback uses only the audited counts behind the Python translations.
# It makes no claim about the current script at the original URL.
PINNED = Path(__file__).with_name("menus.json")


def hosts_for(sid):
    return HOSTS_BY_SID.get(sid, frozenset())


def _menu(cache, sid):
    if cache == PINNED:
        return json.loads(PINNED.read_bytes())[sid]
    if (cache / "static.json").stat().st_size > 1024 * 1024:
        raise ValueError
    result = subprocess.run(
        ["node", "--expose-internals", "--max-old-space-size=96", str(_MENU), str(cache.resolve())],
        check=True,
        timeout=8,
        env={"PATH": os.environ.get("PATH", os.defpath)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        cwd=_MENU.parent,
    )
    return next(row for row in map(json.loads, result.stdout.splitlines()) if row["id"] == sid)


def _id(value):
    if type(value) is int:
        value = str(value)
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,96}={0,2}", value) else ""


def _list(value):
    if not isinstance(value, list):
        raise TypeError
    return value[:256]


def _eligible(row):
    return isinstance(row, dict) and not any(
        row.get(k) not in (None, False, "", "0", 0)
        for k in ("isVip", "vip", "payMark", "isPay", "needLogin", "needPay")
    )


def _label(value):
    return (
        isinstance(value, str)
        and value.strip()
        and _allowed(value)
        and not re.search(r"儿歌|童谣|歌谣|演唱会|授权|登录|歌舞|歌曲|付费|会员|VIP", value, re.IGNORECASE)
    )


def _html(text):
    from lxml import html

    # Strings only, with no external loading, script evaluation or follow-up requests.
    return html.fromstring(text, parser=html.HTMLParser(no_network=True, huge_tree=False))


def _cards(kind, text):
    tree = _html(text)
    if kind == "qq":
        for card in tree.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," list_item ")]')[:256]:
            label = card.xpath("string((.//img)[1]/@alt)")
            if _label(label):
                yield card.xpath("string((.//a)[1]/@data-float)"), label
    else:
        cards = tree.xpath(
            '//*[contains(concat(" ",normalize-space(@class)," ")," pic-list ")'
            ' and contains(concat(" ",normalize-space(@class)," ")," list-box ")]'
            '//*[contains(concat(" ",normalize-space(@class)," ")," items ")]'
        )
        for card in cards[:256]:
            label = card.xpath(
                'string((.//*[contains(concat(" ",normalize-space(@class)," ")," text ")])[1])'
            )
            href = card.xpath("string((.//a)[1]/@href)")
            match = re.fullmatch(r"(?:https://www[.]tuxiaobei[.]com)?/play/([0-9]+)/?", href)
            if match and _label(label):
                yield match[1], label


def _listing(kind, stage, text):
    if kind == "qq" or (kind == "txb" and stage == "home"):
        yield from _cards(kind, text)
        return
    obj = json.loads(text)
    search = stage == "search"
    if kind == "youku":
        if search:
            for item in _list(obj["pageComponentList"]):
                row = item.get("commonData")
                if _eligible(row) and _label(row.get("titleDTO", {}).get("displayName")):
                    yield row.get("showId"), row["titleDTO"]["displayName"]
        else:
            for row in _list(obj["data"]["filterData"]["listData"]):
                if _eligible(row) and _label(row.get("title")):
                    match = re.search(r"/id_([a-zA-Z0-9_=-]+)[.]html", row.get("videoLink", ""))
                    if match:
                        yield match[1], row["title"]
    elif kind == "mgtv" and search:
        for item in _list(obj["data"]["contents"]):
            if item.get("type") == "media" and item.get("data"):
                row = item["data"][0]
                if _eligible(row) and row.get("source") == "imgo" and _label(row.get("title")):
                    match = re.search(r"/(\d+)[.]html", row.get("url", ""))
                    if match:
                        yield match[1], row["title"]
    elif kind == "btime":
        for row in _list(obj["data"]["list"]):
            if _eligible(row) and _eligible(row["data"]) and _label(row["data"].get("title")):
                yield row.get("gid"), row["data"]["title"]
    else:
        collection, key, label = {
            "iqiyi": ("list", "albumId", "name"),
            "mgtv": ("hitDocs", "playPartId", "title"),
            "huya": ("datas", "profileRoom", "introduction"),
            "douyu": ("list", "rid", "roomName"),
            "txb": ("items", "video_id", "name"),
        }[kind]
        sections = _list(obj["data"]) if kind == "douyu" and stage == "home" else [obj["data"]]
        for section in sections:
            for row in _list(section[collection]):
                if _eligible(row) and _label(row.get(label)):
                    yield row.get(key), row[label]


def _episodes(kind, text, ident):
    obj = json.loads(text)
    if kind == "qq":
        if _eligible(obj["c"]) and _label(obj["c"].get("title")):
            for vid in _list(obj["c"]["video_ids"]):
                if _id(vid):
                    yield f"https://v.qq.com/x/cover/{ident}/{vid}.html"
    elif kind == "youku":
        if "优酷" in obj.get("sourceName", ""):
            for row in _list(obj["serisesList"]):
                if _eligible(row) and _id(row.get("videoId")):
                    yield f"https://v.youku.com/v_show/id_{row['videoId']}.html"
    elif kind == "mgtv":
        for row in _list(obj["data"].get("list") or obj["data"].get("series", [])):
            if _eligible(row) and isinstance(row.get("url"), str):
                page = urljoin("https://www.mgtv.com/", row["url"])
                if re.fullmatch(r"https://www[.]mgtv[.]com/[a-zA-Z0-9_/-]+[.]html", page):
                    yield page


def _stream(kind, text):
    if kind == "txb":
        link = str(_html(text).xpath('string((//*[@id="videoWrap"])[1]/@video-src)'))
        if link.startswith("//"):
            link = "https:" + link
    else:
        streams = _list(json.loads(text)["data"]["video_stream"])
        link = streams[0].get("stream_url") if streams and _eligible(streams[0]) else ""
    if (
        not _link(link)
        or "?" in link
        or re.search(
            r"(?i)(?:^|[./_-])(?:music|audio|song|key|login|token|auth|private|session|signature|drm|license)(?:[./_=-]|$)",
            unquote(link),
        )
    ):
        return []
    return [link] if urlsplit(link).path.lower().endswith((".m3u8", ".mp4", ".mpd", ".flv", ".webm")) else []


def _stage(status, count=0, **fields):
    return dict(status=status, count=count, **fields)


def _reviewed_group(kind):
    # The AST counter is not a source of names. Expose only the exact public
    # selector this translation can query. Never invent titles for opaque IDs.
    pattern = _GET[kind].get("category", "")
    query = parse_qs(urlsplit(pattern).query)
    if kind == "youku":
        name = json.loads(query["params"][0])["type"]
        return name, name
    for field in ("channel_id", "channel", "channelId", "gameId", "type", "typeId", "list_id"):
        if field in query:
            value = query[field][0]
            return value, field + "=" + value
    return None


def _verify(sid, site, cache):
    if sid not in _SITES or not isinstance(site, dict) or site.get("type") != 3:
        return "UNSUPPORTED", 0
    if drive_class(site) or not _allowed(str(site.get("name", ""))):
        return "EXCLUDED", 0
    if any(site.get(k) for k in ("header", "headers", "cookie", "token", "authorization", "password")):
        return "AUTH_EXCLUDED", 0
    kind, expected = _SITES[sid]
    identity = json.dumps([site.get("api"), site.get("ext")], ensure_ascii=False).encode()
    if sha256(identity).hexdigest() != expected:
        return "SITE_CHANGED", 0
    try:
        menu = _menu(Path(cache), sid)
    except (OSError, ValueError, StopIteration, subprocess.SubprocessError):
        return "AST_SNAPSHOT_UNAVAILABLE", 0
    if not menu["groups"]:
        return menu["status"], 0
    return kind, menu["groups"]


class JsRule:
    """On-demand Python translation of the pinned read-only JS selectors."""

    def __init__(self, sid, site, cache, fetch):
        self.sid, self.site, self.fetch = sid, site, fetch
        self.kind, self.groups = _verify(sid, site, cache)
        self.stopped = False
        self.stages = {}
        self.episode_names = {}
        self.group = None
        if not self.groups:
            self.stages = {stage: _stage(self.kind) for stage in _STAGES}
            self.stopped = True
            return
        self.group = _reviewed_group(self.kind)

    def _run(self, stage, parse, value=""):
        template = _GET[self.kind][stage]
        if self.stopped or not template.startswith("https://"):
            self.stages[stage] = _stage("SKIPPED" if self.stopped else template)
            return []
        start = monotonic()
        values = []
        try:
            url = template.format(quote(value, safe=""))
            if (
                urlsplit(url).hostname not in hosts_for(self.sid)
                or not public_url(url)
                or drive_class({"url": url})
            ):
                raise ValueError
            data = self.fetch(url)
            if not isinstance(data, bytes) or len(data) > 2 * 1024 * 1024:
                raise ValueError
            values = list(dict.fromkeys(parse(data.decode("utf-8-sig"))))[:256]
            status = "OK" if values else "EMPTY"
        except (KeyError, IndexError, AttributeError):
            status = "INVALID_DATA"
        except Exception as exc:  # noqa: BLE001 - arbitrary transport errors must stay private
            status = _error(exc)
            self.stopped = status in {
                "HTTP_401",
                "HTTP_403",
                "HTTP_429",
                "HTTP_451",
                "CHALLENGE",
                "AUTH_REQUIRED",
                "BLOCKED",
                "REDIRECT",
            }
        self.stages[stage] = _stage(status, len(values), ms=int(1000 * (monotonic() - start)))
        return values

    def listing(self, stage, keyword=""):
        if not self.groups:
            return {}
        if stage == "home" and "home" not in _GET[self.kind]:
            self.stages[stage] = _stage("CATEGORIES_ONLY", classes=self.groups)
            if not self.group:
                # Signed or POST-only, no selectable public category.
                self.stages["category"] = _stage(_GET[self.kind]["category"])
            return {}
        if stage == "search" and (self.site.get("searchable", 1) in (False, 0, "0") or not keyword):
            self.stages[stage] = _stage("DISABLED")
            return {}
        if stage == "search" and (
            not public_label(keyword) or not re.fullmatch(r"[\w -]{1,64}", keyword) or not _label(keyword)
        ):
            self.stages[stage] = _stage("SKIPPED")
            return {}

        def parse(text):
            found = {}
            for raw, title in _listing(self.kind, stage, text):
                ident = _id(raw)
                if ident:
                    found.setdefault(ident, title)
            return found.items()

        rows = self._run(stage, parse, keyword if stage == "search" else "")
        if stage == "home":
            self.stages[stage]["classes"] = self.groups
        return dict(rows)

    def detail(self, ident, title):
        kind = self.kind
        if "detail" in _GET[kind]:
            pages = self._run(
                "detail", lambda text: (v for v in _episodes(kind, text, ident) if _link(v)), ident
            )
            if pages:
                self.stages["detail"].update(count=1, episodes=len(pages))
        else:
            # This is a local episode reference, not an observed detail response.
            self.stages["detail"] = _stage("LOCAL_DETAIL", 1, episodes=1)
            if "resolve" in _GET[kind]:
                return [ident]
            pages = [f"https://m.{kind}.com/{ident}"] if ident.isdigit() else []
        pages = pages[:8]
        self.stages["resolve"] = _stage("NEEDS_PARSE" if pages else "NO_EPISODE", len(pages), direct=0)
        return pages

    def player(self, value):
        if "resolve" in _GET[self.kind]:
            links = self._run("resolve", lambda text: _stream(self.kind, text), value)
            self.stages["resolve"]["direct"] = len(links)
            return (links[0] if links else ""), bool(links)
        return value, False


def probe(sid: str, site: dict, fetch, keyword: str, cache: Path) -> tuple[dict, list[str]]:
    """Use the Python Spider. Return redacted stages and private candidates."""
    from .rule_spider import probe_js

    return probe_js(sid, site, fetch, keyword, cache)
