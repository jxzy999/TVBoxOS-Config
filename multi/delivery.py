"""Check only files published in our own feed. Never follow a subscription link."""

import argparse
import hashlib
import json
import os
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from .assemble import ROOT
from .discover import _AGENT, NoRedirect
from .fetch import store
from .verify import check


def inspect(folder, receipt, *, download=False):
    folder, receipt = Path(folder), Path(receipt)
    if receipt.is_symlink() or receipt.resolve().is_relative_to(folder.resolve()):
        raise ValueError("use a separate receipt outside feed")
    summary = check(folder)
    start = datetime.fromisoformat(summary["completed_at"]).timestamp()
    files = {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file()}
    proof = {}
    if receipt.is_file():
        proof = json.loads(receipt.read_bytes())
        if not isinstance(proof, dict) or not proof.keys() <= files.keys():
            raise ValueError("receipt has unexpected files")
    target = {}
    for name, p in files.items():
        body = p.read_bytes()
        target[name] = dict(
            url=ROOT + name, status=200, sha256=hashlib.sha256(body).hexdigest(), bytes=len(body)
        )
        if name in proof:
            actual = proof[name]
            stamp = actual.get("observed")
            if (
                type(stamp) is not int
                or not start <= stamp <= time.time() + 60
                or actual != dict(target[name], observed=stamp)
            ):
                raise ValueError("receipt does not match this release: " + name)
    if not download and proof.keys() != files.keys():
        raise ValueError("incomplete or missing receipt")
    if download:
        receipt.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        client = urllib.request.build_opener(NoRedirect)
        for name, expected in sorted(target.items()):
            if name in proof:
                continue
            time.sleep(0.45)
            req = urllib.request.Request(
                expected["url"], headers={"Accept-Encoding": "identity", "User-Agent": _AGENT}
            )
            with client.open(req, timeout=25) as res:
                body = res.read(expected["bytes"] + 1)
                if (
                    res.status != 200
                    or len(body) != expected["bytes"]
                    or hashlib.sha256(body).hexdigest() != expected["sha256"]
                ):
                    raise ValueError("remote file mismatch: " + name)
            proof[name] = dict(expected, observed=int(time.time()))
            store(receipt, (json.dumps(proof, sort_keys=True, indent=2) + "\n").encode())
    return len(proof)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feed", type=Path)
    parser.add_argument("receipt", type=Path, help="one JSON receipt per release")
    parser.add_argument(
        "--download", action="store_true", help="download missing files from our own GitHub Raw URLs"
    )
    args = parser.parse_args()
    os.umask(0o077)
    print(
        "OK", inspect(args.feed, args.receipt, download=args.download), "files matching the download receipt"
    )


if __name__ == "__main__":
    main()
