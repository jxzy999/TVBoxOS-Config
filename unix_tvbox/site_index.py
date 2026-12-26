"""Build a local lookup for TVBox X3 1.1.6 performance logs. No network or plugin execution."""

import argparse
import csv
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

from . import sources

_TRIM = "".join(map(chr, range(33)))  # Java String.trim()


def identifier(site):
    """Match ApiConfig and VodTrace. Multiple rows can deliberately share one tag."""
    key = site.get("key")
    kind = site.get("type")
    if isinstance(kind, str) and kind.isascii() and kind.isdecimal() and len(kind) <= 9:
        kind = int(kind)
    if type(kind) is not int or not 0 <= kind <= 2147483647:
        return None
    fields = [key, site.get("api"), site.get("name", key)]
    if not all(isinstance(f, str) for f in fields):
        return None
    parts = ["x3-site-v1", str(kind), *(f.strip(_TRIM) for f in fields)]
    if not parts[2] or any("\0" in f or len(f.encode("utf-16le")) > 16384 for f in parts):
        return None
    return hashlib.sha256(("\0".join(parts) + "\0").encode()).hexdigest()[:24]


def build(records):
    rows = []
    missing = 0
    for source in records:
        if source.kind != "sites":
            continue
        tag = identifier(source.item)
        if not tag:
            missing += 1
            continue
        rows.append((tag, source.id))
    counts = Counter(k for k, _ in rows)
    return rows, dict(
        mapped=len(rows),
        skipped=missing,
        tags=len(counts),
        unique=sum(n == 1 for n in counts.values()),
        ambiguous=sum(n > 1 for n in counts.values()),
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=Path)
    p.add_argument("--snapshot", type=Path)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args(argv)
    if not args.snapshot:
        # Read a single config. Never fetch linked repositories for attribution.
        from discovery.upstream import _document

        if args.config.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Configuration exceeds 8 MiB")
        doc = _document(args.config.read_bytes())
        if not isinstance(doc, dict) or doc.get("urls") or not doc.get("sites"):
            raise ValueError("Provide a single TVBox configuration or use --snapshot")
    rows, summary = build(sources.load(args.config, None, args.snapshot)[0])
    if not rows:
        raise ValueError("No indexable sites")
    with os.fdopen(
        os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8", newline=""
    ) as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["siteId", "id"])
        writer.writerows(rows)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
