"""逐批复核已发布的公开订阅。报告和历史只保存脱敏结果，不发布或删除任何条目。"""

import argparse
import fcntl
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from audit_tools.shortlist import csv_file
from discovery.public_urls import public_entry, public_label, public_url

from . import cms, history, promote
from .__main__ import cli as audit
from .http import Failure, allowed
from .report import KEYS, KINDS


def _digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def _public(source):
    # Match the public feed generator. Optional empty playUrl is emitted by the
    # static discovery catalogue. Inline channels have no single feed URL.
    item = dict(source.item)
    if item.get("playUrl") == "":
        item.pop("playUrl")
    if source.kind != "lives" or "channels" not in item:
        return public_entry(item)
    channels = item.pop("channels")
    if not isinstance(channels, list) or set(item) - {"name", "key", "group", "type"}:
        return False
    if any(not public_label(v) for k, v in item.items() if k != "type"):
        return False
    for channel in channels:
        if not isinstance(channel, dict) or set(channel) - {"name", "group", "urls", "url"}:
            return False
        if any(not public_label(channel[k]) for k in ("name", "group") if k in channel):
            return False
        for key in ("urls", "url"):
            if key not in channel:
                continue
            urls = channel[key]
            if isinstance(urls, str):
                urls = urls.split("#")
            if not isinstance(urls, list) or not all(public_url(url) for url in urls):
                return False
    return True


def identities(sources):
    """Bind to the feed key and entry point, independently of the row number."""
    groups = defaultdict(list)
    for source in sources:
        item = source.item
        endpoint = item.get("api") or item.get("url")
        key = item.get("key") or (item.get("name") if not endpoint else "")
        if not endpoint and not key:
            endpoint = item.get("channels")
        groups[_digest([source.kind, key, endpoint])].append(source)
    ids = {}
    for base, group in groups.items():
        # Disambiguate repeated key/endpoint pairs by exact revision. Occurrence
        # counters are needed only for byte-identical duplicates.
        seen = Counter()
        for source in group:
            suffix = ""
            if len(group) > 1:
                seen[source.digest] += 1
                suffix = "-" + _digest([source.digest, seen[source.digest]])[:24]
            ids[source.id] = "P-" + base + suffix
    return ids


def site_uid(site: dict) -> str:
    """Stable identifier for an unambiguous native site, independent of order."""
    return "P-" + _digest(["sites", site.get("key") or "", site["api"]])


def _managed(site):
    if (
        not isinstance(site, dict)
        or set(site) != {"key", "api", "type", "name", "filterable", "quickSearch", "searchable"}
        or not public_entry(site)
        or not allowed(site["api"])
        or not cms.supports(site)
        or site["type"] not in (0, 1)
        or site["searchable"] not in (0, 1)
        or site["filterable"] != 0
        or site["quickSearch"] != 0
    ):
        return False
    return site["key"] == "x3_cms_" + hashlib.sha256(site["api"].encode()).hexdigest()[:16]


def _utc(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("缺少巡检时区")
    return parsed.astimezone(UTC)


def _journal(state):
    """Read only the ordered online journal for the exact remote subscription."""
    feed = _digest(promote.TARGET)
    folder = state / "online" / feed
    if any(p.is_symlink() for p in (state, state / "online", folder)):
        raise ValueError("巡检历史不能使用符号链接")
    if not folder.exists():
        return
    previous = ""
    finished = None
    for path in sorted(folder.iterdir()):
        if path.suffix != ".json":
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("巡检文件无效")
        doc = json.loads(path.read_bytes())
        if (
            doc["mode"] != "online"
            or doc["subscriptionHash"] != feed
            or doc["batch"] != path.stem
            or not re.fullmatch(r"[0-9]{8}T[0-9]{12}Z-[a-f0-9]{12}", path.stem)
            or doc["previousBatch"] != previous
        ):
            raise ValueError("正式巡检批次不完整")
        started = _utc(doc["startedAt"])
        ended = _utc(doc["finishedAt"])
        written = datetime.strptime(path.stem.split("-")[0], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=UTC)
        if not started <= ended <= written <= datetime.now(UTC) or (finished and started < finished):
            raise ValueError("巡检时间无效")
        observations = {}
        for row in doc["rows"]:
            uid = row["id"]
            if uid in observations or not started <= _utc(row["at"]) <= ended:
                raise ValueError("巡检记录重复或超出时间范围")
            observations[uid] = row
        if Counter(row["result"] for row in observations.values()) != doc["results"]:
            raise ValueError("巡检统计不符")
        previous, finished = path.stem, ended
        yield observations


def _official(state):
    try:
        lock = state / "online" / _digest(promote.TARGET) / ".lock"
        if lock.is_symlink():
            raise ValueError("巡检锁文件无效")
        if lock.exists():
            with lock.open("rb") as reader:
                fcntl.flock(reader, fcntl.LOCK_SH | fcntl.LOCK_NB)
                yield from _journal(state)
        else:
            yield from _journal(state)
    except (OSError, TypeError, KeyError, AttributeError, OverflowError, RecursionError) as exc:
        raise ValueError("正式巡检历史不可读") from exc


def failures(state: Path) -> set[str]:
    """Do not reinstate a failed or withdrawn site from an older passing proof."""
    blocked = set()
    for observations in _official(state):
        for uid, row in observations.items():
            if row["kind"] != "sites" or not row["managed"]:
                continue
            stages = row["stages"]
            if (
                row["result"] == "DECODED"
                and row["adapter"] == "CMS"
                and all(stages.get(k) == "OK" for k in ("home", "detail", "resolve", "play"))
                and stages.get("manifest") in {"OK", "DIRECT"}
                and stages.get("search") in {"OK", "DISABLED"}
            ):
                blocked.discard(uid)
            else:
                blocked.add(uid)
    return blocked


def _lost(row, expected):
    if (
        not row
        or row.get("managed") is not True
        or row.get("kind") != "sites"
        or row.get("adapter") != "CMS"
        or row.get("hash") != expected
        or row.get("stage") != "home"
        or row.get("result") != "HOME_FAILED"
    ):
        return False
    stages = row["stages"]
    return (
        set(stages) == set(KEYS)
        and stages["home"] in {"HTTP_404", "HTTP_410"}
        and all(
            value in {"", "NO_ID", "DISABLED", "SKIPPED", "HTTP_404", "HTTP_410"} for value in stages.values()
        )
    )


def confirmed_retirements(state: Path, sites: list[dict]) -> list[dict]:
    """Return a conservative subset of the current native sites. Never publish here.

    Rebuild every streak from consecutive records instead of trusting a single
    accumulated counter. A skipped day is fine, a skipped batch is not.
    """
    try:
        if len(sites) < 4 or any(
            not isinstance(s, dict) or not s.get("api") or not s.get("key") for s in sites
        ):
            return []
        expected = {site_uid(site): _digest([site, ""]) for site in sites if _managed(site)}
        if not expected or len({s["key"] for s in sites}) != len(sites):
            return []
        streaks = {}
        for observations in _official(state):
            current = {}
            for uid, digest in expected.items():
                row = observations.get(uid)
                if not _lost(row, digest):
                    continue
                at = _utc(row["at"])
                before, days, batches = streaks.get(uid, (None, 0, 0))
                if before is not None and (
                    _utc(row["previousAt"]) != before or row["previousResult"] != "HOME_FAILED"
                ):
                    continue
                days += int(before is None or at.date() > before.date())
                batches += 1
                if (
                    type(row["failureDays"]) is int
                    and row["failureDays"] == days
                    and type(row["failureBatches"]) is int
                    and row["failureBatches"] == batches
                    and row["delistSuggested"] is (days >= 3)
                ):
                    current[uid] = (at, days, batches)
            streaks = current
        cutoff = datetime.now(UTC) - timedelta(days=1)
        qualified = {
            uid for uid, (at, days, batches) in streaks.items() if days >= 3 and batches >= 3 and at >= cutoff
        }
        if len(qualified) * 4 > len(sites):
            return []
        return [dict(site) for site in sites if site_uid(site) in qualified]
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return []


def _outcome(row, stages):
    if row.get("excluded"):
        return "EXCLUDED", "entry"
    if row.get("error"):
        return "ADAPTER_ERROR", "entry"
    if row["kind"] == "parses":
        status = stages["resolve"]
        if status.endswith("TEMPLATE_ONLY"):
            return "TEMPLATE_ONLY", "resolve"
        if status.endswith("_REQUIRED") or status == "UNSUPPORTED":
            return "UNVERIFIED", "resolve"
        if status in {"OK", "STATIC_MEDIA"}:
            return "RESOLVED", "resolve"
        return "RESOLVE_FAILED", "resolve"
    if stages["play"] == "OK":
        return "DECODED", "play"
    if stages["play"] not in ("", "NOT_REQUESTED", "SKIPPED"):
        return "PLAY_FAILED", "play"
    if stages["manifest"] not in ("", "OK", "DIRECT", "NO_APPROVED_MEDIA"):
        return "PLAY_FAILED", "manifest"
    if stages["resolve"] == "OK":
        return "UNVERIFIED", "manifest"
    if stages["home"] in ("PLUGIN_REQUIRED", "NO_SCRIPT", "AST_ONLY", "UNSUPPORTED"):
        return "UNVERIFIED", "home"
    if stages["home"] not in ("OK", "CATEGORIES_ONLY") and not any(
        stages[key] == "OK" for key in ("category", "search", "detail")
    ):
        return "HOME_FAILED", "home"
    if stages["detail"] not in ("", "OK", "NO_ID", "LOCAL_DETAIL", "SKIPPED"):
        return "DETAIL_FAILED", "detail"
    if stages["resolve"] in ("", "NO_ID", "NO_ELIGIBLE", "SKIPPED"):
        return "UNVERIFIED", "resolve"
    return "RESOLVE_FAILED", "resolve"


def _observation(source, row, uid, previous, online):
    stages = {key: row["stages"].get(key, {}).get("status", "") for key in KEYS}
    if source.kind == "sites" and str(source.item.get("searchable", 1)) == "0":
        stages["search"] = "DISABLED"
    result, stage = _outcome(row, stages)
    prior = previous.get("stages", {})
    delta = {key: [prior[key], stages[key]] for key in KEYS if key in prior and prior[key] != stages[key]}
    changes = []
    if not previous:
        changes.append("ADDED")
    elif previous["hash"] != row["hash"]:
        changes.append("CONFIG_CHANGED")
    if previous:
        for key, label in (("search", "SEARCH"), ("resolve", "RESOLVE"), ("play", "PLAY")):
            before, after = prior[key], stages[key]
            if after in ("", "DISABLED", "SKIPPED", "NOT_REQUESTED"):
                continue
            if before == "OK" and after != "OK":
                changes.append(label + "_REGRESSION")
            if after == "OK" and before not in ("OK", "", "DISABLED", "SKIPPED", "NOT_REQUESTED"):
                changes.append(label + "_RECOVERED")
        old = previous["stage"]
        if previous["result"].endswith("_FAILED") and stages.get(old) in ("OK", "DIRECT"):
            changes.append("RECOVERED")

    # A removed episode or dead CDN segment cannot establish a dead site.
    # Only the native catalogue/list entry itself can start a removal streak.
    reliable = (
        online
        and result == "HOME_FAILED"
        and row["adapter"] in ("CMS", "直播列表")
        and stages["home"] in ("HTTP_404", "HTTP_410")
        and not any(value in {"OK", "EMPTY", "NO_MATCH", "SEARCH_UNSUPPORTED"} for value in stages.values())
    )
    days = batches = 0
    if reliable:
        days = batches = 1
        if previous.get("failureDays") and previous["hash"] == row["hash"]:
            day = datetime.fromisoformat(row["at"]).astimezone(UTC).date()
            previous_day = datetime.fromisoformat(previous["at"]).astimezone(UTC).date()
            if day < previous_day:
                raise ValueError("复核日期早于上一批次，拒绝更新历史")
            days = previous["failureDays"] + int(day > previous_day)
            batches += previous.get("failureBatches", previous["failureDays"])
    advice = []
    if days >= 3:
        advice.append("入口已在至少三个不同日期连续失效，建议人工复核下架")
    elif days:
        advice.append("入口返回 404 或 410，另日复查")
    elif result == "PLAY_FAILED":
        advice.append("复核清单和分片，换样本重试")
    elif result == "RESOLVE_FAILED":
        advice.append("复核解析接口或模板")
    elif result in ("ADAPTER_ERROR", "HOME_FAILED", "DETAIL_FAILED"):
        advice.append("复核接口和运行环境，稍后重试")
    elif result in ("TEMPLATE_ONLY", "UNVERIFIED", "RESOLVED"):
        advice.append("补充实播证据")
    elif result == "EXCLUDED":
        advice.append("单列，跳过自动播放")
    if "SEARCH_REGRESSION" in changes:
        advice.append("复查搜索接口和关键词")
    return {
        "id": uid,
        "entry": source.id,
        "kind": source.kind,
        "managed": source.kind == "sites" and _managed(source.item),
        "adapter": row["adapter"],
        "name": row["name"],
        "hash": row["hash"],
        "at": row["at"],
        "result": result,
        "stage": stage,
        "stages": stages,
        "stageChanges": delta,
        "changes": changes,
        "previousResult": previous.get("result", ""),
        "previousAt": previous.get("at", ""),
        "failureDays": days,
        "failureBatches": batches,
        "delistSuggested": days >= 3,
        "advice": "，".join(advice) or "保留并继续观察",
    }


def compare(sources, evidence, previous, online, at):
    ids = identities(sources)
    rows = []
    for source, row in zip(sources, evidence, strict=True):
        if (source.id, source.digest, source.kind) != (row["id"], row["hash"], row["kind"]):
            raise ValueError("证据和本次订阅条目不一致")
        uid = ids[source.id]
        rows.append(_observation(source, row, uid, previous.get(uid, {}), online))
    current = set(ids.values())
    for uid, old in previous.items():
        if uid not in current:
            rows.append(
                dict(
                    old,
                    at=at,
                    entry="",
                    result="REMOVED",
                    stage="subscription",
                    stages={},
                    stageChanges={},
                    changes=["REMOVED"],
                    previousResult=old["result"],
                    previousAt=old["at"],
                    failureDays=0,
                    failureBatches=0,
                    delistSuggested=False,
                    advice="对照上次订阅确认移除原因",
                )
            )
    return rows


def _export(out, doc):
    csv_file(
        out / "巡检回归.csv",
        [
            "时间UTC",
            "批次",
            "模式",
            "编号",
            "稳定编号",
            "类型",
            "名称",
            "结果",
            "阶段",
            *KEYS.values(),
            "上次时间UTC",
            "上次结果",
            "变化",
            "阶段变化",
            "连续明确失效批次",
            "连续明确失效天数",
            "建议人工下架",
            "处理建议",
            "配置指纹",
        ],
        [
            [
                r["at"],
                doc["batch"],
                doc["mode"],
                r["entry"],
                r["id"],
                KINDS[r["kind"]],
                r["name"],
                r["result"],
                r["stage"],
                *(r["stages"].get(k, "") for k in KEYS),
                r["previousAt"],
                r["previousResult"],
                "、".join(r["changes"]),
                "、".join(
                    f"{KEYS[k]} {a or '未测'} → {b or '未测'}" for k, (a, b) in r["stageChanges"].items()
                ),
                r["failureBatches"],
                r["failureDays"],
                "是" if r["delistSuggested"] else "否",
                r["advice"],
                r["hash"],
            ]
            for r in doc["rows"]
        ],
    )
    (out / "patrol.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _record(state, batch, doc):
    with NamedTemporaryFile("w", encoding="utf-8", dir=state, delete=False) as f:
        path = Path(f.name)
        try:
            json.dump(doc, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    path.replace(state / (batch + ".json"))


def _append_history(ledger, doc):
    if ledger and doc["mode"] == "online":
        events = [
            {
                "id": r["id"],
                "hash": r["hash"],
                "at": r["at"],
                "mode": "patrol",
                "result": r["result"],
                "stage": r["stage"],
                "batch": doc["batch"],
            }
            for r in doc["rows"]
        ]
        history.update(ledger, events, [])


def _run(args, state, mode):
    files = sorted(state.glob("*.json"))
    prior = json.loads(files[-1].read_bytes()) if files else {}
    previous = {r["id"]: r for r in prior.get("rows", []) if r["result"] != "REMOVED"}
    sources = []

    def loaded(items, lines):
        if not lines or any(line["state"] != "json" for line in lines):
            raise ValueError("无法读取完整订阅，未更新巡检历史")
        if args.online and any(not _public(source) for source in items):
            raise ValueError("正式巡检只接受公开、无账号信息的订阅")
        sources.extend(items)

    command = [args.config, "--out", str(args.out), "--decode"]
    command += ["--online"] if args.online else ["--fixtures", str(args.fixtures)]
    if args.parser_sample:
        command += ["--parser-sample", args.parser_sample]
    code = audit(command, on_load=loaded)
    summary = json.loads((args.out / "summary.json").read_bytes())
    evidence = (args.out / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
    rows = compare(sources, map(json.loads, evidence), previous, args.online, summary["finishedAt"])
    batch = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid4().hex[:12]
    doc = {
        "mode": mode,
        "subscriptionHash": state.name,
        "batch": batch,
        "previousBatch": prior.get("batch", ""),
        "startedAt": summary["startedAt"],
        "finishedAt": summary["finishedAt"],
        "results": Counter(r["result"] for r in rows),
        "changes": Counter(c for r in rows for c in r["changes"]),
        "delistSuggestions": sum(r["delistSuggested"] for r in rows),
        "rows": rows,
    }
    _export(args.out, doc)
    _append_history(args.ledger, doc)
    _record(state, batch, doc)
    print(json.dumps({k: v for k, v in doc.items() if k != "rows"}, ensure_ascii=False))
    return code


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="新的私有报告目录")
    parser.add_argument("--state", type=Path, required=True, help="持久私有历史目录")
    parser.add_argument("--config", default=promote.TARGET, help="公开订阅 URL 或本地副本")
    parser.add_argument("--ledger", type=Path, help="只在正式在线批次追加复验历史，保留核验表")
    parser.add_argument("--parser-sample", help="可授权披露给第三方解析器的自有公开测试视频，默认只检查模板")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--online", action="store_true", help="使用全新临时缓存核验完整公开订阅")
    mode.add_argument("--fixtures", type=Path, help="离线演示响应目录，单独留存且不写正式台账")
    args = parser.parse_args(argv)
    if args.out.exists() or args.state.resolve().is_relative_to(args.out.resolve()):
        parser.error("报告目录须为独立的新目录")
    if "://" in args.config:
        if not allowed(args.config):
            parser.error("仅接受公开订阅链接")
        feed = args.config
    else:
        feed = str(Path(args.config).resolve())
    mode = "online" if args.online else "fixtures"
    args.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    state = args.state / mode / _digest(feed)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("同一订阅巡检已在进行")
        try:
            return _run(args, state, mode)
        except (Failure, OSError, ValueError) as exc:
            parser.error("巡检未完成，未写入新批次。" + getattr(exc, "status", type(exc).__name__))


if __name__ == "__main__":
    raise SystemExit(cli())
