"""Compare the public discovery tables and refresh inputs offline. Never fetch or publish."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from .crawl import read_seeds
from .fetch import Archive
from .inventory import HEADER, HERE, LABS, public_root
from .ledger import iso, project, source_id
from .register import ADDITION_HEADER, contribution
from .verify import require


def table(path, header):
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f, strict=True)
        require(next(rows, None) == header, f"wrong header in {path.name}")
        for i, row in enumerate(rows, 2):
            require(
                len(row) == len(header) and not any(v.lstrip().startswith(("=", "+", "-", "@")) for v in row),
                f"invalid {path.name} row {i}",
            )
            yield row


def stamp(text, latest):
    require(text and text.endswith("Z"), "missing UTC time")
    t = datetime.fromisoformat(text).timestamp()
    require(iso(t) == text and 0 < t <= latest, "inconsistent UTC time")
    return t


def review(folder=HERE, *, baseline=None, archive=None):
    data = json.loads((folder / "discovery.json").read_bytes())
    end = stamp(data["date_utc"], float("inf"))
    path = folder / "seeds.txt"
    seeds = read_seeds(path)
    raw = (s.strip() for s in path.read_text(encoding="utf-8-sig").splitlines())
    require(seeds == [s for s in raw if s and not s.startswith("#")], "duplicate or non-canonical entry")
    counts = Counter(project(u) for u in seeds)
    require(len(seeds) == data["seed_documents"], "seed count changed")
    require(len(counts) == data["seed_projects_or_hosts"], "source count changed")

    ids = set()
    states = defaultdict(Counter)
    hits = Counter()
    redacted = 0
    for row in table(folder / "upstreams.csv", HEADER):
        key, host, url, branch, state, files, roots, at, old, prior = row
        require(re.fullmatch("[a-f0-9]{18}", key) and key not in ids, "duplicate or invalid project")
        ids.add(key)
        require(host in {"github.com", *LABS} and files.isdecimal() and roots.isdecimal(), "invalid project")
        if url:
            base = "https://" + host + "/"
            repo = url.removeprefix(base)
            name = host + "/" + repo.lower()
            require(url.startswith(base) and public_root(host, repo, branch), "invalid project URL")
            require(key == source_id(name) and int(roots) == counts[name], "project seed mismatch")
        else:
            require(not branch, "incomplete project redaction")
            redacted += 1
        require(bool(at) == (state != "PENDING") and bool(old) == bool(prior), "missing directory evidence")
        if prior:
            stamp(prior, stamp(at, end))
        elif at:
            stamp(at, end)
        states[host][state] += 1
        hits[host] += int(int(files) > 0)
    require(len(ids) == data["projects"] and redacted == data["project_aliases_redacted"], "project count")
    require(set(states) == set(data["platforms"]), "unexpected platform")
    for host, statuses in states.items():
        report = data["platforms"][host]
        require(
            statuses.total() == report["candidate_projects"]
            and dict(statuses) == report["directory_status"]
            and hits[host] == report["candidate_files_found_in"],
            "incorrect platform totals",
        )

    added = []
    for row in table(folder / "additions.csv", ADDITION_HEADER):
        key, at, kind, name, links, vod, live, digest, url, _ = row
        stamp(at, end)
        require(key == source_id(url) and name == project(url), "incorrect document identity")
        require(kind in {"INDEX", "SITES", "LIVE", "README", "LINKS"}, "unexpected document type")
        require(re.fullmatch("[a-f0-9]{64}", digest), "invalid document digest")
        require(all(x.isdecimal() for x in (links, vod, live)), "bad declaration count")
        if archive is not None:
            require(row == list(map(str, contribution(archive, url))), "local document evidence changed")
        added.append(url)
    n = len(seeds) - len(added)
    require(0 <= n and seeds[n:] == sorted(set(added)) == added, "missing or duplicate additions")
    if baseline is not None:
        require(read_seeds(baseline) == seeds[:n], "baseline changed")
    return {"projects": len(ids), "seeds": len(seeds), "additions": len(added), "baseline": n}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=HERE)
    parser.add_argument("--baseline", type=Path, help="earlier seeds.txt to compare with the current roster")
    parser.add_argument("--archive", type=Path, help="original private work/ directory to replay additions")
    args = parser.parse_args()
    if args.archive and not all((args.archive / part).is_dir() for part in ("records", "docs")):
        parser.error("expected original download archive with records/ and docs/")
    print(
        review(args.folder, baseline=args.baseline, archive=Archive(args.archive) if args.archive else None)
    )
