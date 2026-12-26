"""Build public CSV summaries from private configuration and playlist snapshots offline.

python3 -m audit_tools.inventory_settings --work /private/fresh --out audit

One row per top-level scalar, object, or array element in settings.csv. Channels
are grouped within each playlist by group/name. Identical child lists stay separate.
Channel fingerprints cover a sorted set of unique URL strings, never the raw URLs.
Rows are reconstructed offline from the exact inputs to the Android emulator replay.
Validate counts against replay/evidence/results.json for each playlist before export.
"""

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from pathlib import Path

from discovery.public_urls import public_label
from discovery.upstream import _document

SETTINGS = ("线路", "字段", "序号", "名称", "类型", "内容SHA256")
CHANNELS = ("直播条目ID", "序号", "分组", "频道名", "地址数", "地址集合SHA256", "播放核验", "记录来源")
# Limit settings labels to known display fields. Never emit raw option values.
FIELDS = {
    "spider",
    "wallpaper",
    "logo",
    "rules",
    "doh",
    "ads",
    "flags",
    "ijk",
    "danmaku",
    "hosts",
    "proxy",
    "headers",
    "warningText",
    "adblock",
    "菜妮丝",
    "友情提醒",
}
RISK = re.compile(
    r"[/\\]{2}|://|www\.|https?:|rt(?:p|sp|mp):|\w\.[a-z]{2,}\b|\d+\.\d+\.\d+\.\d+"
    r"|[@=<>]|%[0-9a-f]{2}|[a-z0-9_-]{20}|(?:\d[ .-]*){7}"
    r"|authorization|cookie|bearer|token|secret|passwd|password|api.?key|手机号|微信号|加群|密码|密钥|口令",
    re.IGNORECASE | re.ASCII,
)


def label(value, hidden=""):
    if not isinstance(value, str) or not public_label(value):
        return hidden
    value = value.strip()
    normalized = unicodedata.normalize("NFKC", value).strip()
    if (
        not normalized
        or len(normalized) > 120
        or normalized.startswith(("=", "-", "+", "@", "'"))
        or any(unicodedata.category(c).startswith("C") for c in normalized)
        or RISK.search(normalized)
    ):
        return hidden
    return value


