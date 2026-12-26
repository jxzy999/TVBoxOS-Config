"""Search-first HTTP checks for TVBox CMS sites. No APK, JVM or third-party code."""

import argparse
import json
import os
import re
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from audit_tools.stage import sha
from discovery.drive import drive_class
from discovery.public_urls import public_label

from . import cms, history, http, media, player, proxy, sources
from .prefetch import origin

STOP = {"HTTP_401", "HTTP_403", "HTTP_429", "HTTP_451", "HOST_STOPPED"}
TRANSIENT = {"DNS_ERROR", "TIMEOUT", "REQUEST_FAILED", "HTTP_500", "HTTP_502", "HTTP_503", "HTTP_504"}


class Client(http.Client):
    """Use private cache layers, newest first. Preserve each original observation time."""

    def __init__(self, directory, reuse=(), retry=False, **kw):
        if any(not p.is_dir() for p in reuse):
            raise ValueError("Missing private HTTP cache")
        super().__init__(directory, **kw)
        self.reuse = [http.Client(p) for p in reuse]
        self.retry = retry
        self.events = threading.local()

    def _get(self, url, limit, delay, *, prefix=False):
        if prefix:
            raise http.Failure("RESTRICTED")
        key = sha(url.encode())
        name = key + ".json"
        dest = self.cache / name
        for previous in self.reuse:
            if dest.exists():
                break
            try:
                data = previous._get(url, limit, delay)
            except http.Failure as exc:
                if exc.status == "OFFLINE_MISS":
                    continue
                if self.retry and self.online and exc.status in TRANSIENT:
                    break
                self.note(previous.cache / name, key, True, exc.status)
                raise
            self.note(previous.cache / name, key, True, "OK")
            return data
        reused = dest.exists()
        try:
            data = super()._get(url, limit, delay)
        except http.Failure as exc:
            self.note(dest, key, reused, exc.status)
            raise
        self.note(dest, key, reused, "OK")
        return data

    def note(self, path, key, reused, status):
        event = dict(target=key, status=status, reused=reused)
        if path.is_file() and status not in {"CACHE_CHANGED", "OFFLINE_MISS", "HOST_STOPPED"}:
            record = json.loads(path.read_bytes())
            if record.get("at") and record.get("status") == status:
                event["at"] = history._utc(record["at"])
            if status == "OK":
                event["bodyHash"] = record["sha256"]
        if hasattr(self.events, "log"):
            self.events.log.append(event)


def moving(point):
    return (
        point.get("status") == "OK"
        and point.get("ptsAdvanced") is True
        and point.get("frames", 0) >= 3
        and point.get("distinctFrames", 0) >= 2
        and point.get("width", 0) > 0
        and point.get("height", 0) > 0
    )


def sample(url, fetch, *, decode, render):
    """Never send an upstream URL to a decoder or browser."""
    cdn = player.CDN.get(urlsplit(url).hostname, set())
    trial = media.points(url, fetch, 2, cdn=cdn, decode=decode)
    trial["mediaHash"] = sha(url.encode())
    trial["moving"] = sum(map(moving, trial["points"]))
    if render and trial["moving"]:
        from . import browser_video

        for pt in trial["points"]:
            if not moving(pt):
                continue
            try:
                _, video = media.preview(url, fetch, 2, cdn=cdn, segment=pt["index"])
                result = browser_video.render(video, 2)
            except (http.Failure, media._Stop, OSError, ValueError):
                result = {"status": "RENDER_FAILED"}
            pt["display"] = result
            if result["status"] == "RENDERED":
                trial["rendered"] = True
                break
    return trial


