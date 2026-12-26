"""Inventory X3 live channels, without opening channel addresses.

Only the caller's approved-playlist fetch callback performs I/O. The returned
URL list is private and contains only reviewed HLS candidates.
A row with sample=True records selection, never a successful stream check.
"""

import re
from time import monotonic
from unicodedata import normalize
from urllib.parse import unquote, urljoin, urlsplit

from audit_tools.inventory_settings import fingerprint, label, x3_groups
from audit_tools.unix_manifest import LIVE_HOSTS
from audit_tools.unix_manifest import allowed as reviewed_hls
from discovery.drive import drive_class

from . import proxy
from .cms import _error
from .http import Failure, allowed

LIMIT = 2 * 1024 * 1024
PRIVATE = re.compile(
    r"(?i)账号|帐号|授权|会员|密码|登录|用户名|付费|密钥|口令|微信|手机号|加群|订阅码|"
    r"token|cookie|authorization|bearer|secret|user(?:name|id)?\b|passwd|password|api.?key|oauth|login"
)
AUDIO = re.compile(
    r"(?i)音乐|演唱|儿歌|戏曲|电台|歌曲|音频|广播剧|歌单|radio|music|karaoke|\b(?:fm|dj|mv)\b|CCTV[- ]?15"
)
SKIP = re.compile(r"(?i)未知|成人|综艺|娱乐|电影|影视|少儿|网盘|云盘|夸克|磁力|下载|unknown")
NEWS = re.compile(
    r"(?i)(?:CCTV[- ]?13|CGTN(?:英语|法语|西语|阿语|俄语|纪录|新闻|English)?|"
    r"[\u4e00-\u9fff]{0,10}(?:公共|新闻|卫视|经济|法治|综合|纪录|教育))"
    r"(?:频道|高清|新闻|HD|4K|[ -])*"
)
HEADERS = re.compile(rb"(?im)^\s*#(?:EXTHTTP|EXTVLCOPT|KODIPROP):|\|(?:[^\r\n]*=)")


def _name(value):
    clean = label(value)
    if not clean or PRIVATE.search(normalize("NFKC", clean)) or re.search(r"[:/\\&?]", clean):
        return ""
    return clean


def _protected(item):
    return any(
        value and (PRIVATE.search(k) or k.lower() in {"header", "headers", "auth", "pwd", "pass"})
        for k, value in item.items()
    ) or PRIVATE.search(str(item.get("ua", "")))


def _inline(item):
    group = item.get("group") or item.get("name") or "直播"
    channels = item["channels"]
    if not isinstance(channels, list) or len(channels) > 20000:
        raise Failure("INVALID_DATA")
    buckets = {}
    for index, channel in enumerate(channels):
        if not isinstance(channel, dict):
            continue
        title = channel.get("name", "")
        section = channel.get("group") or group
        if not isinstance(section, str) or not isinstance(title, str):
            continue
        values = channel.get("urls", channel.get("url", []))
        if isinstance(values, str):
            values = values.split("#")
        if not isinstance(values, list):
            continue
        links = {v.strip() for v in values if isinstance(v, str) and v.strip()}
        if links:
            bucket = buckets.setdefault(section, {})
            bucket.setdefault((title, None if title else index), set()).update(links)
    return buckets, any(_protected(c) for c in channels if isinstance(c, dict))


def _load(item, base, fetch):
    if not isinstance(item, dict):
        raise Failure("INVALID_DATA")
    if drive_class(item):
        raise Failure("SKIPPED_DRIVE")
    if item.get("api"):
        raise Failure("PLUGIN_REQUIRED")
    if _protected(item) or PRIVATE.search(str(item.get("name", ""))):
        raise Failure("RESTRICTED")
    if AUDIO.search(str(item.get("name", ""))):
        raise Failure("SKIPPED_AUDIO")
    if "channels" in item:
        return _inline(item)
    value = item.get("url")
    if (
        not isinstance(value, str)
        or not value.startswith(("https://", "http://", "./", "/"))
        or value.startswith("//")
    ):
        raise Failure("INVALID_ADDRESS")
    url = urljoin(base, value)
    if not allowed(url):
        raise Failure("RESTRICTED")
    if AUDIO.search(unquote(url)):
        raise Failure("SKIPPED_AUDIO")
    body = fetch(url, limit=LIMIT)
    if not isinstance(body, bytes) or len(body) > LIMIT:
        raise Failure("SIZE_LIMIT")
    # Do not turn HLS media fragments into individual channels.
    if re.search(
        rb"(?im)^\s*#EXT-X-(?:STREAM-INF|TARGETDURATION|MEDIA-SEQUENCE|KEY|MAP|ENDLIST)\b", body
    ) or body.lstrip().startswith(b"<"):
        raise Failure("NOT_PLAYLIST")
    return x3_groups(body.removeprefix(b"\xef\xbb\xbf")), bool(HEADERS.search(body))


def _choose(group, title, links, blocked):
    if not title or not group or blocked:
        return "RESTRICTED", None
    text = normalize("NFKC", group + " " + title)
    if AUDIO.search(text) or SKIP.search(text):
        return "EXCLUDED", None
    if not NEWS.fullmatch(normalize("NFKC", title)):
        return "UNKNOWN", None
    for link in sorted(links):
        if reviewed_hls(link, LIVE_HOSTS) and allowed(link):
            path = urlsplit(link).path
            if not (AUDIO.search(path) or SKIP.search(path) or PRIVATE.search(path)):
                return "CANDIDATE", link
    return "NOT_REVIEWED", None


def probe(sid: str, item: dict, base: str, fetch, *, limit=1):
    start = monotonic()
    stages = {"home": {"status": "EMPTY", "count": 0}, "resolve": {"status": "SKIPPED", "count": 0}}
    try:
        groups, blocked = _load(item, base, fetch)
    except Exception as exc:  # noqa: BLE001 - do not surface messages from external input or fetch
        stages["home"]["status"] = _error(exc)
        return stages, [], []
    if not _name(sid) or not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,31}", sid):
        sid = "LIVE-" + fingerprint(str(sid))[:12]
    rows, urls = [], []
    eligible = 0
    for raw_group, bucket in groups.items():
        group = _name(raw_group)
        for (title, _), links in bucket.items():
            name = _name(title)
            status, candidate = _choose(group, name, links, blocked)
            selected = bool(candidate and candidate not in urls and len(urls) < limit)
            if candidate:
                eligible += 1
                if selected:
                    urls.append(candidate)
            route = "直连候选" if candidate else "待确认"
            if any(proxy._proxy(link) for link in links):
                result = proxy.inspect({}, sorted(links))
                route = result["status"] if result["status"] != "未知" else "含代理待确认"
            rows.append(
                {
                    "id": f"{sid}-C{len(rows) + 1:05d}",
                    "sourceId": sid,
                    "name": name or "已隐藏",
                    "group": group or "已隐藏",
                    "count": len(links),
                    "hash": fingerprint(sorted(links)),
                    "status": status,
                    "sample": selected,
                    "route": route,
                }
            )
    stages["home"] = {
        "status": "OK" if rows else "EMPTY",
        "count": len(rows),
        "groups": len(groups),
        "ms": int((monotonic() - start) * 1000),
    }
    if rows:
        stages["resolve"] = {
            "status": "OK" if urls else "NO_ELIGIBLE",
            "count": len(urls),
            "eligible": eligible,
            "direct": len(urls),
        }
    return stages, urls, rows