def fingerprint(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def settings(work):
    types = {
        dict: "object",
        list: "array",
        str: "string",
        bool: "boolean",
        float: "number",
        int: "number",
        type(None): "null",
    }
    for path in sorted((work / "upstream").glob("[0-9][0-9].json")):
        doc = _document(path.read_bytes())
        for field, value in doc.items():
            if field in ("sites", "lives", "parses"):
                continue
            if field not in FIELDS:
                raise ValueError(f"Review new setting field in line {path.stem} before exporting")
            values = value if isinstance(value, list) and value else [value]
            for i, item in enumerate(values, 1):
                name = ""
                if isinstance(item, dict) and field in ("rules", "doh", "ijk"):
                    name = label(item.get("name") or item.get("group"))
                yield "L" + path.stem, field, i, name, types[type(item)], fingerprint(item)


# String.trim() on Android 6 removes U+0000..U+0020 only, preserving full-width spaces.
TRIM = "".join(map(chr, range(33)))
SETTINGS_PREFIXES = (
    "ua",
    "parse",
    "click",
    "player",
    "header",
    "format",
    "origin",
    "referer",
    "#EXTHTTP:",
    "#EXTVLCOPT:",
    "#KODIPROP:",
)


def x3_groups(body):
    """Reconstruct the grouping and URL lists of TxtSubscribe for TXT and M3U only."""
    text = body.decode("utf-8").strip(TRIM)
    m3u = text.startswith("#EXTM3U")
    groups, group, name = {}, "直播", ""
    for raw in text.replace("\r\n", "\n").replace("\r", "").split("\n"):
        line = raw.strip(TRIM)
        if not line:
            continue
        if m3u:
            if line.startswith(("#EXTM3U",) + SETTINGS_PREFIXES):
                continue
            if "#EXTINF" in line:
                match = re.search(r'group-title="(.*?)"', line)
                group = match[1].strip(TRIM) if match else ""
                if not group or group.lower() == "ungrouped":
                    group = "直播"
                groups.setdefault(group, {})
                match = re.search(r".*,(.+?)$", line)
                name = match[1].strip(TRIM) if match else ""
                continue
            if line.startswith("#"):
                continue
            sources = [line.partition("|")[0]]
        else:
            if line.startswith("#"):
                continue
            name, separator, value = line.partition(",")
            name = name.strip(TRIM)
            # Java accepts a genre heading even without a comma (four on L05-L002).
            if "#genre#" in line:
                group = name if name and name.lower() != "ungrouped" else "直播"
                groups.setdefault(group, {})
                continue
            if not separator:
                continue
            sources = value.split("#")
        bucket = groups.setdefault(group, {})
        links = {u for s in sources if (u := s.strip(TRIM)).startswith(("http", "rtp", "rtsp", "rtmp"))}
        if links:
            # Empty names are not merged by addChannel. M3U keeps its pending name
            # for following URL lines until the next EXTINF.
            key = (name, None if name else len(bucket))
            bucket.setdefault(key, set()).update(links)
    return groups


def channels(work):
    folder = work / "livecheck"
    records = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    expected = set()
    for path in (work / "upstream").glob("[0-9][0-9].json"):
        for i, _ in enumerate(_document(path.read_bytes()).get("lives", []), 1):
            expected.add(f"L{path.stem}-L{i:03d}")
    if len(records) != len(expected) or {r["id"] for r in records} != expected:
        raise ValueError("Incomplete live metadata or duplicate playlist identifiers")
    path = Path(__file__).parent / "replay/evidence/results.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    if report["test"] != "TxtSubscribe.parseToJsonArray" or report["api"] != 23:
        raise ValueError("Expected the X3 API 23 playlist replay")
    replay = {item["id"]: item for item in report["results"]}
    if len(replay) != len(report["results"]) or set(replay) != {
        row["id"] for row in records if row["status"] == "PLAYLIST"
    }:
        raise ValueError("Replay must cover each downloaded playlist exactly once")
    for row in records:
        sid = row["id"]
        if row["status"] != "PLAYLIST":
            continue
        body = (folder / (sid + ".body")).read_bytes()
        if len(body) != row["size"] or hashlib.sha256(body).hexdigest() != row["sha256"]:
            raise ValueError(f"Playlist changed for {sid}")
        android = replay[sid]
        if android["status"] != "PARSED" or android["sha256"] != row["sha256"]:
            raise ValueError(f"Missing matching Android replay for {sid}")
        groups = x3_groups(body)
        count = sum(len(bucket) for bucket in groups.values())
        urls = sum(len(links) for bucket in groups.values() for links in bucket.values())
        if (len(groups), count, urls) != (android["groups"], android["channels"], android["urls"]):
            raise ValueError(f"Grouping, channel or URL count differs from Android for {sid}")
        ordinal = 0
        for group, bucket in groups.items():
            for (name, _), links in bucket.items():
                ordinal += 1
                yield (
                    sid,
                    ordinal,
                    label(group, "已隐藏"),
                    label(name, "已隐藏"),
                    len(links),
                    fingerprint(sorted(links)),
                    "未测",
                    "离线重建，清单计数已核对",
                )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    options = list(settings(args.work))
    rows = list(channels(args.work))
    if not options or not rows:
        parser.error("Missing settings or valid playlists. Check private inputs before regenerating.")
    args.out.mkdir(parents=True, exist_ok=True)
    for name, header, items in [("settings", SETTINGS, options), ("channels", CHANNELS, rows)]:
        with (args.out / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(items)
        print(
            name,
            "rows",
            len(items),
            "sources",
            len({x[0] for x in items}),
            "fingerprints",
            len({x[5] for x in items}),
        )


if __name__ == "__main__":
    main()
