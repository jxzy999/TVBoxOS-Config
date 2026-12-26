"""Build a read-only, site-level provenance map from the matching private snapshot.

Never infer that a CDN is a provider, that a method works because it exists,
or that a host is reachable. No requests, no change to historical test dates.
"""

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from audit_tools.stage import sha
from discovery.drive import drive_class
from discovery.network import _address
from discovery.public_urls import public_url

from . import (
    backlog,
    bili_rules,
    dex_contract,
    history,
    js,
    ott,
    pending,
    prefetch,
    sources,
)

PUBLIC = "原站溯源.csv"
EVIDENCE = Path(__file__).parent / "results/2026-12-26/evidence.jsonl"


def _host(url):
    if not public_url(url) or drive_class({"url": url}):
        return ""
    parsed = urlsplit(url)
    if parsed.query or parsed.fragment or parsed.username is not None or parsed.password is not None:
        return ""
    return _address(url)[0] + "/"


def _js(s):
    if s.id not in js._SITES:
        return []
    pair = [s.item.get("api"), s.item.get("ext")]
    if sha(json.dumps(pair, ensure_ascii=False).encode()) != js._SITES[s.id][1]:
        return []
    return ["https://" + host + "/" for host in sorted(js.hosts_for(s.id))]


def trace(source, tags, urls):
    """Return one mutually exclusive primary role; hints are never used for I/O."""
    api = source.item.get("api", "")
    if urls:
        if "RESTRICTED" in tags or "REVIEW_ONLY" in tags:
            raise ValueError("A restricted entry cannot be assigned an origin")
        if "EXTERNAL_BASE" in tags:
            return "外置规则", "网页或接口候选", "规则字段", urls
        if "DEX_BASE" in tags:
            return "入口类常量", "可能为平台或备用入口", "代码线索", urls
        if "SCRIPT_BASE" in tags:
            return "脚本常量", "网页或接口候选", "代码线索", urls
        role = "分类页" if "CATEGORY" in tags else "接口" if "API" in tags else "网页或接口候选"
        return "配置明示", role, "配置字段", urls
    if rule := ott.compile_rule(source):
        return "直播清单", "聚合列表", "非原站", [rule["endpoint"]]
    if not ({"RESTRICTED", "REVIEW_ONLY"} & set(tags)) and (hosts := _js(source)):
        return "脚本模板", "平台或请求接口", "固定脚本映射", hosts
    if api in bili_rules._APIS or api == "csp_BiliveAmns":
        return "仅知平台", "哔哩哔哩", "按入口名称识别", []
    if "RESTRICTED" in tags or "REVIEW_ONLY" in tags:
        return "需人工复核", "不使用受限参数", "暂不归属", []
    if "CONFIG_REFERENCE" in tags:
        return "外置配置引用", "配置地址", "非原站", []
    if "DEX_REFERENCES" in tags:
        return "其他代码引用", "无法确定用途", "暂不归属", []
    if "OPAQUE_EXT" in tags:
        return "扩展参数", "别名或内部参数", "暂不归属", []
    return "无明确入口", "尚缺原站", "暂不归属", []


def _words(parts):
    if not isinstance(parts, list) or not all(m in dex_contract.METHODS for m in parts):
        raise ValueError("Unexpected plugin method")
    return " / ".join(parts)


def _hint(c):
    if not c:
        return "不适用"
    if not c["found"]:
        return "未定位入口类"
    if c["inherited"]:
        return "部分继承" if c["declared"] else "全部继承"
    return "本类声明" if c["declared"] else "未见标准声明"


def _status(text):
    return text if isinstance(text, str) and re.fullmatch("[a-zA-Z0-9_ -]{1,72}", text) else ""


def _ext(item, tags):
    ext = item.get("ext")
    if not ext:
        return "未提供"
    if "CONFIG_REFERENCE" in tags:
        return "外置文件"
    if isinstance(ext, dict) or "INLINE_JSON" in tags:
        return "结构化字段"
    if "LIVE_PLAYLIST" in tags:
        return "直播列表"
    if "EXT" in tags:
        return "地址"
    return "文本参数"


