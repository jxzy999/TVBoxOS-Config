"""Load one TVBox JSON/JSONC, a local multi-repository index, or a checked snapshot."""

import json
from dataclasses import dataclass
from urllib.parse import urljoin

from audit_tools.stage import inventory, sha
from discovery.drive import drive_class
from discovery.upstream import _document

from .http import Failure, allowed


@dataclass
class Source:
    id: str
    kind: str
    item: dict
    digest: str
    base: str = ""
    dep: dict | None = None


def load(config, client, snapshot=None):
    remote = isinstance(config, str) and config.startswith(("https://", "http://"))
    if remote and (snapshot or not allowed(config)):
        raise ValueError("Expected a public TVBox URL without a local snapshot")
    root = None if remote else config.resolve()
    entries = []
    lines = []

    def parse(data, base, path, depth):
        if len(data) > 8 * 1024 * 1024 or depth > 3:
            raise ValueError("Invalid config size or depth")
        doc = _document(data)
        if not isinstance(doc, dict) or not any(k in doc for k in ("urls", "sites", "lives", "parses")):
            raise ValueError("Expected a TVBox document")
        for k in ("urls", "sites", "lives", "parses"):
            if not isinstance(doc.get(k, []), list):
                raise ValueError("Invalid configuration array")
        if any(k in doc for k in ("sites", "lives", "parses")) or not doc.get("urls"):
            if len(lines) >= 128:
                raise ValueError("Too many sources")
            n = len(lines) + 1
            lines.append(dict(line=n, state="json", sha256=sha(data)))
            for kind, prefix in [("sites", "S"), ("lives", "L"), ("parses", "P")]:
                for j, row in enumerate(doc.get(kind, []), 1):
                    if len(entries) >= 20000:
                        raise ValueError("Too many entries")
                    raw = row if isinstance(row, dict) else {}
                    key = sha(
                        json.dumps(
                            [row, doc.get("spider", "")],
                            sort_keys=True,
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ).encode()
                    )
                    entries.append(Source(f"L{n:02d}-{prefix}{j:03d}", kind, raw, key, base))
        for row in doc.get("urls", []):
            if len(lines) >= 128:
                raise ValueError("Too many sources")
            try:
                link = row.get("url") if isinstance(row, dict) else row
                if not isinstance(link, str) or not link:
                    raise Failure("INVALID_URL")
                if drive_class({"url": link}):
                    raise Failure("DRIVE")
                url = urljoin(base, link)
                if allowed(url):
                    parse(client.get(url), url, None, depth + 1)
                elif path and not link.startswith(("/", "\\")) and ":" not in link:
                    sub = (path.parent / link).resolve()
                    if (
                        not sub.is_relative_to(root.parent)
                        or sub.suffix.lower() not in (".json", ".jsonc", ".txt")
                        or sub.stat().st_size > 8 * 1024 * 1024
                    ):
                        raise Failure("INVALID_LOCAL")
                    parse(sub.read_bytes(), "", sub, depth + 1)
                else:
                    raise Failure("INVALID_URL")
            except (ValueError, Failure, OSError, RecursionError) as exc:
                lines.append(dict(line=len(lines) + 1, state=getattr(exc, "status", "INVALID_CONFIG")))

    if snapshot:
        upstream = snapshot / "upstream"
        if config.read_bytes() != (upstream / "duo.json").read_bytes():
            raise ValueError("Different upstream index")
        index = _document(config.read_bytes())["urls"]
        report = json.loads((upstream / "live/results.json").read_text())
        if len(report) != len(index):
            raise ValueError("Incomplete source matrix")
        accepted = set()
        for n, r in enumerate(report, 1):
            if r["line"] != n:
                raise ValueError("Line mismatch")
            p = upstream / f"{n:02d}.json"
            if r["state"] == "json":
                if sha(p.read_bytes()) != r["sha256"]:
                    raise ValueError("Changed source file")
                accepted.add(n)
            reason = r.get("err", "")
            info = reason if reason.startswith("HTTP ") and reason[5:].isdigit() else ""
            if reason == "Origin not approved":
                info = "ORIGIN_NOT_APPROVED"
            lines.append(dict(line=n, state=r["state"], http=info, sha256=r.get("sha256", "")))
        for sid, kind, row, h, pkg in inventory(snapshot):
            n = int(sid[1:3])
            if n not in accepted:
                raise ValueError("Unrecorded line")
            entries.append(Source(sid, kind, row, h, index[n - 1]["url"], pkg))
    elif remote:
        parse(client.get(config, limit=8 * 1024 * 1024), config, None, 0)
    else:
        parse(root.read_bytes(), "", root, 0)
    if len(entries) != len({r.id for r in entries}):
        raise ValueError("Duplicate entry ID")
    return entries, lines
