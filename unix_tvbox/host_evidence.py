"""Report private host attempts by phase. Do not resolve, open or authorize them.

A selector, DNS call or WebView argument can be seen even if no socket is opened.
Multiple layers may report the same operation. Do not sum counts as HTTP calls.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from audit_tools.stage import sha

from . import history, runtime

PUBLIC = "Linux请求线索.csv"
PHASES = {
    "package": "包初始化",
    "entry": "构造",
    "init": "初始化",
    "home": "首页",
    "recent": "推荐",
    "category": "分类",
    "search": "搜索",
    "detail": "详情",
    "resolve": "播放解析",
    "background": "异步未归属",
}
TECH = {
    "http": "HTTP 意图",
    "https": "HTTPS 意图",
    "browser": "浏览器参数",
    "dns": "主机解析意图",
    "client": "宿主请求意图",
}
ROLES = {
    "package": "依赖或初始化",
    "entry": "依赖或初始化",
    "init": "配置或候选入口",
    "home": "目录接口候选",
    "category": "分类接口候选",
    "detail": "详情接口候选",
    "recent": "推荐接口候选",
    "search": "搜索接口候选",
    "resolve": "播放服务候选",
    "background": "用途未明",
}


def public(events):
    """Allow-list and project guest-controlled records before any Git archive."""
    if runtime.attempts(events) != events:
        raise ValueError("Invalid attempts")
    return [
        dict(stage=v["stage"], via=v["via"], count=v["count"], hostHash=sha(v["host"].encode()))
        for v in events
    ]


def summary(record, batch):
    events = record["attempts"]
    hosts = {v["hostHash"] for v in events}
    result = dict(
        条目ID=record["id"],
        批次=batch,
        检查时间UTC=record["at"],
        主机线索数=str(len(hosts)),
        观察方式=" / ".join(label for key, label in TECH.items() if any(v["via"] == key for v in events)),
    )
    for phase, label in PHASES.items():
        phase_hosts = sorted({v["hostHash"][:12] for v in events if v["stage"] == phase})
        result[label] = " ".join(phase_hosts)
    result.update(
        结果="有主机意图" if events else "未见主机意图",
        联网="插件断网",
        站点可用性="未据此判断",
        资源指纹=record["hash"],
        运行指纹=record["profile"],
    )
    return result


def private_rows(records, archived, candidates):
    """Join to previously reviewed hosts. No paths, cookies, titles or IP addresses."""
    rows = []
    seen = set()
    for record in sorted(records, key=lambda row: row["id"]):
        sid = record["id"]
        proof = archived[sid]
        if (
            sid in seen
            or any(record[k] != proof[k] for k in ("hash", "dep", "profile"))
            or history._utc(record["at"]) != proof["at"]
            or public(record["attempts"]) != proof["attempts"]
        ):
            raise ValueError("Private evidence does not match the public archive")
        seen.add(sid)
        grouped = defaultdict(set)
        for event in record["attempts"]:
            grouped[(event["stage"], event["host"])].add(TECH[event["via"]])
        for (phase, host), handlers in grouped.items():
            rows.append(
                dict(
                    条目ID=sid,
                    核验时间UTC=proof["at"],
                    阶段=PHASES[phase],
                    主机名=host,
                    主机指纹=sha(host.encode())[:12],
                    可能用途=ROLES[phase],
                    观察方式=" / ".join(sorted(handlers)),
                    同一条目命中原有候选="是" if host in candidates.get(sid, set()) else "否",
                    局限="隔离进程的调用意图，未联网，不证明原站归属或可播放",
                )
            )
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, help="Private linux_probe --observe output")
    p.add_argument("snapshot", type=Path)
    p.add_argument("literals", type=Path)
    p.add_argument("configs", type=Path)
    p.add_argument("--audit", default=Path("audit"), type=Path)
    p.add_argument("--private", type=Path, required=True)
    args = p.parse_args()
    private = args.private.resolve()
    if private.is_relative_to(Path(__file__).resolve().parents[1]) or private.is_relative_to(
        args.audit.resolve()
    ):
        raise ValueError("Write private data outside the repository")
    from audit_tools import origin_probe

    refs = defaultdict(set)
    _, targets = origin_probe.collect(args.snapshot, args.literals, args.configs)
    for sid, kind, url in targets:
        refs[sid].add(urlsplit(url).hostname)
    verified = {}
    for f in sorted((args.audit / "linux-dex").glob("*.json")):
        for e in json.loads(f.read_bytes())["entries"]:
            if "attempts" in e:
                verified[e["id"]] = e
    records = [json.loads(f.read_bytes()) for f in (args.folder / "jobs").glob("*.json")]
    if not records or set(verified) != {r["id"] for r in records}:
        raise ValueError("Incomplete observed batch")
    rows = private_rows(records, verified, refs)
    if not rows:
        raise ValueError("No host observations")
    history._write(private, rows[0].keys(), rows)
    print(len(records), "probes", len(rows), "phase + host pairs", len({r["主机名"] for r in rows}), "hosts")


if __name__ == "__main__":
    main()
