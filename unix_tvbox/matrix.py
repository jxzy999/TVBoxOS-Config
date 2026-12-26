"""Build a public, offline view of pending sites. No probing or acceptance.

python3 -m unix_tvbox.matrix
python3 -m unix_tvbox.matrix --check
"""

import argparse
import fcntl
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import backlog, checkpoint, dex_archive, history, host_evidence, pending

VIEW = "Linux逐站功能.csv"
STAGES = dict(
    home="首页",
    category="分类",
    search="搜索",
    detail="详情",
    episode="选集",
    resolve="解析",
    manifest="媒体清单",
    play="播放",
)
JVM = ("首页", "推荐", "分类", "搜索", "详情", "播放解析")
ROLES = JVM[:-1]
UTILITY = {"tool.market", "tool.local", "tool.config", "tool.search"}


def _read(root, file, key="条目ID"):
    _, rows = history._read(root / file)
    return backlog._index(rows, key)


def _match(table, key, digest, identity="资源指纹"):
    row = table.get(key, {})
    if row.get(identity) != digest:
        raise ValueError("编号或资源版本不符 " + key)
    return row


def _progress(root, progress):
    batches = {}
    results = {}
    for sid, p in progress.items():
        key = p["batch"]
        if not re.fullmatch(r"[0-9]{3,4}-[a-z0-9-]{1,48}", key):
            raise ValueError("Invalid batch")
        if key not in batches:
            doc = json.loads((root / "batches" / (key + ".json")).read_text())
            if doc["batch"] != key:
                raise ValueError("归档编号不符")
            batches[key] = backlog._index(doc["entries"], "id")
        rec = batches[key][sid]
        if rec.get("supplement") or checkpoint._progress(rec, key) != p:
            raise ValueError("归档结果不符 " + sid)
        results[sid] = rec
    return results


def rendered(record):
    """Display proof belongs to this plan and site, never to a shared clip."""
    t = record.get("stages", {})
    p = t.get("play", {})
    manifest = t.get("manifest", {})
    # media.preview reports DIRECT for clear MP4/TS. Require actual bytes
    # and a resolved video as well as the browser evidence below.
    direct = (
        manifest.get("status") == "DIRECT"
        and manifest.get("bytes", 0) > 0
        and t.get("resolve", {}).get("status") == "DIRECT_CANDIDATE"
    )
    return (
        record.get("mode") in ("离线重放", "Linux 联网", "Linux 隔离")
        and bool(record.get("planHash"))
        and record.get("adapter") not in UTILITY
        and (manifest.get("status") == "OK" or direct)
        and p.get("status") == "RENDERED"
        and p.get("positionMs", 0) >= 700
        and p.get("frames", 0) >= 3
        and p.get("width", 0) > 0
        and p.get("height", 0) > 0
        and p.get("rendered", 0) >= 2
        and p.get("movement", 0) >= 2
        and p.get("light", 0) >= 2
    )


def _stage(row, plan):
    if not plan:
        return "无草稿"
    if row["适配方式"] in UTILITY:
        return "工具功能"
    if row["Linux出画"] == "已出画":
        return "已出画"
    if row["解析"] == "DIRECT_CANDIDATE":
        return "候选播放地址"
    if row["详情"] == "OK":
        return "详情"
    if row["分类"] == "OK":
        return "分类列表"
    if row["首页"] == "OK":
        return "首页条目"
    if row["首页"] == "CATEGORIES_ONLY":
        return "仅分类菜单"
    if row["首页"] in ("BOOTSTRAP_JSON", "BOOTSTRAP_URL"):
        return "引导配置"
    return "规则待连通"


def _reason(stages, record, dex, q):
    if record:
        return record["reason"]
    if q["planHash"]:
        for k in ("manifest", "play", "home", "category", "detail", "resolve", "search"):
            v = stages[STAGES[k]]
            if v and v not in {
                "OK",
                "未执行",
                "SKIPPED",
                "NOT_TESTED",
                "DISABLED",
                "CATEGORIES_ONLY",
                "NOT_APPLICABLE",
                "NO_ID",
                "NO_ITEM",
            }:
                return STAGES[k] + " " + v
        return "尚无样本出画记录"
    if dex:
        return " / ".join(x for x in (dex["隔离结果"], dex["中断错误"], q["action"]) if x and x != "未执行")
    return q["action"]


