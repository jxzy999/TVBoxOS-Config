"""Build two local DEX migration tables from a complete Unix audit, without loading plugins.

python3 -m unix_tvbox.migration WORK REPORT

Group by (SHA-256 of package, exact class name). Prioritize unadapted entries,
then partial entries, then total reach. No results propagate across a group.
Only the five public API steps determine workflow completeness. Media checks
and native device validation remain separate.
"""

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from audit_tools.shortlist import csv_file
from audit_tools.stage import inventory
from discovery.drive import drive_class

from .plans import SPIDERS
from .runtime import ERRORS, STATUSES

LEDGER = "DEX迁移台账.csv"
QUEUE = "DEX复用优先级.csv"
FULL = "完整公开流程待真机验证"
PARTIAL = "仅复刻规则或目录"
NATIVE = "缺原生环境"
PENDING = "未迁移"
PHASES = (FULL, PARTIAL, NATIVE, PENDING)
STEPS = ("home", "category", "search", "detail", "resolve", "manifest", "play")
ALLOWED = (
    ERRORS
    | STATUSES
    | set(
        "SKIPPED RESTRICTED DISABLED NO_ID NO_SELECTOR NO_MENU NO_TEMPLATE ROBOTS_DENIED "
        "ROBOTS_DNS_ERROR DNS_ERROR NEEDS_PARSE NO_APPROVED_MEDIA UNSUPPORTED_HLS DIRECT "
        "REDIRECT_SCRIPT UNSUPPORTED_METHOD NOT_REQUESTED LOCAL_DETAIL INVALID_DATA PROXY_REQUIRED SEARCH_UNSUPPORTED IDS_ONLY".split()
    )
)


def _code(value):
    if not isinstance(value, str) or not value:
        return ""
    if value in ALLOWED or re.fullmatch(r"(?:ROBOTS_)?HTTP_[1-5][0-9]{2}", value):
        return value
    return "其他状态"


def _count(stage, key):
    value = stage.get(key)
    return value if type(value) is int and 0 <= value <= 10**9 else 0


def _classify(row):
    jvm = row.get("jvm", {})
    native = jvm.get("error") == "UnsatisfiedLinkError" or any(
        isinstance(v, dict) and v.get("status") == "UnsatisfiedLinkError" for v in jvm.values()
    )
    adapter = row.get("adapter")
    mapped = adapter in SPIDERS and row.get("pythonPlugin") == SPIDERS[adapter]
    # Keep JVM-only rows, local menu declarations and cached search misses
    # separate from a complete public Python adapter path.
    stages = row.get("stages", {}) if mapped else {}
    public = [stages.get(k, {}) for k in STEPS]
    home, category, search, detail, resolve, _, play = public
    tests = (
        ("首页", home, "count"),
        ("分类", category, "count"),
        ("搜索命中", search, "matched"),
        ("详情选集", detail, "episodes"),
        ("解析直连候选", resolve, "direct"),
    )
    missing = [
        name
        for name, step, field in tests
        if step.get("status") != "OK" or step.get("offline") or not _count(step, field)
    ]
    if mapped and not missing and not row.get("error"):
        phase, action = FULL, "实机复核媒体请求、首帧和连续播放"
    elif mapped:
        phase = PARTIAL
        action = "待核实 " + "、".join(missing) if missing else "核对适配异常"
    elif native:
        phase, action = NATIVE, "核对原生库及目标设备环境"
    else:
        phase, action = PENDING, "确认原实现依赖和公开接口"
    return {
        "phase": phase,
        "native": native,
        "adapter": adapter if mapped else "",
        "action": action,
        "states": [_code(s.get("status")) for s in public],
        "frames": _count(play, "frames") if play.get("status") == "OK" else 0,
        "jvm": [_code(jvm.get(key)) for key in ("entry", "init", "error")],
    }


