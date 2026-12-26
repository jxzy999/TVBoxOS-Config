"""Compile data-only HTML rules into the Python Spider's private Linux input.

No dynamic imports or arbitrary plugin downloads. The CMS release gate does
not accept these experimental drafts. Android playback remains a separate test.
"""

import json
from urllib.parse import urlsplit

from discovery.drive import drive_class
from discovery.public_urls import public_label
from player import py_universal

from . import js, universal
from .http import Failure, allowed

FAMILY = "html.public"
# Audited shapes, keyed by public origin fingerprint. No site code in the config.
# These profiles are inferred from observed markup, not from similar site names.
_PRESETS = {
    "66be0b123f7d3ba68b84ed6263229b1e72c73e47d57aad47bbfeadc260c6f210": dict(
        category=[
            ("电影", "/channel/1.html"),
            ("连续剧", "/channel/2.html"),
            ("动漫", "/channel/3.html"),
            ("综艺纪录", "/channel/4.html"),
            ("短剧", "/channel/6.html"),
        ],
        item="/detail/{id}.html",
        detail="/play/{id}-{line}-{episode}.html",
        play="webview",
        tabs={"layout": "parallel", "exclude": ["4K"]},
    ),
    "6250cdbcbda54d9d192db24b9aeb775e800c9b499c9708567f4969f370c412b3": dict(
        category=[
            ("电影", "/vodtype/dianying.html"),
            ("剧集", "/vodtype/dianshiju.html"),
            ("综艺", "/vodtype/zongyi.html"),
            ("动漫", "/vodtype/dongman.html"),
        ],
        item="/voddetail/{id}.html",
        detail="/vodplay/{id}-{line}-{episode}.html",
        search="/vodsearch/-------------.html?wd={word}",
        play="webview",
    ),
    "d2113cb2c3a7de311af3ddfadaa7e40a1ef23d75605d519996870b9e8b9bc1be": dict(
        category=[("电影", "/vod/show/id/1")],
        item="/detail/{id}",
        detail="/vod/play/{id}/sid/{episode}",
        play="webview",
    ),
    "a64f687378ce78a39a9cd982f4406a00be52b989dd178be449c8f605f776863d": dict(
        category=[("电影", "/hot/index-movie-热门.html")],
        item="/play/{id}",
        search="/search?q={word}",
        play="webview",
    ),
    "aeedf36b331ceef55f355253ff756548e0690707fdf1b0f2d38f4261697d9027": dict(
        category=[("直播", "/directory/all")], item="/{id}", play="webview"
    ),
    "f749057123f398a58eb1b2ebc9234a853bf849dd65a339a7b216b25f8855b513": dict(
        category=[("故事", "/gushi")],
        home="/gushi",
        item="/play/{id}",
        play="jsonld.free",
        media=["https://resource-cdn.tuxiaobei.com"],
    ),
}


def create(
    origin, *, category, item, play, media=(), home="/", search="disabled", detail="single", tabs=None
):
    if not allowed(origin) or not all(allowed(v) for v in media):
        raise ValueError("Public origins required")
    ops = dict(
        home=home,
        category=[dict(name=name, path=path) for name, path in category],
        item=item,
        play=play,
        search=search,
        detail=detail,
        media=list(media),
    )
    if tabs is not None:
        ops["tabs"] = tabs
    return py_universal.validate(dict(version=1, family=FAMILY, origin=origin, operations=ops))


def validate(rule):
    rule = py_universal.validate(rule)
    if not all(allowed(url) for url in [rule["origin"], *rule["operations"]["media"]]) or drive_class(rule):
        raise ValueError("Unsupported host")
    return rule


def requirements(rule):
    validate(rule)
    return (
        ["python.spider", "browser.video"] if rule["operations"]["play"] == "webview" else ["python.spider"]
    )


def compile_rule(source, origins, tags):
    if (
        source.kind != "sites"
        or source.item.get("type") != 3
        or drive_class(source.item)
        or {"RESTRICTED", "REVIEW_ONLY"} & set(tags)
    ):
        return None
    data = source.item
    if any(
        data.get(k) for k in ("headers", "header", "cookie", "authorization", "token", "playUrl", "password")
    ):
        return None
    # Origins must be selected for this exact site from the reviewed snapshot.
    hints = set()
    if source.id in js._SITES:
        from .provenance import _js

        hints.update(_js(source))
    for url in origins:
        if allowed(url):
            p = urlsplit(url)
            if p.scheme == "https" and not p.query and not p.port:
                hints.add("https://" + p.netloc + "/")
    matches = []
    for url in sorted(hints):
        base = url.rstrip("/")
        spec = _PRESETS.get(universal.fingerprint(base))
        if not spec:
            continue
        spec = json.loads(json.dumps(spec, ensure_ascii=False))
        if "tabs" in spec:
            if (
                source.digest != "c518c55770db75c521d65fffc6e682844c2a66e29855d760ef82c72fdcefb904"
                or data.get("api") != "csp_DyXia"
            ):
                continue
            try:
                config = json.loads(data.get("ext", ""))
            except (TypeError, ValueError, RecursionError):
                continue
            if config != {"blockedFroms": spec["tabs"]["exclude"]}:
                continue
        if data.get("searchable", 1) in (0, "0", False):
            spec["search"] = "disabled"
        matches.append(create(base, **spec))
    return matches[0] if len(matches) == 1 else None


