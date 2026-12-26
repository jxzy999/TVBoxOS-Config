"""Play a bounded silent sample from a TVBox config entirely on Linux.

Defaults to private cached responses. Use --online and a fresh --cache path for
reviewed public data. The CLI never downloads or imports remote plugin code.
"""

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from audit_tools.stage import sha
from discovery.drive import drive_class
from discovery.public_urls import public_label

from . import (
    browser_video,
    channels,
    cms,
    hbcms,
    http,
    media,
    ott,
    pending,
    player,
    portable,
    public_catalog,
    sandbox,
    schedule,
    sources,
)
from .http import Failure, allowed
from .prefetch import origin


def pick(rows, index, stage):
    if type(index) is not int or not 1 <= index <= len(rows):
        raise Failure("NO_" + stage)
    return rows[index - 1]


def _resolve(
    source, client, stages, *, keyword=None, category=None, item=None, line=1, episode=1, channel=None
):
    raw = source.item
    if drive_class(raw):
        raise Failure("DRIVE_EXCLUDED")
    if source.kind == "lives" or (plan := ott.compile_rule(source)):
        if source.kind == "lives":
            groups, blocked = channels._load(raw, source.base, client.get)
            if blocked:
                raise Failure("HEADERS_REQUIRED")
        else:
            groups = ott.inspect(plan, client)
        results = [
            (name, sorted(links))
            for group, values in groups.items()
            for (name, _), links in values.items()
            if (not category or group == category)
            and name == channel
            and not channels.AUDIO.search(group + name)
            and not channels.PRIVATE.search(group + name)
        ]
        stages["home"] = dict(status="OK", groups=len(groups), count=sum(map(len, groups.values())))
        if len(results) > 1 and category is None:
            raise Failure("AMBIGUOUS_CHANNEL")
        title, links = pick(results, item or 1, "CHANNEL")
        stages["diagnostic"] = "测试" in title
        return dict(url=pick(links, line, "ROUTE"), parse=0), set()
    if source.kind != "sites" or channel:
        raise Failure("INVALID_SELECTION")
    origins = set()
    if raw.get("api") == "./py_universal.py":
        rule = portable.read(raw)
        s = portable.spider(rule, client)
        origins.update(rule["operations"]["media"])
        origins.add(rule["origin"])
    elif raw.get("api") == "./public_catalog.py":
        s = public_catalog.spider(raw, client)
        if not category and not keyword:
            category = s.rule["groups"][0]["type_id"]
    elif raw.get("api") == "./py_schedule.py":
        s = schedule.spider(raw, client)
        if not category:
            category = "hot"
    elif cms.supports(raw):
        endpoint = raw["ext"] if raw["type"] == 3 else raw["api"]
        if not allowed(endpoint) or channels._protected(raw):
            raise Failure("RESTRICTED")
        s = hbcms.Spider(client.scoped({origin(endpoint)}))
        s.init_site(raw)
        origins.add(origin(endpoint))
    else:
        raise Failure("ADAPTER_REQUIRED")
    try:
        h = s.homeContent(False)
        rows = h.get("list", [])
        stages["home"] = dict(status="OK" if rows else "NO_ROWS", count=len(rows), classes=len(h["class"]))
        if keyword:
            if raw.get("searchable", 1) in (0, "0", False):
                raise Failure("SEARCH_DISABLED")
            rows = s.searchContent(keyword, False)["list"]
            rows = [v for v in rows if keyword.casefold() in v["vod_name"].casefold()]
            stages["search"] = dict(status="OK" if rows else "NO_MATCH", count=len(rows))
        elif category:
            groups = [c for c in h["class"] if category in (c["type_id"], c["type_name"])]
            group = pick(groups, 1, "GROUP")
            rows = s.categoryContent(group["type_id"], "1", False, {})["list"]
            stages["category"] = dict(status="OK" if rows else "EMPTY", count=len(rows))
        if item is None:
            selected = cms.choose(
                [(o["vod_id"], o["vod_name"], o.get("type_name", ""), i) for i, o in enumerate(rows, 1)]
            )
            item = selected[3] if selected else 1
        row = pick(rows, item, "ITEM")
        if not cms._allowed(row["vod_name"]) or channels.AUDIO.search(
            row["vod_name"] + row.get("type_name", "")
        ):
            raise Failure("UNSUITABLE_SAMPLE")
        stages["item"] = item
        d = pick(s.detailContent([row["vod_id"]])["list"], 1, "DETAIL")
        groups = cms._groups(d)
        stages["detail"] = dict(status="OK", groups=len(groups))
        flag, episode_list = pick(groups, line, "LINE")
        episodes = [v.partition("$")[2] for v in episode_list.split("#") if "$" in v and v.partition("$")[2]]
        stages["episode"] = dict(status="OK" if episodes else "EMPTY", count=len(episodes))
        return s.playerContent(flag, pick(episodes, episode, "EPISODE"), []), origins
    finally:
        s.destroy()


