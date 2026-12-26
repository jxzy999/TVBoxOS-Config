"""Render a self-contained static publication. No LAN API links or discovery logs."""

import json
import re
from urllib.parse import urlsplit

from .drive import drive_class
from .merge import merge_config
from .public_urls import public_entry, public_label, public_url
from .server import index, line_path, vod


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def raw_base(repository):
    if not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][\w.-]*",
                                                          repository, re.ASCII):
        raise ValueError("repository 必须是 GitHub 的 owner/repo")
    return f"https://raw.githubusercontent.com/{repository}"


def _clean_line(record):
    if not all(public_url(u) for u in [record["root"], *record.get("chain", []),
                                      record["entry"], record["url"]]):
        return None
    doc = record["config"]
    clean = {kind: [item for item in doc[kind] if public_entry(item) and not drive_class(item)]
             for kind in ("sites", "lives", "parses")}
    if not clean["sites"] and not clean["lives"]:
        return None
    clean["flags"] = [s for s in doc.get("flags", []) if public_label(s)]
    name = record["name"] if public_label(record["name"]) else "线路"
    return {"entry": record["entry"], "name": name, "config": clean}


def _playlist_text(text):
    return " ".join(text.split()).translate(str.maketrans({'"': '”', ',': '，', '#': '＃'}))


def _discovered(items, raw, adapter, files):
    base = raw + "/publish"
    entries = []
    playlist = ["#EXTM3U"]
    # A category/title sort keeps a crawl rotating its budget from shuffling the feed.
    for item in sorted(items, key=lambda v: (v["category"], v["title"], v["id"])):
        if (not public_url(item["source"]) or not public_url(item["url"]) or "$" in item["url"] or
                not urlsplit(item["url"]).path.lower().endswith((".mp4", ".m3u8")) or
                not public_label(item["title"]) or not public_label(item["category"])):
            continue
        # Keep editorial notes, source page URLs and observation timestamps private.
        safe = dict(item, description="", cover=item["cover"] if public_url(item["cover"]) else "")
        entries.append(vod(safe))
        title, group = _playlist_text(item["title"]), _playlist_text(item["category"])
        playlist.extend([f'#EXTINF:-1 group-title="{group}",{title}', item["url"]])
    if not entries:
        return {}, 0
    files["discovery.m3u"] = ("\n".join(playlist) + "\n").encode()
    files["catalog.json"] = encode({"list": entries})
    if len(files["catalog.json"]) > 4 * 1024 * 1024:
        raise ValueError("片库超过 X3 的 4 MiB 限额，请缩小收录范围")
    discovered = {"lives": [{"name": "发现片库", "type": 0, "url": base + "/discovery.m3u"}]}
    if adapter:
        discovered["sites"] = [{"key": "discovery_static", "name": "发现片库", "type": 3,
                                "api": f"{raw}/{adapter}/player/py_discovery.py",
                                "ext": base + "/catalog.json", "searchable": 1, "quickSearch": 1,
                                "filterable": 0, "playUrl": ""}]
    return discovered, len(entries)


def render(repository, items, records, adapter=None):
    """Inputs are an already re-authorized Catalog.snapshot(), never arbitrary files."""
    raw = raw_base(repository)
    if adapter is not None and (not isinstance(adapter, str) or not re.fullmatch("[0-9a-f]{40}", adapter)):
        raise ValueError("adapter_commit 必须为空或为审阅过的完整提交号")
    files = {}
    lines = [clean for r in records if (clean := _clean_line(r)) is not None]
    library, count = _discovered(items, raw, adapter, files)
    merged = merge_config(library, lines)
    if not merged["sites"] and not merged["lives"]:
        raise ValueError("没有可公开的有效站点或直播列表，保留线上版本")
    for record in lines:
        files[line_path(record).lstrip("/")] = encode(merge_config({}, [record]))
    files["config.json"] = encode(merged)
    # Compatibility alias. Static hosting cannot handle the LAN server's /api/<source> queries.
    files["sites.json"] = files["config.json"]
    files["duo.json"] = encode(index(raw + "/publish", lines))
    if any(len(data) > 4 * 1024 * 1024 for data in files.values()):
        raise ValueError("单个静态文件超过 4 MiB，停止发布")
    stats = {k: len(merged[k]) for k in ("sites", "lives", "parses")}
    stats.update(videos=count, lines=len(lines), excluded_lines=len(records) - len(lines),
                 excluded_videos=len(items) - count)
    return files, stats


def check_change(previous, current):
    """Keep a transient bad crawl from destroying the active feed, even on a fresh clone."""
    if previous is None:
        return
    old = json.loads(previous)
    new = json.loads(current)
    for kind in ("sites", "lives"):
        if len(new[kind]) * 2 < len(old[kind]):
            raise ValueError(f"{kind} 数量比线上减少超过一半，已停止发布，请检查来源和网络")

    def has_library(doc):
        return any(urlsplit(item.get("url", "")).path.endswith("/publish/discovery.m3u")
                   for item in doc["lives"])

    if has_library(old) and not has_library(new):
        raise ValueError("发现片库意外消失，请检查小毛的本地状态目录和发现来源")
