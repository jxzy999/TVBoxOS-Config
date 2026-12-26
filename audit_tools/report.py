"""Link each site to its original position and immutable observations. Never log secrets."""

import argparse
import csv
import json
import re
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from discovery.static_feed import encode
from discovery.upstream import _document

from .inventory_settings import CHANNELS, SETTINGS, channels, settings
from .release import ROOT, build, read
from .stage import inventory, sha


def clean(value):
    text = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", str(value)).strip()
    text = re.sub(
        r"(?i)(?:[a-z][\w+.-]*://|www\.|(?:token|secret|password|cookie|authorization)\s*[:=])\S*",
        "[地址已隐去]",
        text,
    )
    return "'" + text if re.match(r"[\s\ufeff]*[=+@-]", text) else text


def write_csv(output, rows, headers=None):
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(headers or list(rows[0]))
        for row in rows:
            writer.writerow([clean(x) for x in (row.values() if isinstance(row, dict) else row)])


def load_events(path):
    return list(map(json.loads, path.read_text().splitlines()))


def save_events(path, rows):
    path.write_text("".join(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n" for x in rows))


def prior(w):
    original = (w / "prior.csv").exists()
    baseline = w / "prior.csv" if original else ROOT / "audit/resources.csv"
    with baseline.open(encoding="utf-8-sig", newline="") as stream:
        rows = [dict(list(row.items())[:16]) for row in csv.DictReader(stream)]
    byid = {r["条目ID"]: r for r in rows}
    if len(byid) != len(rows):
        raise ValueError("Duplicate prior records")
    if original:
        with zipfile.ZipFile(w / "prior.zip") as archive:
            if archive.read("X3-957条目分类与验证矩阵.csv") != (w / "prior.csv").read_bytes():
                raise ValueError("Prior exports disagree")
            events = list(map(json.loads, archive.read("116条运行事件.jsonl").splitlines()))
    else:
        events = load_events(ROOT / "audit/evidence/prior.jsonl")
    starts = Counter(e["id"] for e in events if e["stage"] == "START")
    ends = [e for e in events if e["stage"] == "END"]
    complete = {i: r["运行终态"] for i, r in byid.items() if r["检测状态"] == "已完成隔离运行尝试"}
    if (
        starts != Counter(e["id"] for e in ends)
        or any(n != 1 for n in starts.values())
        or {e["id"]: e["verdict"] for e in ends} != complete
    ):
        raise ValueError("Prior START / END evidence disagrees with matrix")
    return byid, events


def collect_events(w, items, paths):
    expected = {sid: (key, p.get("digest")) for sid, _, _, key, p in items}
    config, started, runtime = {}, {}, {}
    for path in paths:
        seen = set()
        for e in load_events(path):
            phase = e["phase"]
            if phase == "done":
                continue
            sid = e["id"]
            key, digest = expected[sid]
            if phase == "start":
                started[sid] = path.stem
                continue
            if e["hash"] != key:
                raise ValueError("Event for stale resource " + sid)
            if phase == "config":
                if sid in seen:
                    raise ValueError("Repeated config result " + sid)
                seen.add(sid)
                if sid in config and any(
                    config[sid].get(k) != e.get(k)
                    for k in ("config", "error", "homeRows", "detailRows", "script")
                ):
                    raise ValueError("Inconsistent config checks " + sid)
                config.setdefault(sid, e)
            elif phase == "runtime":
                if sid not in started or started[sid] != path.stem or digest != e["dep"]:
                    raise ValueError("Unpaired runtime " + sid)
                runtime[sid] = e
            else:
                raise ValueError("Unknown event")
        if seen != set(expected):
            raise ValueError("Missing config evidence")
    rows = list(config.values())
    for sid in sorted(started):
        rows.append(dict(id=sid, phase="start", batch=started[sid]))
        if sid in runtime:
            rows.append(runtime[sid])
    save_events(w / "events.jsonl", rows)
    return config, started, runtime, rows


def line_rows(w, items):
    index = _document((w / "upstream/duo.json").read_bytes())["urls"]
    fetched = {r["line"]: r for r in read(w / "upstream/live/results.json")}
    lines = []
    for number, line in enumerate(index, 1):
        record = fetched[number]
        path = w / "upstream" / f"{number:02d}.json"
        actual = Counter(s for sid, s, *_ in items if int(sid[1:3]) == number)
        if record["state"] == "json":
            if sha(path.read_bytes()) != record["sha256"]:
                raise ValueError("Line changed")
            result = "配置已取回"
        else:
            if path.exists() or actual:
                raise ValueError("Stale line data")
            err = record.get("err", "")
            result = {
                "HTTP 401": "HTTP 401 需授权",
                "HTTP 403": "HTTP 403 禁止访问",
                "Origin not approved": "重定向目标未获准",
            }.get(err, "响应非 JSON" if record["state"] == "not-json" else "未取回")
            if (
                number == 1
                and record.get("sha256") == "da3625c67f56091f7611242ceb688af029696c8221a3978b383e86625b98bd97"
            ):
                result = "响应为 JPEG，无法按 JSON 解析"
        lines.append(
            dict(
                线路=number,
                线路名称=line["name"],
                获取结果=result,
                站点=actual["sites"],
                直播=actual["lives"],
                解析=actual["parses"],
                配置指纹=record.get("sha256", ""),
            )
        )
    return lines


def classify(sid, p, started, r, script, meta, config):
    if config.get("error"):
        return ("解析异常", "需检查配置", "检查原始字段与响应")
    if not p:
        if config.get("homeRows") and config.get("detailRows") and meta["status"] == "METADATA_SCHEMA_MATCH":
            return ("目录与详情通过", "目录可读，播放待验", "使用授权样本验证首帧、进度和错误日志")
        return ("配置通过", "直连接口未通过", "复核地址或跳转目标后再取目录")
    if p["state"] == "SCRIPT":
        result = {
            "MODULE_COMPILED": "JS 模块编译通过",
            "IMPORT_UNRESOLVED": "JS 缺少导入模块",
            "AST_PARSED": "脚本可读，主机语法通过",
        }.get(script.get("status"), "脚本只读检查")
        return (result, "脚本功能待验", "在受支持的运行环境补全依赖并验证功能")
    if p["state"] != "DEX":
        return ("配置通过，依赖缺失", "依赖未取得", "复核上游依赖地址")
    if sid not in started:
        return ("配置通过，尚未运行", "插件未运行", "补跑该依赖分组")
    if not r:
        notes = read(ROOT / "audit/evidence/notes.json")
        annotation = notes.get(sid, {})
        if annotation.get("hash") == config["hash"] and annotation.get("dep") == p.get("digest"):
            return (annotation["note"], "隔离运行中断", "复核宿主要求和进程退出记录")
        return ("中途退出或超时", "隔离运行中断", "核对宿主兼容性及插件要求")
    if r.get("error") == "TIMEOUT":
        return ("调用超时", "隔离运行中断", "复查超时阶段与宿主要求")
    if r.get("init") != "OK":
        if r.get("entry") == "OK":
            return ("初始化异常", "隔离初始化未通过", "复核宿主、扩展参数与权限要求")
        return ("入口未加载", "隔离入口未通过", "复核入口类、依赖版本及宿主兼容性")
    if "ROWS" in (r.get("home"), r.get("search")):
        return ("本地返回列表", "隔离有数据，播放待验", "复核结果及授权后再在线验收")
    return ("已初始化", "离线无有效列表", "复核网络依赖与返回结构")


def report(w, out, paths):
    out.mkdir(parents=True, exist_ok=True)
    evidence = out / "evidence"
    evidence.mkdir(exist_ok=True)
    old, previous = prior(w)
    items = list(inventory(w))
    configs, starts, runtime, events = collect_events(w, items, paths)
    rootlines = line_rows(w, items)
    live = {r["id"]: r for r in read(w / "livecheck/results.json")}
    replay_path = ROOT / "audit_tools/replay/evidence/results.json"
    replay = {r["id"]: r for r in read(replay_path)["results"]} if replay_path.exists() else {}
    scripts = w / "scriptcheck/results.jsonl"
    script = {r["id"]: r for r in load_events(scripts)} if scripts.exists() else {}
    integrity = read(w / "integrity.json")
    files, selected, counts = build(w)
    res, extras, interfaces = [], [], []
    for sid, section, x, key, p in items:
        num = int(sid[1:3])
        c = configs[sid]
        name = x.get("name", "") or "未命名"
        choice = selected.get(sid, {}).get("representative", "")
        preview = "保留" if choice == sid else ("并入 " + choice if choice else "未入选")
        if section == "sites":
            r = runtime.get(sid, {})
            s = script.get(sid, {})
            if s and s["digest"] != p["digest"]:
                raise ValueError("Script changed " + sid)
            if clean(old[sid]["名称"]) != clean(x.get("name")) or int(old[sid]["线路"]) != num:
                raise ValueError("Reconcile upstream against prior " + sid)
            meta = {}
            interface = "未访问"
            kind = "DEX 插件"
            if not p:
                kind = {0: "XML 目录", 1: "JSON 目录", 4: "扩展接口"}[x["type"]]
                meta = read(w / "metadata" / (sid + ".json"))
                detail = read(w / "metadata" / (sid + ".detail.json"))
                interfaces.extend([dict(meta, method="directory"), dict(detail, method="detail")])
                interface = (
                    "目录及详情匹配"
                    if choice
                    else ("HTTP " + str(meta["http"]) if meta["http"] else "地址未通过")
                )
            elif not x.get("api", "").startswith("csp_"):
                kind = "Python 脚本" if x["api"].endswith(".py") else "JS 脚本"
            stage, verdict, next_action = classify(sid, p, starts, r, s, meta, c)
            home = str(c["homeRows"]) + " 条目录记录" if "homeRows" in c else r.get("home", "未测")
            res.append(
                dict(
                    old[sid],
                    线路名称=rootlines[num - 1]["线路名称"],
                    资源类型=kind,
                    资源指纹=key,
                    依赖指纹=p.get("digest", ""),
                    依赖结果=p.get("state", "无需插件"),
                    本轮模拟器=stage,
                    本轮首页=home,
                    本轮搜索=r.get("search", "未测"),
                    本轮接口=interface,
                    本轮播放="未验证",
                    核验结论=verdict,
                    发布判定="待复核" if choice else "不纳入",
                    下一步=next_action,
                    目录预览=preview,
                    配置解析=c.get("config", "异常"),
                    依赖声明校验=integrity.get(sid, ""),
                    运行证据=starts.get(sid, ""),
                    本轮异常=r.get("error", c.get("error", "")),
                    脚本状态=s.get("status", ""),
                    本轮耗时毫秒=r.get("ms", ""),
                )
            )
        else:
            status = "配置通过" if c.get("config") == "OK" else "入口无效"
            if section == "lives":
                m = live[sid]
                if sid in replay:
                    a = replay[sid]
                    if a.get("sha256") != m["sha256"]:
                        raise ValueError("Stale playlist " + sid)
                    status = (
                        "X3 解析 " + str(a["channels"]) + " 项"
                        if a.get("status") == "PARSED"
                        else "列表解析异常"
                    )
                interface = m["status"]
                action = "逐频道验收首帧和进度" if m["status"] == "PLAYLIST" else "核对地址或依赖"
                kind = "直播列表"
            else:
                interface = "未请求解析服务"
                action = "仅在有授权测试样本时联调"
                kind = "解析服务"
            extras.append(
                dict(
                    条目ID=sid,
                    线路=num,
                    名称=name,
                    资源类型=kind,
                    资源指纹=key,
                    本轮接口=interface,
                    本轮模拟器=status,
                    本轮播放="未验证",
                    发布判定="待复核" if choice else "不纳入",
                    下一步=action,
                    目录预览=preview,
                )
            )
    if len(res) != len(old):
        raise ValueError("Unmapped records")
    opts = read(ROOT / "config.publish.reviewed.json")
    videos = read(ROOT / "audit_tools/video/evidence/results.json")
    for v in videos:
        u = opts["seeds"][v["index"]]
        if sha(u.encode()) != v["urlSha256"]:
            raise ValueError("Seed order changed")
        passed = v["status"] == "visible_progress"
        extras.append(
            dict(
                条目ID=f"SELF-{v['index'] + 1:03}",
                线路="自采",
                名称=opts["seed_labels"][u]["title"],
                资源类型="自采视频",
                资源指纹=v["contentSha256"],
                本轮接口="官方直链 HTTP 200",
                本轮模拟器="离线解码并比对屏幕",
                本轮播放="首帧与进度通过" if passed else "未验证",
                发布判定="纳入" if passed else "不纳入",
                下一步="投影仪联机复测",
                目录预览="发现片库",
            )
        )
    write_csv(out / "lines.csv", rootlines)
    write_csv(out / "resources.csv", res)
    write_csv(out / "extras.csv", extras)
    write_csv(out / "settings.csv", list(settings(w)), SETTINGS)
    channel_rows = list(channels(w))
    write_csv(out / "channels.csv", channel_rows, CHANNELS)
    save_events(evidence / "prior.jsonl", previous)
    save_events(evidence / "android.jsonl", events)
    save_events(evidence / "interfaces.jsonl", interfaces)
    save_events(evidence / "scripts.jsonl", script.values())
    for src, dest in [
        (w / "livecheck/results.json", "playlists.json"),
        (w / "packages.json", "dependencies.json"),
    ]:
        (evidence / dest).write_bytes(encode(read(src)))
    (evidence / "selection.json").write_bytes(encode(selected))
    summary = dict(
        at=datetime.now(UTC).isoformat(timespec="seconds"),
        lines=len(rootlines),
        sites=len(res),
        resources=len(items),
        channels=len(channel_rows),
        preview=counts,
        configPassed=sum(r.get("config") == "OK" for r in configs.values()),
        previousComplete=sum(x["stage"] == "END" for x in previous),
        attempts=len(starts),
        runtimeResults=len(runtime),
        dexNotStarted=sum(p.get("state") == "DEX" and sid not in starts for sid, _, _, _, p in items),
        dexErrors=Counter(r.get("error", "INIT_OK") for r in runtime.values()),
        emulator=Counter(x["本轮模拟器"] for x in res),
        liveReplay=len(replay),
        configSha256=sha(files["config.json"]),
        probeSha256=sha((w / "probe/probe.apk").read_bytes()),
        batchedProbeSha256=sha((w / "probe2/probe.apk").read_bytes())
        if (w / "probe2/probe.apk").exists()
        else None,
        inputs={
            p.name: sha(p.read_bytes())
            for p in (w / "prior.csv", w / "prior.zip", w / "upstream/duo.json")
            if p.exists()
        },
    )
    (out / "summary.json").write_bytes(encode(summary))
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "audit")
    parser.add_argument("--events", nargs="+", type=Path, required=True)
    args = parser.parse_args()
    report(args.work, args.out, args.events)
