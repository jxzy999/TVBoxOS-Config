"""Turn explicit public CMS declarations into plain X3 sites, without foreign code."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from urllib.parse import parse_qsl, unquote, urlsplit

from discovery.drive import drive_class
from discovery.public_urls import public_entry

from .documents import label
from .fetch import digest
from .urls import DATA_HOSTS, canon

DRIVE = re.compile(
    r"夸克|阿里云盘|天翼盘|百度盘|UC盘|迅雷盘|quark|alipan|baidupan|ucdrive|aliyundrive|123pan|115盘|网盘|云盘|盘搜|搜盘",
    re.I,
)
PROXY = re.compile(
    r"(?i)proxy://|socks[45]?://|(?:^|://|[./])(?:ghproxy|gh-proxy|ghfast|proxy|localhost|0\.0\.0\.0|127\.|192\.168\.|10\.|172\.(?:1[6-9]|2\d|3[01])\.)(?:[.:/?-]|\d)|(?:/proxy(?:[/?=]|$))|(?:需(?:要)?|用|开|经)代理|科学上网|需翻墙|魔法上网"
)
CMS_PATH = re.compile(
    r"(?i)/(?:[\w.-]+/){0,4}(?:(?:api\.php/)?provide/vod(?:/(?:from/[\w-]+|at/(?:xml|json|m3u8)))*/?|(?:api|apijson_vod|sapi|apivideo|api_vod|videolist|vod)\.php/?)"
)
PRIVATE_KEYS = re.compile(
    r"(?i)^(?:cookie[s]?|secret|auth|token|pwd|pass(?:word|wd)?|headers?|authorization|user(?:name)?|login|keypair|api_?key|access_?key|ua)$"
)
HB = "csp_HBcms10CAT"
EMPTY = (None, "", "{}", {})


def kind(item):
    t = item.get("type")
    return int(t) if str(t) in {"0", "1", "3", "4"} else -1


def dependency(item):
    name = str(item.get("name", ""))
    drive = bool(drive_class(item) or DRIVE.search(name))
    detail = unquote(
        json.dumps([item.get(k) for k in ("api", "url", "ext", "jar", "playUrl", "name")], ensure_ascii=False)
    )
    proxy = bool(
        PROXY.search(detail)
        or any(
            item.get(k) not in (False, None, 0, "0", "false", "") for k in ("proxy", "proxyUrl", "useProxy")
        )
        or re.search(r'(?i)"(?:proxy|useproxy|proxyurl)"\s*:\s*(?:"[^"]+"|true|1)', detail)
    )
    return drive, proxy


def cms_url(value):
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw.startswith(("https://", "http://")) or "#" in raw:
        return ""
    try:
        sp = urlsplit(raw)
        query = parse_qsl(sp.query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
        if len(dict(query)) != len(query):
            return ""
        suffix = ""
        for k, v in query:
            if k == "ac" and v in ("list", "detail", "videolist"):
                continue
            if k == "at" and v in ("xml", "json"):
                suffix = "?at=" + v
                continue
            return ""
        base = canon(sp._replace(query="").geturl())
        if not base or urlsplit(base).hostname in DATA_HOSTS:
            return ""
        path = unquote(urlsplit(base).path)
        if not CMS_PATH.fullmatch(path):
            return ""
        return base + suffix
    except (TypeError, ValueError, UnicodeError):
        return ""


def identity(t, api):
    # Do not treat unrelated resources on one host as duplicates.
    p = urlsplit(api)
    return "cms_" + digest(str(t) + " " + p._replace(path=p.path.rstrip("/")).geturl())[:20]


def native(item, deps=None):
    if any(deps if deps is not None else dependency(item)):
        return None
    if any(v for k, v in item.items() if PRIVATE_KEYS.match(k)):
        return None
    if any(item.get(k) not in EMPTY for k in ("playUrl", "jar", "proxyUrl", "click")):
        return None
    t = kind(item)
    api = item.get("api")
    if t == 3 and api == HB:
        t = 1
        api = item.get("ext")
        if not isinstance(api, str) or not re.search(
            r"/api\.php/provide/vod(?:/from/[\w-]+/at/m3u8)?/?$", api, re.I
        ):
            return None
    elif t not in (0, 1) or item.get("ext") not in EMPTY:
        return None
    api = cms_url(api)
    if not api:
        return None
    if (t == 1 and re.search(r"(?i)(?:/at/xml/?|\?at=xml)$", api)) or (
        t == 0 and re.search(r"(?i)(?:/at/json/?|\?at=json)$", api)
    ):
        return None
    name = label(item.get("name"), label(urlsplit(api).hostname, "公共接口", 24), 24)
    obj = dict(
        key=identity(t, api),
        name=name,
        type=t,
        api=api,
        searchable=int(str(item.get("searchable", 1)).lower() not in ("false", "0")),
        quickSearch=int(str(item.get("quickSearch", 1)).lower() not in ("false", "0")),
        filterable=0,
    )
    if not public_entry(obj):
        return None
    return obj


def classify(cfg):
    entries = {}
    counts = Counter()
    for item in cfg.providers:
        counts["sites"] += 1
        deps = dependency(item)
        if deps[0]:
            counts["drive"] += 1
        if deps[1]:
            counts["proxy"] += 1
        if kind(item) == 3 or item.get("jar"):
            counts["plugin"] += 1
        obj = native(item, deps)
        if obj:
            counts["native"] += 1
            entries.setdefault(obj["key"], obj)
    return dict(counts), entries


def choose(variants):
    def pref(site):
        return (
            not site["searchable"],
            not site["api"].endswith("/"),
            len(site["name"]),
            site["name"],
            site["api"],
        )

    return min(variants, key=pref)


class Pool:
    def __init__(self):
        self.variants = defaultdict(dict)

    def add(self, items, source):
        for key, site in items.items():
            self.variants[key][source] = site

    def groups(self):
        for key, by_source in sorted(self.variants.items()):
            yield key, choose(by_source.values()), sorted(by_source)
