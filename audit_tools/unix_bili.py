"""Reproduce the category and filter part of Bili-type TVBox rules without a VM.

Read public category arrays, not account fields. No script, signing, video playback, or cookies.
"""

import argparse
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.robotparser import RobotFileParser

from discovery.drive import drive_class
from discovery.network import _AGENT, _address, _request
from discovery.public_urls import public_url
from discovery.upstream import _document

from .origin_probe import config_records, fetch_config
from .stage import inventory, sha
from .unix_probe import WORKERS, Pace

HOST = "https://search.bilibili.com"
ADDRESSES = {"pizazz.us.ci", "nos.netease.com", "storage.7x24cc.com"}
REVIEWED = "d926ae44be10bfdf8dd274be17bcfcc0b4a35c18c90ec945bc4fce4570ede7f2"


def sites(work):
    return {
        sid: (item, digest)
        for sid, k, item, digest, pkg in inventory(work)
        if k == "sites"
        and item.get("type") == 3
        and "bili" in item["api"].lower()
        and not drive_class(item)
    }


def plan(records, known):
    sources = defaultdict(list)
    for sid, (item, _) in records.items():
        if sid in known:
            continue
        ext = item.get("ext")
        url = ext.get("json") if isinstance(ext, dict) else None
        if not url or not public_url(url) or drive_class({"url": url}):
            continue
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.hostname in ADDRESSES
            and not parts.query
            and not parts.port
            and not parts.fragment
            and parts.path.endswith((".json", ".txt"))
        ):
            sources[_address(url)[1]].append(sid)
    return sorted(sources.items())


def supplement(jobs, dest):
    digest = sha(json.dumps(jobs, separators=(",", ":")).encode())
    if digest != REVIEWED:
        raise ValueError(
            "Changed public configuration list. Review before enabling requests. "
            + digest
        )
    groups = defaultdict(list)
    for url, ids in jobs:
        groups[urlsplit(url).hostname].append((url, ids))
    dest.mkdir(mode=0o700)

    def batch(group):
        pace = Pace()
        return [pace.call(fetch_config, url, ids, dest)[0] for url, ids in group]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        rows = [r for g in pool.map(batch, groups.values()) for r in g]
    (dest / "configs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return {sid: (r, None) for r in rows for sid in r["ids"]}


def home(doc):
    """Build the filter map only from categories in this provider's JSON."""
    if not isinstance(doc, dict):
        return {}
    groups = doc.get("class") or doc.get("classes")
    filters = doc.get("filters") or doc.get("filter")
    if not isinstance(groups, list):
        return {}
    result = {}
    for row in groups:
        if not isinstance(row, dict):
            continue
        title = row.get("type_name")
        key = row.get("type_id")
        if not isinstance(title, str) or type(key) not in (str, int):
            continue
        key = str(key).strip()
        if (
            not title.strip()
            or not key
            or len(key) > 80
            or drive_class({"name": title + " " + key})
            or re.search(
                r"登录|登陆|授权|账户|历史|收藏|配置|扫码|会员|cookie|token|peizhi|https?:|[?@=\\]",
                title + " " + key,
                re.IGNORECASE,
            )
        ):
            continue
        flags = filters.get(key, []) if isinstance(filters, dict) else []
        result[key] = set()
        if isinstance(flags, list):
            for field in flags:
                if isinstance(field, dict) and field.get("key") in (
                    "duration",
                    "order",
                    "tid",
                    "page",
                    "type",
                ):
                    values = field.get("value", [])
                    if isinstance(values, list) and any(
                        isinstance(e, dict) and "v" in e for e in values
                    ):
                        result[key].add(field["key"])
    return result


def category(keyword):
    if not re.fullmatch(r"[\u4e00-\u9fff]{2,15}", keyword):
        return None
    return HOST + "/all?" + urlencode({"keyword": keyword})


def query(labels):
    # One policy check for this origin. Stop the entire batch at a login wall, block or redirect.
    results = {}
    policy = RobotFileParser()
    try:
        code, _, raw = _request(HOST + "/robots.txt", 8, 512 * 1024)
        if code != 200:
            return {s: ("POLICY_UNKNOWN", 0) for s in labels}
        policy.parse(raw.decode("utf-8-sig", errors="replace").splitlines())
    except OSError:
        return {s: ("POLICY_UNKNOWN", 0) for s in labels}
    pace = Pace()
    stop = False
    for label in sorted(set(labels)):
        address = category(label)
        if not address or not policy.can_fetch(_AGENT, address):
            result = ("POLICY_EXCLUDED", 0)
        elif stop:
            result = ("BATCH_STOPPED", 0)
        else:
            try:
                (code, _, raw), _ = pace.call(_request, address, 8, 2 * 1024 * 1024)
                ids = (
                    set(re.findall(rb'/video/(BV[0-9a-zA-Z]{10})(?=[/?#"]|$)', raw))
                    if code == 200
                    else set()
                )
                result = (
                    "PUBLIC_VIDEO_LINKS" if ids else "HTTP_" + str(code),
                    len(ids),
                )
                if code != 200 or not ids:
                    stop = True
            except OSError:
                result = ("REQUEST_FAILED", 0)
                stop = True
        results[label] = result
    return results


def run(work, configs, out, online=False):
    records = sites(work)
    known = config_records(work, configs)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    jobs = plan(records, known)
    if online:
        known.update(supplement(jobs, out / "more"))
    rows = []
    labels = {}
    categories = set()
    for sid, (_, h) in records.items():
        meta = known.get(sid, ({}, None))[0]
        row = {
            "id": sid,
            "hash": h,
            "status": meta.get("status", "NO_PUBLIC_CATEGORY_DOC"),
            "groups": 0,
            "filters": 0,
        }
        if meta.get("status") == "JSON":
            digest = meta["sha256"]
            if not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("Bad rule digest")
            path = configs / digest
            data = (path if path.is_file() else out / "more" / digest).read_bytes()
            if sha(data) != digest:
                raise ValueError("Rule content changed")
            doc = _document(data)
            groups = home(doc)
            row.update(
                status="HOME_CATEGORIES" if groups else "NO_USABLE_CATEGORIES",
                digest=digest,
                groups=len(groups),
                filters=sum(bool(v) for v in groups.values()),
            )
            categories.update(groups)
            key = next((k for k in groups if category(k)), None)
            if key:
                labels[sid] = key
        rows.append(row)
    checks = query(labels.values()) if online and labels else {}
    for row in rows:
        if row["id"] in labels:
            row["listing"], row["links"] = checks.get(labels[row["id"]], ("OFFLINE", 0))
    stats = {
        "sites": len(rows),
        "groups": sum(r["groups"] for r in rows),
        "uniqueIds": len(categories),
        "status": Counter(r["status"] for r in rows),
        "listing": Counter(r["listing"] for r in rows if "listing" in r),
    }
    (out / "rows.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)
    )
    (out / "summary.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["work", "configs", "out"]:
        parser.add_argument(name, type=Path)
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    print(run(args.work, args.configs, args.out, args.online))