def build(snapshot, literals, configs, contracts, ledger, evidence=EVIDENCE):
    src, _ = sources.load(snapshot / "upstream/duo.json", None, snapshot)
    selected = pending.pending(ledger)
    cfg = prefetch.Resources(
        src,
        SimpleNamespace(
            plugins=snapshot, configs=configs, more=None, literals=literals, scripts=None, jvm=None
        ),
    )
    evidence = backlog._index([json.loads(x) for x in evidence.read_text().splitlines()], "id")
    registry = backlog._index(history._read(ledger / "resources.csv")[1], "条目ID")
    contracts = json.loads(contracts.read_text())
    rows, private = [], []
    for s in src:
        if s.id not in selected:
            continue
        sid = s.id
        old = evidence[sid]
        record = registry[sid]
        pkg = s.dep or {}
        if (
            not (selected[sid] == s.digest == record["资源指纹"] == old["hash"])
            or s.kind != "sites"
            or drive_class(s.item)
        ):
            raise ValueError("Stale or excluded source " + sid)
        c = contracts.get(sid)
        if pkg.get("state") == "DEX":
            if not c or c["hash"] != s.digest or c["dep"] != pkg["digest"] or c["dep"] != old["packageHash"]:
                raise ValueError("DEX evidence mismatch " + sid)
        elif c:
            raise ValueError("Unexpected DEX evidence")
        tags = set(cfg.tags[sid])
        role, kind, proof, hints = trace(s, tags, cfg.origins[sid])
        hosts = sorted({_host(url) for url in hints})
        if "" in hosts:
            raise ValueError("Unsafe hint")
        ext = _ext(s.item, tags)
        family = _hint(c)
        api = s.item.get("api", "")
        api = api if re.fullmatch(r"csp_[A-Za-z0-9_]{1,100}", api) else "Python" if ".py" in api else "JS"
        # Hash includes dependency and owners of the recognised public methods.
        # Matching owners do not prove equivalent sites or equivalent arguments.
        schema = sha((c["dep"] + c["schema"]).encode())[:16] if c and c["schema"] else ""
        group = " / ".join(sorted(sha(h.encode())[:16] for h in hosts))
        item = dict(
            条目ID=sid,
            名称=record["名称"],
            线路=record["线路"],
            线路名称=record["线路名称"],
            来源分类=role,
            用途=kind,
            依据=proof,
            候选主机数=str(len(hosts)),
            主机分组=group,
            扩展形式=ext,
            外置规则已读="是" if sid in cfg.rules else "未记录",
            需复核字段="是" if {"RESTRICTED", "REVIEW_ONLY"} & tags else "",
            入口=api,
            依赖状态=_status(pkg.get("state")),
            接口位置=family,
            声明接口=_words(c["declared"]) if c else "",
            继承接口=_words(c["inherited"]) if c else "",
            接口实现分组=schema,
            原生接口声明=_words(c["native"]) if c else "",
            直接依赖线索=" / ".join(
                x for x, v in (("WebView", c.get("web")), ("loadLibrary", c.get("library"))) if v
            )
            if c
            else "",
            历史入口响应=" / ".join(_status(v) for v in old.get("origins", [])),
            历史代理判断=old.get("route", "待确认"),
            资源指纹=s.digest,
            依赖指纹=pkg.get("digest", ""),
        )
        fields = dict(item, id=sid, hash=s.digest)
        safe = history._project(fields, fields.keys())
        public = {key: safe[key] for key in item}
        rows.append(public)
        private.append(dict(public, 候选主机仅供核对=" / ".join(hosts), 上游配置托管主机=_host(s.base)))
    if {r["条目ID"] for r in rows} != set(selected) or len(rows) != len(selected) or not rows:
        raise ValueError("Snapshot and work queue do not match")
    return rows, private


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("snapshot", "literals", "configs", "contracts"):
        p.add_argument(key, type=Path)
    p.add_argument("--ledger", type=Path, default=Path("audit"))
    p.add_argument("--private", type=Path)
    args = p.parse_args()
    rows, private = build(args.snapshot, args.literals, args.configs, args.contracts, args.ledger)
    if args.private:
        path = args.private.resolve()
        if path.is_relative_to(Path(__file__).resolve().parents[1]) or path.is_relative_to(
            args.ledger.resolve()
        ):
            raise ValueError("Private output must be outside the project")
        history._write(path, private[0].keys(), private)
    history._write(args.ledger / PUBLIC, rows[0].keys(), rows)
    for col in ("来源分类", "接口位置", "需复核字段"):
        print(col, Counter(r[col] for r in rows))


if __name__ == "__main__":
    main()
