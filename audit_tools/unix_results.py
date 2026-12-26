"""Summarise a private Unix run, including entries for which no portable rule was found."""

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

from discovery.drive import drive_class

from .shortlist import csv_file, keys
from .stage import inventory


def rows_for(path, entries):
    if not path.is_file():
        return {}
    result = {}
    for line in path.read_text().splitlines():
        row = json.loads(line)
        sid = row["id"]
        if sid in result or sid not in entries or row["hash"] != entries[sid][1]:
            raise ValueError("Unmatched Unix evidence " + sid)
        if drive_class(entries[sid][0]):
            raise ValueError("Drive in Unix probe " + sid)
        result[sid] = row
    return result


def clean_name(s):
    return re.sub(r"(?:https?://|www\.)\S+", "[地址已隐藏]", s, flags=re.IGNORECASE)


def portable(bili, template, cms):
    if bili:
        return [
            "分类菜单",
            bili["status"],
            bili.get("listing", ""),
            bili["groups"],
            "",
            "",
            "",
            "",
        ]
    if template:
        return [
            "网页模板",
            template["status"],
            template.get("currentStatus", template["status"]),
            "",
            template["rows"],
            template["detailRows"],
            template["episodes"],
            template["direct"],
        ]
    if cms:
        return [
            "公开 CMS",
            cms["分级"],
            cms.get("清单首测状态", ""),
            "",
            "",
            cms.get("补查详情数", ""),
            "",
            cms.get("新增详情有直链", ""),
        ]
    return [""] * 8


RULE_HEADERS = [
    "Unix 规则",
    "规则结果",
    "最新请求",
    "分类数",
    "列表入口数",
    "详情数",
    "选集页数",
    "直链统计",
]


def generate(work, out):
    entries = {
        sid: (site, digest, pkg)
        for sid, k, site, digest, pkg in inventory(work)
        if k == "sites"
    }
    if not entries:
        raise ValueError("No upstream inventory")
    origins, menus, templates = [
        rows_for(work / name / "rows.jsonl", entries)
        for name in ["origins", "bili", "templates"]
    ]
    classes = rows_for(work / "python-dex/rows.jsonl", entries)
    cms = {}
    cms_file = work / "extra-vod/sites.csv"
    if cms_file.exists():
        with cms_file.open(encoding="utf-8-sig") as stream:
            for row in csv.DictReader(stream):
                sid = row["条目ID"]
                if sid in cms or sid not in entries or drive_class(entries[sid][0]):
                    raise ValueError("Unexpected CMS row " + sid)
                cms[sid] = row
    groups, sites, drives = {}, [], []
    for sid, (site, h, pkg) in entries.items():
        name = clean_name(site.get("name", ""))
        skip = drive_class(site)
        if skip:
            drives.append([sid, name, skip])
            continue
        c = classes.get(sid, {})
        if c and pkg.get("digest") and pkg["digest"] != c["dep"]:
            raise ValueError("Stale DEX package " + sid)
        t = templates.get(sid)
        b = menus.get(sid)
        web = origins.get(sid, {})
        d = cms.get(sid, {})
        rule = portable(b, t, d)
        if not rule[0]:
            rule[0] = (
                "原站检查"
                if web.get("checks")
                else "仅核外置配置"
                if web.get("config")
                else "未匹配规则"
            )
        if not rule[1]:
            rule[1] = web.get("status", "阶段缺失")
        sites.append(
            [
                sid,
                name,
                groups.setdefault(keys(site, pkg)[-1], sid),
                *rule,
                web.get("status", ""),
                web.get("config", {}).get("status", ""),
                "、".join(sorted(set(web.get("tags", [])))),
                d.get("清单两测通过", ""),
                d.get("合并到", ""),
                h,
                ("找到" if c.get("entryFound") else "未找到") if c else "",
                "、".join(c.get("declared", [])),
                c.get("dep", ""),
            ]
        )
    summary = {
        "cachedDexEntries": len(classes),
        "total": len(entries),
        "drive": len(drives),
        "nonDrive": len(sites),
        "distinctSettings": len(groups),
        "rules": Counter(r[3] for r in sites),
        "missingStages": [
            name
            for name, rows in [
                ("bili", menus),
                ("templates", templates),
                ("origins", origins),
                ("extra-vod", cms),
            ]
            if not rows
        ],
    }
    out.mkdir(mode=0o700, exist_ok=False)
    csv_file(
        out / "sites.csv",
        [
            "条目ID",
            "站点名称",
            "同参数首条",
            *RULE_HEADERS,
            "原站结果",
            "外置配置",
            "依据",
            "清单两测通过",
            "合并到",
            "资源指纹",
            "缓存入口类",
            "缓存声明方法",
            "缓存包指纹",
        ],
        sites,
    )
    csv_file(out / "drive.csv", ["条目ID", "站点名称", "跳过原因"], drives)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    print(json.dumps(generate(args.work, args.out), ensure_ascii=False))
