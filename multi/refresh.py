"""Refresh the public feed once. The 72-hour gate uses UTC and the last successful build."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import tempfile
import time
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from .assemble import build, finish
from .catalog import checks
from .crawl import collect, read_seeds
from .fetch import Archive, CyclePauses, GatewayOutage, Pull
from .ledger import Inventory
from .live import sample_lists
from .search import sample
from .urls import DATA_HOSTS
from .verify import check

INTERVAL = 72 * 3600
HERE = Path(__file__).resolve().parent


def due(previous, now, *, by_day=False):
    if not previous:
        return True
    stamp = datetime.fromisoformat(previous["completed_at"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("success timestamp must include timezone")
    if by_day:
        # A 02:17 job finishing at 03:10 would otherwise skip the third
        # 02:17 check and routinely turn a three-day schedule into four.
        return (datetime.fromtimestamp(now, UTC).date() - stamp.astimezone(UTC).date()).days >= 3
    return now >= stamp.astimezone(UTC).timestamp() + INTERVAL


def guard(old, new):
    if not old:
        return
    for metric in ("fresh_sites", "catalogue_sites"):
        if new[metric] * 2 < old[metric]:
            raise ValueError("large coverage drop in " + metric + "; previous feed preserved")
    for metric in ("original_lines", "live_subscriptions", "live_text_ok"):
        if old.get(metric, 0) >= 10 and new[metric] * 2 < old[metric]:
            raise ValueError("large coverage drop in " + metric + "; previous feed preserved")


@contextmanager
def locked(path):
    # Serialize on the output parent directory. Nothing is created on a skipped run.
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def update(
    out, work, seeds, *, network, offline_probe=False, workers=10, limit=30000, depth=6, hold=(), started=None
):
    started = int(time.time()) if started is None else started
    previous = check(out) if out.exists() else None
    archive = Archive(work / "work")
    # Work directories live for one cycle only. Cached bytes can be resumed after
    # an interruption but must never advance a later collection's success time.
    if network:
        for row in archive.records():
            if not started - 12 * 3600 <= row["at"] <= started + 60:
                raise ValueError("expired workspace; use a new directory")
        if previous:
            prev = datetime.fromisoformat(previous["completed_at"]).timestamp()
            if any(r["at"] <= prev for r in archive.records()):
                raise ValueError("use a new workspace for the next cycle")
    blocked = CyclePauses(work, hold) if network else set(hold)
    blocked.update(urlsplit(r["url"]).hostname for r in archive.records() if r["status"] == "HTTP_429")
    pull = Pull(archive.root, workers=workers, hold=blocked) if network else None
    records, edges, stats = collect(archive, seeds, pull=pull, limit=limit, depth=depth)
    if stats.get("over_budget"):
        raise ValueError("global request budget reached; check new references before raising limit")
    if not network and previous:
        raise ValueError("offline replay requires a new output folder")
    blocked.update(
        urlsplit(r["url"]).hostname
        for r in records.values()
        if r["status"] in ("HTTP_429", "HTTP_401", "HTTP_451")
        and urlsplit(r["url"]).hostname not in DATA_HOSTS
    )
    print("assemble", len(records), "documents", flush=True)
    inv = Inventory(out).ingest(records, edges, archive)
    sites = {k: s for k, s, _ in inv.native.groups()}
    print("native candidates", len(sites), flush=True)
    results = checks(
        sites, work / "catalog", network=network and not offline_probe, workers=workers, hold=blocked
    )
    sample(
        sites,
        results,
        work / "search",
        network=network and not offline_probe,
        workers=min(6, workers),
        hold=blocked,
    )
    if network and any(
        t and t < started - 12 * 3600 for r in results.values() for t in (r["at"], r["search"]["at"])
    ):
        raise ValueError("expired catalogue cache")
    lists = sample_lists(
        inv.live,
        work / "live-samples",
        network=network and not offline_probe,
        workers=min(6, workers),
        hold=blocked,
    )
    if network and any(r["at"] and r["at"] < started - 12 * 3600 for r in lists.values()):
        raise ValueError("expired live metadata")
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".tvbox-stage-") as tmp:
        stage = Path(tmp) / "next"
        summary = build(stage, inv, results, records, edges, stats, started, lists=lists)
        guard(previous, summary)
        completed = (
            int(time.time())
            if network
            else max(
                [started]
                + [r.get("at", 0) for r in results.values()]
                + [r["search"]["at"] for r in results.values()]
                + [r["at"] for r in lists.values()]
                + [r["at"] for r in records.values() if r["status"] != "MISSING"]
            )
        )
        summary["mode"] = "online" if network else "offline"
        finish(stage, out, summary, completed)
        check(stage)
        backup = Path(tmp) / "before"
        if out.exists():
            out.rename(backup)
        try:
            stage.rename(out)
        except BaseException:
            if backup.exists():
                backup.rename(out)
            raise
    return summary


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--if-due", action="store_true", help="run only when at least 72 hours have elapsed")
    mode.add_argument("--force", action="store_true", help="manual online collection")
    mode.add_argument(
        "--offline", action="store_true", help="rebuild into a new folder from private local records only"
    )
    mode.add_argument(
        "--check-due", action="store_true", help="print true or false and exit without network access"
    )
    parser.add_argument(
        "--by-day", action="store_true", help="three UTC calendar days for one daily scheduler check"
    )
    parser.add_argument("--seeds", type=Path, default=HERE / "seeds.txt")
    parser.add_argument("--output", type=Path, default=HERE.parent / "feed")
    parser.add_argument(
        "--work", type=Path, help="private scratch directory outside the project, one per cycle"
    )
    parser.add_argument("--workers", type=int, default=10, choices=range(1, 17))
    parser.add_argument("--limit", type=int, default=30000)
    parser.add_argument("--depth", type=int, default=6)
    parser.add_argument("--hold", action="append", default=[], help="do not request this hostname")
    parser.add_argument(
        "--outage-retries",
        type=int,
        choices=(0, 1, 2),
        default=0,
        help="resume after a shared gateway failure, waiting five minutes between attempts",
    )
    opts = parser.parse_args(args)
    os.umask(0o077)
    if opts.by_day and not (opts.check_due or opts.if_due):
        parser.error("--by-day needs --if-due or --check-due")
    if opts.outage_retries and not (opts.force or opts.if_due):
        parser.error("--outage-retries requires an online refresh")
    if not 1 <= opts.limit <= 60000 or not 0 <= opts.depth <= 10:
        parser.error("budget out of range")
    if opts.output.is_symlink():
        parser.error("symlink output refused")
    out = opts.output.resolve()
    if opts.offline and (not opts.work or out.exists() or out == HERE.parent / "feed"):
        parser.error("offline requires --work and a new --output outside the public feed")
    if opts.work and (
        opts.work.resolve().is_relative_to(HERE.parent) or opts.work.resolve().is_relative_to(out)
    ):
        parser.error("keep the download directory outside the repository and feed")
    out.parent.mkdir(parents=True, exist_ok=True)
    with locked(out.parent):
        state = out / "ledger/current.json"
        if out.exists() and not state.is_file():
            parser.error("not a managed feed")
        old = json.loads(state.read_bytes()) if state.is_file() else None
        ready = due(old, time.time(), by_day=opts.by_day)
        if opts.check_due:
            print("true" if ready else "false")
            return
        if opts.if_due and not ready:
            print("Skipped. Next refresh is not due yet.")
            return
        seeds = read_seeds(opts.seeds)
        with (
            nullcontext(opts.work) if opts.work else tempfile.TemporaryDirectory(prefix="tvbox-private-")
        ) as path:
            for attempt in range(opts.outage_retries + 1):
                try:
                    result = update(
                        out,
                        Path(path),
                        seeds,
                        network=not opts.offline,
                        workers=opts.workers,
                        limit=opts.limit,
                        depth=opts.depth,
                        hold=opts.hold,
                    )
                    break
                except GatewayOutage:
                    if attempt == opts.outage_retries:
                        raise
                    print("Gateway outage. Resuming this run from the private cache in 300 s.", flush=True)
                    time.sleep(300)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
