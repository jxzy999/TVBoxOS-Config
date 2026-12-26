"""Record where each released line came from, without retaining upstream bodies."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .documents import label, parse
from .fetch import digest
from .live import references
from .sites import Pool, classify


def iso(epoch):
    if not epoch:
        return ""
    return datetime.fromtimestamp(int(epoch), UTC).isoformat().replace("+00:00", "Z")


def previous_checks(row):
    return " / ".join(iso(p["at"]) + " " + p["status"] for p in row.get("prior", ()))


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf8")


def jsonlines(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf8") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")


def read_lines(path):
    if path.is_file():
        with path.open(encoding="utf8") as f:
            for line in f:
                yield json.loads(line)


def csvfile(path, header, rows):
    def cell(v):
        if isinstance(v, str) and v.lstrip().startswith(("=", "+", "@", "-")):
            return "'" + v
        return v

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        for row in rows:
            w.writerow([cell(v) for v in row])


def source_id(url):
    return digest(url)[:18] if url else ""


def project(url):
    p = urlsplit(url)
    if p.hostname in {"gitlab.com", "jihulab.com", "gitlab.cn"} and "/-/raw/" in p.path:
        return p.hostname + p.path.partition("/-/raw/")[0].lower()
    if p.hostname in (
        "raw.githubusercontent.com",
        "gitlab.com",
        "gitee.com",
        "codeberg.org",
        "jihulab.com",
        "gitcode.net",
        "bitbucket.org",
    ):
        base = "github.com" if p.hostname == "raw.githubusercontent.com" else p.hostname
        return base + "/" + ("/".join(p.path.split("/")[1:3])).lower()
    return p.hostname


def caption(url, title):
    split = urlsplit(url)
    name = label(title, "", 22)
    if name and not re.search(
        r"扫码|免费群|交流群|加群|群号|微信|公众号|电报|福利|加Q|广告|群[:：]|[<>]", name, re.I
    ):
        return name
    proj = project(url)
    who = proj.split("/")[1] if "/" in proj else proj
    name = unquote(split.path.rstrip("/").split("/")[-1]).rsplit(".", 1)[0]
    fallback = label(who, "公开来源", 22)
    return label(who + " · " + name, fallback, 26) if name else fallback


def transient(status):
    return status in {
        "TIMEOUT",
        "GATEWAY_ERROR",
        "REQUEST_FAILED",
        "DNS_ERROR",
        "HTTP_429",
        "HOST_PAUSED",
        "HTTP_408",
        "DEFERRED",
        "ENCODING",
        "NOT_CONFIG",
        "UNRECOGNIZED",
    } or status.startswith("HTTP_5")


def good_paths(records, edges):
    # Keep only productive README/URL lists. This also terminates on cycle-only graphs.
    parents = defaultdict(set)
    for parent, children in edges.items():
        for child in children:
            parents[child].add(parent)
    good = {url for url, r in records.items() if r.get("kind") in {"SITES", "LIVE", "PARSERS"}}
    queue = list(good)
    while queue:
        for ref in parents[queue.pop()]:
            if ref not in good:
                good.add(ref)
                queue.append(ref)
    return good


class Inventory:
    def __init__(self, old: Path):
        self.sources = {}
        self.native = Pool()
        self.old = {r["id"]: r for r in read_lines(old / "ledger/sources.jsonl")}
        self.previous = old
        self.live = defaultdict(dict)
        self.retained = set()
        self.changes = []
        self.classifications = Counter()

    def ingest(self, records, edges, archive):
        good = good_paths(records, edges)
        self.productive = good
        for url, r in sorted(records.items()):
            rid = source_id(url)
            state = r.get("kind", r["status"])
            if state not in {"SITES", "LIVE", "PARSERS", "INDEX", "LINKS", "README"}:
                old = self.old.get(rid)
                if old and not old["retained"] and transient(state):
                    self.sources[rid] = dict(old, retained=True, checked=r["at"], state=state)
                    self.retained.add(rid)
                continue
            if state in {"LINKS", "README"} and url not in good:
                continue
            cfg = parse(r, archive.read(r))
            counts, items = classify(cfg)
            self.classifications.update(counts)
            self.native.add(items, rid)
            for ref, name in references(cfg).items():
                self.live[ref][rid] = name
            identity = digest(
                (cfg.normalized or cfg.sha) + (" " + cfg.base.rsplit("/", 1)[0] if cfg.relative else "")
            )[:24]
            self.sources[rid] = dict(
                id=rid,
                url=url,
                kind=state,
                sha=cfg.sha,
                identity=identity,
                project=project(url),
                name=caption(url, r["label"]),
                counts=counts,
                plugin=cfg.plugin,
                strict=cfg.strict,
                x3=cfg.compatible,
                live=len(cfg.live),
                parses=cfg.parsers,
                refs=len(cfg.children),
                observed=r["at"],
                checked=r["at"],
                state=state,
                retained=False,
            )
        if self.retained:
            for r in read_lines(self.previous / "ledger/native.jsonl"):
                for rid in self.retained.intersection(r["sources"]):
                    s = r["site"]
                    self.native.add({s["key"]: s}, rid)
        # Missing from the current graph means withdrawn. Never re-add a deliberately
        # removed upstream from history, or keep an expired redirect after a 4xx.
        for rid in sorted(self.old.keys() | self.sources.keys()):
            was = self.old.get(rid)
            now = self.sources.get(rid)
            if not was:
                change = "NEW"
            elif not now:
                change = "REMOVED"
            elif now["retained"]:
                change = "RETAINED_ONCE"
            elif was["retained"]:
                change = "RECOVERED"
            elif was["sha"] != now["sha"]:
                change = "CHANGED"
            else:
                continue
            self.changes.append((rid, change, (now or was)["kind"], now["checked"] if now else 0))
        return self

    def public_originals(self):
        by_bin = defaultdict(dict)

        def priority(s):
            return (not s["url"].startswith("https://"), not s["project"].startswith("github.com/"), s["url"])

        for row in sorted(self.sources.values(), key=priority):
            if not row["x3"] or row["retained"] or row["kind"] != "SITES":
                continue
            types = []
            if row["counts"].get("proxy"):
                types.append("proxy")
            if row["counts"].get("drive"):
                types.append("drive")
            for name in types or ["original"]:
                by_bin[name].setdefault(row["identity"], row)
        return {
            k: sorted(v.values(), key=lambda r: (r["plugin"], -r["counts"]["sites"], r["name"], r["id"]))
            for k, v in by_bin.items()
        }

    def rollups(self, root, edges, ready):
        grouped = defaultdict(list)
        indices = []
        for row in self.sources.values():
            if row["retained"]:
                continue
            if row["kind"] in {"SITES", "LIVE", "INDEX"}:
                grouped[row["project"]].append(row)
            if row["kind"] != "INDEX":
                continue
            children = [self.sources.get(source_id(u)) for u in dict.fromkeys(edges.get(row["url"], []))]
            leaves = [r for r in children if r and not r["retained"] and r["kind"] == "SITES"]
            nested = sum(bool(r and not r["retained"] and r["kind"] == "INDEX") for r in children)
            indices.append(
                (
                    row["id"],
                    row["name"],
                    len(children),
                    len(leaves),
                    nested,
                    sum(r["counts"]["sites"] for r in leaves),
                    sum(r["x3"] for r in leaves),
                    len({k for r in leaves for k in ready[r["id"]]}),
                    iso(row["checked"]),
                    row["url"],
                )
            )
        csvfile(
            root / "indexes.csv",
            [
                "多仓编号",
                "名称",
                "直连子文档数",
                "含站点的子文档",
                "下级多仓",
                "直接声明站点数",
                "符合 X3 结构的子文档",
                "贡献的目录可读接口数",
                "检查 UTC",
                "入口地址",
            ],
            sorted(indices, key=lambda r: (-r[3], r[0])),
        )

        def projects():
            for project, items in sorted(grouped.items()):
                kinds = Counter(x["kind"] for x in items)
                head = min(
                    items,
                    key=lambda x: (x["kind"] != "INDEX", -x["refs"], -x["counts"].get("sites", 0), x["url"]),
                )
                yield (
                    project,
                    len(items),
                    kinds["INDEX"],
                    kinds["SITES"],
                    kinds["LIVE"],
                    sum(x["counts"].get("sites", 0) for x in items),
                    len({k for x in items for k in ready[x["id"]]}),
                    head["url"],
                )

        csvfile(
            root / "projects.csv",
            [
                "项目或独立域名",
                "文档数",
                "多仓",
                "站点配置",
                "纯直播配置",
                "站点声明",
                "贡献的目录可读接口数",
                "样例入口",
            ],
            projects(),
        )

    def log(self, folder, records, edges, started_at, ready):
        root = folder / "ledger"
        self.rollups(root, edges, ready)
        captured = sorted(self.sources.values(), key=lambda r: r["id"])
        jsonlines(root / "sources.jsonl", captured)
        csvfile(
            root / "sources.csv",
            [
                "来源编号",
                "项目或域名",
                "名称",
                "配置类型",
                "本轮状态",
                "最后成功 UTC",
                "本次检查 UTC",
                "子仓",
                "站点声明",
                "可转换声明",
                "插件提示",
                "网盘提示",
                "代理提示",
                "直播组",
                "解析项",
                "X3 结构符合",
                "公开配置地址",
            ],
            (
                (
                    s["id"],
                    s["project"],
                    s["name"],
                    s["kind"],
                    s["state"],
                    iso(s["observed"]),
                    iso(s["checked"]),
                    s["refs"],
                    *[s["counts"].get(k, 0) for k in ("sites", "native", "plugin", "drive", "proxy")],
                    s["live"],
                    s["parses"],
                    int(s["x3"]),
                    s["url"],
                )
                for s in captured
            ),
        )
        csvfile(
            root / "attempts.csv",
            [
                "文档编号",
                "首个父仓编号",
                "层数",
                "检查 UTC",
                "拉取结果",
                "解析类型",
                "新鲜度",
                "本轮更早的检查 UTC 与状态",
            ],
            (
                (
                    source_id(url),
                    source_id(r["parent"]),
                    r["depth"],
                    iso(r["at"]),
                    r["status"],
                    r.get("kind", ""),
                    "保留上轮"
                    if source_id(url) in self.retained
                    else ("本轮" if r["status"] == "OK" else "未读到"),
                    previous_checks(r),
                )
                for url, r in sorted(records.items())
            ),
        )
        csvfile(
            root / "changes.csv",
            ["文档编号", "变化", "类型", "检查 UTC"],
            ((rid, change, kind, iso(at or started_at)) for rid, change, kind, at in self.changes),
        )
        for kind in ("drive", "proxy"):
            csvfile(
                root / (kind + ".csv"),
                ["来源编号", "名称", "命中标识数量", "声明总站数", "检查 UTC", "状态", "来源地址"],
                (
                    (
                        r["id"],
                        r["name"],
                        r["counts"][kind],
                        r["counts"]["sites"],
                        iso(r["checked"]),
                        r["state"],
                        r["url"],
                    )
                    for r in captured
                    if r["counts"].get(kind)
                ),
            )

        def links():
            # Even an unproductive text list can tell us why a document was
            # requested. Preserve its ID but never expose an unconfirmed URL.
            for url in sorted(edges):
                parent = source_id(url)
                for child in sorted(edges[url]):
                    doc = records.get(child)
                    result = doc.get("kind") or doc["status"] if doc else "NOT_SCHEDULED"
                    yield parent, source_id(child), result

        csvfile(root / "links.csv", ["父仓编号", "子文档编号", "子文档结果"], links())
        return dict(Counter(change for _, change, _, _ in self.changes))