class Check:
    """Deduplicate actual media requests, including sites sharing a response."""

    def __init__(self, client, hosts=(), *, maximum=2, decode=False, render=False, prefer=()):
        self.client = client
        self.hosts = player.VIDEO_HOSTS | set(hosts)
        self.maximum = maximum
        self.decode = decode or render
        self.render = render
        self.prefer = prefer
        self.lock = threading.Lock()
        self.per_host = {}
        self.results = {}
        self.stopped = set()

    def check_media(self, url):
        host = urlsplit(url).hostname
        with self.lock:
            lock = self.per_host.setdefault(host, threading.Lock())
        with lock:
            if url in self.results:
                value, events = self.results[url]
                self.client.events.log.extend(dict(e, reused=True) for e in events)
                return value
            if host in self.stopped:
                return dict(
                    mediaHash=sha(url.encode()), manifest={"status": "HOST_STOPPED"}, points=[], moving=0
                )
            fetch = self.client.scoped({origin(url), *player.CDN.get(host, ())})
            index = len(self.client.events.log)
            value = sample(url, fetch, decode=self.decode, render=self.render)
            events = self.client.events.log[index:]
            if any(e["status"] in STOP for e in events):
                self.stopped.add(host)
            self.results[url] = (value, events)
            return value

    def site(self, src, keywords):
        item = src.item
        row = dict(id=src.id, hash=src.digest, at=http.timestamp(), queries=[], events=[])
        self.client.events.log = row["events"]
        if drive_class(item):
            return dict(row, status="DRIVE")
        if not cms.supports(item) or item["type"] == 4:
            return dict(row, status="ADAPTER_REQUIRED")
        api = item["ext"] if item["type"] == 3 else item["api"]
        row["apiHash"] = sha(api.encode())
        fetch = self.client.scoped({origin(api)})
        routes = []
        for keyword in keywords:
            start = len(row["events"])
            info, selections = cms.search_details(
                item, fetch, keyword, maximum=self.maximum, prefer=self.prefer
            )
            stopped = any(e["status"] in STOP for e in row["events"][start:])
            block = dict(keywordHash=sha(keyword.encode()), search=info, titles=[])
            row["queries"].append(block)
            for detail, urls in selections:
                routes.extend(urls)
                links = [u for u in player.candidates(urls, self.hosts) if u.lower().endswith(".m3u8")]
                result = dict(detail, attempts=[])
                block["titles"].append(result)
                if not links and urls:
                    result["resolve"] = "NO_REVIEWED_HLS"
                for link in links[:2]:
                    test = self.check_media(link)
                    result["attempts"].append(test)
                    if test["moving"] or test["manifest"]["status"] in STOP | {"ENCRYPTED"}:
                        break
            if stopped:
                break
            if info["status"] in {"SEARCH_UNSUPPORTED", "DISABLED"}:
                break
        row["proxy"] = proxy.inspect(item, routes)["status"]
        row["status"] = "CHECKED"
        return row


def summarize(row):
    """Keep matched queries, title details and *distinct* media separate."""
    queries = row["queries"]
    titles = [t for query in queries for t in query["titles"]]
    attempts = [a for t in titles for a in t["attempts"]]
    unique = {a["mediaHash"]: a for a in attempts}
    decoded = {h for h, a in unique.items() if a["moving"] >= 2}
    rendered = {h for h in decoded if unique[h].get("rendered")}
    statuses = Counter(a["manifest"]["status"] for a in unique.values())
    dates = [e["at"] for e in row["events"] if e.get("at")]
    result = row["status"]
    if result == "CHECKED":
        if len(rendered) >= 2:
            result = "搜索实播候选"
        elif rendered:
            result = "单样本出画"
        elif decoded:
            result = "多段解码"
        elif any(a["moving"] for a in attempts):
            result = "单段解码"
        elif statuses["OK"]:
            result = "明文清单可读"
        elif any(q["search"]["status"] == "OK" for q in queries):
            result = "搜索有命中"
        else:
            result = "搜索未通过"
    return {
        "条目ID": row["id"],
        "结论": result,
        "查询次数": len(queries),
        "命中查询": sum(q["search"]["status"] == "OK" for q in queries),
        "搜索状态": " / ".join(q["search"]["status"] for q in queries),
        "选中影片": len(titles),
        "详情匹配": sum(t["detail"] == "OK" for t in titles),
        "解析直链": sum(bool(t.get("direct")) for t in titles),
        "去重清单": len(unique),
        "明文清单": statuses["OK"],
        "多段解码": len(decoded),
        "多段解码且出画": len(rendered),
        "清单结果": " / ".join(f"{key}×{n}" for key, n in sorted(statuses.items())),
        "代理": row.get("proxy", "待确认"),
        "最近请求UTC": max(dates, default=""),
        "配置指纹": row["hash"],
    }


