"""A single public CMS search sample for each directory already returning records."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree as ET

from .catalog import _pair
from .fetch import CyclePauses, Pull, digest, resume_gateway, save_probe
from .sites import cms_url

WORD = "中国"


def search_url(site):
    api = site["api"]
    if site["type"] not in (0, 1) or not api or api != cms_url(api):
        raise ValueError("not a public CMS API")
    params = {"wd": WORD}
    if site["type"] == 1:
        params["ac"] = "detail"
    return api + ("&" if "?" in api else "?") + urlencode(params)


def matches(raw, t):
    try:
        txt = raw.decode("utf-8-sig")
        if t == 0:
            if re.search(r"<!\s*(DOCTYPE|ENTITY)", txt, re.I):
                return "INVALID", 0
            root = ET.fromstring(txt)
            if root.tag != "rss" or root.find("list") is None:
                return "INVALID", 0
            rows = ((x.findtext("id"), x.findtext("name")) for x in root.findall("list/video"))
        elif t == 1:
            d = json.loads(txt)
            if not isinstance(d, dict) or not isinstance(d.get("list"), list):
                return "INVALID", 0
            rows = ((x.get("vod_id"), x.get("vod_name")) for x in d["list"] if isinstance(x, dict))
        else:
            return "INVALID", 0
        count = sum(1 for id_, name in rows if _pair(id_, name) and WORD in name)
        return ("MATCH" if count else "NO_MATCH", count)
    except (ValueError, UnicodeError, TypeError, RecursionError, ET.ParseError, LookupError, OverflowError):
        return "INVALID", 0


def sample(sites, results, folder, *, network, workers=6, hold=()):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    blocked = hold if isinstance(hold, CyclePauses) else set(hold)
    blocked.update(
        urlsplit(sites[k]["api"]).hostname
        for k, t in results.items()
        if t["status"] in {"HTTP_429", "HTTP_401", "HTTP_451", "HOST_PAUSED"}
    )
    worker = Pull(folder, workers=workers, timeout=9, hold=blocked) if network else None

    def check(site):
        key = site["key"]
        if results[key]["status"] != "CATALOG":
            return key, dict(status="NO_CATALOG", at=0, matches=0)
        if not site["searchable"]:
            return key, dict(status="DISABLED", at=0, matches=0)
        url = search_url(site)
        file = folder / (digest(url) + ".json")
        previous = None
        if file.is_file():
            previous = json.loads(file.read_bytes())
            if not network or not resume_gateway(previous) or urlsplit(url).hostname in worker.stop:
                return key, previous
        if not network:
            return key, dict(status="UNCHECKED", at=0, matches=0)
        status, raw = worker.read(url)
        # Do not follow results, redirects or returned playback addresses.
        state, count = matches(raw, site["type"]) if status == "OK" else (status, 0)
        report = dict(status=state, at=int(time.time()), matches=count)
        return key, save_probe(file, report, previous)

    counters = Counter()
    with ThreadPoolExecutor(max_workers=workers) as threads:
        for key, report in threads.map(check, sites.values()):
            results[key]["search"] = report
            counters[report["status"]] += 1
    if network:
        print("search", dict(counters), flush=True)


def published_site(site, result):
    # A negative sample for one word does not prove the absence of search.
    # Keep the advertised global search setting and limit quick search to
    # endpoints with a matching result and an upstream opt-in.
    quick = int(site["quickSearch"] and site["searchable"] and result["search"]["status"] == "MATCH")
    return dict(site, quickSearch=quick)
