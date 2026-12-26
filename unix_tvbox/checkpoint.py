"""Archive bounded, redacted experiments. Only pipeline.gate can accept a site.

One directory lock protects the history, public inventory and progress view.
The archive is immutable. Retrying exactly the same batch is idempotent.
"""

import fcntl
import json
import os
import re
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import history, pending
from .http import timestamp
from .universal import fingerprint

PROGRESS = "适配进度.csv"
FIELDS = (
    "id",
    "hash",
    "batch",
    "at",
    "adapter",
    "planHash",
    "route",
    "mode",
    "home",
    "category",
    "search",
    "detail",
    "episode",
    "resolve",
    "manifest",
    "play",
    "android",
    "reason",
)
MODES = {"规则分析", "离线重放", "Linux 联网", "Linux 隔离", "Android 离线接口", "Android 模拟器"}
ROUTES = {"待确认", "仅声明代理能力", "入口代理", "必须代理", "混用", "样本直连出帧", "直连候选"}
_SAFE = re.compile(r"[a-zA-Z0-9_ -]{1,70}")
_HEX = re.compile("[a-f0-9]{64}")
_STAGE = (
    "home",
    "recent",
    "category",
    "search",
    "detail",
    "episode",
    "resolve",
    "manifest",
    "play",
    "android",
    "init",
    "entry",
    "profile",
)
_COUNTS = (
    "count",
    "classes",
    "filters",
    "matched",
    "groups",
    "episodes",
    "direct",
    "proxy",
    "tests",
    "bytes",
    "frames",
    "distinctFrames",
    "light",
    "movement",
    "width",
    "height",
    "positionMs",
    "rendered",
    "dropped",
    "firstFrameMs",
    "errors",
    "requests",
    "reused",
    "ms",
)


def redact(stages):
    clean = {}
    for stage in _STAGE:
        if stage not in stages:
            continue
        item = stages[stage]
        if not isinstance(item, dict) or not _SAFE.fullmatch(str(item.get("status", ""))):
            raise ValueError("Unrecognized stage result")
        safe = {"status": item["status"]}
        for field in _COUNTS:
            value = item.get(field)
            if type(value) is int and 0 <= value < 2**40:
                safe[field] = value
        clean[stage] = safe
    return clean


def observation(source, family, mode, stages, reason, *, rule=None, route="待确认", at=None, attempts=()):
    if (
        source.kind != "sites"
        or not re.fullmatch("L[0-9]{2}-S[0-9]{3}", source.id)
        or not _HEX.fullmatch(source.digest)
        or not re.fullmatch("[a-z0-9_.-]{2,48}", family)
        or route not in ROUTES
        or mode not in MODES
    ):
        raise ValueError("Invalid provider or review group")
    if not re.fullmatch(r"[\w \-，。/、（）]{1,176}", reason) or history.PRIVATE.search(reason):
        raise ValueError("Use an endpoint-free review note")
    attempts = list(attempts)
    checks = []
    for entry in attempts:
        if not _SAFE.fullmatch(entry["status"]) or not _HEX.fullmatch(entry["target"]):
            raise ValueError("Invalid observation")
        checks.append(dict(at=history._utc(entry["at"]), target=entry["target"], status=entry["status"]))
    clean = redact(stages)
    if not clean or not reason or any(not e["at"] for e in checks):
        raise ValueError("Missing observation")
    return dict(
        id=source.id,
        hash=source.digest,
        adapter=family,
        planHash=fingerprint(rule) if rule else "",
        mode=mode,
        route=route,
        stages=clean,
        at=history._utc(at or timestamp()),
        reason=reason,
        attempts=checks,
    )


def _progress(r, batch):
    row = {k: r.get(k, "") for k in FIELDS}
    for k in FIELDS:
        if k in r["stages"]:
            row[k] = r["stages"][k]["status"]
    return dict(row, batch=batch)


def _event(r, batch, at, mode, result, stage):
    return dict(id=r["id"], hash=r["hash"], at=at, mode=mode, result=result, stage=stage, batch=batch)


