"""Append UTC audit observations and update exact resource identities.

    python3 -m unix_tvbox.history /private/tvbox-unix --audit audit

A Unix event represents one row at the time of the run, not a new network
request. Online batches may reuse cached replies. History never advances the
last actual test date. Only explicitly dated decisions can change that date.
"""

import argparse
import csv
import fcntl
import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

HISTORY = "复验历史.csv"
TABLE = "核验表.csv"
EVENT = ("id", "hash", "at", "mode", "result", "stage", "batch")
DECISION = ("id", "hash", "ruleHash", "decision", "reason", "checkedAt", "successAt")
COLUMNS = dict(
    zip(
        DECISION[2:],
        (
            "通用规则指纹",
            "通用核验结论",
            "通用核验原因",
            "最近实测时间UTC",
            "最近成功时间UTC",
        ),
    )
)
PRIVATE = re.compile(r"(?i)://|(?:password|passwd|cookie|token|authorization|secret)\s*[:=]|bearer\s+")


def _utc(value):
    if not value:
        return ""
    when = datetime.fromisoformat(value)
    if when.tzinfo is None:
        raise ValueError("时间须含时区")
    return when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _date(value):
    return datetime.fromisoformat(value) if value else datetime.min.replace(tzinfo=timezone.utc)


def _project(row, fields):
    out = {}
    for key in fields:
        value = row[key]
        if not isinstance(value, str) or PRIVATE.search(value) or "\x00" in value:
            raise ValueError("核验数据包含非文本字段或私有数据")
        if key in ("at", "checkedAt", "successAt"):
            value = _utc(value)
        if value.lstrip().startswith(("=", "+", "-", "@")):
            value = "'" + value
        out[key] = value
    if not out["id"] or not out["hash"] or ("at" in out and not out["at"]):
        raise ValueError("条目编号、资源指纹和事件时间不能为空")
    return out


def _read(path):
    if not path.is_file():
        return [], []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []
        if not fields or len(set(fields)) != len(fields):
            raise ValueError("核验表头缺失或重复")
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise ValueError("核验表行宽有误")
        return fields, rows


def _write(path, fields, rows):
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8-sig", newline="", delete=False) as f:
        temp = Path(f.name)
        try:
            writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _apply(old, current):
    """Preserve measured dates across reuse and reject stale measurements."""
    previous = old.get("checkedAt", "")
    incoming = current["checkedAt"]
    if incoming and _date(incoming) < _date(previous):
        return old
    merged = dict(current)
    merged["checkedAt"] = incoming or previous
    merged["successAt"] = max(old.get("successAt", ""), current["successAt"], key=_date)
    return merged


def _update(folder, events, decisions, *, partial=False):
    history = folder / HISTORY
    fields, archived = _read(history)
    if fields and fields != list(EVENT):
        raise ValueError("历史列不匹配")
    unique = {tuple(_project(r, EVENT).values()) for r in archived}
    appended = []
    for raw in events:
        event = _project(raw, EVENT)
        key = tuple(event.values())
        if key not in unique:
            unique.add(key)
            appended.append(event)

    current = {}
    for raw in decisions:
        decision = _project(raw, DECISION)
        pair = decision["id"], decision["hash"]
        if current.setdefault(pair, decision) != decision:
            raise ValueError("同一条目和资源指纹存在多条不同决策")
    updated = 0
    resource_path = folder / "resources.csv"
    if current:
        path = folder / TABLE
        names, old = _read(path)
        if names and names != list(DECISION):
            raise ValueError("独立核验表列不匹配")
        prior_table = {(r["id"], r["hash"]): r for r in old}
        if partial:
            if len(old) != len({r["id"] for r in old}) or not set(current) <= set(prior_table):
                raise ValueError("定向复验的条目编号或指纹已变化")
            if not {(r["id"], r["hash"]) for r in appended} <= set(current):
                raise ValueError("定向复验含批次外的历史")
        current = {key: _apply(prior_table.get(key, {}), value) for key, value in current.items()}
        columns, resources = _read(resource_path)
        if columns:
            if not {"条目ID", "资源指纹"}.issubset(columns):
                raise ValueError("资源表缺少条目ID或资源指纹")
            for row in resources:
                pair = row["条目ID"], row["资源指纹"]
                if pair not in current:
                    continue
                prior = {k: row.get(v, "") for k, v in COLUMNS.items()}
                merged = _apply(prior, current[pair])
                current[pair] = dict(current[pair], **merged)
                if prior != {k: merged[k] for k in COLUMNS}:
                    row.update({col: merged[field] for field, col in COLUMNS.items()})
                    updated += 1
            if updated:
                columns.extend(v for v in COLUMNS.values() if v not in columns)
        table = (
            [current.get((r["id"], r["hash"]), r) for r in old] if partial else list(current.values())
        )
        # Reconcile the pending index in the same locked operation. Preserve
        # every unchanged row and its actual previous observation timestamp.
        pending_path = folder / "待适配.csv"
        pending_fields, pending_rows = _read(pending_path) if partial else ([], [])
        new_pending = None
        if pending_fields:
            expected = {(r["id"], r["hash"]) for r in old if r["decision"] == "待适配"}
            actual = {(r["id"], r["hash"]) for r in pending_rows}
            if len(actual) != len(pending_rows) or actual != expected:
                raise ValueError("定向复验前待适配表身份不一致")
            wanted = {(r["id"], r["hash"]) for r in table if r["decision"] == "待适配"}
            if not wanted <= actual:
                raise ValueError("新增待适配项须重新生成索引")
            new_pending = [r for r in pending_rows if (r["id"], r["hash"]) in wanted]
        if table != old:
            _write(path, DECISION, table)
        if updated:
            _write(resource_path, columns, resources)
        if new_pending is not None and new_pending != pending_rows:
            _write(pending_path, pending_fields, new_pending)
    if appended:
        appended.sort(key=lambda r: (_date(r["at"]), r["batch"], r["id"], r["stage"]))
        _write(history, EVENT, archived + appended)
    return {
        "added": len(appended),
        "total": len(archived) + len(appended),
        "updated": updated,
        "decisions": len(current),
    }


