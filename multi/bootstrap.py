"""Fetch candidate data files from GitHub. Never download a plugin or clone a working tree."""

import argparse
import concurrent.futures
import gzip
import hashlib
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from .discover import _AGENT, NoRedirect
from .roots import select

local = threading.local()


class Budget:
    def __init__(self, rate):
        self.interval = 1 / rate
        self.next = 0.0
        self.lock = threading.Lock()
        self.stop = threading.Event()

    def delay(self):
        with self.lock:
            wait = self.next - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.next = time.monotonic() + self.interval


def github(url, limit, budget):
    p = urlsplit(url)
    if p.scheme != "https" or p.netloc != "raw.githubusercontent.com" or p.query or p.fragment:
        raise ValueError("unexpected origin")
    for attempt in range(2):
        if budget.stop.is_set():
            return "DEFERRED", None
        budget.delay()
        if not hasattr(local, "reader"):
            local.reader = urllib.request.build_opener(NoRedirect)
        req = urllib.request.Request(url, headers={"User-Agent": _AGENT, "Accept-Encoding": "identity"})
        try:
            with local.reader.open(req, timeout=13) as r:
                if r.status != 200 or r.getheader("Content-Encoding", "identity") != "identity":
                    return "HTTP_" + str(r.status), None
                data = r.read(limit + 1)
                if len(data) > limit:
                    return "TOO_LARGE", None
                return "OK", data
        except urllib.error.HTTPError as exc:
            if exc.code == 429 or exc.headers.get("Retry-After"):
                budget.stop.set()
            return f"HTTP_{exc.code}", None
        except (OSError, http.client.HTTPException, ValueError):
            if attempt == 1:
                return "REQUEST_FAILED", None


def fetch(inputs, folder, workers=6, rate=4):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    budget = Budget(rate)

    def one(row):
        target = folder / row["blob"]
        status = target.with_suffix(".json")
        if status.is_file():
            return "CACHED"
        state, data = github(row["url"], 3 * 1024**2, budget)
        if state == "DEFERRED":
            return state
        if state == "OK":
            # Git object identity is used for change detection and duplicate suppression.
            if (
                len(data) != row["size"]
                or hashlib.sha1(
                    b"blob " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False
                ).hexdigest()
                != row["blob"]
            ):
                state = "CHANGED"
            elif b"\0" in data[:32] or data.startswith((b"PK\x03\x04", b"\xff\xd8\xff", b"\x89PNG")):
                state = "NOT_TEXT"
            else:
                target.with_suffix(".gz").write_bytes(gzip.compress(data, compresslevel=4, mtime=0))
        status.with_suffix(".tmp").write_text(
            json.dumps(dict(state=state, at=int(time.time()), url=row["url"]))
        )
        status.with_suffix(".tmp").replace(status)
        return state

    counts = Counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for i, result in enumerate(pool.map(one, inputs), 1):
            counts[result] += 1
            if i % 100 == 0 or i == len(inputs):
                print(i, len(inputs), dict(counts), flush=True)
    return counts


def main():
    ps = argparse.ArgumentParser(description=__doc__)
    ps.add_argument("repos", type=Path)
    ps.add_argument("workspace", type=Path)
    ps.add_argument("--limit", type=int)
    ps.add_argument("--per-repo", type=int, default=24)
    ps.add_argument("--ranks", type=int, nargs="*")
    args = ps.parse_args()
    os.umask(0o077)
    inputs = select(args.workspace / "trees", json.loads(args.repos.read_bytes()), args.per_repo)
    if args.ranks:
        inputs = [i for i in inputs if i["rank"] in args.ranks]
    inputs = inputs[: args.limit]
    print("files", len(inputs), "volume", sum(i["size"] for i in inputs), flush=True)
    fetch(inputs, args.workspace / "blobs")


if __name__ == "__main__":
    main()