def _record(folder, batch, rows):
    fields, registry = history._read(folder / history.TABLE)
    decisions = {(r["id"], r["hash"]): r for r in registry}
    selected = pending.pending(folder)
    queue_fields, queue = history._read(folder / pending.QUEUE)
    pending.summary(queue, selected)
    queued = {r["id"]: r for r in queue}
    pfields, progress = history._read(folder / PROGRESS)
    if pfields and pfields != list(FIELDS):
        raise ValueError("Progress columns changed")
    state = {(r["id"], r["hash"]): r for r in progress}
    events = []
    changes = []
    for r in rows:
        sid = r["id"]
        pair = sid, r["hash"]
        if selected.get(sid) != r["hash"] or decisions[pair]["successAt"]:
            raise ValueError("Not pending or already accepted: " + sid)
        if (
            r["mode"] not in MODES
            or r["route"] not in ROUTES
            or not r["at"]
            or r["stages"] != redact(r["stages"])
            or (pair in state and history._date(state[pair]["at"]) > history._date(r["at"]))
        ):
            raise ValueError("Invalid or older observation")
        stage = "适配/" + r["adapter"]
        for n, e in enumerate(r["attempts"], 1):
            events.append(_event(r, batch, e["at"], "Linux 联网", e["status"], stage + "/请求" + str(n)))
        events.append(_event(r, batch, r["at"], r["mode"], r["reason"], stage))
        if r.get("supplement"):
            # A secondary implementation may fail earlier than the recorded one.
            # Retain its evidence without replacing the selected adaptation.
            if pair not in state or r["supplement"] is not True:
                raise ValueError("Supplement requires a previous adaptation")
            changes.append(decisions[pair])
            continue
        measured = r["mode"] in {"Linux 联网", "Linux 隔离", "Android 模拟器", "Android 离线接口"}
        entry = _progress(r, batch)
        state[pair] = entry
        item = queued[sid]
        if r["planHash"]:
            item.update(adapter=r["adapter"], action=r["mode"], planHash=r["planHash"], at=r["at"])
            for k in pending.STAGES:
                item[k] = entry[k]
            for k in ("classes", "filters", "episodes"):
                item[k] = str(r["stages"].get("detail" if k == "episodes" else "home", {}).get(k, ""))
            item["candidates"] = str(r["stages"].get("resolve", {}).get("direct", 0))
        d = dict(decisions[pair], reason=r["adapter"] + " / " + r["route"] + " / " + r["reason"])
        if r["planHash"]:
            d["ruleHash"] = r["planHash"]
        if measured:
            d["checkedAt"] = r["at"]
        changes.append(d)
    summary = history._update(folder, events, changes, partial=True)
    history._write(folder / pending.QUEUE, queue_fields, queue)
    history._write(folder / PROGRESS, FIELDS, [state[p] for p in sorted(state)])
    summary["touched"] = len(state)
    return summary


def archive(folder, batch, rows):
    """Use only locally generated observations, never use URL or plugin content as input."""
    rows = list(rows)
    if not re.fullmatch("[0-9]{3,4}-[a-z0-9-]{1,48}", batch):
        raise ValueError("Expected a numbered batch")
    if not 1 <= len(rows) <= 10 or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Choose one to ten distinct unresolved sites")
    folder = Path(folder)
    dest = folder / "batches"
    dest.mkdir(exist_ok=True)
    path = dest / (batch + ".json")
    doc = dict(version=1, batch=batch, entries=rows)
    data = json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if history.PRIVATE.search(data):
        raise ValueError("No URLs or credentials in a checkpoint")
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if path.exists():
            if path.read_text() != data:
                raise ValueError("Batch name already used")
            return dict(added=0, updated=0)
        with NamedTemporaryFile("w", dir=dest, encoding="utf-8", delete=False) as output:
            output.write(data)
            temp = Path(output.name)
        try:
            result = _record(folder, batch, rows)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return result
    finally:
        os.close(fd)


def summary(folder):
    _, rows = history._read(folder / PROGRESS)
    return dict(
        tracked=len(rows),
        adapters=Counter(r["adapter"] for r in rows),
        stages=Counter(r["mode"] for r in rows),
        routes=Counter(r["route"] for r in rows),
    )
