"""One-off public project discovery and seed curation, separate from each 3-day refresh."""

from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode

from .crawl import import_blobs, read_seeds
from .discover import _AGENT, _NAME, NoRedirect
from .documents import parse
from .fetch import Archive
from .inventory import LABS
from .ledger import csvfile, good_paths, iso, previous_checks, project, source_id, write
from .urls import canon

QUERIES = ("TVBox 多仓", "TVBox 接口", "影视仓 多仓", "TVBox 配置", "猫影视 接口")
DEFAULT = Path(__file__).with_name("seeds.txt")


def repositories(items):
    for item in items:
        if (
            not isinstance(item, dict)
            or item.get("private") is not False
            or item.get("archived")
            or item.get("disabled")
            or item.get("visibility", "public") != "public"
        ):
            continue
        name = item.get("full_name", "")
        branch = item.get("default_branch", "")
        if (
            not isinstance(name, str)
            or not _NAME.fullmatch(name)
            or not isinstance(branch, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", branch)
        ):
            continue
        if canon(f"https://raw.githubusercontent.com/{name}/{branch}/README.md", readme=True):
            yield dict(repo=name, branch=branch)


def search(queries, dest):
    """Use only GitHub's public API; respect the anonymous allowance and pause on refusal."""
    found = {}
    opener = urllib.request.build_opener(NoRedirect)
    for i, term in enumerate(queries):
        if i:
            time.sleep(6.2)
        url = "https://api.github.com/search/repositories?" + urlencode(
            dict(q=term + " is:public archived:false", per_page=100, sort="updated")
        )
        req = urllib.request.Request(
            url, headers={"User-Agent": _AGENT, "Accept": "application/vnd.github+json"}
        )
        try:
            with opener.open(req, timeout=20) as r:
                entries = json.loads(r.read(4 * 1024 * 1024))["items"]
                for repo in repositories(entries):
                    found.setdefault(repo["repo"].casefold(), repo)
                if r.headers.get("X-RateLimit-Remaining") == "0":
                    break
        except urllib.error.HTTPError as e:
            print("public project search paused", e.code)
            break
    if not found:
        raise ValueError("no public repositories returned; previous project list left intact")
    write(dest, list(found.values()))
    print(len(found), "public repositories")


def candidates(archive, urls):
    """Promote explicit subscription data, never an arbitrary page or an unparsed body."""
    for url in sorted(set(urls)):
        if not url or url != canon(url, readme=True) or not archive.path(url).is_file():
            continue
        r = archive.record(url)
        if r["status"] != "OK":
            continue
        cfg = parse(r, archive.read(r))
        if cfg.state in {"INDEX", "SITES", "LIVE"} or (cfg.state in {"LINKS", "README"} and cfg.children):
            yield cfg.state, url


def expanded_candidates(archive, urls):
    """Rebuild a review list from a completed local traversal without new HTTP calls."""
    records, edges = {}, {}
    for row in archive.records():
        url = row["url"]
        if row["status"] != "OK" or not url or canon(url, readme=True) != url:
            continue
        if row.get("target") and canon(row["target"]) != row["target"]:
            continue
        cfg = parse(row, archive.read(row))
        records[url] = {"kind": cfg.state}
        if cfg.children:
            edges[url] = [child for _, child in cfg.children]
    productive = good_paths(records, edges)
    for url, row in sorted(records.items()):
        kind = row["kind"]
        if (
            kind == "INDEX"
            or (kind in {"SITES", "LIVE"} and url in urls)
            or (kind in {"LINKS", "README"} and url in productive)
        ):
            yield kind, url


def write_seeds(path, manual, extra):
    fixed = list(dict.fromkeys(manual))
    additions = sorted(set(extra) - set(fixed))
    urls = fixed + additions
    if not urls or not all(u and canon(u, readme=True) == u for u in urls):
        raise ValueError("invalid or missing seed")
    head = ["# TVBox 公开订阅起点。每行一个 URL。仅解析文本。"]
    if fixed:
        head.append("# 已登记的入口")
        head.extend(fixed)
    if additions:
        head.extend(["", "# 本批新增的公开入口", *additions])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(head) + "\n", encoding="utf-8")
    return len(urls)


def changes(path, archive, prior, selected):
    """Record additions relative to a specific reviewed list, without republishing."""
    new = sorted({url for _, url in selected} - set(prior))
    rows = []
    for url in new:
        row = archive.record(url)
        if not url or url != canon(url, readme=True) or row["status"] != "OK":
            raise ValueError("unconfirmed new entry")
        cfg = parse(row, archive.read(row))
        rows.append(
            (
                source_id(url),
                iso(row["at"]),
                cfg.state,
                project(url),
                len(cfg.children),
                len(cfg.providers),
                len(cfg.live),
                row["sha"],
                url,
                previous_checks(row),
            )
        )
    csvfile(
        path,
        [
            "文档编号",
            "文本取得 UTC",
            "文档类型",
            "项目或域名",
            "直接引用数",
            "点播声明数",
            "直播声明数",
            "原文 SHA-256",
            "公开文档地址",
            "本轮更早检查 UTC 与状态",
        ],
        rows,
    )
    return len(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)
    sp = sub.add_parser("search", help="optional public GitHub project search")
    sp.add_argument("dest", type=Path)
    sp.add_argument("--query", action="append")
    reg = sub.add_parser("merge", help="add parsed GitHub or GitLab data files to an existing seed list")
    reg.add_argument("work", type=Path)
    reg.add_argument("dest", type=Path)
    reg.add_argument("--seeds", type=Path, default=DEFAULT)
    reg.add_argument("--additions", type=Path, help="optional CSV listing only new subscription documents")
    reg.add_argument(
        "--expanded",
        action="store_true",
        help="use the local traversal to include nested indexes and filter plain link lists",
    )
    args = p.parse_args()
    os.umask(0o077)
    if args.mode == "search":
        return search(args.query or QUERIES, args.dest)
    if args.work.resolve().is_relative_to(DEFAULT.parent.parent):
        p.error("store private downloads outside Git")
    if args.additions and (
        args.additions.suffix != ".csv"
        or args.additions.resolve() in {args.dest.resolve(), args.seeds.resolve()}
    ):
        p.error("choose a separate CSV file for --additions")
    archive = Archive(args.work / "work")
    urls = set(import_blobs(archive, args.work / "blobs"))
    for prefix in LABS.values():
        path = args.work / (prefix + "-links.txt")
        if path.is_file() and path.stat().st_size:
            urls.update(read_seeds(path))
    selection = expanded_candidates if args.expanded else candidates
    active = list(selection(archive, urls))
    print(Counter(t for t, u in active))
    if not active:
        raise ValueError("no usable candidate file")
    existing = read_seeds(args.seeds)
    if args.additions:
        print(changes(args.additions, archive, existing, active), "new documents")
    print(write_seeds(args.dest, existing, (u for t, u in active)), "seed documents")


if __name__ == "__main__":
    main()
