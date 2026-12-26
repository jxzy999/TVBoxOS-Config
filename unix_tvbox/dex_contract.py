"""Inspect declared and inherited TVBox entry points without executing providers.

Only method names and dependency hints leave the process. A WebView reference
may be optional. Hostnames in shared helpers are never attributed to a site.
"""

import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from audit_tools.stage import sha
from discovery.drive import drive_class

from .sandbox import reap_children

ENTRY = "Lcom/github/catvod/spider/"
SPIDER = "Lcom/github/catvod/crawler/Spider;"
METHODS = (
    "init",
    "homeContent",
    "homeVideoContent",
    "categoryContent",
    "searchContent",
    "detailContent",
    "playerContent",
    "proxyLocal",
)
_CLASS = re.compile(rb"^  Class descriptor\s+: '(L[^';]+;)'")
_SUPER = re.compile(rb"^  Superclass\s+: '(L[^';]+;)'")
_METHOD = re.compile(rb"^      name\s+: '([A-Za-z]+)'")
_NATIVE = re.compile(rb"^      access\s+: .*\bNATIVE\b")
_LIB = re.compile(
    rb"L?java/lang/(?:System|Runtime);?\.?->?loadLibrary|java/lang/(?:System|Runtime);?\.loadLibrary"
)
_WEB = re.compile(rb"Landroid/webkit/WebView(?:Client)?;")


def inspect(lines):
    classes = {}
    obj = None
    method = ""
    for line in lines:
        if line.startswith(b"  Class descriptor"):
            match = _CLASS.match(line)
            obj = None
            method = ""
            if match:
                name = match[1].decode("utf-8", "replace")
                obj = classes[name] = dict(parent="", own=set(), native=set(), web=False, library=False)
            continue
        if obj is None:
            continue
        if line.startswith(b"  Superclass"):
            if match := _SUPER.match(line):
                obj["parent"] = match[1].decode("utf-8", "replace")
        elif line.startswith(b"      name"):
            match = _METHOD.match(line)
            method = match[1].decode() if match else ""
            if method in METHODS:
                obj["own"].add(method)
        elif method in METHODS and _NATIVE.match(line):
            obj["native"].add(method)
        elif b"android/webkit/WebView" in line and _WEB.search(line):
            obj["web"] = True
        elif b"loadLibrary" in line and _LIB.search(line):
            obj["library"] = True
    return classes


def contract(index, api):
    if not re.fullmatch(r"csp_[A-Za-z0-9_]{1,100}", api):
        raise ValueError("Nonstandard entry")
    parent = ENTRY + api[4:] + ";"
    ancestors, inherited, direct, native = set(), set(), set(), set()
    web = library = False
    owners = []
    while parent != SPIDER and parent in index and parent not in ancestors and len(ancestors) < 24:
        obj = index[parent]
        new = obj["own"] - direct - inherited
        (inherited if ancestors else direct).update(new)
        if new:
            owners.append((parent, sorted(new)))
        native.update(new & obj["native"])
        web |= obj["web"]
        library |= obj["library"]
        ancestors.add(parent)
        parent = obj["parent"]
    return dict(
        found=bool(ancestors),
        levels=len(ancestors),
        schema=sha(json.dumps(owners, ensure_ascii=True).encode()) if owners else "",
        declared=sorted(direct),
        inherited=sorted(inherited),
        native=sorted(native),
        web=web,
        library=library,
    )


def _read(dexdump, filename):
    args = [
        "prlimit",
        "--cpu=40",
        "--as=1610612736",
        "--nofile=32",
        "--core=0",
        "--",
        "bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        "/usr/lib",
        "/usr/lib",
        "--symlink",
        "usr/lib",
        "/lib",
        "--ro-bind",
        "/lib64",
        "/lib64",
        "--dev",
        "/dev",
        "--ro-bind",
        str(dexdump),
        "/dexdump",
        "--ro-bind",
        str(filename),
        "/source.jar",
        "--",
        "/dexdump",
        "-d",
        "/source.jar",
    ]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        records = inspect(child.stdout)
        if child.wait() or not records:
            raise ValueError("DEX declaration read failed")
    return records


def scan(sources, assets, dexdump):
    packages = defaultdict(list)
    for source in sources:
        pkg = source.dep or {}
        if source.kind != "sites" or pkg.get("state") != "DEX" or drive_class(source.item):
            continue
        dep = pkg["digest"]
        if not re.fullmatch("[a-f0-9]{64}", dep):
            raise ValueError("Unexpected package digest")
        packages[dep].append(source)
    out = {}
    with reap_children():
        for dep, items in packages.items():
            path = assets / (dep + ".jar")
            if sha(path.read_bytes()) != dep:
                raise ValueError("Changed package")
            index = _read(dexdump, path)
            for s in items:
                out[s.id] = dict(hash=s.digest, dep=dep, **contract(index, s.item["api"]))
    return out


if __name__ == "__main__":
    import argparse

    from .sources import load

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("assets", type=Path)
    parser.add_argument("dexdump", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    sources, _ = load(args.snapshot / "upstream/duo.json", None, args.snapshot)
    rows = scan(sources, args.assets, args.dexdump)
    args.out.write_text(json.dumps(rows, sort_keys=True) + "\n")
    print(len(rows), "DEX entries")
