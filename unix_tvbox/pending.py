"""Inspect the handoff queue, or replay experimental adapters against private offline caches."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urljoin

from discovery.upstream import _document

from . import app_rules, bili_rules, history, prefetch, sources, web_rules
from .http import Client, Failure, timestamp
from .universal import fingerprint

QUEUE = "待适配.csv"
STAGES = ("home", "category", "search", "detail", "episode", "resolve")
FIELDS = (
    "id",
    "hash",
    "adapter",
    "action",
    "at",
    "planHash",
    *STAGES,
    "classes",
    "filters",
    "episodes",
    "candidates",
)
ADAPTERS = {"B站": bili_rules, "App": app_rules, "网页": web_rules}


class Offline(Client):
    """Consult the first matching response. Never turn a denial into a cache miss."""

    def __init__(self, folders):
        if not folders or any(not p.is_dir() for p in folders):
            raise ValueError("缺少离线 HTTP 缓存目录")
        super().__init__(folders[0])
        self.extra = [Client(p) for p in folders[1:]]

    def _get(self, url, limit, delay, *, prefix=False):
        for read in [super()._get, *(cache._get for cache in self.extra)]:
            try:
                return read(url, limit, delay, prefix=prefix)
            except Failure as exc:
                if exc.status != "OFFLINE_MISS":
                    raise
        raise Failure("OFFLINE_MISS")


def pending(ledger):
    _, records = history._read(ledger / history.TABLE)
    if not records or len(records) != len({r["id"] for r in records}):
        raise ValueError("核验表为空或编号不唯一")
    selected = {}
    for row in records:
        if row["decision"] != "待适配":
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]+", row["id"]) or not re.fullmatch(r"[a-f0-9]{64}", row["hash"]):
            raise ValueError("无效编号或指纹")
        selected[row["id"]] = row["hash"]
    return selected


def adapter(s):
    if app_rules.matches(s):
        return "App"
    if web_rules.matches(s):
        return "网页"
    if "bili" in str(s.item.get("api", "")).lower():
        return "B站"
    return "待开发"


def review(s, data, client):
    group = adapter(s)
    row = dict.fromkeys(FIELDS, "")
    row.update(id=s.id, hash=s.digest, adapter=group, action="尚无适配器")
    if group not in ADAPTERS:
        return row
    row["at"] = timestamp()
    if group == "B站" and data is None:
        ext = s.item.get("ext")
        link = ext.get("json") if isinstance(ext, dict) else ext
        if isinstance(link, str) and link:
            try:
                data = _document(client.get(urljoin(s.base, link)))
            except (Failure, ValueError, RecursionError):
                pass
    module = ADAPTERS[group]
    plan = module.compile_rule(s, data)
    if not plan:
        row["action"] = app_rules.classify(s, data) if group == "App" else "缺少可用模板"
        return row
    row.update(action="离线重放", planHash=fingerprint(plan))
    stages, urls = module.probe(json.loads(json.dumps(plan)), client, "自然")
    for name in STAGES:
        status = stages.get(name, {}).get("status", "")
        if status and not re.fullmatch("[A-Z0-9_]{1,64}", status):
            raise ValueError("未知阶段状态")
        row[name] = status
    for key in ("classes", "filters", "episodes"):
        row[key] = stages.get("detail" if key == "episodes" else "home", {}).get(key, "")
    row["candidates"] = len(urls)
    return row


def replay(run, extra, selected):
    root = run / "current"
    items, _ = sources.load(root / "upstream/duo.json", None, root)
    by_id = {s.id: s for s in items if s.kind == "sites"}
    if any(sid not in by_id or by_id[sid].digest != digest for sid, digest in selected.items()):
        raise ValueError("缓存快照与核验表的编号或指纹不一致")
    args = SimpleNamespace(
        plugins=root, configs=run / "configs", more=run / "bili/more", literals=None, jvm=None, scripts=None
    )
    resources = prefetch.Resources(items, args)
    client = Offline([run / "http", *extra])
    return [review(by_id[sid], resources.rules.get(sid), client) for sid in selected]


def events(rows):
    first = next((r["at"] for r in rows if r["at"]), "")
    for r in rows:
        if not r["at"]:
            continue
        tested = bool(r["planHash"])
        status = " ".join(f"{k}={r[k]}" for k in STAGES if r[k])
        yield dict(
            id=r["id"],
            hash=r["hash"],
            at=r["at"],
            mode="离线重放" if tested else "单纯归类",
            stage="待适配/" + r["adapter"],
            result=status or r["action"],
            batch="pending-" + first,
        )


def summary(rows, selected):
    if len(rows) != len(selected) or {r["id"]: r["hash"] for r in rows} != selected:
        raise ValueError("待适配表已过期，请按当前核验表重新生成")
    return {
        "待适配": len(rows),
        "分组": Counter(r["adapter"] for r in rows),
        "离线计划": Counter(r["adapter"] for r in rows if r["planHash"]),
        "媒体候选": sum(int(r["candidates"] or 0) for r in rows),
    }


def select_rows(rows, selected, entries=(), groups=()):
    """Select exact unresolved identities, without revisiting accepted rows."""
    summary(rows, selected)
    available = {r["id"]: r for r in rows}
    if set(entries) - available.keys():
        raise ValueError("指定条目不是当前待适配表中的编号")
    if set(groups) - {r["adapter"] for r in rows}:
        raise ValueError("指定分组不存在")
    chosen = {
        sid: digest for sid, digest in selected.items()
        if (not entries or sid in entries)
        and (not groups or available[sid]["adapter"] in groups)
    }
    if not chosen:
        raise ValueError("没有匹配的待适配条目")
    return chosen


def merge_rows(prior, selected, fresh):
    """Replace only the selected identical fingerprints; preserve all other rows."""
    summary(fresh, selected)
    by_id = {r["id"]: r for r in fresh}
    return [by_id.get(r["id"], r) for r in prior]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ledger", type=Path, default=Path("audit"))
    p.add_argument("--run", type=Path, help="私有 upstream.sh 工作目录")
    p.add_argument("--cache", action="append", default=[], type=Path, help="额外 HTTP 缓存，可重复")
    p.add_argument("--out", type=Path, help="新的 CSV 文件")
    p.add_argument("--record", action="store_true", help="将本次离线操作追加到复验历史")
    p.add_argument("--entry", action="append", default=[], help="只复验指定待适配编号，可重复")
    p.add_argument("--group", action="append", default=[], help="只复验已登记分组，可重复")
    a = p.parse_args(argv)
    if bool(a.run) != bool(a.out) or not a.run and (a.cache or a.record or a.entry or a.group):
        p.error("--run 和 --out 应同时指定；无参数时只核对现有交接表")
    selected = pending(a.ledger)
    if a.run:
        if a.out.exists():
            p.error("请指定新输出文件")
        if a.entry or a.group:
            fields, prior = history._read(a.ledger / QUEUE)
            if fields != list(FIELDS):
                raise ValueError("交接表缺失或表头不匹配")
            chosen = select_rows(prior, selected, a.entry, a.group)
            fresh = replay(a.run, a.cache, chosen)
            rows = merge_rows(prior, chosen, fresh)
        else:
            fresh = rows = replay(a.run, a.cache, selected)
        report = summary(rows, selected)
        report["本次复验条目"] = len(fresh)
        history._write(a.out, FIELDS, rows)
        if a.record:
            report["历史"] = history.update(a.ledger, list(events(fresh)), [])
    else:
        fields, rows = history._read(a.ledger / QUEUE)
        if fields != list(FIELDS):
            raise ValueError("交接表缺失或表头不匹配")
        report = summary(rows, selected)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
