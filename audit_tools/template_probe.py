"""Small read-only Unix adapter for reviewed XBPQ, HBPQCAT and XYQHiker rules.

Only category documents and one same-origin detail page. Never run rule code or
follow redirects, episode links, player scripts, download URLs or media URLs.
"""

import argparse
import ipaddress
import json
import re
import socket
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from discovery.drive import drive_class
from discovery.network import _address, _request
from discovery.public_urls import public_url
from discovery.upstream import _document

from .origin_probe import config_records
from .stage import inventory, sha
from .unix_probe import WORKERS, Pace

APIS = {"csp_HBPQCAT", "csp_XBPQ", "csp_XYQHiker"}
# Explicit numeric categories present in this snapshot, otherwise the first category.
CHOICE = {
    "L15-S002": "3",
    "L15-S003": "89",
    "L15-S004": "3822",
    "L13-S094": "1",
    "L13-S095": "1",
    "L14-S017": "1",
}
PLAN = "b72bdbe5af815054ae0496263bb70e41d41a141108f884ee7a3569a142f57a56"
SKIP = re.compile(
    r"网盘|云盘|盘搜|磁力|下载|夸克|授权|登录|注册|音乐|歌曲|写真|成人|伦理|MV",
    re.IGNORECASE,
)
BLOCK = re.compile(
    r"captcha|challenge-platform|验证后继续|安全验证|访问验证|<input[^>]+type=['\"]?password",
    re.IGNORECASE,
)
MEDIA = re.compile(r"\.(?:mp4|m3u8|webm|mpd)$", re.IGNORECASE)
# Detail routes only. Reject query strings and all opaque links even on the same server.
DETAIL = re.compile(
    r"/(?:archives/\d+/|v/\d+\.html|(?:detail|play|vod|video|subject|voddetail)/\d+(?:\.html)?/?)$"
)
LIMIT = 1024 * 1024


def category(sid, rule):
    pattern = rule.get("分类url") or rule["分类链接"]
    ids = (
        rule["分类名称替换词"].split("&")
        if "分类名称替换词" in rule
        else [c.partition("$")[2] for c in rule["分类"].split("#")]
    )
    chosen = CHOICE.get(sid, ids[0])
    if chosen not in ids or not re.fullmatch("[0-9]{1,9}", chosen):
        raise ValueError("Category changed")
    url = (
        pattern.removesuffix(";;d0")
        .replace("{cateId}", chosen)
        .replace("{catePg}", "1")
    )
    url = re.sub(r"\{(?:area|by|class|lang|letter|year)\}", "", url)
    if not public_url(url) or drive_class({"url": url}) or "{" in url or "}" in url:
        raise ValueError("Unsupported category template")
    return url


def sources(work, configs):
    external = config_records(work, configs)
    targets = []
    for sid, section, item, key, _ in inventory(work):
        if (
            section != "sites"
            or item.get("type") != 3
            or item["api"] not in APIS
            or drive_class(item)
        ):
            continue
        rule = item["ext"]
        if not isinstance(rule, dict):
            record = external.get(sid, ({}, None))[0]
            if record.get("status") != "JSON":
                raise ValueError("Missing external template " + sid)
            data = (configs / record["sha256"]).read_bytes()
            if sha(data) != record["sha256"]:
                raise ValueError("Changed template")
            rule = _document(data)
        if drive_class({"ext": rule}) or re.search(
            r"(?i)\b(?:cookie|authorization|password|token|auth)\b",
            json.dumps(rule, ensure_ascii=False),
        ):
            raise ValueError("Review restricted template " + sid)
        targets.append((sid, key, item["api"], rule, category(sid, rule)))
    return targets


def safe_link(base, value, detail=False):
    if not isinstance(value, str) or not value or value.startswith(("#", "?")):
        return None
    try:
        url = urljoin(base, unescape(value.strip()))
        if (
            not public_url(url)
            or drive_class({"url": url})
            or _address(base)[0] != _address(url)[0]
        ):
            return None
        parts = urlsplit(url)
        if detail and (parts.query or not DETAIL.fullmatch(parts.path)):
            return None
        if re.search(
            r"(?i)download|magnet|login|oauth|captcha|sign[-_]?in|\.torrent", url
        ):
            return None
        return url
    except ValueError:
        return None


def pieces(text, rule):
    left, sep, right = rule.partition("&&")
    if not sep or not left or not right:
        return
    for part in text.split(left)[1:]:
        value, stop, _ = part.partition(right)
        if stop:
            yield unescape(value).strip()


def one(text, rule):
    return next(pieces(text, rule), "")


