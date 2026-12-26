"""Summarize the selected files in a private discovery directory, with no HTTP requests."""

from __future__ import annotations

import argparse
import gzip
import json
import os
import time
from collections import Counter
from pathlib import Path

from .fetch import LIMIT, Archive
from .inventory import LABS, directory_rows
from .labs import Client
from .ledger import iso, write
from .roots import git_blob_id, select


def github(work, archive, per_repo):
    entries = directory_rows(work, "github.com")
    path = work / "projects.json"
    order = json.loads(path.read_bytes()) if path.is_file() else []
    selected = select(work / "trees", order, per_repo)
    files = Counter()
    earlier = Counter()
    missing = 0
    for row in selected:
        oid = row["blob"]
        meta = work / "blobs" / (oid + ".json")
        if meta.is_file():
            state = json.loads(meta.read_bytes())["state"]
            if state == "OK":
                with gzip.open(meta.with_suffix(".gz"), "rb") as f:
                    body = f.read(LIMIT + 1)
                if len(body) != row["size"] or git_blob_id(body) != oid:
                    raise ValueError("local Git object disagrees with public directory")
            files[state] += 1
        elif archive.path(row["url"]).is_file():
            # A response at a URL need not be the same snapshot as the Git directory.
            result = archive.record(row["url"])
            state = result["status"]
            if state == "OK" and git_blob_id(archive.read(result)) != oid:
                state = "CHANGED"
            earlier[state] += 1
        else:
            missing += 1
    return {
        "projects": len(entries),
        "per_project_limit": per_repo,
        "selected_before_deduplication": sum(r["copies"] for r in selected),
        "unique_objects": len(selected),
        "git_download": dict(sorted(files.items())),
        "already_checked_at_url": dict(sorted(earlier.items())),
        "unread": missing,
    }


def coverage(work, *, per_repo=24):
    if not (work / "work" / "records").is_dir() or not (work / "work" / "docs").is_dir():
        raise ValueError("expected discovery workspace with local document records")
    archive = Archive(work / "work")
    platforms = {}
    if (work / "trees").is_dir():
        platforms["github.com"] = github(work, archive, per_repo)
    for host, name in LABS.items():
        if not (work / (name + "-trees")).is_dir():
            continue
        client = Client(host, work)
        jobs = list(client.plan(archive, new_content=True))
        counts = Counter(state for _, _, state in jobs)
        projects = directory_rows(work, host)
        platforms[host] = {
            "projects": len(projects),
            "directories_pending": sum(str(r["state"]) in {"PENDING", "429", "HTTP_429"} for r in projects),
            "per_project_limit": 24,
            "unique_objects": len(jobs),
            "results": dict(sorted(counts.items())),
            "unread_or_deferred": counts["NEW"] + counts["RETRY"],
        }
    if not platforms:
        raise ValueError("no directory records")
    return {
        "date_utc": iso(time.time()),
        "scope": "按平台和 Git 文件编号去重。文件取得记录不代表可用线路。跨平台同内容副本未据此判为可达。",
        "platforms": platforms,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--per-repo", default=24, type=int, help="same GitHub limit as multi.bootstrap")
    parser.add_argument("--out", type=Path, help="optional JSON receipt")
    args = parser.parse_args()
    if not 1 <= args.per_repo <= 100:
        parser.error("per-repo must be between 1 and 100")
    os.umask(0o077)
    report = coverage(args.work, per_repo=args.per_repo)
    if args.out:
        write(args.out, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
