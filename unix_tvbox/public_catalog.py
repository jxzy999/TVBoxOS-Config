"""Linux-only public catalog adapters for three observed Spider contracts.

No Android code or configuration code is executed.  These drafts cannot be
promoted by this module.  They describe a single host and enumerated operations.
"""

import json
import re
from urllib.parse import quote, urljoin, urlsplit

from lxml import html

from audit_tools.stage import sha
from discovery.drive import drive_class
from discovery.public_urls import public_label

from . import runtime, universal
from .http import Failure, allowed

_ENTRIES = {
    "939055e1a5b6660a2638c863851dda52947b7bd371e0d12a97e0b0e1e381513a": "FirstAid",
    "b5bda9567df1d96143fd69692a59fa502061ae011061be8cad3bd933dd083297": "FirstAid",
    "ba75fd707ce75a4c8939aeb5b98c41f08cfa4c1c1d11d5f175c1830dd35dc0de": "AnimeTsukimi",
    "82729edcd35e5dfac84d0e2eb9e6c21fdbbee5a8c7716fd8d6f6e43edf59b0cc": "AnimeGiri",
}
_HOSTS = {
    "FirstAid": "b918c0d44a716430f3c1d7b1a3589713336a119ae9ff76a781d051ce8b7930fa",
    "AnimeTsukimi": "10354a944bc4be6ca46c20be2756964d1d15b066237ff901d8f719b682977723",
    "AnimeGiri": "73d79fd99c7f42a6003882923a04020fb1a57386b1ac26089fe271f6faf2ad7a",
}
_LABELS = (
    "急救技能 家庭生活 急危重症 常见损伤 动物致伤 海洋急救 中毒急救 意外事故".split(),
    "奇幻 科幻 日常 恋爱 悬疑 治愈 音乐 战斗 搞笑 运动 冒险".split(),
    "日番 美番 真人番剧 剧场版 BD副音轨 演唱会及其他".split(),
)
_GROUPS = {
    "FirstAid": tuple((f"jijiu|{i}", k) for i, k in enumerate(_LABELS[0])),
    "AnimeTsukimi": tuple((k, k) for k in _LABELS[1]),
    "AnimeGiri": tuple(zip("2 3 20 21 24 26".split(), _LABELS[2], strict=True)),
}
_OPS = {
    "FirstAid": {
        "category": "/jijiu",
        "blocks": "jj-title-li",
        "items": "list-br3",
        "detail": "href",
        "media": "#video source, #video",
    },
    "AnimeTsukimi": {
        "recent": "/api/catalog?limit=18&page=1&sort=heat",
        "category": "/api/catalog?genre={group}&limit=18&page={page}&sort=heat",
        "search": "/api/catalog?limit=18&page=1&q={q}&sort=match",
        "detail": "/api/catalog/{id}",
        "resolve": "/api/playback/{id}?episode={episode}&source_provider=auto",
        "items": "items",
        "episodes": "episodes",
        "media": "lines",
    },
    "AnimeGiri": {
        "recent": "/api.php/App2/likeList",
        "category": "/api.php/Vod/get_list?type_id={group}&offset={offset}&limit=20",
        "search": "/api.php/Vod/get_list?offset=0&limit=24&vod_name={q}",
        "detail": "/api.php/Vod/get_detail?vod_id={id}",
        "items": "info.rows",
        "episodes": "info.vod_play_url",
    },
}


def create(key, origin):
    if (
        key not in _HOSTS
        or not isinstance(origin, str)
        or not re.fullmatch(r"https://[a-z0-9.-]+", origin)
        or sha(origin[8:].encode()) != _HOSTS[key]
        or not allowed(origin)
    ):
        raise ValueError("Unexpected origin")
    return dict(
        version=1,
        family="public.catalog",
        profile=key,
        origin=origin,
        operations=dict(_OPS[key]),
        groups=[dict(type_id=k, type_name=v) for k, v in _GROUPS[key]],
        searchable="search" in _OPS[key],
    )


