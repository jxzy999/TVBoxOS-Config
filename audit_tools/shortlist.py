"""Rank only active, repeatable HLS samples. Never publishes a feed or executes upstream code."""

import argparse
import csv
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from discovery.drive import drive_class
from discovery.public_urls import public_label
from discovery.static_feed import _playlist_text, encode

from .release import ROOT, candidates, library, read
from .stage import inventory, sha
from .unix_manifest import targets
from .unix_probe import summarize


def csv_file(path, headings, rows):
    def safe(v):
        if isinstance(v, str) and v.lstrip().startswith(("=", "-", "+", "@")):
            return "'" + v
        return v

    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        out = csv.writer(stream, lineterminator="\n")
        out.writerow(headings)
        out.writerows([safe(v) for v in row] for row in rows)


def keys(item, pkg):
    api = (item.get("type"), item.get("api"))
    extended = (*api, item.get("ext"))
    dependent = (*extended, pkg.get("digest") or pkg.get("urlSha"))
    return [sha(encode(v)) for v in (item, api, extended, dependent)]


def compare(entries, folder):
    groups = [defaultdict(list) for _ in range(4)]
    sites = []
    for sid, section, item, _, pkg in entries:
        if section != "sites":
            continue
        values = keys(item, pkg)
        for group, k in zip(groups, values):
            group[k].append(sid)
        name = item["name"] if public_label(item["name"]) else "名称已隐去"
        sites.append((sid, name, drive_class(item), values))
    table, excluded = [], []
    for sid, name, reason, values in sites:
        matches = [g[k] for g, k in zip(groups, values)]
        table.append(
            [
                sid,
                name,
                "网盘授权类" if reason else "其他",
                reason or "未发现网盘标识",
                *[x[0] for x in matches],
                len(matches[1]),
                len(matches[3]),
            ]
        )
        if reason:
            excluded.append([sid, name, "网盘授权类", reason, "跳过测速、推荐与合并"])
    csv_file(
        folder / "sites.csv",
        [
            "条目ID",
            "站点名称",
            "大类",
            "判定依据",
            "相同配置首条",
            "同接口首条",
            "同参数首条",
            "同参数及依赖首条",
            "同接口条数",
            "同参数及依赖条数",
        ],
        table,
    )
    csv_file(folder / "drive.csv", ["条目ID", "站点名称", "大类", "判定依据", "处理"], excluded)
    return {
        "sites": len(sites),
        "groups": dict(zip(["object", "typeApi", "typeApiExt", "typeApiExtDependency"], map(len, groups))),
        "drive": len(excluded),
        "reasons": dict(Counter(x[3] for x in excluded)),
    }


def stable(event):
    return event["status"] in {"MASTER", "MEDIA"} and event.get("recheck") == event["status"]


def name_key(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value)).casefold()


def rank(records, samples, metrics, known, limit):
    choices = []
    seen = set()
    for event in records:
        hash_id = event["sample"]
        if hash_id not in samples or hash_id in seen:
            raise ValueError("Missing, stale or duplicate HLS sample")
        seen.add(hash_id)
        url, origins = samples[hash_id]
        if [sid for sid, _ in origins] != event["ids"]:
            raise ValueError("Sample provenance mismatch")
        if not stable(event):
            continue
        for sid, label in origins:
            site = known[sid]
            metric = metrics[sid]
            if drive_class(site["item"]) or not metric["direct"] or metric["success"] < 2:
                continue
            if not public_label(label) or not name_key(label) or drive_class({"name": label, "url": url}):
                continue
            slow = max(event["ms"], event["recheckMs"])
            if slow > 5000:
                continue
            live = site["section"] == "lives"
            sort = (live, -metric["success"], slow, metric["medianMs"], sid, label)
            choices.append((sort, sid, label, url, live, event))
    if seen != set(samples):
        raise ValueError("Missing samples")
    picks, used = [], set()
    for _, sid, name, url, live, event in sorted(choices):
        # Same channel via multiple lists, or the same tested movie in several CMS mirrors.
        signature = {("sample", url), ("name", live, name_key(name))}
        if not live:
            signature.add(("body", metrics[sid]["fingerprint"]))
        if used & signature:
            continue
        used.update(signature)
        picks.append((sid, name, url, live, event))
        if len(picks) == limit:
            break
    return picks


