"""Repeat only reviewed public directory requests. Never follow redirects or media URLs.

python3 -m audit_tools.unix_probe /private/run --online

One worker per hostname, at most six workers, three rounds. Durations exclude queue
and throttle waits. Fingerprints use release.py's exact-response grouping. Summary
rows and latencies are medians of successful attempts, not playback measurements.
"""

import argparse
import json
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from threading import Lock
from urllib.parse import urlencode, urljoin, urlsplit

from discovery.drive import drive_class
from discovery.network import _address, _request
from discovery.public_urls import public_url
from discovery.upstream import _document

from . import catalog_probe as catalog
from . import live_probe as live

ROUNDS, WORKERS, GAP = 3, 6, 1.0


def targets(work):
    folder = work / "upstream"
    index = _document((folder / "duo.json").read_bytes())["urls"]
    docs = {}
    for sid, expected in {**catalog.APPROVED, **live.APPROVED}.items():
        if expected is None:
            continue
        line = sid[1:3]
        if line not in docs:
            docs[line] = _document((folder / (line + ".json")).read_bytes())
        playlist = sid in live.APPROVED
        row = docs[line]["lives" if playlist else "sites"][int(sid[-3:]) - 1]
        if drive_class(row):
            continue
        if playlist:
            url = urljoin(index[int(line) - 1]["url"], row["url"])
            valid = not row.get("api")
            kind = "live"
        else:
            url, kind = row["api"], row["type"]
            valid = type(kind) is int and kind in (0, 1, 4)
        if not valid or not public_url(url) or catalog.digest(url.encode()) != expected:
            raise ValueError(f"Address or kind requires new review for {sid}")
        yield sid, kind, url


class Pace:
    """Run serially for each host. Charge both the listing and detail call."""

    def __init__(self):
        self.started = -GAP

    def elapsed(self):
        return max(1, round((time.monotonic() - self.started) * 1000))

    def call(self, func, *args):
        delay = self.started + GAP - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self.started = time.monotonic()
        return func(*args), self.elapsed()


def probe(target, number, pace):
    sid, kind, url = target
    event = {
        "id": sid,
        "round": number,
        "success": False,
        "direct": False,
        "rows": 0,
        "directoryMs": 0,
        "detailMs": 0,
        "elapsedMs": 0,
        "fingerprint": None,
        "status": "INVALID",
    }
    if kind == "live":
        try:
            (code, _, raw), ms = pace.call(_request, _address(url)[1], 10, catalog.MAX_BYTES)
        except OSError as exc:
            event.update(status="REQUEST_FAILED", error=type(exc).__name__, elapsedMs=pace.elapsed())
            event["directoryMs"] = event["elapsedMs"]
            return event
        event.update(http=code, directoryMs=ms, elapsedMs=ms, size=len(raw), status=f"HTTP_{code}")
        if code != 200:
            return event
        event.update(sha256=catalog.digest(raw), status="INVALID_PLAYLIST")
        try:
            data = live.parse(raw)
        except (ValueError, RecursionError):
            return event
        event.update(rows=data["channels"], candidates=data["publicUrls"], groups=data["groups"])
        if data["publicUrls"] and data["channels"]:
            event.update(
                status="OK", direct=True, success=True, fingerprint=catalog.digest(event["sha256"].encode())
            )
        else:
            event["status"] = "NO_PUBLIC_CHANNEL"
        return event

    (meta, rows, _), ms = pace.call(catalog.fetch, sid, url, kind)
    event.update(
        http=meta["http"],
        status=meta["status"],
        directoryMs=ms,
        elapsedMs=ms,
        size=meta["size"],
        rows=meta["usableRows"],
        totalRows=meta["rows"],
        sha256=meta["sha256"],
    )
    if "error" in meta:
        event["error"] = meta["error"]
    if not rows:
        return event
    selected = catalog.choose(rows) if kind in (0, 1) else None
    if not selected:
        event["status"] = "NO_MATCHING_SAMPLE"
        return event
    # catalog.choose restricts IDs to digits. No upstream-provided detail URL is used.
    query = urlencode({"ac": "videolist" if kind == 0 else "detail", "ids": selected[0]})
    detail_url = urlsplit(url)._replace(query=query).geturl()
    (detail, _, _), extra = pace.call(catalog.fetch, sid, detail_url, kind, selected)
    event.update(
        status=detail["status"],
        detailHttp=detail["http"],
        detailMs=extra,
        elapsedMs=ms + extra,
        candidates=detail["candidateUrls"],
        detailSha256=detail["sha256"],
        detailSize=detail["size"],
    )
    if "error" in detail:
        event["error"] = detail["error"]
    if detail["status"] == "DETAIL_SCHEMA_MATCH" and detail["usableRows"] == 1 and event["candidates"]:
        fingerprint = catalog.digest((meta["sha256"] + detail["sha256"]).encode())
        event.update(status="OK", success=True, direct=detail["directMediaUrls"] > 0, fingerprint=fingerprint)
    return event


def summarize(events):
    grouped = defaultdict(list)
    for e in events:
        grouped[e["id"]].append(e)
    results = []
    for sid, records in sorted(grouped.items()):
        if sorted(r["round"] for r in records) != list(range(1, ROUNDS + 1)):
            raise ValueError("Missing or duplicate round for " + sid)
        ok = [e for e in records if e["success"]]
        signatures = Counter(r["fingerprint"] for r in ok)
        result = {
            "id": sid,
            "success": len(ok),
            "medianMs": round(median(e["elapsedMs"] for e in ok)) if ok else None,
            "rows": round(median(e["rows"] for e in ok)) if ok else 0,
            "direct": bool(ok) and all(r["direct"] for r in ok),
            "variants": len(signatures),
            "fingerprint": signatures.most_common(1)[0][0] if ok else None,
            "failures": sorted({r["status"] for r in records if not r["success"]}),
        }
        results.append(result)
    return {"rounds": ROUNDS, "workers": WORKERS, "minHostIntervalMs": round(GAP * 1000), "results": results}


def run(work):
    byhost = defaultdict(list)
    for target in targets(work):
        byhost[urlsplit(target[2]).hostname].append(target)
    out = work / "unix-probe"
    out.mkdir(mode=0o700)
    batches = sorted(byhost.values(), key=len, reverse=True)

    def run_host(batch):
        pace = Pace()
        for number in range(1, ROUNDS + 1):
            for target in batch:
                event = probe(target, number, pace)
                event["finishedAt"] = datetime.now(UTC).isoformat(timespec="milliseconds")
                store(event)

    # Write one private attempt log as calls complete, including partial failures.
    lock = Lock()
    events = []
    with (out / "attempts.jsonl").open("x") as f:

        def store(event):
            with lock:
                events.append(event)
                print(json.dumps(event, sort_keys=True), file=f, flush=True)
                print(event["id"], event["round"], event["status"], event["elapsedMs"], flush=True)

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for task in as_completed([pool.submit(run_host, batch) for batch in batches]):
                task.result()
    summary = summarize(events)
    if not events or len(summary["results"]) != sum(map(len, batches)):
        raise ValueError("Incomplete or empty run")
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("--online", action="store_true", required=True)
    run(cli.parse_args().work)