def update(folder: Path, events: list[dict], decisions: list[dict], *, partial=False):
    """Lock one audit directory. For a targeted batch preserve every unseen decision."""
    if partial and not decisions:
        raise ValueError("定向复验必须有相应决策")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return _update(folder, events, decisions, partial=partial)
    finally:
        os.close(fd)


def _event(sid, fingerprint, at, mode, result, stage, batch):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", sid) or not re.fullmatch("[a-f0-9]{64}", fingerprint):
        raise ValueError("历史报告的条目标识或资源指纹无效")
    return dict(id=sid, hash=fingerprint, at=_utc(at), mode=mode, result=result, stage=stage, batch=batch)


def _legacy(folder):
    """Use dated checks only. Config rows bind their original resource hashes."""
    root = folder / "evidence"
    hashes = {}
    config = root / "android.jsonl"
    if config.is_file():
        with config.open(encoding="utf-8-sig") as f:
            for row in map(json.loads, f):
                if row.get("phase") == "config" and row.get("hash"):
                    hashes[row["id"]] = row["hash"]
    selection = root / "selection.json"
    if selection.is_file():
        for sid, row in json.loads(selection.read_bytes()).items():
            if row.get("hash") and hashes.setdefault(sid, row["hash"]) != row["hash"]:
                raise ValueError("旧检查与原配置资源指纹不一致")
    for name, batch in (("interfaces.jsonl", "audit-interfaces"), ("playlists.json", "audit-playlists")):
        path = root / name
        if not path.is_file():
            continue
        records = (
            map(json.loads, path.read_text(encoding="utf-8-sig").splitlines())
            if name.endswith(".jsonl")
            else json.loads(path.read_bytes())
        )
        for r in records:
            sid = r["id"]
            if sid not in hashes or not r.get("checkedAt"):
                continue
            result = r["status"]
            mode = (
                "单纯归类"
                if result
                in {"NO_PUBLIC_DIRECTORY", "INVALID_ADDRESS", "PRIVATE_OR_SENSITIVE", "PLUGIN_REQUIRED"}
                else "联网批次"
            )
            stage = {"directory": "目录", "detail": "详情"}.get(r.get("method"), "直播列表")
            yield _event(sid, hashes[sid], r["checkedAt"], mode, result, stage, batch)


