"""Per-site pipeline. Keep live evidence, guest activity and actual decoded frames separate."""

import ast
import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from urllib.parse import urlsplit

from audit_tools import live_probe, origin_probe, public_listing
from audit_tools.shortlist import keys
from audit_tools.stage import sha
from discovery.drive import drive_class

from . import channels, js, parsers, plans, player, proxy
from .http import Failure, timestamp
from .prefetch import Resources, on_site


def label(name):
    if not isinstance(name, str):
        return ""
    name = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", name)[:120].strip()
    if re.search(r"(?i)://|www\.|token|password|cookie|authorization|手机号|\d{11}", name):
        return "已隐藏"
    return name


def fallback(s, r, client, stages, info):
    if origin_probe.CONTENT_LABEL.search(str(s.item.get("name", ""))):
        return
    checks = []
    for url in r.origins.get(s.id, [])[:12]:
        try:
            data = client.get(url, web=True)
            status = "RESPONSE" if data else "EMPTY"
            if data and s.id in public_listing.REVIEWED_IDS:
                code, count = public_listing.listing(url, data)
                if count and code == "LISTING":
                    stages["home"] = {"status": "OK", "count": count}
        except Failure as exc:
            status = exc.status
        checks.append(status)
    if checks:
        info["origins"] = checks


def py_compat(s, r):
    dep = s.dep.get("digest", "") if s.dep else ""
    if r.cache and re.fullmatch("[a-f0-9]{64}", dep):
        p = r.cache / "deps" / dep
        if p.stat().st_size <= 2 * 1024 * 1024:
            data = p.read_bytes()
            if sha(data) != dep:
                raise ValueError("Changed Python input")
            try:
                methods = {x.name for x in ast.walk(ast.parse(data)) if isinstance(x, ast.FunctionDef)}
                return {
                    "status": "AST_ONLY",
                    "count": len(
                        methods
                        & {
                            "init",
                            "homeContent",
                            "categoryContent",
                            "searchContent",
                            "detailContent",
                            "playerContent",
                        }
                    ),
                }
            except (ValueError, SyntaxError, RecursionError):
                return {"status": "AST_ERROR"}
    return {"status": "NO_SCRIPT"}


class Streams:
    """Share a single future per approved live URL across all playlists."""

    def __init__(self, pool, client, args, hosts):
        self.pool = pool
        self.client = client
        self.args = args
        self.hosts = hosts
        self.futures = {}
        self.lock = Lock()

    def check(self, urls, records):
        selected = [r for r in records if r["sample"]]
        with self.lock:
            # Interleave origins. Do not fill the entire pool with one slow host.
            counts = Counter()

            def queue_key(url):
                host = urlsplit(url).hostname
                counts[host] += 1
                return counts[host]

            for url in sorted(urls, key=queue_key):
                if url not in self.futures:
                    self.futures[url] = self.pool.submit(
                        player.sample, [url], self.client, self.args.seconds, self.hosts, self.args.decode, 1
                    )
            tasks = [self.futures[url] for url in urls]
        samples = []
        best = None

        def rank(result):
            return (result["play"]["status"] == "OK", result["manifest"]["status"] == "OK")

        for rec, task in zip(selected, tasks, strict=True):
            values, observations = task.result()
            if best is None or rank(values) > rank(best):
                best = values
            rec["manifest"] = values["manifest"]["status"]
            rec["play"] = values["play"]["status"]
            if rec["play"] == "OK" and rec["route"] != "混用":
                rec["route"] = "样本直连出帧"
            rec["frames"] = values["play"].get("frames", 0)
            for obs in observations:
                rec["mediaHash"] = obs["mediaHash"]
                samples.append(dict(obs, channelId=rec["id"]))
        return best, samples