def stage(items, rows):
    """An unsigned private Android test input. Never copy plugin code or hidden fields."""
    seen = set()
    api_seen = set()
    sites = []
    for src, row in zip(items, rows, strict=True):
        if (src.id, src.digest) != (row["id"], row["hash"]):
            raise ValueError("Mismatched configuration and evidence")
        if row["status"] != "CHECKED" or row.get("proxy") != "存在直连" or not cms.supports(src.item):
            continue
        api = src.item["ext"] if src.item["type"] == 3 else src.item["api"]
        if not api.startswith("https://") or not http.allowed(api) or row["apiHash"] != sha(api.encode()):
            continue
        if api in api_seen or src.item["type"] not in (0, 1, 3):
            continue
        verified = set()
        title_count = 0
        for q in row["queries"]:
            if q["search"]["status"] != "OK":
                continue
            for t in q["titles"]:
                if t["detail"] != "OK" or t["resolve"] != "OK":
                    continue
                for a in t["attempts"]:
                    valid = [pt for pt in a["points"] if moving(pt)]
                    indexes = {pt["index"] for pt in valid}
                    if (
                        a["manifest"]["status"] == "OK"
                        and len(indexes) >= 2
                        and any(p.get("display", {}).get("status") == "RENDERED" for p in valid)
                    ):
                        if a["mediaHash"] not in verified:
                            title_count += 1
                            verified.add(a["mediaHash"])
                        break
        if title_count < 2 or verified & seen:
            continue
        name = src.item.get("name")
        if not public_label(name):
            name = src.id
        sites.append(
            dict(
                key="review_" + src.id,
                name=name,
                type=int(src.item["type"] != 0),
                api=api,
                searchable=1,
                quickSearch=1,
            )
        )
        seen.update(verified)
        api_seen.add(api)
    return {"sites": sites}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", help="TVBox JSON, JSONC or URL")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--out", required=True, type=Path, help="New private directory")
    parser.add_argument("--online", action="store_true")
    parser.add_argument(
        "--reuse", action="append", default=[], type=Path, help="Previous HTTP cache, newest first"
    )
    parser.add_argument("--retry-transient", action="store_true")
    parser.add_argument(
        "--media-host", action="append", default=[], help="Additional reviewed public HLS hostname"
    )
    parser.add_argument("--keyword", action="append")
    parser.add_argument("--prefer", action="append", default=[])
    parser.add_argument("--entry", action="append")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=5)
    parser.add_argument("--samples", type=int, choices=range(1, 6), default=2)
    parser.add_argument("--decode", action="store_true")
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--stage", action="store_true", help="Also write a private config for Android QA")
    args = parser.parse_args(argv)
    if args.stage and not args.render:
        parser.error("--stage requires --render")
    if any(
        not re.fullmatch(r"[a-z0-9.-]+", h) or not http.allowed("https://" + h + "/") for h in args.media_host
    ):
        parser.error("Expected a public hostname")
    if args.out.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("Keep private results outside the repository")
    kws = list(dict.fromkeys(args.keyword or ["自然"]))
    if len(kws) > 5 or not all(public_label(k) and len(k) <= 64 for k in kws):
        parser.error("Use up to five short public keywords")
    os.umask(0o077)
    args.out.mkdir(parents=True, mode=0o700)
    client = Client(args.out / "http", args.reuse, retry=args.retry_transient, online=args.online)
    config = args.config if args.config.startswith(("https://", "http://")) else Path(args.config)
    items, lines = sources.load(config, client, args.snapshot)
    picked = [s for s in items if s.kind == "sites" and (not args.entry or s.id in args.entry)]
    if not picked or (args.entry and set(args.entry) != {s.id for s in picked}):
        parser.error("No such site selection")
    run = Check(
        client,
        args.media_host,
        maximum=args.samples,
        decode=args.decode,
        render=args.render,
        prefer=args.prefer,
    )
    rows = []
    with (args.out / "records.jsonl").open("x") as dst, ThreadPoolExecutor(max_workers=args.workers) as pool:
        for row in pool.map(lambda s: run.site(s, kws), picked):
            print(json.dumps(row, ensure_ascii=False, sort_keys=True), file=dst, flush=True)
            rows.append(row)
    results = [summarize(r) for r in rows]
    history._write(args.out / "接口核验.csv", tuple(results[0]), results)
    if args.stage:
        draft = stage(picked, rows)
        if draft["sites"]:
            (args.out / "待安卓验收.json").write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps(
            dict(
                configs=len(lines),
                sites=len(results),
                requests=client.stats["requests"],
                results=Counter(r["结论"] for r in results),
            ),
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
