"""Build a private expanded VOD trial from a completed Unix run. Never publish it."""

import argparse
import json
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from discovery.drive import drive_class
from discovery.public_urls import public_entry
from discovery.static_feed import encode
from discovery.upstream import _document

from . import catalog_probe as cms
from . import shortlist, unix_manifest, unix_probe
from .release import candidates, read
from .stage import inventory, sha


def eligible(item):
    return (
        type(item.get("type")) is int
        and item["type"] in (0, 1)
        and not drive_class(item)
        and public_entry(item)
        and not set(item)
        - {"key", "name", "api", "type", "searchable", "filterable", "quickSearch"}
    )


def snapshot(work):
    folder = work / "unix-probe"
    summary = read(folder / "summary.json")
    events = [
        json.loads(line)
        for line in (folder / "attempts.jsonl").read_text().splitlines()
    ]
    if unix_probe.summarize(events) != summary:
        raise ValueError("Inconsistent directory evidence")
    metrics = {r["id"]: r for r in summary["results"]}
    known = {r["id"]: r for r in candidates(work, require_android=False)}
    samples = {
        sha(url.encode()): (url, rows)
        for url, rows in unix_manifest.targets(work).items()
    }
    records = read(folder / "hls.json")
    # rank also checks exact sample provenance, duplicates and completeness.
    live = [
        pick
        for pick in shortlist.rank(records, samples, metrics, known, 100)
        if pick[3]
    ]
    metrics = {k: v for k, v in metrics.items() if k in cms.APPROVED}
    for sid, section, item, _, _ in inventory(work):
        if sid in metrics and section == "sites":
            metrics[sid].update(name=item["name"], drive=drive_class(item))
    sites = {
        k: v["item"]
        for k, v in known.items()
        if k in metrics and v["section"] == "sites" and eligible(v["item"])
    }
    manifests = {sid: row for row in records for sid in row["ids"] if sid in sites}
    return metrics, sites, manifests, live


def other_titles(work, sid, kind):
    """Pick up to two other catalogue items, never interpolating arbitrary input."""
    base = work / "metadata"
    _, _, rows = cms.parse((base / (sid + ".body")).read_bytes(), kind)
    _, _, previous = cms.parse((base / (sid + ".detail.body")).read_bytes(), kind)
    return select_other(rows, previous)


def select_other(rows, previous):
    seen = {str(r[0]) for r in previous}
    picked = []
    for row in rows:
        if str(row[0]) in seen or not isinstance(row[1], str) or not cms.choose([row]):
            continue
        seen.add(str(row[0]))
        picked.append(row)
        if len(picked) == 2:
            break
    return picked


def hls_url(groups):
    for group in groups:
        if isinstance(group, str):
            for token in re.split(r"\$\$\$|#", group):
                url = token.split("$", 1)[-1].strip()
                if unix_manifest.allowed(
                    url,
                    unix_manifest.VOD_HOSTS
                    | {"vod1.maowushi.com", "play.modujx17.com", "svip.ryiplay18.com"},
                ):
                    return url


def by_host(jobs, check):
    grouped = defaultdict(list)
    for url, payload in jobs:
        grouped[urlsplit(url).hostname].append((url, payload))

    def batch(items):
        pace = unix_probe.Pace()
        return [check(pace, url, payload) for url, payload in items]

    with ThreadPoolExecutor(max_workers=unix_probe.WORKERS) as pool:
        return [row for group in pool.map(batch, grouped.values()) for row in group]


