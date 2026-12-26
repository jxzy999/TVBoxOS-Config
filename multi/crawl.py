"""Bounded expansion of explicitly listed public TVBox subscription documents."""

from __future__ import annotations

import gzip
import json
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from .documents import parse
from .fetch import LIMIT, Archive, text
from .urls import DATA_HOSTS, canon


def read_seeds(path):
    seeds = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        url = canon(line, readme=True)
        if not url:
            raise ValueError(f"invalid public seed on line {number}")
        seeds.append(url)
    if not seeds:
        raise ValueError("empty seed set")
    return list(dict.fromkeys(seeds))


def import_blobs(archive, folder):
    """Re-use identity-checked GitHub files already downloaded during discovery."""
    for p in sorted(Path(folder).glob("*.json")):
        rec = json.loads(p.read_bytes())
        if rec["state"] != "OK":
            continue
        url = canon(rec["url"], readme=True)
        if not url:
            continue
        if not archive.path(url).exists():
            with gzip.open(p.with_suffix(".gz"), "rb") as f:
                b = f.read(LIMIT + 1)
            if not text(b):
                continue
            archive.save(url, "OK", b, observed=rec["at"])
        yield url


def collect(archive: Archive, seeds, *, pull=None, depth=5, limit=18000, per_host=200):
    """Walk breadth-first, always following relative references at their actual base.

    The archive belongs to just one cycle. Reusing it in the same cycle is
    intentional. New cycles must use an empty directory to fetch latest bytes.
    """
    queue = {}
    for url in sorted(set(seeds)):
        if not url or canon(url, readme=True) != url:
            raise ValueError("unsafe or non-canonical seed")
        queue[url] = ("", "")
    if depth < 0 or len(queue) > limit:
        raise ValueError("invalid depth or seed count exceeds budget")
    edges = defaultdict(list)
    records = {}
    stats = Counter()
    hosts = Counter()
    if pull and archive.root != pull.archive.root:
        raise ValueError("different download and read archives")
    for level in range(depth + 1):
        if not queue:
            break
        pending = {}
        for url in sorted(queue):
            host = urlsplit(url).hostname
            if host not in DATA_HOSTS and hosts[host] >= per_host:
                stats["over_host_budget"] += 1
                continue
            hosts[host] += 1
            pending[url] = queue[url]
        if pull:
            pull.fetch(pending)
        reserved = len(records) + len(pending)
        queue = {}
        for url, (parent, name) in pending.items():
            r = (
                archive.record(url)
                if archive.path(url).exists()
                else dict(url=url, status="DEFERRED" if pull else "MISSING", at=int(time.time()))
            )
            if r.get("target") and canon(r["target"]) != r["target"]:
                r = dict(url=url, status="UNSAFE_REDIRECT", at=r["at"])
            records[url] = dict(r, parent=parent, label=name, depth=level)
            if r["status"] != "OK":
                continue
            cfg = parse(r, archive.read(r))
            records[url]["kind"] = cfg.state
            stats["blocked_references"] += cfg.blocked
            for label, child in cfg.children:
                edges[url].append(child)
                if child in pending or child in records or child in queue:
                    stats["duplicate_references"] += 1
                    obj = records.get(child)
                    if label and obj and not obj["label"]:
                        obj["label"] = label
                    continue
                if level == depth:
                    stats["over_depth"] += 1
                    continue
                if len(queue) + reserved >= limit:
                    stats["over_budget"] += 1
                    continue
                queue[child] = (url, label)
        stats["levels"] = level + 1
        if pull:
            print("level", level, "visited", len(records), "pending", len(queue), flush=True)
    stats["documents"] = len(records)
    stats["links"] = sum(map(len, edges.values()))
    return records, dict(edges), dict(stats)
