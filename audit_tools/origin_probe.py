"""Classify non-drive type-3 entries. One bounded GET per reviewed URL, only with --online.

python3 -m audit_tools.origin_probe /private/run --out /private/origins [--online]
To include external JSON rules, first run with --fetch-configs --online --out /private/rules,
then pass --configs /private/rules to the origin run. Never publish /private/rules.
Use --literals /private/literal.json to include reviewed DEX class constants, and
--reuse /private/origins to reuse matching URL observations from the preceding day.

Reads the snapshot and cached script text as data. Does not load plugins, execute rules,
retrieve dependency files, submit credentials or request media. A home page response
says nothing about the plugin, catalogue, playback, safety or permission to publish.
"""

import argparse
import ipaddress
import json
import re
import socket
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from discovery.drive import drive_class
from discovery.network import _address, _request
from discovery.public_urls import public_url
from discovery.upstream import _document

from .stage import inventory, sha
from .unix_probe import WORKERS, Pace

# SHA-256 of the reviewed, sorted (site ID, role, normalized target) list. No wildcard
# hosts or automatic requests when a site changes. Review locally in offline mode first.
REVIEWED = {
    # collect without --dependencies. Same reviewed list, minus the two script-only origins.
    "cd339d54198699c54675d2fcdc8d0060c0d57285778c576f3df54323ed91f353",
    "2692ce38882c8332411b1c130967acbd1fa77147afb93909878644b5f7977658",  # Config and script
    "e8a645b0e65f6e2fd499bba9c538f42443a8bd78e1936951fe4866b42288c941",  # Plus DEX
}
# A missing external document must not invalidate otherwise unchanged sites.
# For these optional sources, pin each ID's origin separately.
EXTERNAL = {
    "L13-S055": "9da21060e690b8f10e93215f774d7b4057575df5d8d4ccfd2540625e2d33a65c",
    "L13-S094": "bb58cb39a70d3fdb0315071b5d16bfbf956dc44eb0133b7a7e81f4d4148bdee4",
    "L13-S095": "2382617036b732b269dfd8d78e22e791f42412d047640fc92a148b898a48e380",
    "L13-S096": "74d9eea8ae0ab8a854d49f7eff1a57c24e73b64f6ec07ea7329c90956e4e4c9f",
    "L13-S097": "090f44751d14f2b3b2876e8f8301159282abb7091cf2c331c338b8e1200fec16",
    "L14-S015": "1b838f248de440bfcbd471953e1cee3afe6b06647ea1cb70bee58f1a10f9f006",
    "L15-S002": "401f05a76515ee86f8aba640f257bd134383c47eaf7ad8bb9e716d92cdbd834d",
    "L15-S003": "401f05a76515ee86f8aba640f257bd134383c47eaf7ad8bb9e716d92cdbd834d",
    "L15-S004": "a337c7470cfcd36bc419cd9c2494ccbc791b911bf7959743de029164c3dc0e7d",
}
PRIVATE = re.compile(
    r"cookie|auth|pass|token|key|secret|sign|session|credential|email|username|appId",
    re.IGNORECASE,
)
SCRIPT_BASE = re.compile(
    r"""(?im)^\s*(?:(?:const|let|var)\s+)?(host|baseUrl|DEFAULT_BASE|API)\s*=\s*["'](https?://[^"'\s]+)['"]\s*;?\s*$"""
)
CONFIG = re.compile(r"\.(?:json|txt|conf|yaml|yml)(?:$|[?#])", re.IGNORECASE)
DEPENDENCY = re.compile(r"\.(?:js|py|mjs|jar|dex)(?:$|[?#])", re.IGNORECASE)
SITE_KEYS = {"site", "host", "url", "siteUrl", "home", "主页url", "首页"}
# Conservative manual exclusions from these snapshots, including possible drive aggregators.
REVIEW_ONLY = {"L11-S076", "L11-S077", "L13-S112", "L13-S125", "L14-S075"}
CONTENT_LABEL = re.compile("磁力|听书|有声|音乐|体育|直播|看球|本地|应用商店|🧲")
# Only source domains identifiable from the entry, not all referenced constants.
# Excludes e.g. covers, captcha services, OCR, analytics, media and other sites.
SITE_DOMAINS = frozenset(
    [
        "www.acfun.cn",
        "www.bilibili.com",
        "www.360kan.com",
        "api.web.360kan.com",
        "yqk1.app",
        "hxqapi.hiyun.tv",
        "api-read.qmplaylet.com",
        "api.drama.9ddm.com",
        "kanju18.com",
        "dongpian18.com",
        "www.ixcyy.tv",
        "www.duboku.tv",
        "www.ikanbot.com",
        "www.1905.com",
        "tsukimi.cc",
        "next.xifanacg.com",
        "dmbus.cc",
        "girigirilove.com",
        "www.huazidm.com",
        "www.tuxiaobei.com",
        "m.youlai.cn",
        "www.btime.com",
        "www.youtube.com",
        "www.huya.com",
        "www.douyu.com",
        "www.tangdou.com",
        "www.meijumi.net",
        "www.dyg123.net",
        "www.xb6v.com",
        "www.88kanqiu.la",
        "kafeizhibo.cc",
        "www.tingyou.fm",
        "www.qtfm.cn",
        "m.djuu.com",
    ]
)


