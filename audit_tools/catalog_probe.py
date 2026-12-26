r"""Check the public CMS directories of the X3 upstream snapshot without loading code.

python3 -m audit_tools.catalog_probe --configs /private/upstream --matrix /private/prior.csv \
    --out /private/metadata --online --keep-bodies

Inputs are NN.json for each line number, and the CSV columns 条目ID and 名称.
Use fresh private output directories per run. Omitting --online dry-runs only.
--reuse-directory checks the integrity of cached .body files before requesting details.
Never publish .body files. They are only for local parsing on an isolated emulator.
"""

import argparse
import csv
import hashlib
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree

from discovery.drive import drive_class
from discovery.network import _address, _request
from discovery.public_urls import public_url
from discovery.upstream import _document

# Exact reviewed public entry points only. Changes require a new manual review.
# The invalid Pan aggregator is retained for accounting, never contacted.
APPROVED = {
    "L05-S006": "cc855a82f44a962d25273ceed55852cf3501b6cfcc5a6136bf00a99bde70e2df",
    "L05-S007": "80e01e4f6eeaa2cc5b966731743ad450ff74b8e5574baa46ee4c6cefb62b0211",
    "L05-S008": "6c7ff7fdb0835759aa76048e5ed96bb4e8c9510fd14d1a2f5200d7b6d8895254",
    "L05-S009": "ae181e1d20cffae08449323513843e76802a5c4b05ef25234c38154ac26d7a95",
    "L05-S010": "5ae21dcb4b5630faf8f71ff7aa586a7a0effc8bb7f0f8feff7784512afd150b9",
    "L05-S011": "c690dca7aebfe6f9a7f2788a25f1f5c0ea7a577d669e82fa653e322dee02d10a",
    "L05-S012": "7224b3eed48abddef73cc7d12109ad1b0614b3adb51fff0e0f821577c5b2711e",
    "L05-S013": "662ecff9666ccdd64ba12d3190e8fbf1d99fda095871232f12f02f08e42299a8",
    "L05-S014": "1a9ed2acc377051a635c99690e5c0528695cdfdfcc7289d2917b53e4a60df4b2",
    "L05-S015": "3244395857987950256d413d5bfb66fc4ed83c37de01b77cb25f4d6d926a9fec",
    "L05-S022": "4b444a59887fe542f5716f53ce9c8a6e98f59cdf7a93ba253f56725297f0abac",
    "L05-S049": "51aa00ef91ff6bc79b033a0520a6344f0ae267ee141a174130c4fdb0e3569839",
    "L05-S050": "8a1fb74978507ba8385d49e7b946828233e8c94673f890b9f1d0ac6a472cd5ca",
    "L05-S051": "1639ff6282072f66c9d2d14e524a9a06da2e472d75f1b57f220c813ee6e5fd5d",
    "L05-S052": "23709682074e04fd2d59d4ecd417585c3aa5472de8ff9be9102372c460b9343a",
    "L05-S053": "1d627a77e697536d74d05731a32bf68f28cfe1c6bb863c4edce00767f7820324",
    "L13-S006": None,
    "L13-S138": "e8a135e8b5d2f1f2c09df7a4d5eca5d4a16a6e09e511eede2e2c44d3f5b4207e",
    "L18-S024": "827db570d348ff49b4833ca48b4152d2028b18e4872b8fcbf337b4670230bdfe",
    "L19-S032": "7fcac110f79973adcf4c893cc3e71fda3487990dc79b8c36fa19cd7f015b58b1",
}
MAX_BYTES = 2 * 1024 * 1024


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def record(sid):
    return dict(
        id=sid,
        checkedAt=datetime.now(UTC).isoformat(timespec="seconds"),
        status="INVALID_ADDRESS",
        http=None,
        contentType=None,
        size=0,
        sha256=None,
        format=None,
        rows=0,
        classes=0,
        usableRows=0,
    )


