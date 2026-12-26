"""Optional public GitLab project discovery. Run separately from subscription refreshes."""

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
from urllib.parse import quote, urlencode

from .crawl import read_seeds
from .discover import _AGENT, NoRedirect
from .fetch import Archive, Pull
from .inventory import HERE, LABS, pages, public_root
from .ledger import write
from .pace import cooldown
from .roots import git_blob_id, rank
from .urls import canon

CAP = 2 * 1024 * 1024


class Paused(Exception):
    """Stop all further requests for this service on a rate limit."""

    def __init__(self, message, *, response=None):
        super().__init__(message)
        self.response = response


class Client:
    def __init__(self, host, work, *, interval=0):
        if host not in LABS:
            raise ValueError("unsupported host")
        if type(interval) is not int or not 0 <= interval <= 300:
            raise ValueError("request interval must be an integer from 0 to 300 seconds")
        self.host = host
        self.work = work
        self.interval = interval
        self.last_start = None
        self.pause = work / (LABS[host] + "-pause.json")
        self.folder = work / (LABS[host] + "-trees")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.opener = urllib.request.build_opener(NoRedirect)

    def ready(self):
        if self.pause.exists():
            record = json.loads(self.pause.read_bytes())
            if time.time() < record["until"]:
                raise Paused(
                    f"cooldown until {record['until']} (Unix time), {record.get('reason', 'unknown')}"
                )

    def save_pause(self, reason, seconds="", *, minimum=3600):
        delay = cooldown(seconds, minimum)
        now = int(time.time())
        write(self.pause, {"at": now, "until": now + delay, "reason": reason})
        return delay

    def stop(self, seconds="", *, minimum=3600, reason="PAUSED"):
        delay = self.save_pause(reason, seconds, minimum=minimum)
        raise Paused(f"{reason}, stopped for at least {delay} seconds", response=reason)

    def before_request(self, minimum_wait=0):
        self.ready()
        wait = minimum_wait
        if self.interval and self.last_start is not None:
            wait = max(wait, self.last_start + self.interval - time.monotonic())
        if wait > 0:
            time.sleep(wait)
            self.ready()
        self.last_start = time.monotonic()

    def page(self, suffix):
        self.before_request(minimum_wait=2)
        url = "https://" + self.host + "/api/v4/projects" + suffix
        req = urllib.request.Request(url, headers={"User-Agent": _AGENT, "Accept": "application/json"})
        try:
            with self.opener.open(req, timeout=15) as res:
                raw = res.read(CAP + 1)
                quota = res.headers.get("RateLimit-Remaining", "")
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 418, 429, 451) or exc.headers.get("Retry-After"):
                self.stop(exc.headers.get("Retry-After", ""), reason=f"HTTP_{exc.code}")
            if exc.code == 404:
                return None
            if 500 <= exc.code <= 599:
                self.stop(minimum=180, reason=f"HTTP_{exc.code}")
            raise
        except OSError:
            self.stop(minimum=180, reason="REQUEST_FAILED")
        if len(raw) > CAP:
            raise ValueError("oversized API page")
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise ValueError("invalid project page")
        if quota.isdigit() and int(quota) < 5:
            # This response succeeded. Save its data, then pause before the next request.
            self.save_pause("QUOTA_LOW")
        return [r for r in rows if isinstance(r, dict)]

    def scan(self, number, limit):
        host = self.host
        for page in range(1, number + 1):
            path = self.work / (host.split(".")[0] + (str(page) if page > 1 else "") + ".json")
            if path.is_file():
                continue
            query = urlencode(
                dict(search="tvbox", visibility="public", per_page=100, simple="true", page=page)
            )
            rows = self.page("?" + query)
            if not rows:
                break
            projects = []
            for r in rows:
                repo = r.get("path_with_namespace")
                if (
                    r.get("visibility") != "public"
                    or r.get("archived")
                    or not repo
                    or "deletion_scheduled" in repo
                    or type(r.get("id")) is not int
                ):
                    continue
                projects.append(dict(repo=repo, id=r["id"], branch=r.get("default_branch") or "main"))
            write(path, projects)
            if len(rows) < 100:
                break
        done = 0
        for i, row in pages(self.work, host).items():
            if done >= limit:
                break
            path = self.folder / (str(i) + ".json")
            prior = {}
            if path.exists():
                # Older discovery exports saved 429 as a terminal result. A
                # completed cooldown lets us resume it without re-reading OKs.
                previous = json.loads(path.read_bytes())
                if str(previous.get("state")) not in ("429", "HTTP_429") or not self.pause.is_file():
                    continue
                self.ready()
                prior = {
                    "previous_status": "HTTP_429",
                    "previous_recorded": previous.get("at") or int(path.stat().st_mtime),
                }
            files = []
            try:
                entries = self.page("/" + str(i) + "/repository/tree?per_page=100")
            except Paused as exc:
                # A local cooldown has no HTTP response. Keep untouched projects pending.
                if exc.response in {"HTTP_401", "HTTP_403", "HTTP_418", "HTTP_429", "HTTP_451"}:
                    write(path, {**row, **prior, "state": exc.response, "files": [], "at": int(time.time())})
                raise
            for entry in entries or []:
                name = entry.get("path")
                sha = entry.get("id")
                if (
                    entry.get("type") == "blob"
                    and entry.get("mode") == "100644"
                    and isinstance(name, str)
                    and "/" not in name
                    and rank(name, 300) is not None
                    and isinstance(sha, str)
                    and re.fullmatch("[a-f0-9]{40}", sha)
                ):
                    files.append([name, sha])
            write(
                path,
                dict(
                    row,
                    **prior,
                    state="OK" if entries is not None else "HTTP_404",
                    files=files,
                    at=int(time.time()),
                ),
            )
            done += 1
        return done

    def objects(self, archive):
        origins = {}
        for path in sorted(self.folder.glob("*.json")):
            row = json.loads(path.read_bytes())
            if row.get("state") != "OK":
                continue
            root = public_root(self.host, row["repo"], row["branch"])
            if not root:
                continue
            picks = []
            for name, sha in row["files"]:
                quality = rank(name, 300)
                if quality is None or "/" in name or not re.fullmatch(r"[a-f0-9]{40}", sha):
                    continue
                url = canon(quote(name, safe="-_.~"), root, readme=True)
                if url:
                    picks.append((quality, url, sha))
            for quality, url, sha in sorted(picks)[:24]:
                if sha not in origins or archive.path(url).is_file():
                    origins[sha] = (quality, url)
        return sorted((quality, url, sha) for sha, (quality, url) in origins.items())

    def targets(self, archive):
        return [url for _, url, _ in self.objects(archive)]

    def known_objects(self, archive, wanted):
        """Only locally present, checked bytes can suppress a second discovery download."""
        candidates = set()
        for sha in wanted:
            meta = self.work / "blobs" / (sha + ".json")
            if meta.is_file():
                row = json.loads(meta.read_bytes())
                if row["state"] == "OK":
                    candidates.add(row["url"])
        for host, name in LABS.items():
            path = self.work / (name + "-links.txt")
            if host != self.host and path.is_file() and path.stat().st_size:
                candidates.update(read_seeds(path))
        known = set()
        for url in candidates:
            if not archive.path(url).is_file():
                continue
            row = archive.record(url)
            if row["status"] == "OK":
                known.add(git_blob_id(archive.read(row)))
        return known & wanted

    def plan(self, archive, *, new_content=False):
        rows = self.objects(archive)
        known = self.known_objects(archive, {sha for _, _, sha in rows}) if new_content else set()
        for quality, url, sha in rows:
            state = "NEW"
            if archive.path(url).is_file():
                row = archive.record(url)
                state = row["status"]
                if (
                    state == "HTTP_429"
                    and self.pause.is_file()
                    and json.loads(self.pause.read_bytes())["until"] > row["at"]
                    and not any(r["status"] == "HTTP_429" for r in row.get("prior", []))
                ):
                    # read() checks the persisted cooldown before resuming.
                    state = "RETRY"
            if state == "NEW" and sha in known:
                # Never save a success receipt for a mirror we didn't contact.
                state = "DUPLICATE_CONTENT"
            yield quality, url, state

    def read(self, limit, *, new_content=False):
        folder = self.work / "work"
        archive = Archive(folder)
        path = self.work / (LABS[self.host] + "-links.txt")
        jobs = list(self.plan(archive, new_content=new_content))
        targets = {url for _, url, state in jobs if state != "DUPLICATE_CONTENT"}
        links = set(read_seeds(path)) if path.exists() and path.stat().st_size else set()
        path.write_text("".join(u + "\n" for u in sorted(links | targets)), encoding="utf-8")
        reader = Pull(folder, workers=1)
        stats = Counter()
        for _, url, action in jobs:
            if sum(stats.values()) >= limit:
                break
            if action not in ("NEW", "RETRY"):
                continue
            self.before_request()
            state, body = reader.read(url)
            # Raw downloads only. Never follow sign-in redirects or retrieve a plug-in.
            if state == "REDIRECT":
                state = "REDIRECT_SKIPPED"
            archive.save(url, state, body if state == "OK" else b"")
            stats[state] += 1
            if self.host in reader.stop or state in (
                "HTTP_401",
                "HTTP_403",
                "HTTP_418",
                "HTTP_429",
                "HTTP_451",
            ):
                self.stop(reader.retry_after.get(self.host, ""), reason=state)
            if stats["GATEWAY_ERROR"] >= 5:
                self.stop(minimum=180, reason="GATEWAY_ERROR")
        return dict(stats)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("scan", "plan", "read"))
    ap.add_argument("host", choices=sorted(LABS))
    ap.add_argument("work", type=Path)
    ap.add_argument("--pages", type=int, default=1)
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument(
        "--interval", type=int, default=0, help="additional minimum seconds between request starts"
    )
    ap.add_argument("--new-content", action="store_true", help="skip file copies already read on other hosts")
    args = ap.parse_args()
    if not (1 <= args.pages <= 10 and 1 <= args.limit <= 1000):
        ap.error("request budget out of range")
    if not 0 <= args.interval <= 300:
        ap.error("request interval must be from 0 to 300 seconds")
    if args.work.resolve().is_relative_to(HERE.parent):
        ap.error("place the private work directory outside the project")
    os.umask(0o077)
    client = Client(args.host, args.work, interval=args.interval)
    try:
        if args.mode == "scan":
            print(client.scan(args.pages, args.limit), "additional project directories")
        elif args.mode == "plan":
            jobs = client.plan(Archive(args.work / "work"), new_content=args.new_content)
            print(dict(Counter(state for _, _, state in jobs)))
        else:
            print(client.read(args.limit, new_content=args.new_content))
    except Paused as e:
        print(args.host, e)


if __name__ == "__main__":
    main()
