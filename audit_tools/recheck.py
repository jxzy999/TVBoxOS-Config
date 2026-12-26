"""Join one audited upstream snapshot by ID and content fingerprint. No network access."""

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

from discovery.drive import drive_class

from .shortlist import csv_file, keys
from .stage import inventory
from .unix_results import RULE_HEADERS, clean_name, portable, rows_for

ROOT = Path(__file__).resolve().parents[1] / "audit"
FIELDS = (
    "entry",
    "init",
    "home",
    "recent",
    "search",
    "category",
    "detail",
    "error",
    "packageInit",
)


def json_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def index(rows, key="id"):
    records = {}
    for row in rows:
        if row[key] in records:
            raise ValueError("Duplicate evidence for " + row[key])
        records[row[key]] = row
    return records


def table(path):
    with path.open(encoding="utf-8-sig") as f:
        return index(csv.DictReader(f), "条目ID")


def android(inputs, allowed, history=None):
    starts, runtime, configured = Counter(), {}, set()
    for f in inputs:
        local = set()
        for r in json_lines(f):
            phase, sid = r["phase"], r.get("id")
            if phase == "config" and sid in allowed:
                if r.get("hash") != allowed[sid][0] or r.get("config") != "OK":
                    raise ValueError("Changed configuration " + sid)
                configured.add(sid)
            if phase not in ("start", "runtime"):
                continue
            if sid not in allowed:
                raise ValueError("Unexpected plugin " + str(sid))
            if phase == "start":
                local.add(sid)
                starts[sid] += 1
                continue
            if sid not in local or (r.get("hash"), r.get("dep")) != allowed[sid]:
                raise ValueError("Unmatched execution " + sid)
            local.remove(sid)
            if any(
                not re.fullmatch(r"[A-Za-z0-9_]{1,80}", str(r[k]))
                for k in FIELDS
                if k in r
            ):
                raise ValueError("Unexpected Android field " + sid)
            if type(r.get("ms")) is not int or r["ms"] < 0:
                raise ValueError("Invalid duration " + sid)
            budget = r.get("budgetMs", 3000)
            if type(budget) is not int or not 1000 <= budget <= 30000:
                raise ValueError("Invalid budget " + sid)
            runtime[sid] = {
                k: r[k]
                for k in ("id", "hash", "dep", "ms", *FIELDS, "hasEpisodes")
                if k in r
            }
            runtime[sid]["budgetMs"] = budget
            if history is not None:
                history.setdefault(sid, []).append(runtime[sid])
    if configured != set(allowed):
        raise ValueError("Incomplete Android configuration check")
    if set(starts) != set(allowed):
        raise ValueError(
            "Unattempted DEX entries: " + str(sorted(set(allowed) - set(starts))[:8])
        )
    return starts, runtime


def outcome(r):
    if not r:
        return "启动后中断"
    if r.get("error") == "TIMEOUT":
        return "调用超时"
    if r.get("entry") != "OK":
        return "入口加载失败"
    if r.get("init") != "OK":
        return "初始化异常"
    if r.get("hasEpisodes") is True:
        return "离线详情含选集"
    if any(
        r.get(k) == "ROWS" for k in ("home", "recent", "search", "category", "detail")
    ):
        return "离线返回分类或列表"
    return "初始化成功，未返回列表"


def origin_status(row):
    if row.get("checks"):
        return "原站有响应" if row["status"] == "RESPONSE" else "未确认原站有效响应"
    tags = set(row.get("tags", []))
    if "CMS_HANDOFF" in tags:
        return "独立接口复核"
    if tags & {"RESTRICTED", "REVIEW_ONLY"}:
        return "地址需复核"
    if row.get("config"):
        return "仅核外置配置"
    return "未找到可独立验证的原站"


SCRIPT_STATUS = {
    "HTTP_404": "插件文件不存在（404）",
    "HTTP_POLICY": "依赖受限",
    "HTTP_302": "依赖跳转（302）",
    "OFFLINE_CLASSES": "脚本返回分类",
    "LOAD_ERROR": "脚本加载失败",
    "AST_PARSED": "仅语法解析通过",
    "IMPORT_UNRESOLVED": "导入模块缺失",
}