def display(link, client, *, seconds, approved=(), show=False, mp4_range=False):
    if not allowed(link) or urlsplit(link).scheme != "https" or channels.AUDIO.search(link):
        raise Failure("RESTRICTED")
    host = urlsplit(link).hostname
    if getattr(client, "online", False) and host not in player.VIDEO_HOSTS and origin(link) not in approved:
        raise Failure("MEDIA_ORIGIN_REQUIRED")
    cdn = player.CDN.get(host, set())
    scope = {origin(link), *cdn}
    fetch = client.scoped(scope)
    prefix = mp4_range and link.lower().endswith(".mp4")
    if prefix:

        def read_part(url, limit):
            if url != link:
                raise Failure("RESTRICTED")
            return client.mp4_prefix(url, scope, min(limit, 2 * 1024 * 1024))

        fetch = read_part
    info, video = media.preview(link, fetch, seconds, cdn=cdn)
    if prefix:
        info["sample"] = "MP4_PREFIX"
    result = browser_video.render(video, seconds)
    if show:
        if not shutil.which("ffplay"):
            raise Failure("FFPLAY_MISSING")
        subprocess.run(
            [
                "ffplay",
                "-v",
                "error",
                "-autoexit",
                "-an",
                "-protocol_whitelist",
                "pipe",
                "-f",
                "mov",
                "-i",
                "pipe:0",
            ],
            input=video,
            timeout=seconds + 15,
            check=True,
        )
    return dict(manifest=info, play=result, mediaHash=sha(link.encode()))


def play(source, client, *, seconds=3, approved=(), show=False, mp4_range=False, **choice):
    stages = {}
    result = dict(
        id=source.id,
        hash=source.digest,
        at=http.timestamp(),
        stages=stages,
        mode="online" if getattr(client, "online", False) else "offline",
        seconds=seconds,
    )
    try:
        answer, declared = _resolve(source, client, stages, **choice)
        link = answer.get("url")
        if not link:
            raise Failure("NO_ADDRESS")
        if answer.get("jx") or answer.get("playUrl"):
            raise Failure("EXTERNAL_PARSER")
        if answer.get("parse"):
            stages["resolve"] = dict(status="BROWSER_REQUIRED")
            if not allowed(link) or origin(link) not in declared:
                raise Failure("PAGE_ORIGIN_REQUIRED")
            html = client.get(link, web=True)
            links = browser_video.resolve(link, html, declared | set(approved))
            stages["browser"] = dict(status="OK" if links else "OFFLINE_DOM_NO_MEDIA", count=len(links))
            link = pick(links, 1, "DOM_MEDIA")
        else:
            stages["resolve"] = dict(status="DIRECT_CANDIDATE")
        obs = display(
            link, client, seconds=seconds, approved=declared | set(approved), show=show, mp4_range=mp4_range
        )
        result["mediaHash"] = obs.pop("mediaHash")
        stages.update(obs)
        status = stages["play"]["status"]
    except Failure as e:
        status = e.status
    except media._Stop as e:
        status = str(e)
    except (TypeError, ValueError, IndexError, KeyError, AttributeError, OSError, RecursionError):
        status = "INVALID_INPUT"
    except subprocess.SubprocessError:
        status = "OUTPUT_FAILED"
    result["status"] = status if re.fullmatch("[A-Z_0-9]{1,64}", status) else "FAILED"
    result["endedAt"] = http.timestamp()
    return result


def select(records, key):
    matched = [s for s in records if s.kind in ("sites", "lives") and key in (s.id, s.item.get("key"))]
    if len(matched) != 1:
        raise Failure("SELECT_EXACTLY_ONE_SITE")
    return matched[0]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config")
    p.add_argument("--snapshot", type=Path)
    p.add_argument("--site")
    p.add_argument("--list", action="store_true")
    p.add_argument("--cache", type=Path, action="append", default=[])
    p.add_argument("--online", action="store_true")
    p.add_argument("--allow-origin", action="append", default=[])
    p.add_argument("--show", action="store_true")
    p.add_argument(
        "--mp4-range",
        action="store_true",
        help="Use a separately cached first 2 MiB for a direct MP4 preview only",
    )
    p.add_argument("--seconds", type=int, choices=range(1, media.MAX_SECONDS + 1), default=3)
    p.add_argument("--channel")
    sel = p.add_mutually_exclusive_group()
    sel.add_argument("--category")
    sel.add_argument("--search")
    p.add_argument("--item", type=int)
    p.add_argument("--line", type=int, default=1)
    p.add_argument("--episode", type=int, default=1)
    args = p.parse_args(argv)
    if any(not allowed(v) or origin(v) != v or not v.startswith("https://") for v in args.allow_origin):
        p.error("Expected a reviewed HTTPS origin without path")
    if args.online and len(args.cache) != 1:
        p.error("Online mode needs one private --cache")
    if not args.list and not args.site:
        p.error("Choose --list or --site ID")
    if not args.cache and not args.list:
        p.error("Pass at least one private --cache")
    client = (
        http.Client(args.cache[0], online=True)
        if args.online
        else pending.Offline(args.cache)
        if args.cache
        else None
    )
    remote = args.config.startswith(("https://", "http://"))
    try:
        if not client and remote:
            raise Failure("CACHE_REQUIRED")
        records, _ = sources.load(args.config if remote else Path(args.config), client, args.snapshot)
        if args.list:
            for s in records:
                if s.kind in ("sites", "lives"):
                    n = s.item.get("name")
                    print(s.id, s.kind, n if public_label(n) else "-")
            return 0
        target = select(records, args.site)
        with sandbox.reap_children():
            result = play(
                target,
                client,
                seconds=args.seconds,
                approved=args.allow_origin,
                show=args.show,
                mp4_range=args.mp4_range,
                channel=args.channel,
                keyword=args.search,
                category=args.category,
                item=args.item,
                line=args.line,
                episode=args.episode,
            )
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["status"] == "RENDERED" else 1
    except (ValueError, TypeError, AttributeError, Failure, OSError) as e:
        print(json.dumps(dict(status=getattr(e, "status", "INVALID_CONFIG"))))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