def preview(dest, picks, known):
    # Files stay together. X3 resolves ./selected.m3u against the config URL on import.
    options = read(ROOT / "config.publish.reviewed.json")
    videos = library(options, read(ROOT / "audit_tools/video/evidence/results.json"))
    playlist = ["#EXTM3U"]
    sites = []
    for sid, name, url, live, event in picks:
        if live:
            playlist.extend([f'#EXTINF:-1 group-title="直播初筛",{_playlist_text(name)}', url])
        else:
            sites.append(known[sid]["item"])
    for video in videos:
        playlist.extend([f'#EXTINF:-1 group-title="自采样片",{_playlist_text(video["title"])}', video["url"]])
    dest.mkdir(mode=0o700, exist_ok=False)
    (dest / "selected.m3u").write_text("\n".join(playlist) + "\n", encoding="utf-8")
    config = {
        "sites": sites,
        "lives": [{"name": "X3 精选预览", "type": 0, "url": "./selected.m3u"}],
        "parses": [],
    }
    if sites:
        (dest / "config.json").write_bytes(encode(config))
    return {"vod": len(sites), "channels": len(picks) - len(sites), "self": len(videos)}


def run(work, limit=100):
    if not 1 <= limit <= 100:
        raise ValueError("Choose a limit from 1 to 100")
    folder = work / "shortlist"
    probe = work / "unix-probe"
    events = [json.loads(line) for line in (probe / "attempts.jsonl").read_text().splitlines()]
    snapshot = read(probe / "summary.json")
    if snapshot != summarize(events):
        raise ValueError("Attempt log differs from summary")
    metrics = {e["id"]: e for e in snapshot["results"]}
    known = {e["id"]: e for e in candidates(work, require_android=False)}
    samples = {sha(url.encode()): (url, entries) for url, entries in targets(work).items()}
    records = read(probe / "hls.json")
    picks = rank(records, samples, metrics, known, limit)
    folder.mkdir(mode=0o700, exist_ok=False)
    counts = compare(inventory(work), folder)
    rows = []
    for i, (sid, name, url, live, event) in enumerate(picks, 1):
        d = metrics[sid]
        rows.append(
            [
                i,
                "直播频道" if live else "点播站点",
                name,
                sid,
                f"{d['success']}/3",
                d["medianMs"],
                event["ms"],
                event["recheckMs"],
                "分片清单" if event["status"] == "MEDIA" else "主清单",
                "待安卓复核",
                "、".join(event["ids"]),
            ]
        )
    csv_file(
        folder / "picks.csv",
        [
            "序号",
            "类型",
            "名称",
            "入选来源",
            "目录成功",
            "目录中位毫秒",
            "清单首次毫秒",
            "清单复测毫秒",
            "HLS 类型",
            "实播状态",
            "样本涉及条目",
        ],
        rows,
    )
    table = []
    for sid, d in metrics.items():
        hls = [e for e in records if sid in e["ids"]]
        table.append(
            [
                sid,
                "直播清单" if "-L" in sid else "点播站点",
                d["success"],
                d["medianMs"],
                d["rows"],
                d["variants"],
                "有" if d["direct"] else "未发现",
                len(hls),
                sum(map(stable, hls)),
                sum(p[0] == sid for p in picks),
                ", ".join(d["failures"]),
            ]
        )
    csv_file(
        folder / "metadata.csv",
        [
            "条目ID",
            "类型",
            "三轮成功数",
            "成功中位毫秒",
            "目录行数中位",
            "响应版本数",
            "直链",
            "清单抽样数",
            "两测通过",
            "入选数",
            "失败原因",
        ],
        table,
    )
    counts.update(
        checked=len(metrics),
        attempts=len(events),
        ok=sum(e["success"] for e in events),
        allThree=sum(d["success"] == 3 for d in metrics.values()),
        samples=len(samples),
        twice=sum(map(stable, records)),
        limit=limit,
        selected=preview(folder / "preview", picks, known),
    )
    (folder / "summary.json").write_bytes(encode(counts))
    print(json.dumps(counts, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    run(args.work, args.limit)
