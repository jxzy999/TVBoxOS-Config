"""Deterministic Python replay subsets. Untrusted plans never specify executable code."""

import json
from collections import Counter

from audit_tools.shortlist import csv_file

SPIDERS = {
    "CMS": "hbcms.Spider",
    "CMS插件适配": "hbcms.Spider",
    "JS规则": "rule_spider.Spider",
    "网页模板": "rule_spider.Spider",
    "B站分类": "bili.Spider",
}


def identity(r):
    return {"id": r["id"], "hash": r["hash"], "plugin": SPIDERS[r["adapter"]]}


def playable(r):
    return r["stages"].get("play", {}).get("status") == "OK"


def route(r):
    proxy = r["proxy"]
    if r.get("excluded"):
        return "网盘单列"
    if proxy["status"] in {"必须代理", "混用"}:
        return proxy["status"]
    if proxy.get("entryProxy"):
        return "入口代理"
    if playable(r):
        return "样本直连出帧"
    if proxy["status"] == "存在直连":
        return "直连候选"
    if r["kind"] == "parses":
        return "解析服务"
    if proxy.get("declared"):
        return "仅声明代理能力"
    return "待确认"


def write(out, rows):
    groups = {"必须代理": [], "代理入口": [], "代理能力待核": [], "Python复验": []}

    def export(r):
        return [
            r["id"],
            r["name"],
            r["adapter"],
            r["route"],
            r["proxy"]["reason"],
            r.get("pythonPlugin", ""),
            r["stages"].get("resolve", {}).get("status", ""),
            r["stages"].get("play", {}).get("status", ""),
            r["hash"],
        ]

    for r in rows:
        if r.get("excluded"):
            continue
        if r["proxy"]["status"] in {"必须代理", "混用"}:
            groups["必须代理"].append(r)
        if r["proxy"].get("entryProxy"):
            groups["代理入口"].append(r)
        if (
            r["proxy"].get("declared")
            and not r["proxy"].get("entryProxy")
            and r["proxy"]["status"] not in {"必须代理", "混用"}
        ):
            groups["代理能力待核"].append(r)
        if r.get("pythonPlugin") and r["route"] not in {"必须代理", "混用", "入口代理"}:
            groups["Python复验"].append(r)
    for name, records in groups.items():
        csv_file(
            out / (name + ".csv"),
            ["编号", "名称", "适配", "代理判定", "依据", "Python插件", "解析", "解码", "配置指纹"],
            [export(r) for r in records],
        )
    for key, subset in [
        ("python-plan", groups["Python复验"]),
        ("direct-plan", [r for r in groups["Python复验"] if r["route"] in {"样本直连出帧", "直连候选"}]),
    ]:
        (out / (key + ".json")).write_text(
            json.dumps([identity(r) for r in subset], ensure_ascii=False, indent=2) + "\n"
        )
    return {
        "routes": Counter(r["route"] for r in rows),
        "pythonPlugins": Counter(r["pythonPlugin"] for r in groups["Python复验"]),
        "exports": {k: len(g) for k, g in groups.items()},
    }


def select(sources, args):
    if not args.python_plan and not args.entry:
        return sources
    lookup = {s.id: s for s in sources}
    wanted = set(lookup)
    if args.python_plan:
        if args.jvm:
            raise ValueError("A Python replay must not attach JVM execution records")
        requested = json.loads(args.python_plan.read_bytes())
        if not isinstance(requested, list):
            raise ValueError("Invalid replay plan")
        wanted = set()
        for item in requested:
            s = lookup.get(item["id"])
            if (
                not s
                or s.kind != "sites"
                or s.digest != item["hash"]
                or s.id in wanted
                or item["plugin"] not in SPIDERS.values()
            ):
                raise ValueError("Changed input or stale Python plan")
            wanted.add(s.id)
    if args.entry:
        if not set(args.entry) <= wanted:
            raise ValueError("Entry not in input or replay plan")
        wanted = set(args.entry)
    if not wanted:
        raise ValueError("No matching sites")
    return [s for s in sources if s.id in wanted]
