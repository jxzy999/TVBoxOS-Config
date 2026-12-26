"""Prepare a private, throwaway offline QA APK. Never publish the assets or APK."""

import hashlib
import json
import sys
import re
from pathlib import Path

from discovery.drive import drive_class
from discovery.upstream import _document


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inventory(w):
    pkgs = {i: p for p in json.loads((w / "packages.json").read_text()) for i in p["ids"]}
    for f in sorted((w / "upstream").glob("[0-9][0-9].json")):
        a = _document(f.read_bytes())
        for section, prefix in [("sites", "S"), ("lives", "L"), ("parses", "P")]:
            for ix, item in enumerate(a.get(section, []), 1):
                sid = f"L{f.stem}-{prefix}{ix:03d}"
                p = pkgs.get(sid, {})
                content = [item, p.get("urlSha", "")]
                key = sha(
                    json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
                )
                yield sid, section, item, key, p


def stage(w):
    assets = w / "probe/assets"
    assets.mkdir(parents=True, exist_ok=True)
    with (assets / "items").open("w") as out:
        for sid, section, item, key, pkg in inventory(w):
            state = "DRIVE_SKIPPED" if drive_class(item) else pkg.get("state", "")
            row = dict(id=sid, section=section, hash=key, data=item, state=state)
            if state in ("DEX", "SCRIPT"):
                digest = pkg["digest"]
                if not re.fullmatch(r"[a-f0-9]{64}", digest):
                    raise ValueError("Invalid dependency hash")
                raw = (w / "deps" / digest).read_bytes()
                if sha(raw) != digest:
                    raise ValueError("Changed dependency " + sid)
                row["dep"] = digest
                dest = assets / (digest + (".jar" if state == "DEX" else ".txt"))
                if not dest.exists() or sha(dest.read_bytes()) != digest:
                    dest.write_bytes(raw)
            for suffix in ["", ".detail"]:
                base = w / "metadata" / (sid + suffix)
                path = Path(str(base) + ".body")
                if path.exists():
                    data = path.read_bytes()
                    meta = json.loads(Path(str(base) + ".json").read_text())
                    if sha(data) != meta["sha256"] or meta["id"] != sid:
                        raise ValueError("Changed response " + sid)
                    (assets / path.name).write_bytes(data)
                    row["fmt" + suffix] = meta["format"]
            out.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    stage(Path(sys.argv[1]))