def match_scripts(script, diag, inventory_rows):
    for sid, row in script.items():
        pkg = inventory_rows[sid][2]
        key = "digest" if pkg.get("digest") else "urlSha"
        if not row.get(key) or row[key] != pkg[key]:
            raise ValueError("Changed script " + sid)
    for sid, row in diag.items():
        if (
            sid not in script
            or script[sid]["status"] != "LOAD_ERROR"
            or row["mode"] != "PARSER_DENIAL_DIAGNOSTIC"
            or script[sid]["digest"] != row["digest"]
        ):
            raise ValueError("Unexpected diagnostic " + sid)


def generate(
    work,
    origins,
    scripts,
    inputs,
    out,
    bili,
    templates,
    diagnostics=None,
    listings=None,
    js_menu=None,
):
    inventory_rows = {
        sid: (item, h, pkg) for sid, k, item, h, pkg in inventory(work) if k == "sites"
    }
    previous = table(ROOT / "resources.csv")
    if set(previous) != set(inventory_rows) or any(
        previous[k]["资源指纹"] != v[1] for k, v in inventory_rows.items()
    ):
        raise ValueError(
            "Inventory changed. Regenerate and review the upstream matrix first."
        )
    excluded = {
        k: drive_class(v[0]) for k, v in inventory_rows.items() if drive_class(v[0])
    }
    plugins = {
        k
        for k, (item, _, _) in inventory_rows.items()
        if item["type"] == 3 and k not in excluded
    }
    dex = {
        k: (h, pkg["digest"])
        for k, (_, h, pkg) in inventory_rows.items()
        if k in plugins and pkg.get("state") == "DEX"
    }
    static = index(json_lines(work / "classes.jsonl"))
    native = rows_for(work / "python-dex/rows.jsonl", inventory_rows)
    if set(native) != set(dex) or any(
        any(
            native[sid].get(field) != row[field]
            for field in ("entryFound", "declared", "dep")
        )
        for sid, row in static.items()
        if sid in native
    ):
        raise ValueError("Python DEX declarations do not match the SDK reference")
    web = index(json_lines(origins / "rows.jsonl"))
    script = index(json_lines(scripts))
    if (
        set(static) != set(dex)
        or set(web) != plugins
        or set(script) != plugins - set(dex)
    ):
        raise ValueError("Incomplete or duplicate class, origin, or script evidence")
    if any(
        row["hash"] != inventory_rows[k][1]
        for rows in [static, web]
        for k, row in rows.items()
    ):
        raise ValueError("Stale origin or class record")
    if any(row["dep"] != dex[k][1] for k, row in static.items()):
        raise ValueError("Changed plugin")
    diag = index(json_lines(diagnostics)) if diagnostics else {}
    match_scripts(script, diag, inventory_rows)
    js = index(json_lines(js_menu)) if js_menu else {}
    if js_menu and set(js) != {sid for sid, row in script.items() if row.get("digest")}:
        raise ValueError("Incomplete JS evidence")
    pairs = Counter()
    for sid, row in js.items():
        if row["digest"] != script[sid]["digest"]:
            raise ValueError("Stale JS menu")
        if row["groups"]:
            actual = diag.get(sid, script[sid]).get("homeClasses")
            pairs[
                "missing"
                if actual is None
                else "match"
                if actual == row["groups"]
                else "mismatch"
            ] += 1
    menus = rows_for(bili, inventory_rows)
    html = rows_for(templates, inventory_rows)
    listing = rows_for(listings, inventory_rows) if listings else {}
    if (
        not menus
        or not html
        or (listings and not listing)
        or not (menus.keys() | html.keys() | listing.keys()) <= plugins
    ):
        raise ValueError("Missing or invalid portable checks")
    history = {}
    starts, results = android(inputs, dex, history)
    first = {k: v[0] for k, v in history.items()}
    groups = {}
    java_groups = {}
    packages = set()
    sites, drives, picks, evidence = [], [], [], []
    cms = table(ROOT / "extra-vod/sites.csv")
    if not set(cms) <= set(previous) or not set(
        previous
    ) - excluded.keys() - plugins <= set(cms):
        raise ValueError("Missing source record")
    # L13-S092 explicitly names the same public CMS as L05-S022. Check the current snapshot.
    duplicate = "L13-S092"
    same = "L05-S022"
    if inventory_rows[duplicate][0].get("ext") != inventory_rows[same][0]["api"]:
        raise ValueError("Recheck the CMS alias")
    for sid, (item, h, pkg) in inventory_rows.items():
        old = previous[sid]
        name = clean_name(old["名称"])
        if sid in excluded:
            drives.append([sid, name, excluded[sid], old["线路名称"], "跳过调用与合并"])
            continue
        r, w, c = results.get(sid, {}), web.get(sid, {}), static.get(sid, {})
        data = cms.get(sid, {})
        b, t, listing_row = menus.get(sid, {}), html.get(sid, {}), listing.get(sid, {})
        rule = portable(b, t, data)
        if sid in js:
            rule[:4] = ["脚本分类提取", js[sid]["status"], "", js[sid]["groups"]]
        if sid == duplicate:
            rule[:2] = ["公开 CMS", "同一入口"]
        elif not rule[0]:
            rule[:2] = [
                "原站检查"
                if w.get("checks")
                else "仅核外置配置"
                if w.get("config")
                else "未匹配规则",
                w.get("status", ""),
            ]
        sg = script.get(sid, {})
        entry_group = groups.setdefault(keys(item, pkg)[-1], sid)
        if sid in dex:
            kind, status = "安卓插件", outcome(r)
            packages.add(pkg["digest"])
            java_groups.setdefault(keys(item, pkg)[-1], sid)
        elif sid in script:
            kind = "脚本" if pkg["state"] == "SCRIPT" else "缺少依赖"
            status = SCRIPT_STATUS.get(sg["status"], sg["status"])
        else:
            kind, status = "直接接口", "按接口复核"
        site_check = origin_status(w) if w else "直接接口复核"
        tier = data.get("分级", "未收录")
        if sid == duplicate:
            tier = "相同入口或响应"
            data = {"合并到": same}
        if tier in ("清单两测通过", "仅目录与直链"):
            picks.append(
                [
                    sid,
                    name,
                    tier,
                    data["来源"],
                    data["三轮成功数"],
                    data["清单样本数"],
                    data["清单两测通过"],
                    data["清单首测状态"],
                    "待实播",
                ]
            )
        api = item.get("api", "")
        entry = api if re.fullmatch(r"csp_[A-Za-z0-9_]{1,80}", api) else ""
        calls = [
            r.get(k, "") for k in ("home", "recent", "search", "category", "detail")
        ]
        http = "、".join(sorted({i["status"] for i in w.get("checks", [])}))
        sites.append(
            [
                sid,
                name,
                tier,
                kind,
                status,
                site_check,
                data.get("三轮成功数", ""),
                data.get("清单样本数", ""),
                data.get("清单两测通过", ""),
                data.get("合并到", ""),
                http,
                w.get("config", {}).get("status", ""),
                entry,
                r.get("error", ""),
                *calls,
                r.get("ms", ""),
                starts.get(sid, ""),
                old["本轮模拟器"],
                old["内容标签"],
                old["线路名称"],
                *rule,
                listing_row.get("status", ""),
                listing_row.get("rows", ""),
                entry_group,
                outcome(first.get(sid)) if sid in dex else "",
                r.get("budgetMs", ""),
                sg.get("homeClasses", ""),
                diag.get(sid, {}).get("homeClasses", ""),
                "、".join(w.get("tags", [])),
                ("找到" if c.get("entryFound") else "未找到") if c else "",
                "、".join(c.get("declared", [])),
            ]
        )
        record = {"id": sid, "hash": h, "kind": kind, "status": status, "tier": tier}
        if sid in dex:
            record.update(code=c, attempts=starts[sid], runtime=r)
            if len(history.get(sid, [])) > 1:
                record["earlier"] = history[sid][:-1]
        for key, rows in (
            ("bili", menus),
            ("template", html),
            ("diagnostic", diag),
            ("listing", listing),
            ("jsMenu", js),
        ):
            if sid in rows:
                record[key] = rows[sid]
        if data:
            record["cms"] = {k: v for k, v in data.items() if k != "站点"}
        if w:
            record["origin"] = w
        if sid in script:
            record["script"] = script[sid]
        evidence.append(record)
    counts = Counter(row[2] for row in sites)
    picks.sort(key=lambda row: (row[2] != "清单两测通过", row[0]))
    summary = {
        "total": len(previous),
        "drive": len(drives),
        "checked": len(sites),
        "kinds": Counter(x[3] for x in sites),
        "dexStarted": len(starts),
        "dependencyCount": len(packages),
        "unixDexCompared": len(native),
        "dexDistinctSettings": len(java_groups),
        "nonDriveDistinctSettings": len(groups),
        "timeoutsFirst": sum(v.get("error") == "TIMEOUT" for v in first.values()),
        "repeated": sum(len(v) > 1 for v in history.values()),
        "timeoutsRecovered": sum(
            v[0].get("error") == "TIMEOUT" and v[-1].get("error") != "TIMEOUT"
            for v in history.values()
        ),
        "unixScripts": {
            "sites": len(js),
            "groups": sum(r["groups"] for r in js.values()),
            "status": Counter(r["status"] for r in js.values()),
            "countsVsAndroid": pairs,
        },
        "unixBili": json.loads(bili.with_name("summary.json").read_text()),
        "unixTemplate": {
            "sites": len(html),
            **{
                k: sum(r[k] for r in html.values())
                for k in ("rows", "detailRows", "episodes", "direct")
            },
        },
        "listing": {
            "sites": len(listing),
            "rows": sum(r["rows"] for r in listing.values()),
            "status": Counter(r["status"] for r in listing.values()),
        },
        "diagnostics": Counter(r["status"] for r in diag.values()),
        "dexReturned": len(results),
        "dexStatus": Counter(outcome(results.get(k)) for k in dex),
        "interrupted": sorted(set(dex) - results.keys()),
        "entriesFound": sum(r["entryFound"] for r in static.values()),
        "firstStatuses": Counter(outcome(first.get(k)) for k in dex),
        "web": json.loads((origins / "summary.json").read_text()),
        "tiers": counts,
        "scriptStatus": Counter(row["status"] for row in script.values()),
        "onlinePlaybackConfirmed": 0,
    }
    evidence_text = "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in evidence
    )
    if re.search(
        r"(?:https?://|www\.|bearer |\b(?:token|cookie|authorization)\s*[:=])",
        evidence_text,
        re.IGNORECASE,
    ):
        raise ValueError("Private URI or header in public evidence")
    out.mkdir(parents=True, exist_ok=False)
    csv_file(
        out / "sites.csv",
        [
            "条目ID",
            "站点名称",
            "入选分级",
            "接入方式",
            "本轮执行结果",
            "原站核验",
            "三轮成功数",
            "清单样本数",
            "清单两测通过",
            "合并到",
            "原站请求结果",
            "外置配置",
            "插件名",
            "插件异常",
            "首页",
            "最近更新",
            "搜索",
            "分类",
            "详情",
            "批内用时毫秒",
            "启动次数",
            "上轮模拟器",
            "内容标签",
            "上游线路",
            *RULE_HEADERS,
            "主页结构",
            "主页入口数",
            "同参数首条",
            "首轮离线结果",
            "末轮时限毫秒",
            "脚本分类数",
            "模拟绑定分类数",
            "原站判据",
            "入口类",
            "声明方法",
        ],
        sites,
    )
    csv_file(
        out / "drive.csv",
        ["条目ID", "站点名称", "判定依据", "上游线路", "处理"],
        drives,
    )
    csv_file(
        out / "picks.csv",
        [
            "条目ID",
            "站点名称",
            "入选分级",
            "来源",
            "三轮成功数",
            "清单样本数",
            "清单两测通过",
            "清单首测状态",
            "实播状态",
        ],
        picks,
    )
    (out / "evidence.jsonl").write_text(evidence_text)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("work", "origins", "scripts", "out", "bili", "templates"):
        parser.add_argument("--" + option, required=True, type=Path)
    parser.add_argument("--js-menu", type=Path)
    parser.add_argument("--diagnostics", type=Path)
    parser.add_argument("--listings", type=Path)
    parser.add_argument("--events", nargs="+", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            generate(
                args.work,
                args.origins,
                args.scripts,
                args.events,
                args.out,
                args.bili,
                args.templates,
                args.diagnostics,
                args.listings,
                args.js_menu,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )
