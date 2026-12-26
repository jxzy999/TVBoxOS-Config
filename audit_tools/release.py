"""Build one local TVBox import. Network publication requires separate playback approvals."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin

from discovery.drive import drive_class
from discovery.git_publish import publish
from discovery.job import ROOT, _check_remote
from discovery.public_urls import public_entry, public_url
from discovery.static_feed import check_change, encode, render
from discovery.upstream import _document

from . import catalog_probe, live_probe
from .playback import check_log
from .stage import inventory, sha


def read(path):
    return json.loads(path.read_bytes())


def usable_video(v):
    return (
        v["status"] == "visible_progress"
        and v["eos"]
        and v["framesSubmitted"] > 1
        and v["lastPtsUs"] > v["firstPtsUs"]
        and len({s["frameIndex"] for s in v["screenshots"]}) >= 2
    )


def library(options, evidence):
    passed = {r["urlSha256"]: r for r in evidence if usable_video(r)}
    videos = []
    for url in dict.fromkeys(options["seeds"]):
        key = sha(url.encode())
        if key not in passed or not public_url(url):
            continue
        label = options["seed_labels"][url]
        videos.append(
            dict(
                id=key[:24],
                title=label["title"],
                category=label["category"],
                url=url,
                source=url,
                description="",
                cover="",
            )
        )
    if not videos:
        raise ValueError("缺少自采片库的出画与进度证据")
    for v in passed.values():
        for screen in v["screenshots"]:
            shot = ROOT / "audit_tools/video/evidence" / screen["file"]
            if sha(shot.read_bytes()) != screen["sha256"]:
                raise ValueError("自采出画证据不一致")
    return videos


def verified_body(w, meta, stem, directory):
    path = w / directory / (stem + ".body")
    if meta["http"] != 200 or not path.exists() or sha(path.read_bytes()) != meta["sha256"]:
        raise ValueError("响应证据缺失或内容变化 " + stem)
    return meta["sha256"]


def candidates(w, *, require_android=True):
    configs = (
        {
            r["id"]: r
            for r in map(json.loads, (w / "events.jsonl").read_text().splitlines())
            if r["phase"] == "config"
        }
        if require_android
        else {}
    )
    lines = _document((w / "upstream/duo.json").read_bytes())["urls"]
    live = {r["id"]: r for r in read(w / "livecheck/results.json")}
    for sid, section, x, key, pkg in inventory(w):
        if pkg or drive_class(x):
            continue
        a = configs.get(sid, {})
        if require_android and a.get("hash") != key:
            raise ValueError("配置或依赖已变化 " + sid)
        if require_android and (a.get("config") != "OK" or a.get("error")):
            continue
        if section == "sites" and x.get("type") in (0, 1):
            api = x["api"]
            if sha(api.encode()) != catalog_probe.APPROVED.get(sid) or (
                require_android and (not a.get("homeRows") or not a.get("detailRows"))
            ):
                continue
            m = read(w / "metadata" / (sid + ".json"))
            d = read(w / "metadata" / (sid + ".detail.json"))
            if not (
                m["id"] == d["id"] == sid
                and m["status"] == "METADATA_SCHEMA_MATCH"
                and d["status"] == "DETAIL_SCHEMA_MATCH"
                and d["candidateUrls"] > 0
                and d["usableRows"] == 1
            ):
                continue
            body = verified_body(w, m, sid, "metadata") + verified_body(w, d, sid + ".detail", "metadata")
            item = dict(
                key="x3_" + sid,
                type=x["type"],
                name=x["name"],
                api=api,
                searchable=0,
                quickSearch=0,
                filterable=0,
            )
            at = min(m["checkedAt"], d["checkedAt"])
        elif section == "lives" and x.get("type", 0) == 0 and live[sid]["status"] == "PLAYLIST":
            url = urljoin(lines[int(sid[1:3]) - 1]["url"], x["url"])
            if sha(url.encode()) != live_probe.APPROVED.get(sid) or live[sid]["publicUrls"] < 1:
                continue
            body = verified_body(w, live[sid], sid, "livecheck")
            item = dict(name=x["name"], type=0, url=url)
            at = live[sid]["checkedAt"]
        else:
            continue
        if public_entry(item):
            yield dict(
                id=sid, section=section, item=item, hash=key, checkedAt=at, response=sha(body.encode())
            )


def approved(row, proof, now, work):
    if not proof or proof.get("hash") != row["hash"] or proof.get("response") != row["response"]:
        return False
    if proof.get("rightsReviewed") is not True or proof.get("privacyReviewed") is not True:
        return False
    when = datetime.fromisoformat(row["checkedAt"])
    if not 0 <= (now - when).total_seconds() <= 7 * 86400:
        return False
    live = row["section"] == "lives"
    if live:
        replay = read(ROOT / "audit_tools/replay/evidence/results.json")["results"]
        if not any(
            e["id"] == row["id"] and e["status"] == "PARSED" and sha(e["sha256"].encode()) == row["response"]
            for e in replay
        ):
            return False
    log = work / "playback" / (row["id"] + ".jsonl")
    return log.is_file() and check_log(log.read_bytes(), proof, live, when, now)


def build(w, approvals=None):
    options = read(ROOT / "config.publish.reviewed.json")
    evidence = read(ROOT / "audit_tools/video/evidence/results.json")
    videos = library(options, evidence)
    used, decisions = {}, {}
    config = dict(sites=[], lives=[], parses=[])
    now = datetime.now(UTC)
    for c in candidates(w):
        sid = c["id"]
        if approvals is not None:
            if sid not in approvals:
                continue
            if not approved(c, approvals[sid], now, w):
                raise ValueError("实播记录、审核或有效期未通过 " + sid)
        signature = (c["section"], c["response"])
        first = used.setdefault(signature, sid)
        decisions[sid] = {k: c[k] for k in ["hash", "response", "checkedAt"]}
        decisions[sid]["representative"] = first
        if first == sid:
            config[c["section"]].append(c["item"])
    if approvals is not None and decisions.keys() != approvals.keys():
        raise ValueError("审核清单中存在本轮未通过的条目")
    if not decisions:
        raise ValueError("无符合条件的上游资源，保留现有版本")
    root = options["upstreams"][0]
    records = [dict(name="X3", entry=root, root=root, url=root, config=config)]
    files, counts = render(options["repository"], videos, records)
    if counts["videos"] != len(videos) or counts["lines"] != 1:
        raise ValueError("不符合静态发布条件")
    return files, decisions, counts


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("--approvals", type=Path)
    cli.add_argument("--push", action="store_true")
    args = cli.parse_args()
    if args.push and not args.approvals:
        cli.error("目录预览不能推送，需提供逐条实播复核记录")
    review = read(args.approvals) if args.approvals else None
    if args.approvals and not isinstance(review, dict):
        cli.error("审核文件须为按条目编号索引的对象")
    files, decisions, counts = build(args.work, review)
    output = args.work / ("release" if review is not None else "merged")
    output.mkdir(mode=0o700, exist_ok=True)
    for name, data in files.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (output / "selection.json").write_bytes(encode(decisions))
    print(output, counts)
    if args.push:
        _check_remote(read(ROOT / "config.publish.reviewed.json")["repository"])
        print(publish(files, ROOT, validate_previous=lambda old: check_change(old, files["config.json"])))


if __name__ == "__main__":
    main()
