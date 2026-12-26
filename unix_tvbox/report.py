"""Prepare redacted reports. The media URLs and responses stay in the private workspace."""

import json
from collections import Counter

from audit_tools.shortlist import csv_file

from . import plans
from .http import timestamp

KEYS = {
    "home": "首页",
    "category": "分类",
    "search": "搜索",
    "detail": "详情",
    "resolve": "解析",
    "manifest": "清单",
    "play": "解码",
}
KINDS = {"sites": "点播", "lives": "直播", "parses": "解析器"}


def status(r, key):
    return r["stages"].get(key, {}).get("status", "")


def conclusion(r):
    if r.get("excluded"):
        return "排除", r["excluded"]
    if r.get("error"):
        return "执行异常", r["error"]
    if r["kind"] == "parses":
        v = status(r, "resolve")
        return ("模板可识别" if v.endswith("TEMPLATE_ONLY") else "解析器检查"), v
    if status(r, "play") == "OK":
        return "样本已出画", "仅代表抽样解码"
    if status(r, "manifest") == "OK":
        return "清单可读", status(r, "play")
    if status(r, "resolve") == "OK":
        return "有候选地址", status(r, "manifest")
    if r["kind"] == "lives":
        return ("频道列表可读" if status(r, "home") == "OK" else "清单未确认"), status(
            r, "resolve"
        ) if status(r, "home") == "OK" else status(r, "home")
    if any(status(r, k) == "OK" for k in ["home", "category", "search", "detail"]):
        return "有目录响应", status(r, "resolve") or status(r, "detail")
    if any(status(r, k) == "ROWS" for k in ["home", "recent", "category", "search", "detail"]):
        return "离线有行", "未验证在线内容"
    if status(r, "home") == "CATEGORIES_ONLY":
        return "仅有分类", status(r, "search")
    if r.get("jvm", {}).get("error"):
        return "插件未完成", r["jvm"]["error"]
    return "未确认", status(r, "home") or status(r, "resolve")


