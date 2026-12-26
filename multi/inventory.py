"""Offline search inventory. Separate candidate projects from actual feed contributions."""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from pathlib import Path

from .crawl import read_seeds
from .ledger import csvfile, iso, project, source_id, write
from .roots import rank
from .urls import canon

LABS = {"gitlab.com": "gitlab", "jihulab.com": "jihu"}
HERE = Path(__file__).resolve().parent
REPO = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+")
BRANCH = re.compile(r"[A-Za-z0-9._-]+")
HEADER = [
    "项目编号",
    "托管平台",
    "公开项目地址",
    "读取分支",
    "目录状态",
    "候选文件数",
    "当前刷新起点数",
    "目录记录 UTC",
    "上次目录状态",
    "上次目录记录 UTC",
]


def directory_record(path):
    record = json.loads(path.read_bytes())
    # Historical scanner batches stored the receipt time only on the file.
    record.setdefault("at", int(path.stat().st_mtime))
    return record


def public_root(host, repo, branch):
    if (
        not isinstance(repo, str)
        or not REPO.fullmatch(repo)
        or not isinstance(branch, str)
        or not BRANCH.fullmatch(branch)
    ):
        return ""
    base = "https://" + ("raw.githubusercontent.com" if host == "github.com" else host)
    path = "/" if host == "github.com" else "/-/raw/"
    return canon(base + "/" + repo + path + branch + "/README.md", readme=True)


def pages(work, host):
    name = host.split(".")[0]
    projects = {}
    for path in sorted(work.glob(name + "*.json")):
        if not re.fullmatch(name + r"\d*\.json", path.name):
            continue
        for row in json.loads(path.read_bytes()):
            if (
                type(row.get("id")) is int
                and row["id"] > 0
                and row.get("repo")
                and "deletion_scheduled" not in row["repo"]
            ):
                projects[row["id"]] = row
    return projects


def directory_rows(work, host):
    # GitHub's scanner stores one result per attempted project. The optional search
    # list lets us retain projects it has not reached yet.
    if host == "github.com":
        docs = {}
        manifest = work / "projects.json"
        if manifest.is_file():
            for row in json.loads(manifest.read_bytes()):
                docs[row["repo"].casefold()] = dict(row, state="PENDING")
        for path in sorted((work / "trees").glob("*.json")):
            row = directory_record(path)
            docs[row["repo"].casefold()] = row
        return list(docs.values())
    folder = work / (LABS[host] + "-trees")
    documents = {i: dict(row, state="PENDING") for i, row in pages(work, host).items()}
    for p in folder.glob("*.json"):
        r = directory_record(p)
        if r.get("id") in documents:
            documents[r["id"]] = r
    return list(documents.values())


def inventory(work, seeds, out, *, now=None):
    seed_counts = Counter(project(u) for u in seeds)
    platform_counts = {}
    rows = []
    for host in ["github.com", *LABS]:
        docs = directory_rows(work, host)
        if not docs:
            continue
        states = Counter()
        hits = 0
        for r in sorted(docs, key=lambda x: x["repo"].casefold()):
            repo = r["repo"]
            key = host + "/" + repo.lower()
            state = r["state"]
            branch = r.get("branch") or "main"
            valid = public_root(host, repo, branch)
            if state == "OK" and r.get("truncated"):
                state = "ROOT_ONLY"
            if state.isnumeric():
                state = "HTTP_" + state
            n = sum(rank(t[0], t[2] if len(t) > 2 else 300) is not None for t in r.get("files", []))
            states[state] += 1
            hits += int(n > 0)
            rows.append(
                (
                    source_id(key),
                    host,
                    "https://" + host + "/" + repo if valid else "",
                    branch if valid else "",
                    state,
                    n,
                    seed_counts.get(key, 0),
                    iso(r.get("at")),
                    r.get("previous_status", ""),
                    iso(r.get("previous_recorded")),
                )
            )
        platform_counts[host] = dict(
            candidate_projects=len(docs),
            directory_status=dict(sorted(states.items())),
            candidate_files_found_in=hits,
        )
    if not rows:
        raise ValueError("no candidate directories; previous report preserved")
    report = dict(
        date_utc=iso(now or time.time()),
        scope="公开项目搜索。只统计候选目录，不代表配置有效或视频可播。",
        projects=len(rows),
        platforms=platform_counts,
        seed_documents=len(seeds),
        seed_projects_or_hosts=len(seed_counts),
        project_aliases_redacted=sum(not r[2] for r in rows),
    )
    csvfile(out / "upstreams.csv", HEADER, rows)
    write(out / "discovery.json", report)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("work", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--seeds", type=Path, default=HERE / "seeds.txt")
    args = ap.parse_args()
    result = inventory(args.work, read_seeds(args.seeds), args.out)
    print(result["projects"], "candidate projects,", result["seed_documents"], "refresh seeds")


if __name__ == "__main__":
    main()
