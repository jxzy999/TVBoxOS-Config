"""Export a redacted, fingerprint-checked work queue from existing evidence.

No requests, plugin execution, media reads or new test timestamps. This is
planning data, not a new validation result or a subscription configuration.
"""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from . import history, pending

ROUTES = {"待确认", "仅声明代理能力", "入口代理", "必须代理", "混用", "样本直连出帧", "直连候选", "网盘单列"}
FIELDS = ("id", "hash", "decision", "adapter", "route", "routeScope", "packageHash", "entryClass", "sameImplementationPending", "action")


def _index(rows, field):
    result = {}
    for row in rows:
        if not row[field] or row[field] in result:
            raise ValueError("缺少编号或出现重复编号")
        result[row[field]] = row
    return result


def _hex(value):
    return value if isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) else ""


def build(ledger, evidence_file, migration_file):
    _, decisions = history._read(ledger / history.TABLE)
    fields, queue = history._read(ledger / pending.QUEUE)
    if fields != list(pending.FIELDS):
        raise ValueError("待适配表头不一致")
    selected = pending.pending(ledger)
    pending.summary(queue, selected)
    all_rows = _index(decisions, "id")
    queued = _index(queue, "id")
    with evidence_file.open(encoding="utf-8-sig") as f:
        evidence = _index([json.loads(line) for line in f if line.strip()], "id")
    _, migration = history._read(migration_file)
    dex = _index(migration, "编号")
    groups = {}
    for sid, row in queued.items():
        e = evidence.get(sid)
        if not e or e.get("kind") != "sites" or e.get("hash") != row["hash"]:
            raise ValueError("待适配记录与旧证据身份不一致")
        old = dex.get(sid)
        if old:
            sha, cls = _hex(old.get("包SHA256")), old.get("入口类", "")
            if not sha or sha != e.get("packageHash") or not re.fullmatch(r"csp_[A-Za-z0-9_]{1,100}", cls):
                raise ValueError("DEX 包指纹或入口类不一致")
            groups[sid] = (sha, cls)
    counts = Counter(groups.values())
    output = []
    for sid, row in all_rows.items():
        decision = row["decision"]
        if decision not in {"待适配", "网盘单列", "暂缓", "验收通过"}:
            raise ValueError("未知核验结论")
        if not _hex(row["hash"]):
            raise ValueError("无效资源指纹")
        q = queued.get(sid, {})
        if decision == "网盘单列":
            route, scope, action = "网盘单列", "独立授权类", "单列，不请求授权或账号资料"
        elif decision != "待适配":
            old = evidence.get(sid, {})
            route = old.get("route") if old.get("hash") == row["hash"] else "待确认"
            if route not in ROUTES:
                route = "待确认"
            scope, action = "沿用历史结论", "已核验结论保留，未重新测试"
        else:
            route = evidence[sid].get("route")
            if route not in ROUTES:
                raise ValueError("未知历史代理状态")
            scope = "历史样本，未重新测试"
            action = "历史代理能力待核" if route == "仅声明代理能力" else "待补声明式规则与来源许可"
        sha, cls = groups.get(sid, ("", ""))
        output.append(dict(
            id=sid, hash=row["hash"], decision=decision, adapter=q.get("adapter", ""),
            route=route, routeScope=scope, packageHash=sha, entryClass=cls,
            sameImplementationPending=str(counts[sha, cls]) if sha else "", action=action,
        ))
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=Path("audit"))
    base = Path("unix_tvbox/results/2026-12-26")
    parser.add_argument("--evidence", type=Path, default=base / "evidence.jsonl")
    parser.add_argument("--migration", type=Path, default=base / "DEX迁移台账.csv")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--drive-out", type=Path)
    parser.add_argument("--proxy-out", type=Path)
    args = parser.parse_args(argv)
    paths = [p for p in (args.out, args.drive_out, args.proxy_out) if p is not None]
    if len({p.resolve() for p in paths}) != len(paths) or any(p.exists() for p in paths):
        parser.error("请指定不同的新的输出文件")
    output = build(args.ledger, args.evidence, args.migration)
    history._write(args.out, FIELDS, output)
    if args.drive_out:
        history._write(args.drive_out, FIELDS, [r for r in output if r["decision"] == "网盘单列"])
    if args.proxy_out:
        history._write(args.proxy_out, FIELDS, [r for r in output if r["route"] in
                       {"必须代理", "混用", "入口代理", "仅声明代理能力"}])
    print(json.dumps(dict(entries=len(output),
        decisions=Counter(r["decision"] for r in output),
        pendingRoutes=Counter(r["route"] for r in output if r["decision"] == "待适配"),
        dexGroups=len({(r["packageHash"], r["entryClass"]) for r in output if r["packageHash"]})),
        ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
