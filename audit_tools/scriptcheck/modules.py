"""Build a hash-bound JS module graph. Host processing is limited to parsing source text."""

import argparse
import ast
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from discovery.drive import drive_class
from discovery.network import _address, _request
from discovery.public_urls import public_url
from discovery.upstream import _document

from ..extra_vod import by_host
from ..stage import inventory, sha

# Exact ordered list of source IDs, roles and literal URLs, including the two app assets.
REVIEWED = "357b8029fe82f5bd372defd143542b4311ad3d384e901f336ecbb6f83514da8f"
LIMIT = 2 * 1024 * 1024


def parse(raw):
    js = Path(__file__).with_name("ast.cjs")
    return json.loads(
        subprocess.check_output(
            ["node", "--expose-internals", str(js)], input=raw, timeout=10
        )
    )


def body(path, digest):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid hash")
    data = (path / digest).read_bytes()
    if sha(data) != digest or len(data) > LIMIT:
        raise ValueError("Script changed")
    return data


def inspect(work):
    urls = {sha(u.encode()): u for u in json.loads((work / "jars.json").read_text())}
    catalog = _document((work / "upstream/duo.json").read_bytes())["urls"]
    entries, targets, seen = {}, [], set()
    for sid, section, item, _, pkg in inventory(work):
        if (
            section != "sites"
            or not pkg
            or pkg["state"] != "SCRIPT"
            or drive_class(item)
        ):
            continue
        api = urls[pkg["urlSha"]]
        digest = pkg["digest"]
        raw = body(work / "deps", digest)
        row = entries[sid] = {"id": sid, "digest": digest, "status": "AST_PARSED"}
        if api.endswith(".py"):
            tree = ast.parse(raw)
            row.update(
                lang="py",
                imports=sorted(
                    {
                        v.module
                        for v in ast.walk(tree)
                        if isinstance(v, ast.ImportFrom) and v.module
                    }
                    | {
                        n.name
                        for v in ast.walk(tree)
                        if isinstance(v, ast.Import)
                        for n in v.names
                    }
                ),
                exports=[
                    fn.name
                    for cls in tree.body
                    if isinstance(cls, ast.ClassDef) and cls.name == "Spider"
                    for fn in cls.body
                    if isinstance(fn, ast.FunctionDef)
                ],
            )
            continue
        parsed = parse(raw)
        row.update(lang="js", exports=parsed["exports"], imports={})
        if item.get("ext"):
            rule = urljoin(catalog[int(sid[1:3]) - 1]["url"], item["ext"])
            targets.append((sid, "rule", rule))
            row["rule"] = sha(rule.encode())
        for module in parsed["imports"]:
            address = urljoin(api, module)
            row["imports"][module] = sha(address.encode())
            if api not in seen:
                targets.append((sid, "module", address))
        seen.add(api)
    if sha(json.dumps(targets, ensure_ascii=False).encode()) != REVIEWED:
        raise ValueError(
            "Changed imports or rules. Review the original sources before use."
        )
    return entries, targets


def collect(work, assets, targets):
    checked = work / "checked"
    checked.mkdir(mode=0o700)

    def request(pace, url, spec):
        sid, kind = spec
        event = {
            "id": sid,
            "type": kind,
            "hash": sha(url.encode()),
            "checkedAt": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        if url in ["assets://js/lib/cheerio.min.js", "assets://js/lib/crypto-js.js"]:
            raw = (assets / Path(url).name).read_bytes()
            event["source"] = "app"
        else:
            if (
                not public_url(url)
                or drive_class({"url": url})
                or urlsplit(url).query
                or not url.endswith(".js")
            ):
                raise ValueError("Invalid JS dependency")
            try:
                (status, _, raw), ms = pace.call(_request, _address(url)[1], 9, LIMIT)
            except OSError as exc:
                return dict(event, status=type(exc).__name__)
            event.update(http=status, ms=ms, source="upstream")
            if status != 200:
                return dict(event, status="HTTP_" + str(status))
        try:
            src = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return dict(event, status="INVALID_UTF8")
        if len(src) < 20 or "<html" in src[:200].lower():
            return dict(event, status="INVALID_TEXT")
        parsed = parse(raw)
        if "error" in parsed:
            return dict(event, status="AST_ERROR")
        digest = sha(raw)
        (checked / digest).write_bytes(raw)
        return dict(
            event,
            status="AST_PARSED",
            digest=digest,
            size=len(raw),
            imports=len(parsed["imports"]),
        )

    jobs = [(url, (sid, kind)) for sid, kind, url in targets]
    records = by_host(jobs, request)
    (work / "fetch.json").write_text(json.dumps(records, indent=2))
    retry = {e["hash"] for e in records if e["status"] == "HTTP_503"}
    if retry:
        records = by_host(
            [job for job in jobs if sha(job[0].encode()) in retry], request
        )
        (work / "retry.json").write_text(json.dumps(records, indent=2))


def stage_graph(work, entries):
    files = [work / "fetch.json", work / "retry.json"]
    records = {
        r["hash"]: r for p in files if p.exists() for r in json.loads(p.read_text())
    }
    graph = {}

    def load(key):
        rec = records[key]
        if rec["status"] == "AST_PARSED":
            raw = body(work / "checked", rec["digest"])
            (work / "scriptcheck/assets" / rec["digest"]).write_bytes(raw)
        return rec

    for sid, row in entries.items():
        if row["lang"] != "js":
            continue
        imports = {name: load(k) for name, k in row["imports"].items()}
        row["imports"] = list(imports.values())
        rule = ""
        if "rule" in row:
            row["rule"] = load(row["rule"])
            rule = row["rule"].get("digest", "")
            if not rule:
                row["status"] = "RULE_UNRESOLVED"
        if any(m["status"] != "AST_PARSED" or m["imports"] for m in imports.values()):
            row["status"] = "IMPORT_UNRESOLVED"
        if row["status"] == "AST_PARSED":
            graph[sid] = {
                "digest": row["digest"],
                "imports": {k: m["digest"] for k, m in imports.items()},
                "rule": rule,
            }
    (work / "scriptcheck/assets/graph").write_text(
        json.dumps(graph, ensure_ascii=False)
    )
    (work / "static.json").write_text(json.dumps(list(entries.values()), indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("--online", type=Path, metavar="X3_JS_LIB")
    args = cli.parse_args()
    rows, links = inspect(args.work)
    if args.online:
        collect(args.work, args.online, links)
    else:
        stage_graph(args.work, rows)