def parse(raw, kind):
    """Match the actual response, not just the server's MIME header."""
    values = []
    if kind == 0:
        text = raw.decode("utf-8-sig")
        if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
            raise ValueError("No XML DTDs allowed")
        root = ElementTree.fromstring(text)
        if root.tag != "rss":
            raise ValueError("Unexpected XML root")
        for row in root.findall("list/video"):
            values.append(
                (
                    row.findtext("id"),
                    row.findtext("name"),
                    row.findtext("type"),
                    [item.text for item in row.findall("dl/dd")],
                )
            )
        return "xml", len(root.findall("class/ty")), values
    obj = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(obj, dict) or not isinstance(obj.get("list"), list):
        raise ValueError("Expected CMS JSON directory")
    for row in obj["list"]:
        if isinstance(row, dict):
            values.append(
                (row.get("vod_id"), row.get("vod_name"), row.get("type_name"), [row.get("vod_play_url")])
            )
    classes = obj.get("class")
    return "json", len(classes) if isinstance(classes, list) else 0, values


def choose(rows):
    # Only one record from the returned catalogue. Never use titles as URL parameters.
    for pattern in (
        r"纪录片|电影|剧情片|喜剧片|动作片|动画片|剧情|动作|喜剧|爱情片",
        r"国产剧|大陆剧|内地剧|欧美剧|国产动漫|中国动漫|日韩动漫|动漫",
        r"爽文短剧",
    ):
        for row in rows:
            if (
                re.fullmatch(pattern, str(row[2]))
                and re.fullmatch(r"[0-9]{1,16}", str(row[0]))
                and not re.search(r"歌曲|演唱会|音乐|MV|写真|成人|伦理", row[1], re.IGNORECASE)
            ):
                return row
    return None


def candidates(groups):
    urls = set()
    for group in groups:
        if not isinstance(group, str):
            continue
        for item in re.split(r"\$\$\$|#", group):
            value = item.split("$", 1)[-1].strip()
            if public_url(value):
                urls.add(value)
    direct = sum(
        urlsplit(url).path.lower().endswith((".m3u8", ".mp4", ".mpd", ".webm", ".mkv", ".avi", ".flv", ".ts"))
        for url in urls
    )
    return len(urls), direct


def fetch(sid, url, kind, selected=None):
    result = record(sid)
    if selected:
        result.update(candidateUrls=0, directMediaUrls=0)
    try:
        if not public_url(url):
            return result, [], None
        status, headers, raw = _request(_address(url)[1], 8, MAX_BYTES)
        mime = headers.get("Content-Type", "").split(";")[0].strip().lower()
        result.update(
            http=status,
            contentType=mime if re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", mime) else "",
            size=len(raw),
            status="HTTP_ERROR_OR_REDIRECT",
        )
        if status != 200:
            return result, [], None
        result.update(sha256=digest(raw), status="INVALID_METADATA")
        fmt, classes, rows = parse(raw, kind)
        usable = [v for v in rows if v[0] and isinstance(v[1], str) and v[1].strip()]
        result.update(format=fmt, rows=len(rows), classes=classes, usableRows=len(usable))
        if selected:
            matches = [
                row
                for row in usable
                if str(row[0]) == str(selected[0]) and row[1].strip() == selected[1].strip()
            ]
            result["usableRows"] = len(matches)
            if len(rows) != 1 or len(matches) != 1:
                result.update(status="DETAIL_MISMATCH")
                return result, [], None
            n, direct = candidates(matches[0][3])
            result.update(
                candidateUrls=n,
                directMediaUrls=direct,
                status="DETAIL_SCHEMA_MATCH" if n else "DETAIL_NO_PUBLIC_URL",
            )
        elif usable:
            result.update(status="METADATA_SCHEMA_MATCH")
        else:
            result.update(status="METADATA_EMPTY_OR_SCHEMA_MISMATCH")
            return result, [], None
        return result, usable, raw
    except (ValueError, TypeError, RecursionError, ElementTree.ParseError):
        result.update(status="INVALID_METADATA")
    except OSError as exc:
        result.update(status="REQUEST_FAILED", error=type(exc).__name__)
    return result, [], None


def write(base, result, raw, keep):
    def save(suffix, data):
        # No partial files or world-readable bodies, even with a permissive umask.
        with NamedTemporaryFile(dir=base.parent, delete=False) as f:
            f.write(data)
        Path(f.name).replace(Path(str(base) + suffix))

    if raw is not None and keep:
        save(".body", raw)
    save(".json", json.dumps(result, ensure_ascii=False, indent=1).encode("utf-8"))


def check(args, sid, site, name):
    base = args.out / sid
    url, kind = site.get("api"), site.get("type")
    approved = (
        not drive_class(site)
        and kind in (0, 1, 4)
        and site.get("name") == name
        and public_url(url)
        and digest(url.encode()) == APPROVED[sid]
    )
    if not args.online:
        print(sid, "REVIEWED" if approved else "BLOCKED")
        return
    meta = record(sid)
    usable = []
    if not approved:
        if public_url(url):
            meta.update(status="NOT_REVIEWED")
        write(base, meta, None, False)
    elif args.reuse_directory:
        meta = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
        if meta.get("id") != sid:
            raise ValueError("Wrong cached ID")
        if meta.get("status") == "METADATA_SCHEMA_MATCH":
            raw = base.with_suffix(".body").read_bytes()
            if len(raw) > MAX_BYTES or digest(raw) != meta.get("sha256"):
                raise ValueError("Changed cached response")
            _, _, usable = parse(raw, kind)
            usable = [r for r in usable if r[0] and isinstance(r[1], str) and r[1].strip()]
    else:
        meta, usable, raw = fetch(sid, url, kind)
        write(base, meta, raw, args.keep_bodies)
        time.sleep(1)

    detail = record(sid)
    detail.update(status="NO_PUBLIC_DIRECTORY", candidateUrls=0, directMediaUrls=0)
    body = None
    if usable and kind in (0, 1):
        selected = choose(usable)
        if selected is not None:
            # SourceViewModel.getDetail uses ac=videolist for XML, ac=detail for JSON.
            query = urlencode({"ac": "videolist" if kind == 0 else "detail", "ids": selected[0]})
            target = urlsplit(url)._replace(query=query).geturl()
            detail, _, body = fetch(sid, target, kind, selected)
            time.sleep(1)
        else:
            detail.update(status="NO_MATCHING_SAMPLE")
    write(args.out / (sid + ".detail"), detail, body, args.keep_bodies)
    print(sid, meta["status"], detail["http"], detail["status"], detail["candidateUrls"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("configs", "out", "matrix"):
        parser.add_argument("--" + arg, required=True, type=Path)
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--keep-bodies", action="store_true")
    parser.add_argument("--reuse-directory", action="store_true")
    args = parser.parse_args()
    with args.matrix.open(encoding="utf-8-sig", newline="") as stream:
        names = {r["条目ID"]: r["名称"] for r in csv.DictReader(stream)}
    if args.online:
        args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
        if any(args.out.glob("L??-S???.detail.*")) or (
            not args.reuse_directory and any(args.out.glob("L??-S???.*"))
        ):
            parser.error("Use a fresh private run directory to avoid stale evidence")
    cache = {}
    for sid in sorted(APPROVED):
        line, idx = sid[1:3], int(sid[-3:]) - 1
        if line not in cache:
            cache[line] = _document((args.configs / (line + ".json")).read_bytes())["sites"]
        if idx >= len(cache[line]) or sid not in names or not isinstance(cache[line][idx], dict):
            parser.error(f"Line or matrix missing {sid}, reconcile the snapshot before retrying")
        check(args, sid, cache[line][idx], names[sid])


if __name__ == "__main__":
    main()