def build(root):
    selected = pending.pending(root)
    decisions = _read(root, history.TABLE, "id")
    q = _read(root, pending.QUEUE, "id")
    pending.summary(list(q.values()), selected)
    origins = _read(root, "原站溯源.csv")
    dex = _read(root, dex_archive.VIEW)
    hosts = _read(root, host_evidence.PUBLIC)
    progress = _read(root, checkpoint.PROGRESS, "id")
    batches = _progress(root, progress)
    history_by_id = defaultdict(list)
    for h in history._read(root / history.HISTORY)[1]:
        if selected.get(h["id"]) == h["hash"]:
            history_by_id[h["id"]].append(h)
    output = []
    for sid, digest in sorted(selected.items()):
        o = _match(origins, sid, digest)
        a = decisions[sid]
        item = q[sid]
        p = progress.get(sid, {})
        record = batches.get(sid, {})
        plan = item["planHash"]
        if plan and not backlog._hex(plan):
            raise ValueError("无效规则指纹 " + sid)
        if p and (
            p["hash"] != digest
            or p["planHash"] != plan
            or (plan and any(item[k] != p[k] for k in pending.STAGES))
        ):
            raise ValueError("规则与适配进度不一致 " + sid)
        j = {}
        h = {}
        if o["依赖状态"] == "DEX":
            j = _match(dex, sid, digest)
            h = _match(hosts, sid, digest)
            if j["依赖指纹"] != o["依赖指纹"] or j["运行指纹"] != h["运行指纹"] or j["批次"] != h["批次"]:
                raise ValueError("插件身份不符 " + sid)
        elif not p:
            raise ValueError("未记录脚本或缺失依赖 " + sid)
        events = history_by_id[sid]
        if not events:
            raise ValueError("缺少复验记录 " + sid)
        last = max(events, key=lambda e: history._date(e["at"]))
        stages = {
            label: (p.get(k) or item.get(k) or "未执行") if plan else "无草稿" for k, label in STAGES.items()
        }
        row = dict(
            条目ID=sid,
            名称=o["名称"],
            入口=o["入口"],
            依赖状态=o["依赖状态"],
            适配方式=p.get("adapter") or item["adapter"],
            有规则草稿="是" if plan else "否",
            最远结果="",
            Linux出画="已出画" if rendered(record) else "未证实",
            **stages,
            原因=_reason(stages, record, j, item),
            代理判断=p.get("route") or o["历史代理判断"],
            历史代理声明=o["历史代理判断"],
            静态依据=o["来源分类"],
            候选主机数=o["候选主机数"],
            运行主机数=h.get("主机线索数", ""),
            目录调用主机="有" if any(h.get(k) for k in ROLES) else "未见" if h else "未观测",
            调用阶段=" / ".join(k for k in host_evidence.PHASES.values() if h.get(k)),
            隔离结果=j.get("隔离结果", "不适用"),
            插件逻辑=j.get("逻辑分组", ""),
            **{"原插件" + k: j.get(k, "不适用") for k in JVM},
            复验记录数=str(len(events)),
            最近记录UTC=history._utc(last["at"]),
            最近记录方式=last["mode"],
            最近实测UTC=history._utc(a["checkedAt"]),
            草稿核验UTC=history._utc(item["at"]) if plan else "",
            规则批次=p.get("batch", ""),
            原插件批次=j.get("批次", ""),
            资源指纹=digest,
            规则指纹=plan,
            依赖指纹=o["依赖指纹"],
        )
        row["最远结果"] = _stage(row, plan)
        if any(
            history.PRIVATE.search(v) or v.lstrip().startswith(("=", "+", "-", "@")) for v in row.values()
        ):
            raise ValueError("拒绝原始地址或不安全字段 " + sid)
        output.append(row)
    return output


def summarize(rows):
    plans = [r for r in rows if r["规则指纹"] and r["适配方式"] not in UTILITY]
    filters = [
        ("视频规则草稿", plans),
        ("分类列表", [r for r in plans if r["分类"] == "OK"]),
        ("详情", [r for r in plans if r["详情"] == "OK"]),
        ("候选直连", [r for r in plans if r["解析"] == "DIRECT_CANDIDATE"]),
        ("Linux出画", [r for r in plans if r["Linux出画"] == "已出画"]),
    ]
    return dict(
        待适配=len(rows),
        有规则=sum(bool(r["规则指纹"]) for r in rows),
        目录主机线索=sum(r["目录调用主机"] == "有" for r in rows),
        阶段={k: dict(条目=len(arr), 规则=len({r["规则指纹"] for r in arr})) for k, arr in filters},
        最远结果=Counter(r["最远结果"] for r in rows),
    )


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--ledger", type=Path, default=Path("audit"))
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args(argv)
    root = args.ledger
    path = root / VIEW
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH if args.check else fcntl.LOCK_EX)
        rows = build(root)
        if args.check:
            if history._read(path)[1] != rows:
                cli.error("逐站表需要更新")
        elif rows:
            history._write(path, list(rows[0]), rows)
        print(json.dumps(summarize(rows), ensure_ascii=False, indent=2))
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