def supplement(work, metrics, sites, manifests):
    def fresh(pace, url, sid):
        (_event, rows, _), _ = pace.call(cms.fetch, sid, url, 1)
        primary = cms.choose(rows)
        return sid, (select_other(rows, [primary]) or [primary]) if primary else []

    derived = dict(
        by_host(
            [
                (site["api"], sid)
                for sid, site in sites.items()
                if sid in DERIVED and metrics[sid]["success"] >= 2
            ],
            fresh,
        )
    )
    if derived:
        time.sleep(unix_probe.GAP)
    jobs = []
    for sid, item in sites.items():
        if metrics[sid]["success"] < 2:
            continue
        kind = item["type"]
        rows = derived[sid] if sid in derived else other_titles(work, sid, kind)
        for row in rows:
            query = urlencode(
                {"ac": "videolist" if kind == 0 else "detail", "ids": row[0]}
            )
            jobs.append(
                (urlsplit(item["api"])._replace(query=query).geturl(), (sid, kind, row))
            )

    def detail(pace, url, payload):
        sid, kind, expected = payload
        (e, rows, _), ms = pace.call(cms.fetch, sid, url, kind, expected)
        event = {
            k: e[k]
            for k in (
                "id",
                "checkedAt",
                "status",
                "http",
                "sha256",
                "candidateUrls",
                "directMediaUrls",
            )
        }
        event.update(elapsedMs=ms, request=sha(url.encode()))
        sample = None
        if e["status"] == "DETAIL_SCHEMA_MATCH" and e["directMediaUrls"]:
            if drive_class({"ext": rows[0][3]}):
                event["status"] = "DRIVE_DEPENDENCY"
            else:
                sample = hls_url(rows[0][3])
        return event, sample

    details, urls = [], defaultdict(list)
    for event, sample in by_host(jobs, detail):
        details.append(event)
        sid = event["id"]
        # Leave denied streams alone. No redirect, bearer credential or media segment requests.
        if sample and manifests.get(sid, {}).get("http") not in (401, 403, 429, 444):
            event["sample"] = sha(sample.encode())
            if sid not in urls[sample]:
                urls[sample].append(sid)

    def check(pace, url, ids):
        event, _ = pace.call(unix_manifest.probe, url)
        if event["status"] in {"MASTER", "MEDIA"}:
            second, _ = pace.call(unix_manifest.probe, url)
            event.update(
                recheck=second["status"],
                recheckMs=second["ms"],
                recheckedAt=second["at"],
            )
        return dict(event, ids=ids)

    return details, by_host(urls.items(), check)


# Manually reviewed exact URLs. Only the plain CMS endpoint is used, never the plugin.
DERIVED = {
    "L13-S089": "471be5031f678b34b7eca52e53cd80b5665f497c33cde36427fef3413893a834",
    "L13-S091": "0d8b65c1823e6fd35c12bf36efe885d986b6b4274411eb9a2d53b8a161449afa",
    "L13-S099": "49e0eabdb034c8f3b8cad6f8a2bd1bdf70b46e98e59e3462ec77d8d46cdcc898",
    "L13-S110": "b301db37a2f747106f19aa0f29c987990c03616d3b448bc5843c997987207d6e",
    "L13-S111": "d86021d825b4a77d7721a554edc0341c0e19d851bbd9fc1f51cae8357d4f53d9",
}


def derived_sites(work):
    items = _document((work / "upstream/13.json").read_bytes())["sites"]
    result = {}
    for sid, digest in DERIVED.items():
        original = items[int(sid[-3:]) - 1]
        url = original["ext"]
        if (
            original["type"] != 3
            or original["api"] != "csp_HBcms10CAT"
            or drive_class(original)
            or not isinstance(url, str)
            or sha(url.encode()) != digest
        ):
            raise ValueError("Changed CMS endpoint " + sid)
        site = {
            "key": "cms_" + sid,
            "name": original["name"],
            "api": url,
            "type": 1,
            "searchable": 0,
            "quickSearch": 0,
            "filterable": 0,
        }
        if not eligible(site):
            raise ValueError("Unsafe derived site " + sid)
        result[sid] = site
    return result


def check_derived(sites):
    def check(pace, url, sid):
        attempts = []
        for number in range(1, unix_probe.ROUNDS + 1):
            event = unix_probe.probe((sid, 1, url), number, pace)
            event["finishedAt"] = datetime.now(UTC).isoformat(timespec="milliseconds")
            attempts.append(event)
        return attempts

    return [
        e
        for batch in by_host([(site["api"], sid) for sid, site in sites.items()], check)
        for e in batch
    ]