def script(work, pkg, tags):
    if pkg.get("state") != "SCRIPT":
        tags.add("SCRIPT_UNAVAILABLE")
        return []
    digest = pkg["digest"]
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid script fingerprint")
    data = (work / "deps" / digest).read_bytes()
    if sha(data) != digest:
        raise ValueError("Cached script changed")
    text = data.decode("utf-8", errors="replace")
    tags.add("SCRIPT_TEXT")
    literals = SCRIPT_BASE.findall(text)
    if len(re.findall("https?://", text)) > len(literals):
        tags.add("OTHER_SCRIPT_REFERENCES")
    return [("SCRIPT_BASE", value) for _, value in literals]


def category(ext):
    # Only uncomplicated category/page templates and a numeric ID actually declared
    # by the source. Do not evaluate expressions or fill unknown filter parameters.
    pattern = ext["分类url"]
    first = str(ext.get("分类", "")).split("#")[0].partition("$")[2]
    if not re.fullmatch(r"[0-9]{1,9}", first) or not isinstance(pattern, str):
        return None
    if not re.fullmatch(
        r"https?://[a-zA-Z0-9.-]+/[\w/.-]*\{cateId\}[\w/.-]*\{catePg\}\.html", pattern
    ):
        return None
    return pattern.replace("{cateId}", first).replace("{catePg}", "1")


def fields(ext, tags):
    if isinstance(ext, str) and ext.lstrip().startswith("{"):
        try:
            ext = json.loads(ext)
        except (ValueError, RecursionError):
            tags.add("OPAQUE_EXT")
            return []
        tags.add("INLINE_JSON")
    if isinstance(ext, str):
        if CONFIG.search(ext):
            tags.add("CONFIG_REFERENCE")
        elif DEPENDENCY.search(ext):
            tags.add("DEPENDENCY_REFERENCE")
        elif ext.endswith(".m3u"):
            tags.add("LIVE_PLAYLIST")
        elif ext.startswith(("http://", "https://")):
            if "|" in ext:
                tags.add("RESTRICTED")
            else:
                return [("EXT", value) for value in ext.split(",")]
        elif ext:
            tags.add("OPAQUE_EXT")
        return []
    if not isinstance(ext, dict):
        return []
    result = []
    if "分类url" in ext:
        tags.add("CATEGORY_TEMPLATE")
        if url := category(ext):
            result.append(("CATEGORY", url))
        elif public_url(ext["分类url"]) and not drive_class({"url": ext["分类url"]}):
            result.append(("TEMPLATE_BASE", _address(ext["分类url"])[0] + "/"))
    for name, value in ext.items():
        if PRIVATE.search(name):
            tags.add("RESTRICTED")
        elif name in ("config", "commonConfig", "json"):
            tags.add("CONFIG_REFERENCE")
        elif name in SITE_KEYS:
            values = value.split(",") if isinstance(value, str) else value
            for part in values if isinstance(values, list) else []:
                if not isinstance(part, str) or not part.startswith(
                    ("http://", "https://")
                ):
                    continue
                if CONFIG.search(part):
                    tags.add("CONFIG_REFERENCE")
                else:
                    result.append(("FIELD", part))
        elif (
            name != "分类url"
            and isinstance(value, str)
            and re.search(r"https?://", value)
        ):
            tags.add("OTHER_REFERENCES")
    return result