def _entries(work, report):
    evidence = {}
    with (report / "evidence.jsonl").open(encoding="utf-8-sig") as src:
        for line in src:
            row = json.loads(line)
            if row["id"] in evidence:
                raise ValueError("Duplicate evidence ID")
            evidence[row["id"]] = row
    grouped = defaultdict(list)
    for sid, kind, item, fingerprint, package in inventory(work):
        if kind != "sites" or package.get("state") != "DEX" or drive_class(item):
            continue
        digest = package.get("digest")
        api = item.get("api")
        row = evidence.pop(sid, {})
        if (
            not re.fullmatch(r"L[0-9]{2}-S[0-9]{3}", sid)
            or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or row.get("kind") != "sites"
            or row.get("hash") != fingerprint
            or row.get("packageHash") != digest
            or row.get("excluded")
        ):
            raise ValueError("Missing or mismatched DEX evidence")
        # Never echo an untrusted class identifier or collapse unrecognized
        # identifiers into a single, fictitious implementation.
        if not isinstance(api, str) or not re.fullmatch("csp_[A-Za-z0-9_]{1,100}", api):
            raise ValueError("Invalid DEX entry class")
        grouped[digest, api].append({"id": sid, **_classify(row)})
    if not grouped:
        raise ValueError("No reviewed DEX entries")
    return grouped


def write(work: Path, report: Path):
    report = Path(report)
    grouped = _entries(Path(work), report)
    counts = {key: Counter(item["phase"] for item in items) for key, items in grouped.items()}

    def order(key):
        phases = counts[key]
        return (-(phases[PENDING] + phases[NATIVE]), -phases[PARTIAL], -len(grouped[key]), key)

    ledger, queue = [], []
    totals = Counter()
    for rank, key in enumerate(sorted(grouped, key=order), 1):
        digest, api = key
        items = sorted(grouped[key], key=lambda x: x["id"])
        phases = counts[key]
        totals.update(phases)
        native = sum(r["native"] for r in items)
        unadapted = phases[NATIVE] + phases[PENDING]
        queue.append(
            [
                rank,
                api,
                digest,
                len(items),
                unadapted,
                *(phases[p] for p in PHASES),
                native,
                sum(r["frames"] > 0 for r in items),
                "、".join(r["id"] for r in items),
            ]
        )
        for r in items:
            ledger.append(
                [
                    r["id"],
                    rank,
                    api,
                    digest,
                    len(items),
                    r["phase"],
                    r["adapter"],
                    r["action"],
                    *r["states"],
                    r["frames"],
                    *r["jvm"],
                    "是" if r["native"] else "否",
                ]
            )
    csv_file(
        report / LEDGER,
        [
            "编号",
            "复用优先序",
            "入口类",
            "包SHA256",
            "同实现条数",
            "迁移阶段",
            "Python适配",
            "下一步",
            "公开首页",
            "公开分类",
            "公开搜索",
            "公开详情",
            "公开解析",
            "清单",
            "解码",
            "样本有效帧数",
            "JVM入口",
            "JVM初始化",
            "JVM错误",
            "观察到原生链接异常",
        ],
        sorted(ledger, key=lambda r: r[0]),
    )
    csv_file(
        report / QUEUE,
        [
            "优先序",
            "入口类",
            "包SHA256",
            "条目总数",
            "尚无适配条数",
            *PHASES,
            "原生链接异常条数",
            "样本已出帧条数",
            "条目编号",
        ],
        queue,
    )
    return {
        "entries": len(ledger),
        "groups": len(queue),
        "packages": len({d for d, _ in grouped}),
        "phases": {phase: totals[phase] for phase in PHASES},
        "nativeLinkErrors": sum(item["native"] for items in grouped.values() for item in items),
        "decoded": sum(item["frames"] > 0 for items in grouped.values() for item in items),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, metavar="WORK")
    parser.add_argument("report", type=Path, metavar="REPORT")
    args = parser.parse_args()
    print(json.dumps(write(args.work, args.report), ensure_ascii=False, indent=2))
