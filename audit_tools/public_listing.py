"""Check only reviewed HTML homepages for same-origin VOD detail anchors."""

import argparse
import ipaddress
import json
import re
import socket
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from discovery.network import _AGENT, _ROBOTS_LIMIT, _address, _request

from .origin_probe import REVIEWED, collect
from .stage import sha
from .unix_probe import WORKERS

# Manually identified film, series and animation entries. Never infer new hosts
# from the input observations, HTML, redirects or nested configuration files.
REVIEWED_IDS = {
    "L12-S005",
    "L12-S036",
    "L12-S045",
    "L12-S056",
    "L12-S057",
    "L12-S058",
    "L12-S062",
    "L12-S064",
    "L18-S012",
    "L18-S016",
}
LIMIT = 512 * 1024


def targets(work, evidence):
    entries, plan = collect(work, work / "literal.json")
    if sha(json.dumps(plan, separators=(",", ":")).encode()) not in REVIEWED:
        raise ValueError("Unreviewed origin plan")
    approved = {
        (sid, sha(url.encode())): url
        for sid, role, url in plan
        if role == "BASE"
        and sid in REVIEWED_IDS
        and url == _address(url, origin_only=True)[0] + "/"
    }
    selected = {}
    for raw in evidence.read_text().splitlines():
        row = json.loads(raw)
        sid = row["id"]
        if sid not in REVIEWED_IDS or row["status"] != "RESPONSE":
            continue
        if sid in selected or entries[sid]["hash"] != row["hash"]:
            raise ValueError("Duplicate or changed entry")
        for check in row["checks"]:
            if (check["status"], check.get("http"), check.get("prefix")) != (
                "RESPONSE",
                200,
                "HTML",
            ):
                continue
            url = approved.get((sid, check["target"]))
            if not url or sid in selected:
                raise ValueError("Unreviewed or ambiguous homepage")
            selected[sid] = (row["hash"], url)
    return selected


def fetch(url):
    """One policy request and at most one HTML GET. Neither follows redirects."""
    origin, normalized = _address(url, origin_only=True)
    if normalized != origin + "/" or not origin.startswith("https://"):
        raise ValueError("Expected HTTPS homepage")
    try:
        info = socket.getaddrinfo(urlsplit(url).hostname, None, type=socket.SOCK_STREAM)
        if not info or any(not ipaddress.ip_address(x[4][0]).is_global for x in info):
            return "DNS_RESTRICTED", b""
        code, headers, data = _request(origin + "/robots.txt", 8, _ROBOTS_LIMIT)
        if code not in (200, 404, 410):
            return f"ROBOTS_HTTP_{code}", b""
        delay = 1
        if code == 200:
            if b"<html" in data.lower() or b"<!doctype" in data.lower():
                return "ROBOTS_UNREADABLE", b""
            rules = RobotFileParser()
            rules.parse(data.decode("utf-8-sig").splitlines())
            if not rules.can_fetch(_AGENT, normalized):
                return "ROBOTS_DENIED", b""
            rate = rules.request_rate(_AGENT)
            delay = max(
                1,
                rules.crawl_delay(_AGENT) or 0,
                rate.seconds / rate.requests if rate and rate.requests else 0,
            )
            if delay > 30:
                return "ROBOTS_DELAY", b""
        time.sleep(delay)
        code, headers, data = _request(normalized, 8, LIMIT, {"Accept": "text/html"})
        if code != 200:
            return f"HTTP_{code}", b""
        if headers.get("Content-Type", "").split(";")[0].strip().lower() != "text/html":
            return "NOT_HTML", b""
        return "OK", data
    except (OSError, ValueError):
        return "REQUEST_FAILED", b""


# Only the two numeric detail route families observed in this review. The URL
# is used for counting, never fetched. Multiple links to a title count once.
DETAIL = re.compile(r"/(play|v)/([1-9][0-9]{0,11})(?:\.html)?/?")
BLOCKED = re.compile(
    r"captcha|challenge-platform|验证后继续|安全验证|访问验证|访问受限|请先登录|"
    r"window\.location|location\.(?:replace|href)|http-equiv\s*=\s*['\"]?refresh",
    re.IGNORECASE,
)
SKIP = re.compile(
    r"网盘|云盘|夸克|授权|登录|磁力|下载|歌曲|音乐|(?:立即|点击)?(?:播放|观看)|"
    r"^(?:详情|更多|预告|高清|完结|更新至.*|第\d+集|[\d.]+)$"
)


class Anchors(HTMLParser):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.by_route = defaultdict(dict)
        self.link = None
        self.labels = []
        self.blocked = False
        self.templates = 0

    def handle_starttag(self, tag, attrs):
        if tag == "template":
            self.templates += 1
        if self.templates:
            return
        attr = dict(attrs)
        if (tag == "base" and "href" in attr) or (
            tag == "input" and (attr.get("type") or "").lower() == "password"
        ):
            self.blocked = True
        if tag == "img" and self.link:
            self.labels.extend((attr.get("alt"), attr.get("title")))
        if tag != "a":
            return
        self.link = None
        href = attr.get("href") or ""
        if not href or any(c in href for c in ("#", "?", "\\")) or "onclick" in attr:
            return
        try:
            target = urljoin(self.url, href)
            if _address(target)[0] != _address(self.url)[0]:
                return
            self.link = DETAIL.fullmatch(urlsplit(target).path)
            self.labels = [attr.get("title")]
        except ValueError:
            return

    def handle_data(self, data):
        if self.link and not self.cdata_elem and not self.templates:
            self.labels.append(data)

    def handle_endtag(self, tag):
        if self.templates:
            if tag == "template":
                self.templates -= 1
            return
        if tag == "a" and self.link:
            kind, key = self.link.groups()
            self.link = None
            for label in self.labels:
                label = " ".join((label or "").split())
                if (
                    1 < len(label) <= 100
                    and not SKIP.search(label)
                    and re.search(r"[A-Za-z\u4e00-\u9fff]", label)
                ):
                    self.by_route[kind].setdefault(key, label)
                    break


def listing(url, data):
    text = data.decode("utf-8-sig", "replace")
    if BLOCKED.search(text):
        return "RESTRICTED", 0
    html = Anchors(url)
    try:
        html.feed(text)
        html.close()
    except (AssertionError, ValueError):
        return "INVALID_HTML", 0
    if html.blocked:
        return "RESTRICTED", 0
    count = max(
        (len(set(values.values())) for values in html.by_route.values()), default=0
    )
    return ("LISTING", count) if count >= 3 else ("NO_LISTING", 0)


def observe(url):
    status, data = fetch(url)
    return status, data, datetime.now(UTC).isoformat(timespec="seconds")


def run(work, evidence, out, online=False, load=observe):
    selected = targets(work, evidence)
    grouped = defaultdict(list)
    for sid, (digest, url) in selected.items():
        grouped[url].append((sid, digest))
    report = {"sites": len(selected), "homepages": len(grouped), "online": online}
    if not online:
        return report
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    results = []
    with ThreadPoolExecutor(max_workers=min(WORKERS, 4)) as pool:
        for url, (status, data, timestamp) in zip(grouped, pool.map(load, grouped)):
            status, count = listing(url, data) if status == "OK" else (status, 0)
            for sid, digest in grouped[url]:
                results.append(
                    {
                        "id": sid,
                        "hash": digest,
                        "status": status,
                        "rows": count,
                        "checkedAt": timestamp,
                    }
                )
    results.sort(key=lambda r: r["id"])
    (out / "rows.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in results)
    )
    report["status"] = Counter(r["status"] for r in results)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(run(args.work, args.evidence, args.out, args.online), sort_keys=True)
    )