def classify(work, sid, item, pkg, constants=()):
    tags = set()
    addresses = fields(item.get("ext"), tags)
    if DEPENDENCY.search(item["api"]):
        tags.add("DEPENDENCY_REFERENCE")
        addresses.extend(script(work, pkg, tags))
    if sid in REVIEW_ONLY:
        tags.add("REVIEW_ONLY")
    if "cookie" in item or any(PRIVATE.search(k) for k in item if k != "key"):
        tags.add("RESTRICTED")
    if CONTENT_LABEL.search(item.get("name", "")):
        tags.add("OTHER_CONTENT")
    if constants:
        tags.add("DEX_REFERENCES")
        # Literal URLs may point to libraries, helpers or an obsolete fallback.
        # Use them only as supplemental evidence where there is no explicit source.
        if not addresses and "LIVE_PLAYLIST" not in tags and pkg.get("state") == "DEX":
            for url in constants:
                if (
                    public_url(url)
                    and urlsplit(url).netloc in SITE_DOMAINS
                    and urlsplit(url).path in ("", "/")
                    and not drive_class({"url": url})
                ):
                    addresses.append(("DEX_BASE", url))
                else:
                    tags.add("DEX_OTHER_REFERENCES")
    jobs = []
    for source, value in addresses:
        if not public_url(value) or drive_class({"url": value}):
            tags.add("RESTRICTED")
            continue
        parts = urlsplit(value)
        if (
            parts.query
            or (parts.port and parts.netloc != "vip.wwgz.cn:5200")
            or re.fullmatch("[0-9.]+", parts.hostname)
        ):
            tags.add("RESTRICTED")
            continue
        if "/provide/vod/" in parts.path:
            tags.add("CMS_HANDOFF")
            continue
        if source == "CATEGORY":
            kind = "CATEGORY"
        elif parts.path == "/api.php/v1.vod":
            kind = "API"
        elif parts.path in ("", "/"):
            kind = "BASE"
        else:
            tags.add("NON_ROOT_REFERENCE")
            continue
        tags.update([source, kind])
        jobs.append((sid, kind, _address(value)[1]))
    if {"RESTRICTED", "REVIEW_ONLY"} & tags:
        jobs.clear()
    return sorted(tags or {"NO_EXPLICIT_SITE"}), jobs


CONFIG_DIGEST = "07019e3477b11921bf6bd22dd90108dac95d2971e76aa267f637cec946ad52c6"


def config_plan(work):
    index = _document((work / "upstream/duo.json").read_bytes())["urls"]
    jobs = defaultdict(list)
    for sid, section, item, _, pkg in inventory(work):
        if section != "sites" or item.get("type") != 3 or drive_class(item):
            continue
        tags, _ = classify(work, sid, item, pkg)
        if "CONFIG_REFERENCE" not in tags or {"RESTRICTED", "REVIEW_ONLY"} & set(tags):
            continue
        ext = item.get("ext")
        candidates = (
            [ext]
            if isinstance(ext, str)
            else [ext.get(k) for k in ("json", "config", "commonConfig")]
            if isinstance(ext, dict)
            else []
        )
        for value in candidates:
            if not isinstance(value, str) or not value.startswith(
                ("./", "http://", "https://")
            ):
                continue
            url = urljoin(index[int(sid[1:3]) - 1]["url"], value)
            if not public_url(url) or drive_class({"url": url}):
                continue
            parts = urlsplit(url)
            if (
                parts.hostname
                not in {"120.46.39.251", "nos.netease.com", "szyyds.cn", "bd.qiqiv.cn"}
                or parts.query
                or parts.port
                or not parts.path.endswith((".json", ".txt"))
            ):
                continue
            jobs[_address(url)[1]].append(sid)
    return sorted(jobs.items())