def _outcome(row, mode):
    stages = row.get("stages", {})
    adapter = row.get("adapter")
    if row.get("excluded"):
        return "单纯归类", "网盘单列", "筛选"
    if row.get("error"):
        return "单纯归类", "适配异常", "适配"
    if adapter in {"依赖缺失", "Python静态检查", "其他接口", "无效条目"}:
        return "单纯归类", adapter, "适配"
    if row.get("kind") == "parses" and not stages.get("resolve", {}).get("requests"):
        return "单纯归类", "未调用解析服务", "解析器"
    origins = row.get("origins")
    if adapter in {"JVM隔离", "插件"}:
        if origins:
            return mode, "原站有响应" if "RESPONSE" in origins else "原站未确认", "原站"
        return "单纯归类", "引用已有隔离记录" if row.get("jvm") else "需插件", "插件"
    for key, title in (
        ("play", "解码"),
        ("manifest", "清单"),
        ("resolve", "解析"),
        ("detail", "详情"),
        ("search", "搜索"),
        ("category", "分类"),
        ("home", "首页"),
    ):
        step = stages.get(key, {})
        status = step.get("status", "")
        if step.get("offline") or status in {
            "",
            "SKIPPED",
            "DISABLED",
            "NO_ID",
            "NO_EPISODE",
            "NOT_REQUESTED",
            "NO_APPROVED_MEDIA",
            "NO_ELIGIBLE",
            "NO_TEMPLATE",
            "POST_REQUIRED",
            "AUTH_QUERY_FIELD",
            "PRIVATE_QUERY_FIELD",
            "SIGNED_REQUEST_REQUIRED",
            "UNSUPPORTED_METHOD",
            "RESTRICTED",
            "SKIPPED_AUDIO",
        }:
            continue
        if key == "play" and status == "OK" and not step.get("frames"):
            return "单纯归类", "无帧数证据", title
        if status in {
            "CATEGORIES_ONLY",
            "NO_MENU",
            "RULE_AST_ERROR",
            "PLUGIN_REQUIRED",
            "INVALID_ADDRESS",
            "AST_SNAPSHOT_UNAVAILABLE",
        }:
            mode = "单纯归类"
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,47}", status):
            status = "其他状态"
        return mode, status, title
    return "单纯归类", "无实测步骤", "筛选"


def _reports(root):
    for summary in sorted(root.rglob("summary.json")):
        evidence = summary.with_name("evidence.jsonl")
        if not evidence.is_file() or any(
            p.lower().startswith("demo") for p in summary.relative_to(root).parts
        ):
            continue
        info = json.loads(summary.read_bytes())
        if info.get("fixtures") or info.get("transport", {}).get("fixtureHits"):
            continue
        if not info.get("startedAt") or not isinstance(info.get("online"), bool):
            continue
        started = _utc(info["startedAt"])
        tag = hashlib.sha256(evidence.read_bytes()).hexdigest()[:16]
        batch = "unix-" + started + "-" + tag
        mode = "联网批次" if info["online"] else "离线重放"
        ids = set()
        with evidence.open(encoding="utf-8-sig") as f:
            for row in map(json.loads, f):
                sid = row["id"]
                if sid in ids:
                    raise ValueError("Unix 报告条目编号重复")
                ids.add(sid)
                yield _event(sid, row["hash"], row.get("at") or started, *_outcome(row, mode), batch)
        if info.get("entries", len(ids)) != len(ids):
            raise ValueError("Unix 报告条目总数与汇总不一致")


def import_history(root: Path, folder: Path):
    """Import completed reports and timestamped audit/evidence records, never refresh decisions."""
    root, folder = Path(root), Path(folder)
    if not root.is_dir():
        raise ValueError("找不到历史报告目录")
    events = list(_legacy(folder)) + list(_reports(root))
    unique = {tuple(event.values()): event for event in events}
    stats = update(folder, list(unique.values()), [])
    stats["modes"] = dict(Counter(e["mode"] for e in unique.values()))
    stats["batches"] = len({e["batch"] for e in unique.values()})
    return stats


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, help="Unix 历史报告目录")
    cli.add_argument("--audit", type=Path, default=Path("audit"), help="台账目录，默认 audit")
    args = cli.parse_args()
    print(json.dumps(import_history(args.root, args.audit), ensure_ascii=False, indent=2))


def record_publication(folder, accepted, publication):
    """Update the matching source rows only after an acknowledged publication."""
    folder = Path(folder)
    path = folder / "resources.csv"
    if (
        not path.exists()
        or publication.get("dry_run")
        or not re.fullmatch("[0-9a-f]{40}", publication["commit"])
    ):
        return
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        fields, rows = _read(path)
        for field in ("正式站点键", "正式发布版本", "历史发布状态", "历史发布判定"):
            if field not in fields:
                fields.append(field)
        for row in rows:
            pair = (row["条目ID"], row["资源指纹"])
            key = accepted.get(pair)
            if key:
                if (
                    row.get("正式站点键") == key
                    and row.get("发布状态") == "已发布"
                    and key not in publication.get("updated", [])
                ):
                    continue
                row["历史发布状态"] = row.get("历史发布状态") or row.get("发布状态", "")
                row["历史发布判定"] = row.get("历史发布判定") or row.get("发布判定", "")
                row.update(
                    正式站点键=key,
                    正式发布版本=publication["commit"],
                    发布状态="已发布",
                    发布判定="原生 JSON · Android 缓存回放通过",
                )
            elif row.get("正式站点键") in publication.get("removed", []):
                row.update(
                    正式发布版本=publication["commit"], 发布状态="已下架", 发布判定="多次异日巡检确认入口失效"
                )
        for name in ("发布判定", "发布状态"):
            if name not in fields:
                fields.append(name)
        _write(path, fields, rows)
    finally:
        os.close(fd)
