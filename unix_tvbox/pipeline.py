"""Incremental upstream + own CMS conversion, Linux verification, X3 gate and feed update."""

import argparse
import fcntl
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from audit_tools import collect
from audit_tools.catalog_probe import APPROVED
from audit_tools.stage import sha
from discovery.static_feed import encode

from . import (
    android_replay,
    engine,
    history,
    patrol,
    promote,
    sources,
    universal,
    x3_wire,
)
from .http import Client, Fixtures, timestamp
from .prefetch import origin
from .sandbox import reap_children
from .universal import compile_site, fingerprint

BASE = Path(__file__).with_name("results") / "2026-12-26"
SCENARIO = "native-json-browse-hls-v1"


def gate(rule, proof, wire, android):
    if (
        not proof
        or proof.get("error")
        or proof.get("excluded")
        or proof.get("kind") != "sites"
        or proof.get("adapter") not in {"CMS", "CMS插件适配"}
        or not promote.direct_playback(proof)
    ):
        return "缺少无代理实播证据"
    if rule["family"] != "cms.json":
        return "待补该接口的安卓场景"
    site = compile_site(rule, search_ok=proof["stages"]["search"].get("matched", 0) > 0)
    if site["searchable"]:
        return "待补安卓搜索场景"
    if (
        not wire
        or wire.get("status") != "OK"
        or wire.get("apiHash") != sha(site["api"].encode())
        or not wire["batch"].get("matched")
        or wire["batch"]["matched"] != wire["batch"]["expected"]
        or wire["detail"]["status"] not in ("OK", "PREVIOUSLY_CHECKED")
    ):
        return "待核安卓请求参数"
    if (
        not android
        or android.get("status") != "PASS"
        or android.get("siteHash") != fingerprint(site)
        or android.get("ruleHash") != fingerprint(rule)
        or android.get("app") != "1.1.5"
        or android.get("api") != 23
        or android.get("scenario") != SCENARIO
        or android.get("errors") != []
        or not android.get("positionMs")
        or android.get("rendered", 0) < 2
        or android.get("mediaHash")
        not in {x["mediaHash"] for x in proof["samples"] if x["play"]["status"] == "OK"}
        or not {"config", "home", "batch", "detail", "playlist", "segment"} <= set(android.get("stages", []))
    ):
        return "待安卓模拟器验收"
    if any(row.get("hash") != proof["hash"] for row in (wire, android)):
        return "证据与站点不匹配"
    if urlsplit(site["api"]).scheme != "https" and sha(site["api"].encode()) not in APPROVED.values():
        return "新站须使用公开 HTTPS 接口"
    return ""


def event(s, at, mode, result, stage, batch):
    return dict(id=s.id, hash=s.digest, at=at, mode=mode, result=result, stage=stage, batch=batch)


def reference():
    rows = {
        r["hash"]: r
        for r in map(json.loads, (BASE / "evidence.jsonl").read_text().splitlines())
        if r["kind"] == "sites"
    }
    for filename in ("x3-wire.json", "android-gate.json"):
        key = "wire" if filename.startswith("x3") else "android"
        for extra in json.loads((BASE / filename).read_bytes()):
            row = rows[extra["hash"]]
            if extra["id"] != row["id"]:
                raise ValueError("Evidence ID mismatch")
            row[key] = extra
    for session in json.loads((BASE / "android-replay.json").read_bytes())["sessions"]:
        if session["status"] != "FIRST_FRAME_AND_PROGRESS":
            for row in rows.values():
                if row["id"] == session["source"] and "android" not in row:
                    row["failedAndroidAt"] = session["lastObservation"]
    return rows


def inputs(a, client):
    entries = []
    lines = []
    if a.own:
        entries.extend(universal.own(a.own))
    root = a.snapshot
    if a.reviewed:
        root = a.out / "current"
        collect.collect(SimpleNamespace(out=root, offline=None, dependencies=False, online=True))
    if root:
        items, lines = sources.load(root / "upstream/duo.json", client, root)
        entries.extend(items)
    for n, name in enumerate(a.input, 1):
        items, results = sources.load(
            name if name.startswith(("http://", "https://")) else Path(name), client
        )
        for item in items:
            if n > 1 or root:
                item.id = f"U{n:02d}-" + item.id
        entries.extend(items)
        lines.extend(results)
    if len(entries) > 20000 or not entries:
        raise ValueError("No input or more than 20,000 records")
    return [s for s in entries if s.kind == "sites"], lines, Counter(s.kind for s in entries)


