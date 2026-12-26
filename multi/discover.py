"""List public TVBox project files. No clone, checkout or upstream code execution."""

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

MAX_TREE = 6 * 1024 * 1024
_AGENT = "TVBoxOS-Config/1.0 (+https://github.com/jxzy999/TVBoxOS-Config)"
_NAME = re.compile(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+")
_SUFFIX = re.compile(r"\.(?:md|jsonc?|txt|conf|config|yaml|yml|jsn|api|box)$", re.I)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def public_tree(repo, branch, opener, *, recursive=True):
    if (
        not _NAME.fullmatch(repo)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", branch)
        or any(n in {".", ".."} for n in [*repo.split("/"), branch])
    ):
        return dict(state="INVALID")
    url = f"https://api.github.com/repos/{repo}/git/trees/{quote(branch)}" + (
        "?recursive=1" if recursive else ""
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _AGENT,
            "Accept": "application/vnd.github+json",
            "Accept-Encoding": "identity",
        },
    )
    with opener.open(req, timeout=15) as response:
        raw = response.read(MAX_TREE + 1)
        if len(raw) > MAX_TREE:
            if recursive:
                return public_tree(repo, branch, opener, recursive=False)
            return dict(state="TOO_LARGE")
        info = json.loads(raw)
        quota = response.headers.get("X-RateLimit-Remaining")
    if not isinstance(info.get("tree"), list) or not re.fullmatch("[0-9a-f]{40}", info.get("sha", "")):
        return dict(state="BAD_TREE")
    files = []
    for blob in info["tree"]:
        if blob.get("type") != "blob" or blob.get("mode") != "100644":
            continue
        name = blob.get("path", "")
        if not 2 <= len(name) <= 260 or any(
            part in {"", "..", "."} or part.startswith(".") for part in name.split("/")
        ):
            continue
        if any(x in name for x in "\r\n\t\\?#") or len(name.split("/")) > 6:
            continue
        size = blob.get("size", 0)
        if not 10 <= size <= 4 * 1024 * 1024 or not re.fullmatch("[0-9a-f]{40}", blob.get("sha", "")):
            continue
        if _SUFFIX.search(name) or ("." not in name.rsplit("/", 1)[-1] and size <= 500000):
            files.append([name, blob["sha"], size])
    return dict(
        state="OK",
        sha=info["sha"],
        truncated=not recursive or bool(info.get("truncated")),
        files=files,
        quota=int(quota) if quota and quota.isdigit() else None,
    )


def trees(repos, folder, workers=4, rate=3):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = threading.Lock()
    paused = threading.Event()
    last = 0.0

    def one(row):
        nonlocal last
        repo = row["repo"]
        br = row["branch"]
        key = hashlib.sha256((repo + "\0" + br).encode()).hexdigest()
        fn = folder / (key + ".json")
        if fn.exists():
            return "CACHED"
        if paused.is_set():
            return "DEFERRED"
        with lock:
            wait = last + 1 / rate - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            last = time.monotonic()
        opener = urllib.request.build_opener(NoRedirect)
        try:
            res = public_tree(repo, br, opener)
            if res.get("quota") is not None and res["quota"] < 10:
                paused.set()
        except urllib.error.HTTPError as exc:
            res = dict(state="HTTP_" + str(exc.code))
            if (
                exc.code == 429
                or exc.headers.get("Retry-After")
                or exc.headers.get("X-RateLimit-Remaining") == "0"
            ):
                paused.set()
        except (ValueError, TypeError, AttributeError, OSError, RecursionError) as exc:
            res = dict(state=type(exc).__name__)
        temp = fn.with_suffix(".tmp")
        temp.write_text(json.dumps(dict(repo=repo, branch=br, **res), ensure_ascii=False), encoding="utf8")
        temp.replace(fn)
        return res["state"]

    stats = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for n, state in enumerate(pool.map(one, repos), 1):
            stats[state] = stats.get(state, 0) + 1
            if n % 50 == 0 or n == len(repos):
                print(n, stats, flush=True)
    return stats


if __name__ == "__main__":
    pa = argparse.ArgumentParser(description=__doc__)
    pa.add_argument("repos", type=Path)
    pa.add_argument("folder", type=Path)
    opts = pa.parse_args()
    os.umask(0o077)
    trees(json.loads(opts.repos.read_text()), opts.folder)
