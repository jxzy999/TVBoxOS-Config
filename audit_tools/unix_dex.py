"""Index TVBox class and method declarations from cached Android packages using only Python.

Read the documented DEX 035–040 header, IDs and class_data_item. Never load a class,
inspect instructions or resolve a network address. Only selected method names are kept.
"""

import argparse
import json
import re
import struct
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from discovery.drive import drive_class

from .stage import inventory, sha

METHODS = {
    name.encode()
    for name in (
        "init",
        "homeContent",
        "homeVideoContent",
        "categoryContent",
        "detailContent",
        "searchContent",
        "playerContent",
    )
}
NAME = re.compile(rb"Lcom/github/catvod/spider/([a-zA-Z0-9_]+)(?:\$[^;]*)?;")
LIMIT = 32 * 1024 * 1024


def declarations(data, requested, methods_filter=METHODS):
    if (
        len(data) < 112
        or len(data) > LIMIT
        or not re.fullmatch(rb"dex\n0(?:3[5789]|40)\x00", data[:8])
    ):
        raise ValueError("Unsupported DEX image")
    if struct.unpack_from("<III", data, 32) != (len(data), 112, 0x12345678):
        raise ValueError("Invalid DEX header")

    def table(pos, width):
        count, start = struct.unpack_from("<II", data, pos)
        if count > 1_000_000 or start + width * count > len(data):
            raise ValueError("Invalid DEX table")

        def entry(i):
            if i >= count:
                raise ValueError("Invalid DEX ID")
            return start + width * i

        return count, entry

    def number(offset):
        return struct.unpack_from("<I", data, offset)[0]

    def integer(offset):
        value = 0
        for i in range(5):
            if offset >= len(data):
                break
            b = data[offset]
            value |= (b & 127) << (i * 7)
            offset += 1
            if b < 128 and value < 2**32:
                return value, offset
        raise ValueError("Invalid ULEB128")

    _, strings = table(56, 4)
    _, types = table(64, 4)
    method_count, methods = table(88, 8)
    count, classes = table(96, 32)

    def string(index):
        _, start = integer(number(strings(index)))
        # Only ASCII provider descriptors and API names are relevant.
        end = data.find(b"\x00", start, start + 512)
        return bytes(data[start:end]) if end >= 0 else b""

    found = {}
    remaining = 2_000_000
    for i in range(count):
        row = classes(i)
        desc = string(number(types(number(row))))
        m = NAME.fullmatch(desc)
        if not m or m[1].decode() not in requested:
            continue
        names = found.setdefault(m[1].decode(), set())
        offset = number(row + 24)
        if not offset:
            continue
        counts = []
        for _ in range(4):
            n, offset = integer(offset)
            counts.append(n)
        remaining -= sum(counts)
        if remaining < 0 or sum(counts[2:]) > method_count:
            raise ValueError("Excessive DEX members")
        for _ in range(2 * sum(counts[:2])):
            _, offset = integer(offset)
        for n in counts[2:]:
            method = 0
            for _ in range(n):
                diff, offset = integer(offset)
                method += diff
                _, offset = integer(offset)
                _, offset = integer(offset)
                name = string(number(methods(method) + 4))
                if name in methods_filter:
                    names.add(name.decode())
    return found


def inspect(path, digest, requested, methods_filter=METHODS):
    if path.stat().st_size > LIMIT or sha(path.read_bytes()) != digest:
        raise ValueError("Package changed")
    with zipfile.ZipFile(path) as z:
        entries = [
            f
            for f in z.infolist()
            if re.fullmatch(r"classes(?:[2-9]|[1-9][0-9]+)?\.dex", f.filename)
        ]
        if (
            not entries
            or len(entries) > 16
            or sum(f.file_size for f in entries) > LIMIT
        ):
            raise ValueError("Unsupported DEX archive")
        result = {}
        for entry in entries:
            for name, methods in declarations(z.read(entry), requested, methods_filter).items():
                result.setdefault(name, set()).update(methods)
        return result


def run(work, out):
    groups = defaultdict(list)
    for sid, k, item, h, pkg in inventory(work):
        if k != "sites" or pkg.get("state") != "DEX" or drive_class(item):
            continue
        digest = pkg["digest"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid digest")
        groups[digest].append((sid, h, item["api"].removeprefix("csp_")))
    if not groups:
        raise ValueError("No DEX packages in the supplied cache")
    rows = []
    for digest, entries in groups.items():
        classes = inspect(work / "deps" / digest, digest, {e[2] for e in entries})
        rows.extend(
            {
                "id": sid,
                "hash": h,
                "dep": digest,
                "entryFound": api in classes,
                "declared": sorted(classes.get(api, ())),
            }
            for sid, h, api in entries
        )
    rows.sort(key=lambda r: r["id"])
    summary = {
        "sites": len(rows),
        "packages": len(groups),
        "found": sum(r["entryFound"] for r in rows),
        "methods": Counter(k for r in rows for k in r["declared"]),
    }
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    (out / "rows.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)
    )
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.work, args.out)))
