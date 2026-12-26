"""Classify observed playback routes, without requesting or exporting any address.

A method name or an explicit proxy setting is a declaration, not proof that
playback uses it. Counts are about the observed sample only, not every title.
"""

import ast
import json
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

from audit_tools import unix_dex
from audit_tools.stage import inventory, sha
from discovery.drive import drive_class
from discovery.public_urls import public_url

_METHODS = {b"proxy", b"proxyLocal", b"localProxy"}
_FIELDS = {
    "proxy",
    "proxylocal",
    "localproxy",
    "useproxy",
    "proxyenabled",
    "enableproxy",
    "proxyurl",
    "proxyplay",
    "playproxy",
    "videoproxy",
    "m3u8proxy",
    "proxyvideo",
    "proxym3u8",
    "代理",
    "播放代理",
    "视频代理",
    "播放是否需要代理",
    "是否开启代理",
}
_VIDEO = (".mp4", ".m3u8", ".mpd", ".webm", ".mov", ".avi", ".mkv", ".ts", ".flv")
_HOSTS = {"localhost", "127.0.0.1", "::1"}


def declarations(work: Path) -> set[str]:
    """Return IDs with named entry-class methods. Only inspect verified local bytes."""
    groups = defaultdict(list)
    found = set()
    if not work:
        return found
    work = Path(work)
    for sid, kind, item, _, pkg in inventory(work):
        state = pkg.get("state")
        if kind != "sites" or state not in ("DEX", "SCRIPT") or drive_class(item):
            continue
        digest = pkg.get("digest", "")
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid package fingerprint")
        api = str(item.get("api", ""))
        if state == "DEX":
            groups[digest].append((sid, api.removeprefix("csp_")))
        elif api.endswith(".py"):
            path = work / "deps" / digest
            if path.stat().st_size > 2 * 1024 * 1024:
                continue
            raw = path.read_bytes()
            if sha(raw) != digest:
                raise ValueError("Changed Python package")
            try:
                tree = ast.parse(raw)
            except (ValueError, SyntaxError, RecursionError):
                continue
            if any(
                isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.encode() in _METHODS
                for c in tree.body
                if isinstance(c, ast.ClassDef) and c.name == "Spider"
                for n in c.body
            ):
                found.add(sid)
    for digest, items in groups.items():
        methods = unix_dex.inspect(work / "deps" / digest, digest, {name for _, name in items}, _METHODS)
        found.update(sid for sid, name in items if methods.get(name))
    return found


def _proxy(value):
    if not isinstance(value, str) or len(value) > 65536:
        return False
    value = value.strip().lower()
    if value.startswith("proxy://"):
        return len(value) > 8
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or parts.username is not None:
            return False
        return (
            parts.hostname in _HOSTS
            and parts.port != 0
            and unquote(parts.path).rstrip("/") in {"/proxy", "/proxym3u8"}
        )
    except ValueError:
        return False


def _direct(value):
    if not public_url(value) or drive_class({"url": value}):
        return False
    parts = urlsplit(value)
    # A remote proxy-like path does not prove a local proxy, nor a direct route.
    if re.search(
        r"(?i)/(?:proxy|proxym3u8|relay)(?:/|[.])|[?&](?:proxy|playurl|jx|parse)=1(?:&|$)",
        unquote(parts.path + "?" + parts.query),
    ):
        return False
    return parts.path.lower().endswith(_VIDEO)


def _json(value):
    if not isinstance(value, (str, bytes)) or len(value) > 2 * 1024 * 1024:
        return value
    try:
        return json.loads(value)
    except (ValueError, RecursionError):
        return value


def _enabled(value):
    if isinstance(value, dict):
        return _enabled(value.get("enabled", value.get("enable", bool(value))))
    return bool(value) and str(value).strip().lower() not in {
        "",
        "0",
        "false",
        "off",
        "no",
        "none",
        "null",
        "否",
        "关闭",
    }


def _declares(data, depth=0):
    if depth > 6:
        return False
    if isinstance(data, str):
        if _proxy(data):
            return True
        data = _json(data)
    if isinstance(data, list):
        return any(_declares(v, depth + 1) for v in data[:256] if isinstance(v, dict))
    if not isinstance(data, dict):
        return False
    for key, value in data.items():
        key = re.sub(r"[ _-]", "", str(key)).lower()
        if key in _FIELDS and _enabled(value):
            return True
        if key in {"api", "url", "playurl", "playerurl"} and _proxy(value):
            return True
        if key in {"ext", "config", "player", "play", "playerconfig", "rules", "rule"} and _declares(
            value, depth + 1
        ):
            return True
    return False


def _sequence(value):
    return value if isinstance(value, (tuple, list, set)) else [value]


