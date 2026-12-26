"""Locate public origin candidates inside each configured DEX provider class, offline.

No code execution or deobfuscation. This yields private suggestions for manual review,
not an allowlist or proof that a hostname is the provider's home page.
"""

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from subprocess import DEVNULL, PIPE, Popen

from discovery.drive import drive_class
from discovery.public_urls import public_url

from .stage import sha

CLASS = re.compile(
    rb"^  Class descriptor  : 'Lcom/github/catvod/spider/([A-Za-z0-9_]+)(?:\$[^;]*)?;'"
)
URL = re.compile(
    rb'(?:const-string(?:/jumbo)? v\d+, |value\s+: )"(https?://[a-zA-Z0-9.-]+)([/"])([^"]*)"?.*'
)
METHOD = re.compile(
    rb"^\s+name\s+: '(init|homeContent|homeVideoContent|categoryContent|detailContent|searchContent|playerContent)'"
)
EXCLUDE = re.compile(
    r"(?:^|[.])(?:baidu|quark|alipan|aliyundrive|uc|189|xunlei|115|123pan|139|weixin|example|localhost|googleapis|gitee|github|githubusercontent|jsdelivr|google)\.",
    re.IGNORECASE,
)


def extract(lines, classes):
    found = {k: {"seen": False, "methods": set(), "hosts": set()} for k in classes}
    current = None
    for line in lines:
        if line.startswith(b"  Class descriptor"):
            m = CLASS.match(line)
            current = found.get(m[1].decode()) if m else None
        if current is None:
            continue
        current["seen"] = True
        match = METHOD.match(line)
        if match:
            current["methods"].add(match[1].decode())
        if b"http" not in line:
            continue
        m = URL.search(line)
        if not m:
            continue
        host = m[1].decode().lower() + "/"
        # Only direct string literals for public web origins. No query parameters,
        # headers, IPs, media, login endpoints or links to cloud-drive providers.
        if m[2] == b"/" and (
            len(m[3]) > 100
            or re.search(rb"[?=@#%]|auth|token|login|\.m3u8|\.mp4", m[3], re.IGNORECASE)
        ):
            continue
        if not re.search(r"\.[a-z]{2,20}/$", host) or EXCLUDE.search(
            host.split("//")[1]
        ):
            continue
        if public_url(host) and not drive_class({"url": host}):
            current["hosts"].add(host)
    return found


def scan(assets, dexdump):
    packages = defaultdict(list)
    for row in map(json.loads, (assets / "items").read_text().splitlines()):
        if row["state"] == "DEX" and not drive_class(row["data"]):
            packages[row["dep"]].append(row)
    summary, candidates = [], {}
    for dep, rows in packages.items():
        if not re.fullmatch("[0-9a-f]{64}", dep):
            raise ValueError("Unsafe dependency name")
        filename = assets / (dep + ".jar")
        if sha(filename.read_bytes()) != dep:
            raise ValueError("Dependency changed")
        classes = {r["id"]: r["data"]["api"].removeprefix("csp_") for r in rows}
        with Popen(
            [str(dexdump), "-d", str(filename)], stdout=PIPE, stderr=DEVNULL
        ) as child:
            data = extract(child.stdout, classes.values())
            if child.wait() != 0:
                raise ValueError("Failed to read DEX " + dep)
        for r in rows:
            sid = r["id"]
            info = data[classes[sid]]
            summary.append(
                {
                    "id": sid,
                    "hash": r["hash"],
                    "dep": dep,
                    "entryFound": info["seen"],
                    "declared": sorted(info["methods"]),
                    "originCount": len(info["hosts"]),
                }
            )
            if info["hosts"]:
                candidates[sid] = sorted(info["hosts"])
    return sorted(summary, key=lambda r: r["id"]), candidates


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("work", type=Path)
    args.add_argument("dexdump", type=Path)
    cfg = args.parse_args()
    summary, candidates = scan(cfg.work / "probe/assets", cfg.dexdump)
    (cfg.work / "classes.jsonl").write_text(
        "".join(json.dumps(s) + "\n" for s in summary)
    )
    (cfg.work / "literal.json").write_text(json.dumps(candidates, indent=2))
    print(
        "DEX entries",
        len(summary),
        "found",
        sum(r["entryFound"] for r in summary),
        "with origins",
        len(candidates),
        "origin counts",
        Counter(r["originCount"] for r in summary),
    )
