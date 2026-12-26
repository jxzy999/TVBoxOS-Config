"""Exercise one Linux JVM per unresolved DEX entry. No device, no guest network.

Use --sdk with a local Android SDK declarations jar if desired. Output files
contain counters only. A completed ID is resumed only for identical inputs.
"""

import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic

from audit_tools.stage import sha

from . import history, http, logic, plugins, runtime, sandbox, universal


def check_profile(work, sdk, keyword, observe=False):
    source = Path(__file__).parent
    files = [
        *sorted((source / "jvm").glob("*.java")),
        source / "jvm/maven.lock",
        source / "runtime.py",
        Path(__file__),
    ]
    return universal.fingerprint(
        dict(
            files=[sha(p.read_bytes()) for p in files],
            sdk=sha(sdk.read_bytes()) if sdk else "",
            keyword=keyword,
            observe=observe,
            translation=sha((work / "translated/index.json").read_bytes()),
        )
    )


def _data(s, restricted):
    data = dict(s.item)
    if restricted:
        data.pop("ext", None)
    return data


def attempt(source, *, profile, work, jdk, sdk, path, keyword, restricted, observe=False):
    t = monotonic()
    start = http.timestamp()
    events = [] if observe else None
    jvm = runtime.invoke(work, jdk, path, _data(source, restricted), keyword, sdk=sdk, observe=events)
    if restricted and source.item.get("ext"):
        jvm["extOmitted"] = True
    return dict(
        id=source.id,
        hash=source.digest,
        dep=source.dep["digest"],
        profile=profile,
        start=start,
        at=http.timestamp(),
        ms=int(1000 * (monotonic() - t)),
        jvm=jvm,
        **({"attempts": events} if observe else {}),
    )


def task(items, provenance, profile, paths, out, *, work, jdk, sdk, keyword, workers=3, observe=False):
    out.mkdir(exist_ok=True, mode=0o700, parents=True)

    def test(s):
        restricted = provenance[s.id]["需复核字段"] == "是"
        if s.digest != provenance[s.id]["资源指纹"] or not re.fullmatch(r"L\d{2}-S\d{3}", s.id):
            raise ValueError("Mismatched provenance")
        dep = s.dep["digest"]
        key = universal.fingerprint([profile, s.digest, dep, restricted, s.id])
        dest = out / (key + ".json")
        if dest.exists():
            row = json.loads(dest.read_bytes())
            if (
                row["id"] != s.id
                or row["hash"] != s.digest
                or row["profile"] != profile
                or row["dep"] != dep
                or runtime.clean(json.dumps(row["jvm"])) != row["jvm"]
                or (observe and runtime.attempts(row.get("attempts")) != row.get("attempts"))
                or (not observe and "attempts" in row)
            ):
                raise ValueError("Cached run identity changed")
            return row, True
        row = attempt(
            s,
            profile=profile,
            work=work,
            jdk=jdk,
            sdk=sdk,
            path=paths[dep],
            keyword=keyword,
            restricted=restricted,
            observe=observe,
        )
        temp = dest.with_suffix(".tmp")
        temp.write_text(json.dumps(row, sort_keys=True) + "\n")
        temp.replace(dest)
        return row, False

    with sandbox.reap_children(), ThreadPoolExecutor(max_workers=workers) as pool:
        yield from pool.map(test, items)


def run(args):
    if args.observe:
        if args.out.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError("Host observations belong outside the repository")
        args.out.mkdir(parents=True, mode=0o700, exist_ok=True)
        if args.out.stat().st_mode & 0o077:
            raise ValueError("Set a private output directory with mode 0700")
    jdk = Path(os.environ["JAVA_HOME"]).resolve()
    items = logic.select(args.snapshot, args.ledger)
    plugins.prepare(args.work, jdk, False)
    paths, groups = logic.packages(items, args.snapshot, args.work)
    to_check = sorted(sid for ids in groups.values() for sid in ids)
    if args.entry:
        if not set(args.entry) <= set(to_check):
            raise ValueError("Not an unresolved DEX record")
        to_check = sorted(set(args.entry))
    provenance = {r["条目ID"]: r for r in history._read(args.ledger / "原站溯源.csv")[1]}
    profile = check_profile(args.work, args.sdk, args.keyword, args.observe)
    count = reused = 0
    records = []
    batch = []
    args.out.mkdir(parents=True, exist_ok=True, mode=0o700)
    result = args.out / (profile + ".jsonl")
    for row, read in task(
        [items[k] for k in to_check],
        provenance,
        profile,
        paths,
        args.out / "jobs",
        work=args.work,
        jdk=jdk,
        sdk=args.sdk,
        keyword=args.keyword,
        workers=args.workers,
        observe=args.observe,
    ):
        records.append(row)
        count += 1
        reused += int(read)
        batch.append(row)
        if len(batch) == 10 or count == len(to_check):
            dest = args.out / ("probe-" + batch[0]["id"] + "-" + batch[-1]["id"] + ".json")
            temp = dest.with_suffix(".tmp")
            temp.write_text(json.dumps(batch, sort_keys=True) + "\n")
            temp.replace(dest)
            print(count, len(to_check), reused, "reused", batch[-1]["id"], flush=True)
            batch = []
    result.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
    print("Saved", len(records), profile)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("snapshot", "work", "out"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--ledger", type=Path, default=Path("audit"))
    cli.add_argument("--sdk", type=Path)
    cli.add_argument("--keyword", default="自然")
    cli.add_argument("--entry", action="append")
    cli.add_argument(
        "--observe",
        action="store_true",
        help="Save host-only HTTP attempts in the private output, still offline",
    )
    cli.add_argument("--workers", type=int, choices=range(1, 5), default=3)
    run(cli.parse_args())


if __name__ == "__main__":
    main()