def _player_routes(payload, depth=0):
    if depth > 4:
        return
    obj = _json(payload)
    if isinstance(obj, list):
        for entry in obj[:256]:
            yield from _player_routes(entry, depth + 1)
        return
    if not isinstance(obj, dict):
        return
    if "playerContent" in obj:
        yield from _player_routes(obj["playerContent"], depth + 1)
    data = _json(obj.get("data"))
    if isinstance(data, dict):
        obj = {**obj, **data}
    if obj.get("msg") or "url" not in obj:
        return
    parse = any(_enabled(obj.get(k)) for k in ("parse", "jx"))
    prefix = obj.get("playUrl") or ""
    value = obj["url"]
    if isinstance(value, str) and value.lstrip().startswith("["):
        value = _json(value)
    # TVBox represents multi-quality links as alternating label / URL pairs.
    if isinstance(value, list):
        if len(value) % 2:
            yield "", True
            return
        values = value[1::2]
    else:
        values = [value]
    for link in values[:256]:
        if not isinstance(link, str) or not isinstance(prefix, str):
            yield "", True
        elif prefix:
            yield prefix + link, parse
        else:
            yield link, parse


def _positive(value):
    return value if type(value) is int and value > 0 else 0


def inspect(item, urls=(), *, row=None, player=None, rule=None, declared=False, kind=None):
    """Return only Chinese status/reason and redacted counters for engine.verify.

    urls is the actual route list. player optionally accepts playerContent JSON
    objects, strings or a sequence of either. row supplies stages and JVM flags.
    rule is a site-specific external rule. declared means sid in declarations().
    """
    row = row or {}
    item = item if isinstance(item, dict) else {}
    kind = kind or row.get("kind") or "sites"
    entry = any(_proxy(item.get(k)) for k in ("api", "url"))
    declared = bool(declared or _declares(item) or _declares(rule))
    proxied = direct = unknown = 0

    def finish(status, reason):
        return dict(
            status=status,
            reason=reason,
            proxied=proxied,
            direct=direct,
            unknown=unknown,
            declared=declared,
            entryProxy=entry,
        )

    if row.get("excluded") or drive_class(item):
        return finish("不适用", "网盘或授权线路单列")
    if kind in ("parses", "解析器"):
        return finish("不适用", "解析入口使用代理，未核验媒体" if entry else "解析器不代表播放线路")

    resolve = (row.get("stages") or {}).get("resolve") or {}
    jvm = (row.get("jvm") or {}).get("resolve") or {}
    pending = resolve.get("status") == "NEEDS_PARSE" or bool(item.get("playUrl"))
    seen = set()

    def route(value, parsing=False):
        nonlocal proxied, direct, unknown
        if not isinstance(value, str) or not value.strip():
            unknown += 1
            return
        value = value.strip()
        if value.startswith("video://"):
            value, parsing = value[8:], True
        if value in seen:
            return
        seen.add(value)
        if _proxy(value):
            proxied += 1
        elif not parsing and _direct(value):
            direct += 1
        else:
            unknown += 1

    for value, parsing in _player_routes(player):
        route(value, parsing)
    for value in _sequence(urls):
        if value is not None:
            route(value, pending)
    if kind in ("lives", "直播"):
        # Subscription URLs identify the catalogue transport, never the media.
        for channel in _sequence(item.get("channels")):
            if isinstance(channel, dict):
                for value in _sequence(channel.get("urls", channel.get("url"))):
                    if isinstance(value, str):
                        for link in value.split("#"):
                            route(link)
    elif "url" in item and not item.get("api") and not seen:
        for value, parsing in _player_routes(item):
            route(value, parsing)
    # A positive direct count is usable for a redacted replay with no raw links.
    if not seen and not unknown and not pending and resolve.get("status") == "OK":
        direct = _positive(resolve.get("direct"))
    if _positive(jvm.get("proxy")) or _positive(resolve.get("proxy")):
        proxied = max(proxied, 1)

    if proxied and direct:
        return finish("混用", "已观察到代理地址和直连媒体地址")
    if direct:
        return finish("存在直连", "已观察到直连媒体候选，未据此判断能否播放")
    if proxied and unknown:
        return finish("未知", "已观察到代理地址，另有未确定的播放路径")
    if proxied:
        return finish("必须代理", "本次观察到的播放地址均经代理")
    if declared:
        return finish(
            "声明有代理能力",
            "订阅入口经代理，媒体路径未确定"
            if entry and kind in ("lives", "直播")
            else "配置或入口类声明代理能力，未观察到实际代理播放",
        )
    if pending or unknown:
        return finish("未知", "待解析或未取得可判定的媒体地址")
    return finish("未知", "没有播放路径证据")
