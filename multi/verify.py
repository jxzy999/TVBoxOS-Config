"""Offline integrity and privacy checks for the entire generated multi-repository feed."""

from __future__ import annotations

import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from discovery.public_urls import public_entry

from .assemble import GROUPS, PAGE, ROOT, group_name, order, original_entry
from .documents import label, x3_shape
from .ledger import project, read_lines, source_id
from .live import playlist, ready, shortlist
from .report import report
from .search import published_site
from .sites import native
from .urls import canon


def require(value, msg):
    if not value:
        raise ValueError(msg)


def load(p):
    return json.loads(p.read_bytes())


def check_times(row, end):
    stamps = [r["at"] for r in row.get("prior", ())] + [row["at"]]
    require(stamps == sorted(stamps) and 0 <= stamps[0] and stamps[-1] <= end, "inconsistent probe times")


def links(folder, name):
    o = load(folder / name)
    require(isinstance(o, dict) and set(o) == {"urls"} and type(o["urls"]) is list, "bad multi index")
    rows = o["urls"]
    seen = set()
    for row in rows:
        require(
            type(row) is dict
            and set(row) == {"name", "url"}
            and isinstance(row["name"], str)
            and label(row["name"], width=100) == row["name"],
            "unsafe line name",
        )
        u = row["url"]
        require(u and u not in seen, "empty or duplicate URL")
        seen.add(u)
        if u.startswith(ROOT):
            path = u[len(ROOT) :]
            require(
                re.fullmatch(r"lines/cms-[0-9]{3,6}\.json", path) and (folder / path).is_file(),
                "missing or invalid local line",
            )
        else:
            require(u == canon(u), "unsafe public URL")
    return rows