def choose(metrics, sites, details, hls):
    """Use exact CMS API and combined directory + detail hashes, never one shared episode."""
    rows = {}
    choices = []
    for sid, metric in metrics.items():
        site = sites.get(sid)
        checks = [e for e in details if e["id"] == sid]
        direct = sum(
            e["status"] == "DETAIL_SCHEMA_MATCH" and e["directMediaUrls"] > 0
            for e in checks
        )
        samples = {e["sample"]: e for e in hls if sid in e["ids"]}
        passed = sum(
            shortlist.stable(e) and max(e["ms"], e["recheckMs"]) <= 5000
            for e in samples.values()
        )
        row = rows[sid] = {
            "tested": len(checks),
            "direct": direct,
            "samples": len(samples),
            "passed": passed,
            "status": "暂不收录",
            "duplicate": "",
        }
        if any(e["status"] == "DRIVE_DEPENDENCY" for e in checks):
            row["status"] = "详情含网盘地址"
            continue
        if metric.get("drive"):
            row["status"] = metric["drive"]
            continue
        if (
            not site
            or not eligible(site)
            or metric["success"] < 2
            or not metric["fingerprint"]
        ):
            continue
        if not metric["direct"] or not direct:
            row["status"] = "缺少直链复核"
            continue
        choices.append(
            (not passed, -metric["success"], -direct, metric["medianMs"], sid)
        )

    selected, used = [], {}
    for *_, sid in sorted(choices):
        keys = (("api", sites[sid]["api"]), ("response", metrics[sid]["fingerprint"]))
        duplicate = next((used[k] for k in keys if k in used), None)
        if duplicate:
            rows[sid].update(status="相同入口或响应", duplicate=duplicate)
            continue
        selected.append(sid)
        used.update(dict.fromkeys(keys, sid))
        rows[sid]["status"] = "清单两测通过" if rows[sid]["passed"] else "仅目录与直链"
    return selected, rows


def build(out, base, derived, extra):
    metrics, sites, manifests, live = base
    new = {e["id"]: e for e in unix_probe.summarize(extra["attempts"])["results"]}
    if set(new) != set(derived):
        raise ValueError("Incomplete derived checks")
    metrics = {**metrics, **new}
    sites = {**sites, **derived}
    hls = list(manifests.values()) + extra["hls"]
    selected, rows = choose(metrics, sites, extra["details"], hls)
    if not selected:
        raise ValueError("No direct VOD sites")
    names = []
    for sid in sorted(rows):
        metric, row = metrics[sid], rows[sid]
        names.append(
            [
                sid,
                "独立 CMS" if sid in derived else "原接口",
                sites.get(sid, {}).get("name", metric.get("name", "")),
                metric["success"],
                metric["medianMs"],
                row["tested"],
                row["direct"],
                row["samples"],
                row["passed"],
                row["status"],
                row["duplicate"],
                "、".join(metric["failures"]),
                "、".join(sorted({e["status"] for e in hls if sid in e["ids"]})),
            ]
        )
    shortlist.csv_file(
        out / "sites.csv",
        [
            "条目ID",
            "来源",
            "站点",
            "三轮成功数",
            "成功中位毫秒",
            "补查详情数",
            "新增详情有直链",
            "清单样本数",
            "清单两测通过",
            "分级",
            "合并到",
            "目录或详情错误",
            "清单首测状态",
        ],
        names,
    )

    def write_preview(folder, ids):
        known = {}
        for sid in ids:
            item = sites[sid]
            prefix = "清单通过" if rows[sid]["passed"] else "仅目录"
            known[sid] = {"item": dict(item, name=f"〔{prefix}〕{item['name']}")}
        picks = [(sid, "", "", False, None) for sid in ids]
        return shortlist.preview(out / folder, picks + live, known)

    strict = [sid for sid in selected if rows[sid]["passed"]]
    result = {
        "checked": len(metrics),
        "derived": len(derived),
        "details": len(extra["details"]),
        "detailMatches": sum(
            r["status"] == "DETAIL_SCHEMA_MATCH" for r in extra["details"]
        ),
        "newSamples": len(extra["hls"]),
        "newTwice": sum(shortlist.stable(e) for e in extra["hls"]),
        "merged": sum(bool(r["duplicate"]) for r in rows.values()),
        "expanded": write_preview("expanded", selected),
        "strict": write_preview("strict", strict) if strict else None,
    }
    (out / "summary.json").write_bytes(encode(result))
    (out / "evidence.json").write_bytes(encode(extra))
    return result


def run(work, out):
    out.mkdir(mode=0o700, exist_ok=False)
    base = snapshot(work)
    derived = derived_sites(work)
    attempts = check_derived(derived)
    metrics = {r["id"]: r for r in unix_probe.summarize(attempts)["results"]}
    time.sleep(unix_probe.GAP)
    details, hls = supplement(
        work, {**base[0], **metrics}, {**base[1], **derived}, base[2]
    )
    return build(
        out, base, derived, {"attempts": attempts, "details": details, "hls": hls}
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--online", action="store_true", required=True)
    args = cli.parse_args()
    print(run(args.work, args.out))
