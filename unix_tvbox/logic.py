"""Map the public Spider callbacks of a verified private snapshot in Linux.

The dataflow index is descriptive only. Static hints may include optional or
unreachable branches, and cannot establish a site's actual playback behaviour.
"""

import argparse
import json
import os
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from audit_tools.stage import sha

from . import dex_contract, history, pending, plugins, sandbox, sources

SIGNALS = frozenset(
    """
NATIVE ABSTRACT BROWSER DEX_HOST NATIVE_LOAD DYNAMIC SPIDER_CALL PREFERENCES
ANDROID HTML JSON REGEX HTTP DB XML ANDROID_UI JS HTTP_LITERAL PROXY_LITERAL
EPISODES ITEMS MENU PLAY_MODE ACCOUNT_FIELD
""".split()
)
STAGES = ("package", "construct", *dex_contract.METHODS)
LABELS = ("包初始化", "构造", "初始化", "首页", "推荐", "分类", "搜索", "详情", "播放解析", "代理入口")
NOTES = dict(
    zip(
        "NATIVE ABSTRACT BROWSER DEX_HOST NATIVE_LOAD DYNAMIC SPIDER_CALL PREFERENCES ANDROID HTML JSON REGEX HTTP DB XML ANDROID_UI JS HTTP_LITERAL PROXY_LITERAL EPISODES ITEMS MENU PLAY_MODE ACCOUNT_FIELD".split(),
        "原生方法 抽象接口 浏览器 动态加载 原生库 反射 Spider调用 偏好存储 安卓接口 HTML JSON 正则 请求 数据库 XML 安卓界面 脚本 网址常量 代理常量 选集字段 条目字段 菜单字段 解析标志 账号字段".split(),
    )
)
TABLE = "插件方法表.csv"


def select(snapshot, ledger):
    selected = pending.pending(ledger)
    src, _ = sources.load(snapshot / "upstream/duo.json", None, snapshot)
    found = {s.id: s for s in src if s.id in selected and selected[s.id] == s.digest and s.kind == "sites"}
    if set(found) != set(selected):
        raise ValueError("Pending and source identities differ")
    return found


def packages(rows, snapshot, work):
    index = json.loads((work / "translated/index.json").read_text())
    paths = {}
    groups = defaultdict(dict)
    for sid, item in rows.items():
        pkg = item.dep or {}
        if pkg.get("state") != "DEX":
            continue
        dep = pkg["digest"]
        api = item.item["api"]
        if not re.fullmatch("csp_[A-Za-z0-9_]{1,100}", api) or not re.fullmatch("[a-f0-9]{64}", dep):
            raise ValueError("Unexpected class or dependency")
        if dep not in paths:
            path = work / "translated" / (dep + ".jar")
            if sha(path.read_bytes()) != index[dep] or sha((snapshot / "deps" / dep).read_bytes()) != dep:
                raise ValueError("Plugin identity changed")
            paths[dep] = path
        groups[dep][sid] = api[4:]
    return paths, groups


def validate(record):
    for op in STAGES:
        row = record[op]
        if (
            type(row["partial"]) is not bool
            or not isinstance(row["signals"], list)
            or not set(row["signals"]) <= SIGNALS
            or any(
                type(row[k]) is not int or not 0 <= row[k] <= 10**6
                for k in ("methods", "own", "inherited", "directOps")
            )
        ):
            raise ValueError("Unexpected method trace")
    if type(record["found"]) is not bool:
        raise ValueError("Expected class match flag")


def scan(jdk, work, snapshot, selected, workers=3):
    paths, groups = packages(selected, snapshot, work)

    def run(dep):
        ids = groups[dep]
        rc, data, _ = sandbox.isolated(
            jdk,
            [
                (work / "host", "/host"),
                (work / "translator", "/tool"),
                (work / "libs", "/libs"),
                (paths[dep], "/source.jar"),
            ],
            ["-cp", "/host:/tool/*:/libs/*", "Flow"],
            json.dumps(sorted(set(ids.values()))).encode(),
            timeout=45,
            capacity=2 * 1024 * 1024,
        )
        if rc:
            raise ValueError("Failed to read translated public methods")
        report = json.loads(data)
        result = {}
        for sid, classname in ids.items():
            row = dict(
                hash=selected[sid].digest, dep=dep, package=report["init"], **report["entries"][classname]
            )
            validate(row)
            result[sid] = row
        return result

    with sandbox.reap_children(), ThreadPoolExecutor(max_workers=workers) as pool:
        return {k: v for result in pool.map(run, sorted(groups)) for k, v in result.items()}


def flags(row, *fields):
    return {tag for k in fields or dex_contract.METHODS for tag in row[k]["signals"]}


def format_stage(op):
    if not op["methods"]:
        return "未定位"
    loc = "声明" if op["own"] else "继承"
    body = "、".join(NOTES[x] for x in op["signals"]) or "未判型"
    return loc + " / " + body + (" / 限深" if op["partial"] else "")


def classify(row):
    if not row["found"]:
        return "入口未定位"
    native = bool({"NATIVE", "NATIVE_LOAD"} & flags(row, "construct", "init", "playerContent"))
    inherited = all(not row[k]["own"] for k in dex_contract.METHODS)
    if inherited and native and "SPIDER_CALL" in flags(row, "playerContent"):
        return "基类委托与原生调用"
    if "BROWSER" in flags(row, "playerContent"):
        return "浏览器调用线索"
    if native:
        return "原生调用线索"
    if "HTTP" in flags(row):
        return "可见请求调用"
    return "其他接口"


def export(selected, flow, ledger):
    rows = []
    for sid, s in selected.items():
        if (s.dep or {}).get("state") != "DEX":
            continue
        a = flow[sid]
        validate(a)
        if s.digest != a["hash"] or s.dep["digest"] != a["dep"]:
            raise ValueError("Trace does not match resource")
        row = dict(条目ID=sid, 入口类=s.item["api"], 分组=classify(a))
        row.update({label: format_stage(a[op]) for op, label in zip(STAGES, LABELS)})
        row.update(资源指纹=s.digest, 包指纹=a["dep"])
        rows.append(row)
    if not rows or len(rows) != len(flow):
        raise ValueError("Mismatched DEX index")
    history._write(ledger / TABLE, rows[0].keys(), rows)
    return Counter(r["分组"] for r in rows)


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("snapshot", type=Path)
    arg.add_argument("work", type=Path)
    arg.add_argument("--ledger", type=Path, default=Path("audit"))
    arg.add_argument("--workers", type=int, choices=range(1, 5), default=3)
    args = arg.parse_args()
    jdk = Path(os.environ["JAVA_HOME"]).resolve()
    selected = select(args.snapshot, args.ledger)
    plugins.prepare(args.work, jdk, False)
    result = scan(jdk, args.work, args.snapshot, selected, args.workers)
    (args.work / "flow.json").write_text(json.dumps(result, sort_keys=True) + "\n")
    print(export(selected, result, args.ledger))


if __name__ == "__main__":
    main()