def _path(state, key):
    return state / (key + ".json")


def _write(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_bytes(encode(value))
    os.replace(temp, path)


def linux(rule, s, client, a):
    site = compile_site(rule, search_ok=True)
    obj = sources.Source(s.id, "sites", site, s.digest)
    empty = SimpleNamespace(tags={}, native={}, rules={}, proxy_declarations=set())
    from .player import VIDEO_HOSTS

    hosts = VIDEO_HOSTS | set(a.media_host)
    if a.fixtures:
        hosts = hosts | {"demo.tvbox.invalid"}
    return engine.verify(obj, client, empty, a, hosts, None)[0]


def _group(s, rule):
    # Only consumed inputs and finite operations determine the test. A changed template
    # invalidates the proof. No upstream executable participates in these native rules.
    return fingerprint(
        [s.digest, (s.dep or {}).get("digest", "") if s.item.get("type") == 3 else "", rule, SCENARIO]
    )


def process(a, client, state):
    sites, lines, kinds = inputs(a, client)
    if not sites:
        raise ValueError("No VOD sites in input")
    if a.entry:
        _, prior = history._read(a.ledger / history.TABLE)
        by_id = {r["id"]: r for r in prior}
        by_site = {s.id: s for s in sites}
        if len(by_id) != len(prior) or len(by_site) != len(sites):
            raise ValueError("重复条目编号")
        for sid in a.entry:
            old, item = by_id.get(sid), by_site.get(sid)
            if not old or not item or old["hash"] != item.digest:
                raise ValueError("定向复验的条目编号或指纹已变化")
            if old["decision"] not in {"待适配", "暂缓"}:
                raise ValueError("定向复验只接受尚未验收的条目")
        wanted = set(a.entry)
        sites = [s for s in sites if s.id in wanted]
    refs = {} if a.fixtures else reference()
    batch = timestamp()
    events = []
    previously_failed = patrol.failures(a.state) if not a.fixtures else set()
    plans = {}
    members = {}
    decisions = []

    def record(s, rule, status, reason, at="", passed=""):
        decisions.append(
            dict(
                id=s.id,
                hash=s.digest,
                ruleHash=fingerprint(rule) if rule else "",
                decision=status,
                reason=reason,
                checkedAt=at,
                successAt=passed,
            )
        )

    for s in sites:
        rule, reason = universal.convert(s.item)
        ref = refs.get(s.digest, {})
        if not rule:
            route = ref.get("route", "")
            mode, _, _ = history._outcome(ref, "离线重放")
            observed = ref.get("at", "") if mode != "单纯归类" else ""
            if reason == "网盘单列":
                record(s, None, "网盘单列", ref.get("excluded", reason))
            else:
                record(
                    s,
                    None,
                    "待适配",
                    f"{ref.get('adapter', '未知接口')} / {route or reason} / {reason}" if ref else reason,
                    observed,
                )
            continue
        key = _group(s, rule)
        plans.setdefault(key, (s, rule))
        members.setdefault(key, []).append(s)
    # Round trip both documents. The verifier consumes only the serialized rules.
    rules_path = a.out / "rules.json"
    _write(rules_path, dict(version=1, rules=[r for s, r in plans.values()]))
    for key, read in zip(plans, json.loads(rules_path.read_bytes())["rules"], strict=True):
        s, rule = plans[key]
        if universal.validate(read) != rule:
            raise ValueError("Rule round trip failed")
        plans[key] = (s, read)
    evidence = {}
    counts = Counter()
    fresh = set()
    # A successful sample is terminal for the Linux stage. A missing Android check
    # never causes a new Linux decode. Rebuild mode consumes even failed evidence.
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        tasks = {}
        for key, (s, rule) in plans.items():
            path = _path(state, key)
            doc = json.loads(path.read_bytes()) if path.is_file() else {}
            if doc and (doc.get("key") != key or doc["proof"]["hash"] != s.digest):
                raise ValueError("State fingerprint mismatch")
            row = doc.get("proof") or refs.get(s.digest)
            if row and not row.get("android") and refs.get(s.digest, {}).get("failedAndroidAt"):
                row["failedAndroidAt"] = refs[s.digest]["failedAndroidAt"]
            if patrol.site_uid(compile_site(rule)) in previously_failed:
                row = None  # A later patrol result invalidates older success, including bundled records.
            if row and (a.reuse_only or promote.direct_playback(row)):
                counts["linuxReused"] += 1
                evidence[key] = row
            elif not a.reuse_only:
                tasks[pool.submit(linux, rule, s, client, a)] = key
            else:
                evidence[key] = {}
        for task in as_completed(tasks):
            key = tasks[task]
            s, rule = plans[key]
            row = task.result()
            evidence[key] = row
            fresh.add(key)
            counts["linuxTested"] += 1
            _write(_path(state, key), dict(key=key, proof=row, cache=str(client.cache.resolve())))
            for source in members[key]:
                events.append(
                    event(
                        source,
                        row["at"],
                        "离线演示" if a.fixtures else "Linux 联网",
                        row["route"],
                        "通用配置",
                        batch,
                    )
                )
    ready = {}
    accepted = {}
    publish_rules = []
    queue = []
    for key, (s, rule) in plans.items():
        row = evidence[key]
        if row and (row.get("hash") != s.digest or row.get("kind") != "sites"):
            raise ValueError("Unexpected evidence source")
        wire = row.get("wire")
        android = row.get("android")
        site = compile_site(rule, search_ok=row.get("stages", {}).get("search", {}).get("matched", 0) > 0)
        if row and promote.direct_playback(row):
            counts["decoded"] += 1
        reason = gate(rule, row, wire, android)
        previous = _path(state, key)
        caches = [client if a.fixtures else Client(client.cache)]
        if key not in fresh and previous.exists():
            old_cache = json.loads(previous.read_bytes()).get("cache")
            if old_cache and Path(old_cache).is_dir() and not a.fixtures:
                caches.insert(0, Client(Path(old_cache)))
        if reason == "待核安卓请求参数" and a.online:
            # Reuse this batch's single-ID evidence when OkGo sends the same query.
            wire = x3_wire.check(
                site, client.scoped([origin(site["api"])]), skip_detail=not urlsplit(site["api"]).query
            )
            wire.update(id=s.id, hash=s.digest, apiHash=sha(site["api"].encode()), at=timestamp())
            row["wire"] = wire
            events.append(event(s, wire["at"], "Linux 联网", wire["status"], "安卓请求", batch))
            reason = gate(rule, row, wire, android)
        if reason == "待安卓模拟器验收" and a.emulator:
            from . import emulator

            try:
                bundle = android_replay.Bundle(rule, row, caches)
                logs = emulator.run(bundle, a.emulator)
                android = android_replay.summarize(rule, row, bundle.events, logs)
            except (ValueError, KeyError, StopIteration, TimeoutError, OSError, IndexError) as exc:
                android = dict(at=timestamp(), status="FAILED_" + type(exc).__name__, id=s.id, hash=s.digest)
            row["android"] = android
            events.append(event(s, android["at"], "Android 模拟器", android["status"], SCENARIO, batch))
            reason = gate(rule, row, wire, android)
        if row and (not a.reuse_only or promote.direct_playback(row)):
            _write(previous, dict(key=key, proof=row, cache=str(caches[0].cache.resolve())))
        if a.fixtures:
            reason = "演示数据不可发布"
        if patrol.site_uid(site) in previously_failed and key not in fresh:
            reason = "巡检异常，待修复后重新验证"
        at = (android or wire or row).get("at", "")
        if not android and row.get("failedAndroidAt"):
            at = row["failedAndroidAt"]
            reason = "Android 未到详情，暂停发布"
        if reason == "缺少无代理实播证据":
            statuses = row.get("stages", {})
            failure = next(
                (
                    f"{name} {statuses[name]['status']}"
                    for name in ("home", "detail", "resolve", "manifest", "play")
                    if name in statuses and statuses[name].get("status") not in ("OK", "DIRECT")
                ),
                "",
            )
            if failure:
                reason += " / " + failure
        if reason:
            queue.append(dict(id=s.id, ruleHash=fingerprint(rule), reason=reason))
        elif site["api"] not in ready:
            ready[site["api"]] = site
            publish_rules.append(rule)
        for source in members[key]:
            if not reason and ready[site["api"]] == site:
                accepted[(source.id, source.digest)] = site["key"]
            record(
                source,
                rule,
                "暂缓" if reason else "验收通过",
                reason or "安卓首帧和进度已验证",
                at,
                at if not reason else "",
            )
    decisions.sort(key=lambda x: x["id"])
    if len(decisions) != len(sites):
        raise ValueError("Missing decisions")
    # Validate the actual emitted native entries, including field stripping and search switches.
    payload = dict(version=1, rules=publish_rules)
    _write(a.out / "verified.json", payload)
    compiled = [compile_site(i) for i in json.loads((a.out / "verified.json").read_bytes())["rules"]]
    if promote._validated_sites(compiled) != list(ready.values()):
        raise ValueError("Final config validation failed")
    _write(a.out / "candidate.json", {"sites": compiled})
    _write(a.out / "pending.json", queue)
    _write(a.out / "observations.json", list(evidence.values()))
    history.update(a.ledger or state, events, decisions, partial=bool(a.entry))
    history.update(a.out, events, decisions)
    summary = dict(
        at=batch,
        inputs=kinds,
        lines=len(lines),
        lineFailures=sum(i["state"] != "json" for i in lines),
        decisions=Counter(d["decision"] for d in decisions),
        rules=len(plans),
        tests=counts,
        targeted=len(a.entry),
        freshLinuxAttempts=sorted({e["id"] for e in events if e["mode"] == "Linux 联网" and e["stage"] == "通用配置"}),
        freshAndroidAttempts=sorted({e["id"] for e in events if e["mode"] == "Android 模拟器"}),
        freshAndroidPass=sorted({e["id"] for e in events if e["mode"] == "Android 模拟器" and e["result"] == "PASS"}),
        ready=len(compiled),
        published=False,
    )
    _write(a.out / "conversion.json", summary)
    if a.push and (compiled or a.retire_confirmed):
        if patrol.failures(a.state) != previously_failed:
            raise ValueError("Patrol status changed during verification. Rebuild from saved results.")
        result = promote.promote_sites(
            compiled, push=True, retire_state=a.state if a.retire_confirmed else None
        )
        summary.update(published=result["changed"], publication=result)
        if a.ledger:
            history.record_publication(a.ledger, accepted, result)
        _write(a.out / "conversion.json", summary)
    return summary


def cli(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--ledger", type=Path)
    p.add_argument("--input", action="append", default=[], help="TVBox file or URL (repeatable)")
    p.add_argument("--own", type=Path, help="v1 JSON with rules for our own sites")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--snapshot", type=Path)
    source.add_argument("--reviewed", action="store_true", help="Fetch the reviewed upstream index")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--online", action="store_true")
    mode.add_argument("--reuse-only", action="store_true", help="Build from completed observations only")
    mode.add_argument("--fixtures", type=Path)
    p.add_argument("--emulator", help="Dedicated offline Android 6 emulator serial")
    p.add_argument("--entry", action="append", default=[], help="Exact unresolved snapshot ID, up to 10, preview only")
    p.add_argument("--push", action="store_true")
    p.add_argument(
        "--retire-confirmed",
        action="store_true",
        help="Opt into guarded removal using production patrol records",
    )
    p.add_argument("--workers", type=int, default=8, choices=range(1, 17))
    p.add_argument("--media-host", action="append", default=[])
    a = p.parse_args(argv)
    if a.entry and (not a.snapshot or not a.ledger or a.push or a.fixtures
                    or len(a.entry) > 10 or len(set(a.entry)) != len(a.entry)):
        p.error("A targeted batch requires --snapshot and --ledger, 1..10 unique IDs, no publication")
    if a.retire_confirmed and (not a.push or not a.online):
        p.error("Guarded removal needs --online --push")
    if a.fixtures and (a.push or a.ledger) or not a.online and (a.reviewed or a.emulator):
        p.error("Fixture runs are isolated. Fetching and emulator tests require online mode.")
    if a.out.exists() or a.state.resolve().is_relative_to(a.out.resolve()):
        p.error("Use a new output directory and a persistent state directory outside it")
    a.keyword = "自然"
    a.decode = True
    a.samples = 2
    a.seconds = 5
    a.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    state = a.state / ("fixture-" + fingerprint(str(a.fixtures.resolve())) if a.fixtures else "production")
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        client = Fixtures(a.fixtures) if a.fixtures else Client(a.out / "http", online=a.online)
        with reap_children():
            result = process(a, client, state)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