def fetch_config(url, ids, where):
    event = {
        "ids": ids,
        "target": sha(url.encode()),
        "checkedAt": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    try:
        info = socket.getaddrinfo(urlsplit(url).hostname, None, type=socket.SOCK_STREAM)
        if not info or any(not ipaddress.ip_address(x[4][0]).is_global for x in info):
            return dict(event, status="DNS_RESTRICTED")
        status, _, data = _request(url, 8, 512 * 1024)
        if status != 200:
            return dict(event, status=f"HTTP_{status}")
        event["sha256"] = sha(data)
        obj = _document(data)
        if not isinstance(obj, (dict, list)):
            return dict(event, status="NON_OBJECT")
        (where / event["sha256"]).write_bytes(data)
        return dict(event, status="JSON")
    except (TypeError, ValueError, RecursionError):
        return dict(event, status="NON_JSON")
    except OSError:
        return dict(event, status="REQUEST_FAILED")


def configs(work, out, online=False):
    plan = config_plan(work)
    digest = sha(json.dumps(plan, separators=(",", ":")).encode())
    if not online:
        return {
            "digest": digest,
            "urls": len(plan),
            "sites": sum(len(ids) for _, ids in plan),
        }
    if digest != CONFIG_DIGEST:
        raise ValueError("Review configuration URLs before fetching")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    groups = defaultdict(list)
    for url, ids in plan:
        groups[urlsplit(url).hostname].append((url, ids))

    def batch(group):
        pace = Pace()
        return [pace.call(fetch_config, url, ids, out)[0] for url, ids in group]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        events = [e for group in pool.map(batch, groups.values()) for e in group]
    (out / "configs.jsonl").write_text(
        "".join(json.dumps(e, sort_keys=True) + "\n" for e in events)
    )
    return {"digest": digest, "counts": Counter(e["status"] for e in events)}


def config_records(work, folder):
    # Accept only the reviewed, matching inputs and never follow URLs discovered in nested files.
    plan = config_plan(work)
    if sha(json.dumps(plan, separators=(",", ":")).encode()) != CONFIG_DIGEST:
        raise ValueError("Configuration sources changed")
    expected = {sha(url.encode()): ids for url, ids in plan}
    results = {}
    for line in (folder / "configs.jsonl").read_text().splitlines():
        record = json.loads(line)
        ids = expected.pop(record["target"], None)
        if ids != record["ids"] or not re.fullmatch(
            "JSON|REQUEST_FAILED|HTTP_[0-9]{3}|DNS_RESTRICTED|NON_JSON|NON_OBJECT",
            record["status"],
        ):
            raise ValueError("Unknown configuration evidence")
        observation = {
            "status": record["status"],
            "target": record["target"],
            "checkedAt": datetime.fromisoformat(record["checkedAt"]).isoformat(),
        }
        origin = None
        if record["status"] == "JSON":
            digest = record["sha256"]
            if not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError("Unexpected config fingerprint")
            data = (folder / digest).read_bytes()
            if sha(data) != digest:
                raise ValueError("Cached rule changed")
            observation["sha256"] = digest
            obj = _document(data)
            if (
                isinstance(obj, dict)
                and not drive_class({"ext": obj})
                and not any(PRIVATE.search(k) for k in obj)
            ):
                for field in ("首页推荐链接", "分类url", "分类链接", "apiDomain"):
                    value = obj.get(field)
                    if public_url(value) and not drive_class({"url": value}):
                        origin = _address(value)[0] + "/"
                        break
        for sid in ids:
            results[sid] = (observation, origin)
    if expected:
        raise ValueError("Incomplete configuration evidence")
    return results


def collect(work, literals=None, configs=None):
    external = config_records(work, configs) if configs else {}
    extra = json.loads(literals.read_text()) if literals else {}
    if not isinstance(extra, dict) or any(
        not isinstance(values, list) for values in extra.values()
    ):
        raise ValueError("Expected site ID to origin list mapping")
    rows, plan = {}, []
    for sid, section, item, key, pkg in inventory(work):
        if section != "sites" or item.get("type") != 3 or drive_class(item):
            continue
        tags, jobs = classify(work, sid, item, pkg, extra.get(sid, ()))
        rows[sid] = {"id": sid, "hash": key, "tags": tags, "checks": []}
        plan.extend(jobs)
        if sid in external:
            event, origin = external[sid]
            rows[sid]["config"] = event
            if origin and EXTERNAL.get(sid) == sha(origin.encode()):
                tags.append("EXTERNAL_BASE")
                plan.append((sid, "EXTERNAL_BASE", origin))
            elif origin:
                tags.append("EXTERNAL_REVIEW")
    return rows, sorted(set(plan))


def request(url):
    # The project URL validator checks literal addresses. Also reject non-global DNS answers.
    parts = urlsplit(url)
    try:
        info = socket.getaddrinfo(parts.hostname, None, type=socket.SOCK_STREAM)
        if not info or any(not ipaddress.ip_address(x[4][0]).is_global for x in info):
            return {"status": "DNS_RESTRICTED"}
        status, _, raw = _request(url, 8, 65536, probe=True)
    except (ValueError, OSError) as exc:
        return {"status": "REQUEST_FAILED", "error": type(exc).__name__}
    if status != 200 or not raw:
        return {
            "status": f"HTTP_{status}" if status != 200 else "EMPTY",
            "http": status,
        }
    body = raw.removeprefix(b"\xef\xbb\xbf").lstrip()
    if re.search(rb"(?i)<(?:!doctype\s+html|html|head|body)\b", body[:2048]):
        kind = "HTML"
    elif body.startswith((b"{", b"[")):
        kind = "JSON_PREFIX"
    else:
        kind = "OTHER"
    return {"status": "RESPONSE", "http": status, "prefix": kind, "bytesRead": len(raw)}


def recent(reuse):
    if not reuse:
        return {}
    result = {}
    for line in (reuse / "requests.jsonl").read_text().splitlines():
        row = json.loads(line)
        when = datetime.fromisoformat(row["checkedAt"])
        age = (datetime.now(UTC) - when).total_seconds()
        if not 0 <= age < 86400:
            continue
        # Only retain structured fields from a prior private run, never URLs or body data.
        status = row["status"]
        if not re.fullmatch(
            r"RESPONSE|REQUEST_FAILED|HTTP_[0-9]{3}|DNS_RESTRICTED|EMPTY", status
        ):
            raise ValueError("Unexpected cached request status")
        saved = {
            "target": row["target"],
            "checkedAt": when.isoformat(timespec="seconds"),
            "status": status,
        }
        for key in ("ms", "http", "bytesRead"):
            if key in row:
                saved[key] = int(row[key])
        if status == "RESPONSE":
            if (
                saved.get("http") != 200
                or not 0 < saved.get("bytesRead", 0) <= 65536
                or row["prefix"] not in {"HTML", "JSON_PREFIX", "OTHER"}
            ):
                raise ValueError("Inconsistent cached response")
            saved["prefix"] = row["prefix"]
        if "error" in row and re.fullmatch(r"[A-Za-z]{1,48}", row["error"]):
            saved["error"] = row["error"]
        result[row["target"]] = saved
    return result


def check(plan, reuse):
    cache = recent(reuse)
    groups = defaultdict(lambda: defaultdict(list))
    for sid, kind, url in plan:
        groups[urlsplit(url).hostname][url].append((sid, kind))

    def batch(host):
        records = []
        pace = Pace()
        for url, entries in host.items():
            target = sha(url.encode())
            ids = [sid for sid, _ in entries]
            if target in cache:
                records.append(dict(cache[target], ids=ids, reused=True))
                continue
            value, ms = pace.call(request, url)
            records.append(
                dict(
                    ids=ids,
                    target=target,
                    ms=ms,
                    checkedAt=datetime.now(UTC).isoformat(timespec="seconds"),
                    **value,
                )
            )
        return records

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return [event for group in pool.map(batch, groups.values()) for event in group]


def run(work, out, online=False, literals=None, reuse=None, configs=None):
    rows, plan = collect(work, literals, configs)
    digest = sha(json.dumps(plan, separators=(",", ":")).encode())
    fixed = [job for job in plan if job[1] != "EXTERNAL_BASE"]
    if (
        online
        and sha(json.dumps(fixed, separators=(",", ":")).encode()) not in REVIEWED
    ):
        raise ValueError(
            "Review changed site list offline before enabling network requests"
        )
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    events = check(plan, reuse) if online else []
    for e in events:
        for sid in e["ids"]:
            rows[sid]["checks"].append({k: v for k, v in e.items() if k != "ids"})
    for row in rows.values():
        statuses = {r["status"] for r in row["checks"]}
        row["status"] = (
            "RESPONSE"
            if "RESPONSE" in statuses
            else "NO_RESPONSE_CONFIRMED"
            if statuses
            else "NOT_REQUESTED"
        )
    summary = {
        "sites": len(rows),
        "online": online,
        "configuration": Counter(
            r["config"]["status"] for r in rows.values() if "config" in r
        ),
        "planDigest": digest,
        "plannedSites": len({s for s, _, _ in plan}),
        "reused": sum(1 for e in events if e.get("reused")),
        "plannedUrls": len({u for _, _, u in plan}),
        "status": Counter(r["status"] for r in rows.values()),
        "requests": Counter(e["status"] for e in events),
        "tags": Counter(k for r in rows.values() for k in r["tags"]),
    }
    for name, data in (("rows", rows.values()), ("requests", events)):
        (out / (name + ".jsonl")).write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in data)
        )
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n"
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--literals", type=Path)
    parser.add_argument("--reuse", type=Path)
    parser.add_argument("--online", action="store_true")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--fetch-configs", action="store_true")
    source.add_argument("--configs", type=Path)
    options = parser.parse_args()
    if options.fetch_configs:
        report = configs(options.work, options.out, options.online)
    else:
        report = run(
            options.work,
            options.out,
            options.online,
            options.literals,
            options.reuse,
            options.configs,
        )
    print(json.dumps(report, indent=2))