def compile_rule(source, record):
    key = _ENTRIES.get(source.digest)
    if (
        not key
        or source.kind != "sites"
        or source.item.get("type") != 3
        or source.item.get("api") != "csp_" + key
        or drive_class(source.item)
        or record.get("hash") != source.digest
        or record.get("id") != source.id
        or not (source.dep or {}).get("digest")
        or record.get("dep") != source.dep["digest"]
    ):
        return None
    home = record.get("jvm", {}).get("home", {})
    if home.get("status") != "CATEGORIES_ONLY" or home.get("groups") != len(_GROUPS[key]):
        return None
    hosts = {
        e["host"]
        for e in runtime.attempts(record.get("attempts"))
        if e["stage"] == "category" and e["via"] == "https"
    }
    if len(hosts) != 1:
        return None
    try:
        return create(key, "https://" + hosts.pop())
    except ValueError:
        return None


def draft(rule, name):
    if not public_label(name) or not name.strip() or drive_class({"name": name}) or type(rule) is not dict:
        raise ValueError("Invalid source")
    canonical = create(rule.get("profile"), rule.get("origin"))
    if universal.fingerprint(rule) != universal.fingerprint(canonical):
        raise ValueError("Changed catalog")
    return dict(
        key="py_catalog_" + universal.fingerprint(rule)[:16],
        name=name,
        type=3,
        api="./public_catalog.py",
        ext=json.dumps(rule, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
        searchable=int(rule["searchable"]),
        quickSearch=0,
        filterable=0,
    )


def spider(item, client):
    raw = item.get("ext")
    if type(raw) is not str or len(raw) > 4096:
        raise ValueError("Missing rule")
    rule = json.loads(raw)
    if item != draft(rule, item.get("name", "")):
        raise ValueError("Changed item")
    return Spider(rule, client.scoped({rule["origin"]}, web=True))


def _clean(t):
    return (
        type(t) is str
        and 0 < len(t.strip()) <= 100
        and not re.search(r"[<>#$|\\\x00-\x1f]|://", t)
        and not drive_class({"name": t})
    )


def _id(v):
    return str(v) if type(v) in (int, str) and re.fullmatch("[a-zA-Z0-9_-]{1,64}", str(v)) else ""


def _media(url):
    if (
        not isinstance(url, str)
        or not re.fullmatch(r"https://[a-z0-9.-]+/[a-zA-Z0-9_./%-]+[.](mp4|m3u8)", url)
        or len(url) > 600
        or ".." in url
        or not allowed(url)
    ):
        return ""
    return url


def _nodes(tree, name):
    return tree.xpath('.//*[contains(concat(" ",normalize-space(@class)," "),$n)]', n=" " + name + " ")


class Spider:
    def __init__(self, rule, fetch):
        self.rule = rule
        self.base = rule["origin"]
        self.key = rule["profile"]
        self.fetch = fetch
        self.ops = rule["operations"]
        self.destroy()

    def destroy(self):
        self.rows = {}
        self.episodes = {}

    def _get(self, path):
        uri = self.base + path
        if not path.startswith("/") or not allowed(uri):
            raise Failure("RESTRICTED")
        raw = self.fetch(uri)
        if not isinstance(raw, bytes) or not 0 < len(raw) <= 2097152:
            raise Failure("INVALID_RESPONSE")
        if self.key == "FirstAid":
            try:
                return html.fromstring(raw.decode("utf-8-sig"), parser=html.HTMLParser(no_network=True))
            except (ValueError, html.etree.ParserError) as err:
                raise Failure("INVALID_HTML") from err
        data = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(data, dict):
            raise Failure("INVALID_JSON")
        if self.key == "AnimeGiri":
            if str(data.get("code")) != "1":
                raise Failure("UNAVAILABLE")
            return data.get("info")
        return data

    def homeContent(self, filter):
        return {"class": [dict(t) for t in self.rule["groups"]], "list": []}

    def homeVideoContent(self):
        return self._list("recent") if "recent" in self.ops else {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        if (
            tid not in dict(_GROUPS[self.key])
            or not re.fullmatch("[1-9][0-9]?", str(pg))
            or extend not in (None, {}, "")
        ):
            raise ValueError("Unknown category")
        if self.key == "FirstAid" and str(pg) != "1":
            return {"list": []}
        return self._list(
            "category",
            group=quote(tid, safe=""),
            page=int(pg),
            offset=20 * (int(pg) - 1),
            idx=list(dict(_GROUPS[self.key])).index(tid),
        )

    def searchContent(self, key, quick=False):
        if not self.rule["searchable"]:
            raise Failure("SEARCH_DISABLED")
        if not _clean(key) or not re.fullmatch(r"[一-鿿a-zA-Z0-9 ]{1,30}", key):
            raise ValueError("Invalid keyword")
        return self._list("search", q=quote(key, safe=""))

    def _list(self, which, **kw):
        self.destroy()
        d = self._get(self.ops[which].format(**kw))
        if self.key == "FirstAid":
            blocks = _nodes(d, self.ops["blocks"])
            if len(blocks) <= kw["idx"]:
                raise Failure("BLOCK_MISSING")
            for li in _nodes(blocks[kw["idx"]], self.ops["items"])[:100]:
                for a in li.xpath(".//a[@href]")[:16]:
                    href = a.get("href")
                    url = urljoin(self.base, href)
                    name = " ".join(a.text_content().split())
                    if (
                        not _clean(name)
                        or not url.startswith(self.base + "/")
                        or not re.fullmatch(r"/[a-zA-Z0-9_./-]{1,240}", url[len(self.base) :])
                        or not allowed(url)
                    ):
                        continue
                    self.rows[sha(url.encode())] = (name, urlsplit(url).path)
        else:
            if self.key == "AnimeTsukimi":
                data = d.get("items")
                ident, name = "id", "title"
            else:
                data = d if which == "recent" else d.get("rows")
                ident, name = "vod_id", "vod_name"
            if type(data) is not list or len(data) > 200:
                raise Failure("INVALID_ROWS")
            for row in data:
                if isinstance(row, dict) and (i := _id(row.get(ident))) and _clean(row.get(name)):
                    self.rows[i] = (row[name], self.ops["detail"].format(id=i))
        return {"list": [dict(vod_name=v[0], vod_id=k) for k, v in self.rows.items()]}

    def detailContent(self, ids):
        self.episodes = {}
        if type(ids) is not list or len(ids) != 1 or ids[0] not in self.rows:
            raise ValueError("Unknown item")
        i = ids[0]
        name, path = self.rows[i]
        d = self._get(path)
        groups = []
        if self.key == "FirstAid":
            items = d.xpath('//*[@id="video"]/source/@src|//*[@id="video"]/@src')
            groups = [[urljoin(self.base, u) for u in items[:8]]]
        elif self.key == "AnimeTsukimi":
            n = d.get("episodes")
            if _id(d.get("id")) != i or type(n) is not int or not 1 <= n <= 500:
                raise Failure("DETAIL_MISMATCH")
            groups = [[(i, j) for j in range(1, n + 1)]]
        else:
            if not isinstance(d, dict) or _id(d.get("vod_id")) != i:
                raise Failure("DETAIL_MISMATCH")
            raw = d.get("vod_play_url")
            flags = d.get("vod_play_from")
            if not isinstance(raw, str) or not isinstance(flags, str) or len(raw) > 196608:
                raise Failure("NO_EPISODES")
            chunks = raw.split("$$$")
            if len(chunks) > 20 or len(chunks) != len(flags.split("$$$")):
                raise Failure("LINE_MISMATCH")
            for flag, entry in zip(flags.split("$$$"), chunks):
                if not _clean(flag):
                    continue
                groups.append([v.partition("$")[2] for v in entry.split("#")[:500] if "$" in v])
        lines = []
        for g, eps in enumerate(groups, 1):
            line = f"line{g}"
            entries = []
            for j, e in enumerate(eps, 1):
                if not isinstance(e, tuple) and not _media(e):
                    continue
                token = f"{g}-{j}"
                self.episodes[line, token] = e
                entries.append(f"{j}${token}")
            if entries:
                lines.append((line, "#".join(entries)))
        if not lines:
            raise Failure("NO_PUBLIC_EPISODE")
        return {
            "list": [
                dict(
                    vod_id=i,
                    vod_name=name,
                    vod_play_from="$$$".join(v[0] for v in lines),
                    vod_play_url="$$$".join(v[1] for v in lines),
                )
            ]
        }

    def playerContent(self, flag, id, vipFlags):
        v = self.episodes.get((flag, id))
        if not v:
            raise ValueError("Unknown episode")
        if type(v) is tuple:
            d = self._get(self.ops["resolve"].format(id=v[0], episode=v[1]))
            lines = d.get("lines")
            if type(lines) is not list or len(lines) > 40:
                raise Failure("INVALID_LINES")
            v = next(
                (
                    _media(line.get("url"))
                    for line in lines
                    if isinstance(line, dict) and _media(line.get("url"))
                ),
                "",
            )
        if not _media(v):
            raise Failure("NO_PUBLIC_EPISODE")
        return {"parse": 0, "url": v}