def check(folder: Path, *, summary=None):
    folder = Path(folder)
    require(folder.is_dir() and not folder.is_symlink(), "invalid feed directory")
    require(not any(p.is_symlink() for p in folder.rglob("*")), "symlink in feed")
    ledger = folder / "ledger"
    if summary is None:
        summary = load(ledger / "current.json")
    end = datetime.fromisoformat(summary["completed_at"])
    start = datetime.fromisoformat(summary["started_at"])
    require(start.tzinfo and end.tzinfo and start <= end, "invalid run timestamps")
    completed = end.timestamp()
    require(
        summary["base"] == ROOT and summary["interval_hours"] == 72,
        "incorrect public base or refresh interval",
    )
    src = {}
    for r in read_lines(ledger / "sources.jsonl"):
        url = r["url"]
        require(0 < r["observed"] <= r["checked"] <= completed, "inconsistent source times")
        require(
            url
            and canon(url, readme=True) == url
            and source_id(url) == r["id"]
            and r["id"] not in src
            and project(url) == r["project"],
            "invalid source identity",
        )
        require(r["name"] and label(r["name"], width=50) == r["name"], "unsafe label")
        src[r["id"]] = r
    require(src and len(src) >= summary["fresh_sites"] > 0, "missing source ledger")
    wanted = {}
    confirmed = {}
    for r in read_lines(ledger / "native.jsonl"):
        s = r["site"]
        c = r["catalog"]
        check_times(c, completed)
        check_times(c["search"], completed)
        key = s["key"]
        require(native(s) == s and public_entry(s), "forbidden raw site")
        require(r["sources"] and set(r["sources"]) <= src.keys(), "orphan native site")
        if c["status"] == "CATALOG":
            require(
                c["at"] > 0 and c["categories"] + c["items"] > 0 and key not in wanted,
                "invalid catalogue result",
            )
            if c["search"]["status"] == "MATCH":
                require(
                    c["search"]["at"] > 0 and c["search"]["matches"] > 0 and s["searchable"],
                    "missing search evidence",
                )
            wanted[key] = published_site(s, c)
            confirmed[key] = r
    duo = links(folder, "duo.json")
    require(duo and len(duo) == summary["native_groups"], "empty or inconsistent multi index")
    expected = {"duo.json", "live.json", "all.json", "storehouse.json"} | {n + ".json" for n in GROUPS}
    published = set()
    sequence = []
    for index, row in enumerate(duo, 1):
        require(row["url"].startswith(ROOT), "third-party URL in local index")
        path = row["url"][len(ROOT) :]
        expected.add(path)
        obj = load(folder / path)
        require(
            set(obj) == {"sites", "parses", "lives", "flags"}
            and all(obj[k] == [] for k in ("lives", "parses", "flags"))
            and x3_shape(obj)
            and 1 <= len(obj["sites"]) <= 40,
            "incompatible line",
        )
        for num, s in enumerate(obj["sites"], 1):
            key = s["key"]
            require(key in wanted and key not in published, "unconfirmed or duplicate site")
            require(s == dict(wanted[key], name=f"{num:02d} {wanted[key]['name']}"), "native site altered")
            published.add(key)
            sequence.append(key)
        group = [confirmed[s["key"]] for s in obj["sites"]]
        require(row["name"] == group_name(index, group), "unsubstantiated search badge")
    require(
        published == wanted.keys() and len(published) == summary["catalogue_sites"],
        "catalogue count mismatch",
    )
    require(sequence == [r["site"]["key"] for r in order(confirmed.values())], "incorrect group priority")
    general = links(folder, "all.json")
    by_category = {}
    for name in GROUPS:
        rows = links(folder, name + ".json")
        by_category[name] = rows
        require(len(rows) == summary[name + "_lines"], "line total mismatch")
        seen = set()
        for num, item in enumerate(rows, 1):
            u = item["url"]
            s = src[source_id(u)]
            require(
                s["url"] == u
                and s["x3"]
                and s["kind"] == "SITES"
                and not s["retained"]
                and s["identity"] not in seen,
                "invalid remote reference",
            )
            seen.add(s["identity"])
            require(item == original_entry(s, num), "label mismatch")
            require(
                (not s["counts"].get("drive") and not s["counts"].get("proxy"))
                if name == "original"
                else s["counts"].get(name),
                "dependency in wrong group",
            )
    require(
        general == duo + by_category["original"] and len(general) == summary["all_lines"],
        "expanded index mismatch",
    )
    store = load(folder / "storehouse.json")
    require(
        set(store) == {"storeHouse"} and store["storeHouse"][0]["sourceUrl"] == ROOT + "duo.json",
        "wrong default repository",
    )
    joined = {name: [] for name in GROUPS}
    for e in store["storeHouse"][1:]:
        path = e["sourceUrl"].removeprefix(ROOT)
        parts = re.fullmatch(r"(?:pages/)?(original|drive|proxy)(?:-[0-9]{3,6})?\.json", path)
        require(
            e["sourceUrl"].startswith(ROOT) and parts and set(e) == {"sourceUrl", "sourceName"},
            "unsafe page name",
        )
        expected.add(path)
        rows = links(folder, path)
        require(0 < len(rows) <= PAGE, "oversized or empty page")
        joined[parts[1]].extend(rows)
    require(joined == by_category, "incomplete or repeated pages")
    live = load(folder / "live.json")
    require(
        set(live) == {"lives"} and len(live["lives"]) == summary["live_subscriptions"], "live count mismatch"
    )
    unique = set()
    for rank, entry in enumerate(live["lives"], 1):
        u = entry["url"]
        require(
            set(entry) == {"name", "url", "type"}
            and entry["type"] == 0
            and u
            and u == playlist(u)
            and u not in unique
            and entry["name"].startswith(f"{rank:04d} ")
            and label(entry["name"], width=100) == entry["name"],
            "unsafe live entry",
        )
        unique.add(u)
    receipts = {r["url"]: r for r in read_lines(ledger / "live.jsonl")}
    for receipt in receipts.values():
        check_times(receipt, completed)
    require(
        unique == receipts.keys() and sum(ready(r) for r in receipts.values()) == summary["live_text_ok"],
        "missing list evidence",
    )
    short = shortlist(live["lives"], receipts)
    require(
        load(folder / "live-lite.json") == dict(lives=short) and len(short) == summary["live_shortlist"],
        "wrong live subset",
    )
    expected.update(("live-lite.json", "ledger/live.jsonl", "README.md"))
    require(
        (folder / "README.md").read_text(encoding="utf8") == report(summary, ROOT), "report totals mismatch"
    )
    expected.update(
        "ledger/" + f
        for f in (
            "native.csv",
            "projects.csv",
            "indexes.csv",
            "probes.csv",
            "native.jsonl",
            "attempts.csv",
            "drive.csv",
            "proxy.csv",
            "live.csv",
            "links.csv",
            "changes.csv",
            "sources.jsonl",
            "sources.csv",
            "current.json",
            "history.jsonl",
        )
    )
    require(
        {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()} == expected,
        "unexpected or missing generated file",
    )
    with (ledger / "attempts.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f)
        next(rows)
        attempts = {r[0]: r[5] or r[4] for r in rows}
        require(len(attempts) == summary["crawl"]["documents"], "coverage mismatch")
    count = 0
    with (ledger / "links.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f)
        next(rows)
        for parent, child, result in rows:
            require(
                parent in attempts and result == attempts.get(child, "NOT_SCHEDULED"),
                "invalid reference evidence",
            )
            count += 1
    require(count == summary["crawl"]["links"], "reference coverage mismatch")
    require(
        list(read_lines(ledger / "history.jsonl"))[-1]["completed_at"] == summary["completed_at"],
        "missing run history",
    )
    return summary


if __name__ == "__main__":
    result = check(Path(sys.argv[1] if len(sys.argv) > 1 else "feed"))
    print("OK", result["catalogue_sites"], "catalogues,", result["all_lines"], "lines")