def save(rows, channels, lines, args, client, started):
    out = args.out
    data = []
    counts = Counter()
    for r in rows:
        tag = "网盘单列" if r.get("excluded") else KINDS[r["kind"]]
        counts[tag] += 1
        verdict, why = conclusion(r)
        st = r["stages"]
        play = st.get("play", {})
        j = r.get("jvm", {})
        data.append(
            [
                r["id"],
                tag,
                r["name"],
                r["adapter"],
                verdict,
                *(status(r, k) for k in KEYS),
                play.get("frames", ""),
                f"{play['width']}×{play['height']}" if "width" in play else "",
                j.get("init", j.get("error", "")),
                why,
                st.get("home", {}).get("count", ""),
                st.get("category", {}).get("count", ""),
                st.get("search", {}).get("count", ""),
                st.get("search", {}).get("matched", ""),
                st.get("detail", {}).get("episodes", ""),
                play.get("fps", ""),
                play.get("decodeFps", ""),
                play.get("distinctFrames", ""),
                play.get("ptsAdvanced", ""),
                r.get("ms", ""),
                r.get("jvmMs", ""),
                "、".join(sorted(set(r.get("origins", [])))),
                r["hash"],
                r.get("providerHash", ""),
                "、".join(r.get("sourceTags", [])),
                j.get("entry", ""),
                j.get("error", ""),
                r["route"],
                r["proxy"]["reason"],
                r.get("pythonPlugin", ""),
                r["proxy"].get("entryProxy", False),
            ]
        )
    csv_file(
        out / "全部条目.csv",
        [
            "编号",
            "类型",
            "名称",
            "适配",
            "结论",
            *KEYS.values(),
            "帧数",
            "分辨率",
            "JVM初始化",
            "原因",
            "首页行数",
            "分类行数",
            "搜索行数",
            "标题命中",
            "选集数",
            "标称帧率",
            "软件解码帧率",
            "不同帧",
            "时间戳推进",
            "任务耗时ms",
            "JVM耗时ms",
            "原站访问",
            "配置指纹",
            "接口规则和依赖指纹",
            "来源标签",
            "JVM入口",
            "JVM错误",
            "代理判定",
            "判定依据",
            "Python插件",
            "代理入口",
        ],
        data,
    )
    csv_file(
        out / "直播频道.csv",
        [
            "编号",
            "来源",
            "分组",
            "频道名",
            "地址数",
            "筛选状态",
            "抽样",
            "清单",
            "解码",
            "地址集合指纹",
            "抽样地址指纹",
            "帧数",
            "代理判定",
        ],
        [
            [
                v.get(k, "")
                for k in (
                    "id",
                    "sourceId",
                    "group",
                    "name",
                    "count",
                    "status",
                    "sample",
                    "manifest",
                    "play",
                    "hash",
                    "mediaHash",
                    "frames",
                    "route",
                )
            ]
            for v in channels
        ],
    )
    csv_file(
        out / "仓库.csv",
        ["线路", "状态", "HTTP", "内容指纹"],
        [[r.get(k, "") for k in ("line", "state", "http", "sha256")] for r in lines],
    )

    def stats(group):
        return {key: Counter(status(r, key) or "NOT_RUN" for r in group) for key in KEYS}

    p = [r for r in rows if r["kind"] == "sites" and not r.get("excluded")]
    live = [r for r in rows if r["kind"] == "lives" and not r.get("excluded")]
    jvm = [r["jvm"] for r in p if "jvm" in r]

    def sample_stats(group):
        samples = [s for row in group for s in row.get("samples", [])]
        return dict(
            references=len(samples),
            distinct=len({s["mediaHash"] for s in samples}),
            manifests=len({s["mediaHash"] for s in samples if s["manifest"]["status"] == "OK"}),
            decoded=len({s["mediaHash"] for s in samples if s["play"]["status"] == "OK"}),
        )

    def distinct(group):
        return {
            key: len({r[key] for r in group}) for key in ("hash", "interfaceHash", "ruleHash", "providerHash")
        }

    summary = {
        "keyword": args.keyword,
        "startedAt": started,
        "finishedAt": timestamp(),
        "workers": args.workers,
        "online": args.online,
        "fixtures": bool(args.fixtures),
        "decode": args.decode,
        "seconds": args.seconds,
        "lines": len(lines),
        "readableLines": sum(r["state"] == "json" for r in lines),
        "entries": len(rows),
        "kinds": counts,
        "channels": len(channels),
        "channelRefs": sum(c["count"] for c in channels),
        "liveLimit": args.live_limit,
        "parserSample": bool(args.parser_sample),
        "liveSamples": sample_stats(live),
        "vodSamples": sample_stats(p),
        "distinctChannelGroups": len({r["hash"] for r in channels}),
        "distinctVod": distinct(p),
        "distinctSites": distinct([r for r in rows if r["kind"] == "sites"]),
        "excluded": Counter(r["excluded"] for r in rows if r.get("excluded")),
        "vod": stats(p),
        "live": stats(live),
        "parsers": stats([r for r in rows if r["kind"] == "parses"])["resolve"],
        "adapters": Counter(r["adapter"] for r in p),
        "jvm": dict(
            attempts=len(jvm),
            loaded=sum(r.get("entry") == "OK" for r in jvm),
            initialized=sum(r.get("init") == "OK" for r in jvm),
            errors=Counter(r["error"] for r in jvm if "error" in r),
        ),
        "outcomes": Counter(conclusion(r)[0] for r in p),
        "transport": client.stats,
        "adapterErrors": Counter(r["error"] for r in rows if r.get("error")),
    }
    if getattr(client, "observed", None):
        times = client.observed.values()
        summary["cacheWindow"] = {"from": min(times), "to": max(times), "keys": len(client.observed)}
    summary.update(plans.write(out, rows))
    summary["channelRoutes"] = Counter(v["route"] for v in channels)
    for key, group in [("vodSamples", p), ("liveSamples", live)]:
        by_address = {s["mediaHash"]: s for r in group for s in r.get("samples", [])}
        summary[key]["warnings"] = Counter(
            s["play"]["warning"] for s in by_address.values() if "warning" in s["play"]
        )
        summary[key]["manifestStatus"] = Counter(s["manifest"]["status"] for s in by_address.values())
        summary[key]["playStatus"] = Counter(s["play"]["status"] for s in by_address.values())
    csv_file(
        out / "出帧样本.csv",
        [
            "编号",
            "来源",
            "类型",
            "名称",
            "帧数",
            "不同帧",
            "分辨率",
            "帧率",
            "首帧时间µs",
            "末帧时间µs",
            "抽样地址指纹",
            "时间戳推算帧率",
            "注意",
        ],
        frame_samples(rows, channels),
    )
    csv_file(
        out / "代理频道.csv",
        ["编号", "来源", "名称", "代理判定", "地址集合指纹"],
        [
            [v[k] for k in ("id", "sourceId", "name", "route", "hash")]
            for v in channels
            if v["route"] in ("混用", "必须代理", "含代理待确认")
        ],
    )
    summary["vodRoutes"] = Counter(r["route"] for r in p)
    (out / "evidence.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)
    )
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    )
    (out / "progress.jsonl").rename(out / "completion-order.jsonl")
    return summary


def frame_samples(rows, channels):
    titles = {c["id"]: c["name"] for c in channels}
    seen = set()
    for r in rows:
        for sample in r.get("samples", []):
            h = sample["mediaHash"]
            play = sample["play"]
            if h in seen or play["status"] != "OK":
                continue
            seen.add(h)
            sid = sample.get("channelId", r["id"])
            yield [
                sid,
                r["id"],
                KINDS[r["kind"]],
                titles.get(sid, r["name"]),
                play["frames"],
                play["distinctFrames"],
                f"{play['width']}×{play['height']}",
                play["fps"],
                play["firstPtsUs"],
                play["lastPtsUs"],
                h,
                play.get("ptsFps", ""),
                play.get("warning", ""),
            ]