def pq_pairs(rule, text):
    # Do not infer missing plugin defaults by collecting arbitrary anchors.
    for part in pieces(text, rule.get("数组", "")):
        yield one(part, rule["标题"]), one(part, rule.get("链接", 'href="&&"'))


def xy_pairs(rule, text):
    if rule["分类列表数组规则"] == "data.items":
        # Strip only the exact JSONP envelope. Never evaluate JavaScript.
        left, sep, right = rule["分类Json数据二次截取"].partition("&&")
        raw = text.strip()
        if (
            (left, sep, right) != ("jsonp(", "&&", ");")
            or not raw.startswith(left)
            or not raw.endswith(right)
        ):
            raise ValueError("Expected a single JSONP document")
        obj = json.loads(raw[len(left) : -len(right)])
        for row in obj["data"]["items"]:
            number = str(row[rule["分类片单链接"]])
            if number.isdigit():
                yield row[rule["分类片单标题"]], rule["分类片单链接加前缀"] + number
        return
    from lxml import html

    tree = html.fromstring(text)
    # Fixed alternatives for the three reviewed selectors, no XPath from source files.
    paths = {
        ".list-con&&.items": '//*[contains(concat(" ",normalize-space(@class)," ")," list-con ")]//*[contains(concat(" ",normalize-space(@class)," ")," items ")]',
        ".globalPicList&&li": '//*[contains(concat(" ",normalize-space(@class)," ")," globalPicList ")]//li',
        "body&&.bj-col4:has(img)": '//body//*[contains(concat(" ",normalize-space(@class)," ")," bj-col4 ")][.//img]',
    }
    for card in tree.xpath(paths[rule["分类列表数组规则"]]):
        link = card.xpath("(.//a[@href])[1]")
        if not link:
            continue
        title = rule["分类片单标题"]
        if title == "a&&title":
            label = link[0].get("title")
        elif title in (".title&&Text", ".sTit&&Text"):
            name = title.split("&&")[0][1:]
            label = card.xpath(
                'string((.//*[contains(concat(" ", normalize-space(@class)," "),$name)])[1])',
                name=" " + name + " ",
            )
        else:
            continue
        yield label, link[0].get("href")


def clean(value):
    return re.sub(r"\s+", "", unescape(re.sub("<[^>]+>", "", value)))


def listing(api, rule, text, url):
    pairs = xy_pairs(rule, text) if api == "csp_XYQHiker" else pq_pairs(rule, text)
    result = {}
    for title, value in pairs:
        link = safe_link(url, value, True)
        if link and isinstance(title, str) and clean(title) and not SKIP.search(title):
            result.setdefault(link, clean(title))
    return result


def episodes(rule, text, url):
    # Explicit download tables are not episode lists.
    if "跳转播放链接" in rule:
        return set()
    links = set()
    if "播放列表" in rule:
        for group in pieces(text, rule.get("播放数组", "")):
            for part in pieces(group, rule["播放列表"]):
                label = one(part, rule.get("播放标题", ">&&<"))
                href = one(part, rule.get("播放链接", 'href="&&"'))
                link = safe_link(url, href)
                if link and link != url and label and not SKIP.search(label):
                    links.add(link)
    elif "选集链接" in rule:
        from lxml import html

        tree = html.fromstring(text)
        paths = {
            "mip-search-video&&video-src": '//body//*[contains(concat(" ",normalize-space(@class)," ")," video ")]//mip-search-video/@video-src',
            "a&&href": '//*[@id="leftTabBox"]//*[contains(concat(" ",normalize-space(@class)," ")," numList ")]//li/a/@href',
        }
        for value in tree.xpath(paths[rule["选集链接"]]):
            if link := safe_link(url, value):
                links.add(link)
    return links


def fetch(url):
    try:
        info = socket.getaddrinfo(urlsplit(url).hostname, None, type=socket.SOCK_STREAM)
        if not info or any(not ipaddress.ip_address(x[4][0]).is_global for x in info):
            return "DNS_RESTRICTED", b""
        status, headers, body = _request(_address(url)[1], 8, LIMIT)
        if status != 200:
            return f"HTTP_{status}", b""
        if headers.get("Content-Type", "").split(";")[0].strip().lower() not in {
            "text/html",
            "application/json",
            "text/plain",
            "application/javascript",
            "text/javascript",
        }:
            return "UNEXPECTED_TYPE", b""
        return "OK", body
    except OSError as exc:
        return type(exc).__name__, b""


def page(event, phase, url, load, pace):
    (status, body), ms = pace.call(load, url)
    record = {
        "target": sha(url.encode()),
        "status": status,
        "ms": ms,
        "checkedAt": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    event[phase] = record
    if status != "OK":
        return ""
    record["sha256"] = sha(body)
    text = body.decode("utf-8-sig", errors="replace")
    if not text.strip():
        record["status"] = "EMPTY"
    elif BLOCK.search(text):
        record["status"] = "CHALLENGE"
    elif re.search(r"(?i)<meta[^>]+http-equiv=['\"]?refresh", text) or (
        len(text) < 2048
        and re.search(r"(?i)location\s*(?:\.href\s*=|\.replace\(|=)", text)
    ):
        record["status"] = "REDIRECT_SCRIPT"
    else:
        return re.sub(r"(?is)<!--.*?-->|<(script|style)\b[^>]*>.*?</\1\s*>", "", text)
    return ""


def simulate(target, load, pace):
    sid, key, api, rule, url = target
    event = {
        "id": sid,
        "hash": key,
        "api": api,
        "rows": 0,
        "detailRows": 0,
        "episodes": 0,
        "direct": 0,
    }

    def result(status):
        return dict(event, status=status)

    text = page(event, "category", url, load, pace)
    if not text:
        return result("CATEGORY_" + event["category"]["status"])
    if api != "csp_XYQHiker" and "数组" not in rule:
        return result("NO_EXPLICIT_SELECTOR")
    try:
        items = listing(api, rule, text, url)
    except (KeyError, TypeError, ValueError, RecursionError):
        return result("LIST_MISMATCH")
    event["rows"] = len(items)
    if not items:
        return result("LIST_MISMATCH")
    detail, title = next(iter(items.items()))
    data = page(event, "detail", detail, load, pace)
    if not data:
        return result("DETAIL_" + event["detail"]["status"])
    headings = re.findall(r"(?is)<(?:title|h1)\b[^>]*>(.*?)</(?:title|h1)>", data)
    if not any(title in clean(h) for h in headings):
        return result("DETAIL_MISMATCH")
    event["detailRows"] = 1
    links = episodes(rule, data, detail)
    event["episodes"] = len(links)
    event["direct"] = sum(bool(MEDIA.search(urlsplit(link).path)) for link in links)
    if event["direct"]:
        return result("DIRECT_REFERENCE")
    return result("EPISODE_PAGES" if links else "DETAIL_ONLY")


def combine(previous, current, out):
    """Retain one complete observation per site, plus both outcomes. Ties prefer the latest."""

    def records(path):
        lines = path.read_text().splitlines()
        rows = {item["id"]: item for item in map(json.loads, lines)}
        if len(rows) != len(lines):
            raise ValueError("Duplicate template ID")
        return rows

    old, new = records(previous), records(current)
    if old.keys() != new.keys():
        raise ValueError("Different site inventories")
    result = []
    for sid, last in new.items():
        first = old[sid]
        if (
            first["hash"] != last["hash"]
            or first["category"]["target"] != last["category"]["target"]
        ):
            raise ValueError("Template snapshot changed")
        names = ("direct", "episodes", "detailRows", "rows")
        if any(
            type(row[key]) is not int or row[key] < 0
            for row in (last, first)
            for key in names
        ):
            raise ValueError("Invalid template counters")
        if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", first["status"]):
            raise ValueError("Invalid status")
        best = max([last, first], key=lambda x: tuple(x[k] for k in names))
        result.append(
            {
                "id": sid,
                "hash": last["hash"],
                "api": last["api"],
                "status": best["status"],
                "selected": "current" if best is last else "previous",
                "previousStatus": first["status"],
                "currentStatus": last["status"],
                **{key: best[key] for key in names},
            }
        )
    out.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in result))


def run(work, configs, out, load=fetch, previous=None):
    targets = sources(work, configs)
    plan = sorted((sid, url) for sid, _, _, _, url in targets)
    if sha(json.dumps(plan, separators=(",", ":")).encode()) != PLAN:
        raise ValueError("Review changed category URLs")
    groups = defaultdict(list)
    for target in targets:
        groups[urlsplit(target[-1]).hostname].append(target)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)

    def batch(group):
        pace = Pace()
        return [simulate(t, load, pace) for t in group]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        rows = sorted(
            [r for group in pool.map(batch, groups.values()) for r in group],
            key=lambda x: x["id"],
        )
    summary = {"sites": len(rows), "status": Counter(r["status"] for r in rows)}
    for field in ("rows", "detailRows", "episodes", "direct"):
        summary[field] = sum(r[field] for r in rows)
    (out / "rows.jsonl").write_text(
        "".join(json.dumps(e, sort_keys=True) + "\n" for e in rows)
    )
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if previous:
        combine(previous, out / "rows.jsonl", out / "combined.jsonl")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--configs", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--online", action="store_true", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            run(args.work, args.configs, args.out, previous=args.previous), indent=2
        )
    )