def draft(rule, name):
    """For local audit/export only. No upload URL or unreviewed entry points."""
    validate(rule)
    if not public_label(name) or not name.strip() or drive_class({"name": name}):
        raise ValueError("Invalid site label")
    return dict(
        key="py_x3_" + universal.fingerprint(rule)[:16],
        name=name,
        type=3,
        api="./py_universal.py",
        ext=json.dumps(rule, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
        searchable=int(rule["operations"]["search"] != "disabled"),
        quickSearch=0,
        filterable=0,
    )


def read(item):
    if type(item) is not dict or not isinstance(item.get("ext"), str) or len(item["ext"]) > 16384:
        raise ValueError("Expected a local Python rule")
    rule = validate(json.loads(item["ext"]))
    expected = draft(rule, item.get("name", ""))
    if item != expected:
        raise ValueError("Unexpected Python configuration")
    return rule


def spider(rule, client):
    validate(rule)
    s = py_universal.Spider(client.scoped({rule["origin"]}, web=True))
    s.init(json.dumps(rule, ensure_ascii=False))
    return s


def probe(rule, client, keyword="自然", index=0, *, listing_source=None):
    """Report catalogue, detail, selected episode, and browser handoff separately."""
    s = spider(rule, client)
    stages = {}
    answer = {}

    def call(key, method, *args):
        try:
            result = method(*args)
        except Failure as exc:
            stages[key] = {"status": exc.status}
            return {}
        except (TypeError, KeyError, ValueError, IndexError, AttributeError, RecursionError):
            stages[key] = {"status": "INVALID_DOCUMENT"}
            return {}
        rows = result.get("list", [])
        stages[key] = dict(status="OK" if rows else "EMPTY", count=len(rows))
        return result

    try:
        home = call("home", s.homeContent, False)
        listing = home.get("list", [])
        classes = home.get("class", [])
        if classes:
            stages["home"]["classes"] = len(classes)
            if not listing:
                stages["home"]["status"] = "CATEGORIES_ONLY"
        category = []
        if rule["operations"]["category"]:
            category = call("category", s.categoryContent, "1", "1", False, {}).get("list", [])
        else:
            stages["category"] = {"status": "DISABLED"}
        search = []
        if rule["operations"]["search"] != "disabled":
            search = call("search", s.searchContent, keyword, False).get("list", [])
            if search:
                matches = sum(keyword in row["vod_name"] for row in search)
                stages["search"]["matched"] = matches
                if not matches:
                    stages["search"]["status"] = "NO_MATCH"
        else:
            stages["search"] = {"status": "DISABLED"}
        rows = (
            (listing or category or search)
            if listing_source is None
            else {"home": listing, "category": category, "search": search}[listing_source]
        )
        if 0 <= index < len(rows):
            detail = call("detail", s.detailContent, [rows[index]["vod_id"]]).get("list", [])
            if detail:
                row = detail[0]
                flags = row["vod_play_from"].split("$$$")
                lines = row["vod_play_url"].split("$$$")
                if len(flags) != len(lines):
                    raise ValueError("Invalid playback lines")
                episodes = [(flag, ep) for flag, line in zip(flags, lines) for ep in line.split("#") if ep]
                stages["detail"]["episodes"] = len(episodes)
                if len(flags) > 1:
                    stages["detail"]["groups"] = len(flags)
                stages["episode"] = dict(status="OK" if episodes else "EMPTY", count=len(episodes))
                if episodes:
                    answer = call(
                        "resolve", s.playerContent, episodes[0][0], episodes[0][1].partition("$")[2], []
                    )
                    if answer:
                        direct = answer["parse"] == 0
                        stages["resolve"] = dict(
                            status="DIRECT_CANDIDATE" if direct else "BROWSER_REQUIRED", direct=int(direct)
                        )
        for stage in ("detail", "episode", "resolve"):
            stages.setdefault(stage, dict(status="SKIPPED"))
        return stages, answer
    finally:
        s.destroy()
