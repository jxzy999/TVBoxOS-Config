"""Sample reviewed public HLS text manifests only. No media, keys, redirects or plugin execution."""

import argparse
import json
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from discovery.drive import drive_class
from discovery.network import _address, _request
from discovery.public_urls import public_url

from . import catalog_probe, live_probe
from .release import candidates
from .stage import sha

# Only text playlists on reviewed HTTPS hosts, no IPs, query strings, private links or auth.
VOD_HOSTS = set(
    [
        "vip.dytt-cinema.com",
        "tyyszywvod2.com",
        "v.cdnlz21.com",
        "setup.ffzy-ting.com",
        "v15.rstu6.com",
        "vv.jisuzyv.com",
        "v13.rstu6.com",
        "b3.bdzybf22.com",
        "v.fengbao15.com",
        "hn.bfvvs.com",
        "v15.qqqrst.com",
        "v.gsuus.com",
        "play.xluuss.com",
    ]
)
LIVE_HOSTS = set(
    [
        "jwcdnqx.hebyun.com.cn",
        "jwliveqxzb.hebyun.com.cn",
        "english-livebkali.cgtn.com",
        "liveplay-srs.voc.com.cn",
        "ali-m-l.cztv.com",
        "m3u8.channel.dzsm.com",
        "masterpull.hljtv.com",
        "liveout.xntv.tv",
        "livedoc.cgtn.com",
        "livefr.cgtn.com",
        "livear.cgtn.com",
        "livees.cgtn.com",
        "liveru.cgtn.com",
        "english-livetx.cgtn.com",
        "liveplay-yuanling.rednet.cn",
        "jwplay.hebyun.com.cn",
        "stream.hrbtv.net",
        "hwapi.yunshicloud.com",
        "l.cztvcloud.com",
        "event.pull.hebtv.com",
        "lglivepull.sznews.com",
        "stream.thmz.com",
        "zb-live.ynurl.com",
        "live-play.cctvnews.cctv.com",
        "live.mastvnet.com",
        "rthktv32-live.akamaized.net",
        "www.sgmsw.cn",
        "livestream.oeeee.com",
        "hls.gstv.com.cn",
        "pili-live-hls-bynr.tianma3600.com",
        "pili-live-hls-kanqi.tianma3600.com",
        "pili-live-hls.wdit.com.cn",
    ]
)


def allowed(url, hosts):
    if not public_url(url):
        return False
    p = urlsplit(url)
    return (
        p.scheme == "https"
        and p.netloc in hosts
        and not p.query
        and re.fullmatch(r"/[A-Za-z0-9/_.-]+\.m3u8", p.path)
        and ".." not in p.path
    )


def samples(work, entry):
    sid, item = entry["id"], entry["item"]
    if drive_class(item):
        return
    if entry["section"] == "sites":
        body = (work / "metadata" / (sid + ".detail.body")).read_bytes()
        _, _, rows = catalog_probe.parse(body, item["type"])
        for _, _, _, groups in rows:
            for group in groups:
                if not isinstance(group, str):
                    continue
                for token in re.split(r"\$\$\$|#", group):
                    url = token.split("$", 1)[-1].strip()
                    if allowed(url, VOD_HOSTS):
                        yield url, item["name"]
                        return
    else:
        body = (work / "livecheck" / (sid + ".body")).read_bytes()
        _, _, channels = live_probe.playlist(body)
        seen = set()
        for (_, name), links in channels.items():
            if re.search(
                "音乐|演唱|少儿|戏曲|综艺|娱乐|电台|歌曲|电影|影视|FM|MV|radio|music", name, re.IGNORECASE
            ):
                continue
            if not re.search(
                "卫视|电视台|综合|公共|经济|生活|法治|文旅|新闻|教育|纪录|科技|体育|财经|CGTN|CCTV-?13|港台电视",
                name,
                re.IGNORECASE,
            ):
                continue
            for url in sorted(links):
                if allowed(url, LIVE_HOSTS) and url not in seen:
                    seen.add(url)
                    yield url, name
                    if len(seen) >= 180:
                        return
                    break


def inspect(body):
    lines = [x.strip() for x in body.decode("utf-8-sig").splitlines() if x.strip()]
    if not lines or lines[0] != "#EXTM3U":
        return "NOT_HLS"
    tags = set()
    pending = None
    for line in lines[1:]:
        if line.startswith("#EXT-X-STREAM-INF:"):
            pending = "MASTER"
        elif line.startswith("#EXTINF:"):
            pending = "MEDIA"
        elif not line.startswith("#") and pending:
            if not any(c in line for c in "<> "):
                tags.add(pending)
            pending = None
    return tags.pop() if len(tags) == 1 else "INVALID"


def probe(url):
    then = time.monotonic()
    row = {"sample": sha(url.encode()), "at": datetime.now(UTC).isoformat(timespec="seconds")}
    try:
        code, _, body = _request(_address(url)[1], 7, 256 * 1024)
        row["http"] = code
        row["status"] = inspect(body) if code == 200 else f"HTTP_{code}"
    except (OSError, ValueError, UnicodeError) as exc:
        row["status"] = type(exc).__name__
    row["ms"] = round((time.monotonic() - then) * 1000)
    return row


def targets(work):
    index = defaultdict(list)
    summary = json.loads((work / "unix-probe/summary.json").read_bytes())
    eligible = {r["id"] for r in summary["results"] if r["direct"] and r["success"] >= 2}
    for entry in candidates(work, require_android=False):
        if entry["id"] in eligible:
            for url, label in samples(work, entry):
                index[url].append((entry["id"], label))
    return index


def run(work):
    index = targets(work)
    groups = defaultdict(list)
    for url in index:
        groups[urlsplit(url).hostname].append(url)

    output = work / "unix-probe/hls.json"
    if output.exists():
        raise FileExistsError(output)
    lock = Lock()
    finished = 0

    def check(urls):
        nonlocal finished
        records = []
        for number, url in enumerate(urls):
            if number:
                time.sleep(1)
            first = probe(url)
            if first["status"] in {"MASTER", "MEDIA"}:
                time.sleep(1)
                second = probe(url)
                first.update(recheck=second["status"], recheckMs=second["ms"], recheckedAt=second["at"])
            record = dict(first, ids=[k for k, label in index[url]])
            records.append(record)
            with lock:
                print(json.dumps(record), file=log, flush=True)
                finished += 1
                print(f"HLS {finished}/{len(index)}", record["status"], flush=True)
        return records

    with (work / "unix-probe/hls-events.jsonl").open("x") as log, ThreadPoolExecutor(max_workers=6) as pool:
        events = [r for batch in pool.map(check, groups.values()) for r in batch]
    with output.open("x") as dest:
        json.dump(events, dest, indent=2)
    print(len(events), "samples,", sum(r["status"] in {"MASTER", "MEDIA"} for r in events), "HLS manifests")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("--online", action="store_true", required=True)
    run(cli.parse_args().work)
