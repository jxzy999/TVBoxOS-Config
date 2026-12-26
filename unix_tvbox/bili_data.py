"""Decode a bounded menu from a private, byte-matched snapshot. Never load a plugin.

The public bindings file contains hashes, not download URLs. Upstream JSON files
may be gzip data regardless of their suffix. Git blobs are checked separately
from raw bytes. The resulting draft retains public class/filter fields only.
"""

import argparse
import hashlib
import json
import zlib
from pathlib import Path

from audit_tools.stage import sha
from discovery.drive import drive_class
from discovery.upstream import _document

from . import bili_rules, http, pending, sources
from .universal import fingerprint

LIMIT = 512 * 1024
BINDINGS = Path(__file__).with_name("bili_sources.json")
# A single reviewed upstream document omitted the opening "filters" object.
# Never use heuristics to repair a different revision or accept trailing code.
_INCOMPLETE = "20933cc73976e5856406fc9625d624cb3a8992e0660478d07ab3cf429d421179"


def document(blob):
    if type(blob) is not bytes or not 0 < len(blob) <= LIMIT:
        raise ValueError("Menu size")
    kind = "JSON"
    if blob.startswith(b"\x1f\x8b"):
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            blob = dec.decompress(blob, LIMIT + 1)
        except zlib.error as exc:
            raise ValueError("Invalid gzip") from exc
        if not dec.eof or dec.unused_data or dec.unconsumed_tail or len(blob) > LIMIT:
            raise ValueError("Invalid, concatenated or oversized gzip")
        kind = "GZIP_JSON"
    if sha(blob) == _INCOMPLETE:
        blob = blob.replace('"小品": ['.encode(), '"filters":{"小品": ['.encode(), 1)
        kind = "REVIEWED_FILTER_REPAIR"
    parsed = _document(blob)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("class") or parsed.get("classes"), list):
        raise ValueError("Missing categories")
    return parsed, kind


def compile_snapshot(source, raw, binding):
    """Verify entry, JSON reference and body separately. The original URL is never called."""
    e = source.item.get("ext")
    if (
        source.kind != "sites"
        or not isinstance(e, dict)
        or not isinstance(e.get("json"), str)
        or drive_class(source.item)
        or source.digest != binding["hash"]
        or sha(e["json"].encode()) != binding["ref"]
        or sha(raw) != binding.get("body")
        or isinstance(binding.get("size"), bool)
        or len(raw) != binding["size"]
    ):
        raise ValueError("Source or document changed")
    if "git" in binding and hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() != binding["git"]:
        raise ValueError("Git object changed")
    data, kind = document(raw)
    rule = bili_rules.compile_rule(source, data)
    if not rule:
        raise ValueError("No public categories")
    return rule, kind


def load(source, folder):
    binding = json.loads(BINDINGS.read_text()).get(source.id)
    if not binding:
        return None
    digest = binding["body"]
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("Invalid document fingerprint")
    path = Path(folder) / digest
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError("Missing local menu")
    return compile_snapshot(source, path.read_bytes(), binding)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("snapshot", type=Path)
    p.add_argument("folder", type=Path, help="Local documents named by SHA-256")
    p.add_argument("--cache", required=True, action="append", type=Path)
    p.add_argument("--site", action="append", default=[])
    p.add_argument("--audit", type=Path, default=Path("audit"))
    args = p.parse_args()
    client = pending.Offline(args.cache)
    selected = pending.pending(args.audit)
    items, _ = sources.load(args.snapshot / "upstream/duo.json", None, args.snapshot)
    available = json.loads(BINDINGS.read_text())
    ids = set(args.site or available)
    rows = [s for s in items if s.id in ids and s.id in available and selected.get(s.id) == s.digest]
    if not rows or {s.id for s in rows} != ids:
        raise ValueError("Requested data not in snapshot and pending review")
    for s in rows:
        rule, kind = load(s, args.folder)
        stages, _ = bili_rules.probe(rule, client, "自然")
        print(
            json.dumps(
                dict(
                    id=s.id,
                    hash=s.digest,
                    profile=kind,
                    planHash=fingerprint(rule),
                    stages=stages,
                    at=http.timestamp(),
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
