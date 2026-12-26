"""Archive up to ten Linux-only interface checks. No playback decisions."""

import argparse
import fcntl
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import backlog, history, host_evidence, logic, runtime

VIEW = "Linux插件核验.csv"
LABELS = dict(home="首页", recent="推荐", category="分类", search="搜索", detail="详情", resolve="播放解析")


def _safe(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("Invalid identity")
    return value


def observation(record):
    sid = record["id"]
    if not re.fullmatch(r"L[0-9]{2}-S[0-9]{3}", sid):
        raise ValueError("Invalid site ID")
    jvm = runtime.clean(json.dumps(record["jvm"]))
    # The component category is enough for public output.
    jvm.pop("missingApi", None)
    data = dict(
        id=sid,
        hash=_safe(record["hash"]),
        dep=_safe(record["dep"]),
        profile=_safe(record["profile"]),
        at=history._utc(record["at"]),
        start=history._utc(record["start"]),
        ms=record["ms"],
        jvm=jvm,
    )
    if (
        not data["at"]
        or not data["start"]
        or history._date(data["at"]) < history._date(data["start"])
        or type(data["ms"]) is not int
        or not 0 <= data["ms"] <= 300000
    ):
        raise ValueError("Invalid completion time")
    if "attempts" in record:
        data["attempts"] = host_evidence.public(record["attempts"])
    return data


def describe(jvm):
    if jvm.get("entry") != "OK":
        return "入口中断"
    if jvm.get("init") != "OK":
        return "初始化中断"
    if jvm.get("resolve", {}).get("status") == "CANDIDATE":
        return "仅返回候选地址"
    if jvm.get("detail", {}).get("episodes", 0):
        return "到达选集"
    if jvm.get("detail"):
        return "到达详情"
    if jvm.get("category"):
        return "到达分类"
    if jvm.get("home"):
        return "到达首页"
    return "未返回目录"


def _flatten(item, trace, batch):
    jvm = item["jvm"]
    row = dict(
        条目ID=item["id"],
        批次=batch,
        完成时间UTC=item["at"],
        入口类=trace["入口类"],
        逻辑分组=trace["分组"],
        隔离结果=describe(jvm),
        包初始化=jvm.get("package", "未返回"),
        插件入口=jvm.get("entry", "未完成"),
        初始化=jvm.get("init", "未完成"),
        扩展已省略="是" if jvm.get("extOmitted") else "否",
        中断错误=jvm.get("error", ""),
        中断线索=jvm.get("component", ""),
        包异常线索=jvm.get("packageComponent", ""),
    )
    for key, name in LABELS.items():
        metric = jvm.get(key, {})
        row[name] = metric.get("status", "未执行")
        if key != "resolve":
            row[name + "条数"] = str(metric.get("count", ""))
    row.update(
        分类数=str(jvm.get("home", {}).get("groups", "")),
        搜索命中=str(jvm.get("search", {}).get("matched", "")),
        选集数=str(jvm.get("detail", {}).get("episodes", "")),
        代理样本="是" if jvm.get("resolve", {}).get("proxy") else "未确认",
        浏览器样本="是" if jvm.get("resolve", {}).get("browser") else "未确认",
        出画="接口隔离不测出画",
        耗时毫秒=str(item["ms"]),
        资源指纹=item["hash"],
        依赖指纹=item["dep"],
        运行指纹=item["profile"],
    )
    return row


def _archive(ledger, batch, items):
    if (
        not 1 <= len(items) <= 10
        or len({a["id"] for a in items}) != len(items)
        or not re.fullmatch(r"[0-9]{3,4}-[a-z0-9-]{1,48}", batch)
    ):
        raise ValueError("One to ten distinct entries are required")
    archive = ledger / "linux-dex"
    archive.mkdir(exist_ok=True)
    path = archive / (batch + ".json")
    data = (
        json.dumps(dict(version=1, batch=batch, entries=items), ensure_ascii=False, sort_keys=True, indent=2)
        + "\n"
    )
    if history.PRIVATE.search(data):
        raise ValueError("Private data")
    if path.exists():
        if path.read_text() != data:
            raise ValueError("Batch is immutable")
        return dict(added=0)
    traces = backlog._index(history._read(ledger / logic.TABLE)[1], "条目ID")
    tracked = backlog._index(history._read(ledger / VIEW)[1], "条目ID")
    decisions = backlog._index(history._read(ledger / history.TABLE)[1], "id")
    reported = backlog._index(history._read(ledger / host_evidence.PUBLIC)[1], "条目ID")
    events, changes = [], []
    for item in items:
        sid = item["id"]
        rec = decisions[sid]
        ref = traces[sid]
        if (
            rec["decision"] != "待适配"
            or rec["successAt"]
            or item["hash"] != rec["hash"]
            or ref["资源指纹"] != item["hash"]
            or ref["包指纹"] != item["dep"]
        ):
            raise ValueError("Source or status changed")
        if sid in tracked and history._date(tracked[sid]["完成时间UTC"]) >= history._date(item["at"]):
            raise ValueError("Not a new measurement")
        row = tracked[sid] = _flatten(item, ref, batch)
        result = " / ".join(
            [row["隔离结果"], row["中断错误"] or row["首页"], row["搜索"], row["详情"], row["播放解析"]]
        )
        if "attempts" in item:
            observed = reported[sid] = host_evidence.summary(item, batch)
            result += " / 主机线索" + observed["主机线索数"]
        events.append(
            dict(
                id=sid,
                hash=item["hash"],
                at=item["at"],
                mode="Linux 隔离",
                result=result,
                stage="插件逐项检查",
                batch=batch,
            )
        )
        changes.append(dict(rec, checkedAt=item["at"]))
    with NamedTemporaryFile("w", dir=archive, encoding="utf-8", delete=False) as tmp:
        tmp.write(data)
        staging = Path(tmp.name)
    try:
        outcome = history._update(ledger, events, changes, partial=True)
        history._write(ledger / VIEW, row.keys(), [tracked[key] for key in sorted(tracked)])
        if reported:
            history._write(
                ledger / host_evidence.PUBLIC,
                next(iter(reported.values())).keys(),
                [reported[k] for k in sorted(reported)],
            )
        staging.replace(path)
        return dict(outcome, tracked=len(tracked))
    finally:
        staging.unlink(missing_ok=True)


def archive(ledger, batch, items):
    clean = [observation(v) for v in items]
    fd = os.open(ledger, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return _archive(ledger, batch, clean)
    finally:
        os.close(fd)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    cli.add_argument("batch")
    cli.add_argument("--ledger", type=Path, default=Path("audit"))
    args = cli.parse_args()
    print(archive(args.ledger, args.batch, json.loads(args.file.read_bytes())))
