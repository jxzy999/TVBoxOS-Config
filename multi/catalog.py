"""Optional read-only home directory check. No playlists, searches, plugins or media."""

from __future__ import annotations

import concurrent.futures
import json
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from .fetch import Pull, digest, resume_gateway, save_probe
from .sites import cms_url


def _pair(x, y):
    return type(x) in (str, int) and bool(str(x).strip()) and isinstance(y, str) and bool(y.strip())


def inspect(raw, t):
    """Only count catalogue records, never retain titles, IDs or response bodies."""
    try:
        src = raw.decode("utf-8-sig")
        if t == 0:
            if re.search(r"<!\s*(DOCTYPE|ENTITY)", src, re.I):
                return ("INVALID", 0, 0)
            root = ET.fromstring(src)
            if root.tag != "rss":
                return ("INVALID", 0, 0)
            c = sum(_pair(x.get("id"), x.text) for x in root.findall("class/ty"))
            n = sum(_pair(x.findtext("id"), x.findtext("name")) for x in root.findall("list/video"))
        elif t == 1:
            obj = json.loads(src)
            if not isinstance(obj, dict) or not any(isinstance(obj.get(k), list) for k in ("class", "list")):
                return ("INVALID", 0, 0)
            c = sum(
                _pair(x.get("type_id"), x.get("type_name"))
                for x in obj.get("class") or []
                if isinstance(x, dict)
            )
            n = sum(
                _pair(x.get("vod_id"), x.get("vod_name"))
                for x in obj.get("list") or []
                if isinstance(x, dict)
            )
        else:
            return ("INVALID", 0, 0)
        return ("CATALOG" if c or n else "EMPTY", c, n)
    except (UnicodeError, TypeError, ValueError, RecursionError, ET.ParseError, LookupError, OverflowError):
        return ("INVALID", 0, 0)


def checks(sites, folder: Path, *, network=False, workers=10, timeout=8, hold=()):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    client = Pull(folder, workers=workers, timeout=timeout, hold=hold) if network else None
    by_url = defaultdict(set)
    results = {}
    for key, site in sites.items():
        api = site["api"]
        t = site["type"]
        if not api or cms_url(api) != api or t not in (0, 1):
            raise ValueError("not a public CMS endpoint")
        by_url[api].add(t)

    def check(url):
        path = folder / (digest(url) + ".json")
        previous = None
        if path.is_file():
            cached = json.loads(path.read_bytes())
            if cached.get("url") != url:
                raise ValueError("wrong CMS result")
            if not network or any(cached.get(t, {}).get("status") != "GATEWAY_ERROR" for t in ("0", "1")):
                return cached
            previous = dict(cached, status="GATEWAY_ERROR")
            if not resume_gateway(previous) or urlsplit(url).hostname in client.stop:
                return cached
        if not network:
            return None
        status, raw = client.read(url)
        row = {"url": url, "at": int(time.time())}
        for t in (0, 1):
            flag, count, items = inspect(raw, t) if status == "OK" else (status, 0, 0)
            row[str(t)] = dict(status=flag, categories=count, items=items)
        return save_probe(path, row, previous)

    order = defaultdict(list)
    for url in sorted(by_url):
        order[urlsplit(url).hostname].append(url)
    batch = []
    while order:
        for host in list(order):
            batch.append(order[host].pop())
            if not order[host]:
                del order[host]
    tested = {}
    counts = Counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for i, row in enumerate(pool.map(check, batch), 1):
            if row:
                url = row["url"]
                tested[url] = row
                counts.update(row[str(t)]["status"] for t in by_url[url])
            if network and (i % 200 == 0 or i == len(batch)):
                print("catalog", i, len(batch), counts.most_common(6), flush=True)
    for key, site in sites.items():
        row = tested.get(site["api"])
        results[key] = (
            dict(
                row[str(site["type"])],
                at=row["at"],
                prior=[dict(at=h["at"], status=h["status"]) for h in row.get("prior", [])],
            )
            if row
            else dict(status="UNCHECKED", categories=0, items=0, at=0, prior=[])
        )
    return results