def verify(s, client, resources, args, hosts, streams):
    t = time.monotonic()
    stages = {}
    records = []
    row = dict(
        id=s.id, kind=s.kind, hash=s.digest, name=label(s.item.get("name", "")), stages=stages, at=timestamp()
    )
    if s.kind == "sites":
        row["interfaceHash"], row["ruleHash"], row["providerHash"] = keys(s.item, s.dep or {})[1:]
        if s.id in resources.tags:
            row["sourceTags"] = resources.tags[s.id]
    skip = drive_class(s.item)
    if skip:
        row.update(adapter="网盘单列", excluded=skip)
        row["proxy"] = proxy.inspect(s.item, row=row)
        row["route"] = plans.route(row)
        return row, records
    urls = []
    try:
        if s.kind == "sites":
            dep = (s.dep or {}).get("state", "")
            if dep.startswith("HTTP_") or dep in {"FETCH_ERROR", "INTEGRITY_BLOCKED"}:
                row["adapter"] = "依赖缺失"
                stages["home"] = {"status": dep}
            elif str(s.item.get("api", "")).endswith(".py"):
                row["adapter"] = "Python静态检查"
                stages["home"] = py_compat(s, resources)
            else:
                k, values, urls = on_site(s, resources, client, args.keyword)
                row["adapter"] = k
                stages.update(values)
                if k == "插件":
                    fallback(s, resources, client, stages, row)
            if s.id in resources.native:
                result = resources.native[s.id]
                guest = result["jvm"]
                row["jvm"] = guest
                row["jvmMs"] = result["ms"]
                row["packageHash"] = result["dep"]
                if row["adapter"] == "插件":
                    row["adapter"] = "JVM隔离"
                    for stage in ("home", "category", "search", "detail", "resolve", "recent"):
                        if stage in guest and stage not in stages:
                            stages[stage] = dict(guest[stage], offline=True)
                    if "home" not in stages:
                        stages["home"] = {"status": guest.get("error", "NO_RETURN"), "offline": True}
                    if str(s.item.get("searchable", 1)) == "0":
                        stages["search"] = {"status": "DISABLED"}
            if "home" not in stages:
                stages["home"] = {"status": "PLUGIN_REQUIRED"}
        elif s.kind == "lives":
            row["adapter"] = "直播列表"

            def retrieve(url, limit):
                if args.snapshot and sha(url.encode()) != live_probe.APPROVED.get(s.id):
                    raise Failure("NOT_REVIEWED")
                return client.get(url, limit=limit)

            values, urls, records = channels.probe(s.id, s.item, s.base, retrieve, limit=args.live_limit)
            stages.update(values)
        else:
            row["adapter"] = "解析器"
            values, _ = parsers.probe(
                s.id,
                s.item,
                lambda url: client.parser_request(s.item, args.parser_sample, url),
                args.parser_sample,
            )
            stages.update(values)
        if urls and stages.get("resolve", {}).get("status") == "OK":
            if s.kind == "lives":
                values, samples = streams.check(urls, records)
            else:
                permitted = args.decode and row["adapter"] in {"CMS", "CMS插件适配"}
                values, samples = player.sample(urls, client, args.seconds, hosts, permitted, args.samples)
            stages.update(values)
            row["samples"] = samples
    except Failure as exc:
        row["error"] = exc.status
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        OSError,
        RecursionError,
        OverflowError,
    ) as exc:
        row["error"] = "ADAPTER_" + type(exc).__name__
    row.setdefault("adapter", "无效条目")
    row["proxy"] = proxy.inspect(
        s.item, urls, row=row, rule=resources.rules.get(s.id), declared=s.id in resources.proxy_declarations
    )
    row["route"] = plans.route(row)
    if row["route"] == "样本直连出帧":
        row["proxy"]["reason"] = "本次样本从媒体地址取回视频并解码，未经过应用代理"
    if row["adapter"] == "JS规则":
        row["menuSource"] = "PINNED_TRANSLATION" if resources.js == js.PINNED else "AST_REPLAY"
    if row["adapter"] in plans.SPIDERS:
        row["pythonPlugin"] = plans.SPIDERS[row["adapter"]]
    row["ms"] = int((time.monotonic() - t) * 1000)
    return row, records


def run(sources, args, client):
    resources = Resources(sources, args)
    resources.proxy_declarations = proxy.declarations(args.plugins) if args.plugins else set()
    expected = (
        {r["id"]: r["plugin"] for r in json.loads(args.python_plan.read_bytes())} if args.python_plan else {}
    )
    hosts = player.VIDEO_HOSTS | set(args.media_host)
    if args.fixtures:
        hosts = hosts | {"demo.tvbox.invalid"}
    out = {}
    with (
        (args.out / "progress.jsonl").open("x") as journal,
        ThreadPoolExecutor(max_workers=min(args.workers, 6)) as live_pool,
        ThreadPoolExecutor(max_workers=args.workers) as pool,
    ):
        streams = Streams(live_pool, client, args, hosts)
        tasks = {pool.submit(verify, s, client, resources, args, hosts, streams): s.id for s in sources}
        for task in as_completed(tasks):
            key = tasks[task]
            row, channels = task.result()
            if expected and expected[key] != row.get("pythonPlugin"):
                row["error"] = "PYTHON_ADAPTER_CHANGED"
            out[key] = (row, channels)
            journal.write(json.dumps(row, ensure_ascii=False) + "\n")
            journal.flush()
            if len(out) % 100 == 0:
                print(f"{len(out)}/{len(sources)}", flush=True)
    return [out[s.id][0] for s in sources], [c for s in sources for c in out[s.id][1]]
