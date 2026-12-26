"""Cross-check selected TXT references against public Git metadata. Never change the feed."""

import argparse
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .fetch import LIMIT, text
from .ledger import csvfile, iso, read_lines
from .live import ListReader, inspect_list, playlist, ready

HEADER = [
    "公开清单地址",
    "对照结果",
    "直接读取结果",
    "直接检查 UTC",
    "Git 文件抽样",
    "文件样本地址数",
    "文件检查 UTC",
    "取样方式",
    "样本字节数",
    "Git 文件对象",
]


def prefix(work, sha, size):
    """Prefer the Git object already downloaded during discovery."""
    stem = work / "blobs" / sha
    meta = stem.with_suffix(".json")
    if meta.is_file() and (row := json.loads(meta.read_bytes()))["state"] == "OK":
        with gzip.open(stem.with_suffix(".gz"), "rb") as f:
            body = f.read(LIMIT + 1)
        if not text(body) or len(body) != size:
            raise ValueError("unexpected Git payload")
        git_id = hashlib.sha1(b"blob " + str(size).encode() + b"\0" + body, usedforsecurity=False).hexdigest()
        if git_id != sha:
            raise ValueError("Git payload does not match public directory")
        return body[: ListReader.prefix], row["at"], "同轮 Git 文件开头"
    # Optional trusted file-reader export. A sample alone cannot authenticate
    # a complete object. Match the provider's returned ID with the public tree.
    path = work / "git-prefixes" / (sha + ".json")
    if path.is_file() and path.stat().st_size <= 512 * 1024:
        record = json.loads(path.read_bytes())
        if record["sha"] != sha or not isinstance(record["sample"], str):
            raise ValueError("sample does not match public directory")
        raw = record["sample"].encode("utf-8")[: ListReader.prefix]
        if not text(raw):
            raise ValueError("invalid text sample")
        return raw, record["at"], "公开文件前 100 行"
    return None


def compare(work, feed):
    refs = defaultdict(dict)
    for row in read_lines(feed / "ledger/live.jsonl"):
        u = row["url"]
        parts = urlsplit(u)
        if parts.hostname != "raw.githubusercontent.com" or not u.endswith(".txt") or playlist(u) != u:
            continue
        owner, repo, branch, name = unquote(parts.path[1:]).split("/", 3)
        key = ((owner + "/" + repo).casefold(), branch, name)
        refs[key][u] = row
    seen = set()
    samples = {}
    for path in sorted((work / "trees").glob("*.json")):
        tree = json.loads(path.read_bytes())
        if tree["state"] != "OK":
            continue
        for name, sha, size in tree["files"]:
            matching = refs.get((tree["repo"].casefold(), tree["branch"], name))
            if not matching or not re.fullmatch("[0-9a-f]{40}", sha):
                continue
            if sha not in samples:
                src = prefix(work, sha, size)
                if src:
                    raw, at, method = src
                    samples[sha] = (*inspect_list(raw), at, method, len(raw))
                else:
                    samples[sha] = None
            if not samples[sha]:
                continue
            status, count, at, method, length = samples[sha]
            for u, row in matching.items():
                if u in seen:
                    raise ValueError("multiple Git objects for one reference")
                seen.add(u)
                if ready(row):
                    flag = "两处均有清单" if count >= 2 else "仅直接读取有清单"
                else:
                    flag = "仅仓库有清单" if count >= 2 else "均未确认"
                yield (u, flag, row["status"], iso(row["at"]), status, count, iso(at), method, length, sha)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("work", type=Path)
    ap.add_argument("feed", type=Path)
    ap.add_argument("output", type=Path)
    opts = ap.parse_args()
    if opts.output.resolve().is_relative_to(opts.feed.resolve()) or opts.output.suffix != ".csv":
        ap.error("write a separate .csv outside feed")
    rows = sorted(compare(opts.work, opts.feed))
    if not rows:
        ap.error("no matching project data, preserving previous report")
    csvfile(opts.output, HEADER, rows)
    print(len(rows), "references", len({r[-1] for r in rows}), "objects", dict(Counter(r[1] for r in rows)))


if __name__ == "__main__":
    main()
