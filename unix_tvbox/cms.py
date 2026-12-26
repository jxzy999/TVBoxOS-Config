"""Read public CMS catalogues as in SourceViewModel, AbsJson and Movie.

The caller supplies *all* I/O and the target allowlist. Returned candidates are
private, unverified addresses. Only stage counters may go into public reports.
"""

import json
import re
from collections import defaultdict, deque
from time import monotonic
from unicodedata import normalize
from urllib.parse import parse_qsl, quote_plus, unquote, urlencode, urlsplit
from xml.etree import ElementTree as ET

from audit_tools.catalog_probe import choose
from discovery.drive import drive_class
from discovery.public_urls import public_label, public_url

_STAGES = ("home", "category", "search", "detail", "resolve")
_ID = re.compile(r"[\w.-]{1,96}")
_HB = re.compile(r"/api\.php/provide/vod(?:/from/[\w-]+/at/m3u8)?/?", re.I)
_MUSIC = re.compile(r"音乐|歌曲|演唱会|歌单|音频|写真|成人|伦理|music|karaoke|(?<![a-z])mv(?![a-z])", re.I)
_DRIVE = re.compile(r"夸克|天翼盘|百度盘|阿里盘|迅雷盘|quark|alipan|baidupan|ucdrive|aliyundrive", re.I)
_DIRECT = (".m3u8", ".mp4", ".mpd", ".webm", ".mkv", ".avi", ".flv", ".ts", ".mov")
_SKIP = (".mp3", ".m4a", ".wav", ".flac", ".ogg", ".aac", ".js", ".apk", ".jar", ".zip")
_MAX_LINKS = 8


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _id(value):
    value = str(value) if type(value) is int else _text(value)
    return value if _ID.fullmatch(value) and value not in (".", "..") else ""


def _allowed(label):
    return not (_MUSIC.search(label) or _DRIVE.search(label) or drive_class({"name": label}))


def _link(value):
    return (
        public_url(value)
        and not drive_class({"url": value})
        and not unquote(urlsplit(value).path).lower().endswith(_SKIP)
    )


def supports(site: dict) -> bool:
    """Check protocol eligibility only. No plugin or remote extension is loaded."""
    if not isinstance(site, dict) or type(site.get("type")) is not int:
        return False
    if drive_class(site) or not _allowed(_text(site.get("name"))):
        return False
    if any(site.get(k) for k in ("headers", "cookie", "token", "authorization", "password")):
        return False
    header = site.get("header") or {}
    if not isinstance(header, dict) or any(str(k).lower() != "user-agent" for k in header):
        return False  # User-Agent is never copied either.
    kind, api, ext = site["type"], site.get("api"), site.get("ext")
    if kind == 3:
        if api != "csp_HBcms10CAT" or not public_url(ext):
            return False
        target = urlsplit(ext)
        return bool(_HB.fullmatch(target.path) and not target.query)
    if kind not in (0, 1, 4) or not public_url(api):
        return False
    # Do not relay opaque or remote extension data. The Android app may fetch it.
    return ext is None or ext == "" or ext == "{}" or ext == {}


def _url(api, params):
    if not params:
        return api
    parts = urlsplit(api)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in params]
    return parts._replace(query=urlencode(query + list(params.items()))).geturl()


def _groups(row):
    flags = _text(row.get("vod_play_from")).split("$$$")
    groups = _text(row.get("vod_play_url")).split("$$$")
    return list(zip(flags, groups))


class SearchUnsupported(ValueError):
    status = "SEARCH_UNSUPPORTED"


def _parse(raw, kind, *, search=False):
    text = raw.decode("utf-8-sig")
    if search and text.strip().rstrip("。！!") in ("暂不支持搜索", "不支持搜索", "搜索已关闭"):
        raise SearchUnsupported()
    if kind == 0:
        if re.search(r"<!DOCTYPE|<!ENTITY", text, re.I):
            raise ValueError
        root = ET.fromstring(text)
        if root.tag != "rss" or (root.find("list") is None and root.find("class") is None):
            raise ValueError
        classes = [(x.get("id"), x.text, x.get("pid", x.get("type_pid"))) for x in root.findall("class/ty")]
        rows = [
            (
                x.findtext("id"),
                x.findtext("name"),
                x.findtext("type"),
                [(dd.get("flag", ""), dd.text) for dd in x.findall("dl/dd")],
            )
            for x in root.findall("list/video")
        ]
    else:
        doc = json.loads(text)
        if not isinstance(doc, dict) or not any(isinstance(doc.get(k), list) for k in ("class", "list")):
            raise ValueError
        classes = [
            (x.get("type_id"), x.get("type_name"), x.get("type_pid", x.get("pid")))
            for x in (doc.get("class") or [])
            if isinstance(x, dict)
        ]
        rows = [
            (x.get("vod_id"), x.get("vod_name"), x.get("type_name"), _groups(x))
            for x in (doc.get("list") or [])
            if isinstance(x, dict)
        ]
    classes = [(_id(i), _text(n), _id(p)) for i, n, p in classes if _id(i) and _text(n) and _allowed(n)]
    rows = [
        (_id(i), _text(n), _text(t), groups)
        for i, n, t, groups in rows
        if _id(i) and _text(n) and _allowed(_text(n) + " " + _text(t))
    ]
    return classes, rows


def _leaf(classes, root):
    """Find one safe descendant, using only explicit links in this catalogue."""
    if root == "0":  # CMS root sentinel, not a specific parent.
        return None
    children = defaultdict(list)
    for tid, _, parent in classes:
        if parent and parent != "0":
            children[parent].append(tid)
    seen = {root}
    todo = deque(children[root])
    while todo:
        tid = todo.popleft()
        if tid in seen:
            continue
        if not children[tid]:
            return tid
        seen.add(tid)
        todo.extend(children[tid])
    return None


def _episodes(groups, kind):
    # Sample the first allowed episode of each line, so a long web-only line
    # cannot hide the following HLS line. Preserve Android's flag/url alignment.
    count, picks = 0, []
    for flag, group in groups:
        flag = _text(flag)
        if (kind != 0 and not flag) or not _allowed(flag):
            continue
        picked = False
        for episode in _text(group).split("#"):
            label, sep, value = episode.partition("$")
            value = (value if sep else label).strip()
            if sep and not _allowed(label):
                continue
            if not _link(value) and not (kind == 4 and _id(value)):
                continue
            count += 1
            if not picked and len(picks) < _MAX_LINKS:
                picks.append((flag, value))
                picked = True
    return count, picks


def _player(raw):
    result = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(result, dict):
        raise ValueError
    if any(result.get(k) for k in ("header", "headers", "cookie", "authorization", "token")):
        return [], True
    value = _text(result.get("url"))
    parse = any(str(result.get(k, 0)) != "0" for k in ("jx", "parse")) or bool(result.get("playUrl"))
    if value.startswith("["):
        pairs = json.loads(value)
        if not isinstance(pairs, list):
            raise ValueError
        return [x for x in pairs[1::2] if _link(x)][:_MAX_LINKS], parse
    return ([value] if _link(value) else []), parse


def _elapsed(start):
    return int(1000 * (monotonic() - start))


def _error(exc):
    code = getattr(exc, "status", "")
    if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,39}", code):
        return code
    if isinstance(exc, (ValueError, TypeError, ET.ParseError, RecursionError)):
        return "INVALID_DATA"
    return "FETCH_FAILED"


def _matches(rows, keyword):
    needle = normalize("NFKC", keyword.strip()).casefold()
    return [r for r in rows if needle in normalize("NFKC", r[1]).casefold()]


def search_details(site, fetch, keyword, *, maximum=2, prefer=()):
    """Follow distinct *search* hits into their own details, never a home fallback.

    The returned links are private. Each detail is bound to the original ID and
    normalized title by the same checks as probe(). No returned URL is opened.
    """
    if type(maximum) is not int or not 1 <= maximum <= 5:
        raise ValueError("Expected 1–5 samples")
    if not supports(site) or site["type"] == 4:
        return dict(status="UNSUPPORTED"), []
    if site.get("searchable", 1) in (0, "0", False):
        return dict(status="DISABLED"), []
    if not public_label(keyword) or len(keyword) > 64 or not _allowed(keyword):
        return dict(status="SKIPPED"), []
    api = site["ext"] if site["type"] == 3 else site["api"]
    kind = 1 if site["type"] == 3 else site["type"]
    ac = "videolist" if kind == 0 else "detail"
    params = {"wd": keyword}
    if kind:
        params.update(ac=ac)
    try:
        _, rows = _parse(fetch(_url(api, params)), kind, search=True)
    except Exception as exc:
        return dict(status=_error(exc)), []
    hits = _matches(rows, keyword)
    status = "OK" if hits else "NO_MATCH" if rows else "EMPTY"
    info = dict(status=status, count=len(rows), matched=len(hits))

    # Prefer documentaries for the public playback check. Several TVBox
    # catalogues use 记录片 instead of 纪录片. Keep the original order within
    # each preference and never select two FF variants of the same title.
    def priority(row):
        if "纪录" in row[2] or "记录" in row[2]:
            return 0
        return 1 if any(tag in row[1] for tag in prefer) else 2

    seen = set()
    titles = set()
    selections = []
    for hit in sorted(hits, key=priority):
        vid, title = hit[:2]
        label = "".join(normalize("NFKC", title).casefold().split())
        if vid in seen or label in titles:
            continue
        seen.add(vid)
        titles.add(label)
        try:
            _, detail = _parse(fetch(_url(api, dict(ac=ac, ids=vid))), kind)
        except Exception as exc:
            reason = _error(exc)
            selections.append((dict(detail=reason, resolve="SKIPPED"), []))
            if reason in {"HTTP_401", "HTTP_403", "HTTP_429", "HTTP_451", "HOST_STOPPED"}:
                break
        else:
            if len(detail) != 1 or detail[0][:2] != hit[:2]:
                selections.append(
                    (dict(detail="DETAIL_MISMATCH" if detail else "EMPTY", resolve="SKIPPED"), [])
                )
            else:
                episodes, picks = _episodes(detail[0][3], kind)
                links = list(dict.fromkeys(u for _, u in picks))
                direct = (
                    []
                    if site.get("playUrl")
                    else [u for u in links if urlsplit(u).path.lower().endswith(_DIRECT)]
                )
                state = "OK" if direct else "NEEDS_PARSE" if links else "EMPTY"
                selections.append(
                    (dict(detail="OK", episodes=episodes, resolve=state, direct=len(direct)), direct)
                )
        if len(selections) >= maximum:
            break
    return info, selections


def probe(site: dict, fetch, keyword: str) -> tuple[dict, list[str]]:
    """Query the configured endpoint, never the returned URLs or any plugin."""
    if not supports(site):
        return {k: {"status": "UNSUPPORTED"} for k in _STAGES}, []
    kind = 1 if site["type"] == 3 else site["type"]
    api = site["ext"] if site["type"] == 3 else site["api"]
    ac = "videolist" if kind == 0 else "detail"
    stages = {}
    stopped = False

    def request(params):
        if kind == 4 and site.get("ext") in ("{}", {}):
            params["extend"] = "{}"
        return fetch(_url(api, params))

    def listing(name, params):
        nonlocal stopped
        if stopped:
            stages[name] = {"status": "SKIPPED"}
            return [], []
        start = monotonic()
        try:
            classes, rows = _parse(request(params), kind, search=name == "search")
            status = "OK" if rows or (name == "home" and classes) else "EMPTY"
        except Exception as exc:
            classes, rows, status = [], [], _error(exc)
            stopped = status in {
                "HTTP_401",
                "HTTP_403",
                "HTTP_429",
                "HTTP_451",
                "CHALLENGE",
                "AUTH_REQUIRED",
                "BLOCKED",
                "REDIRECT",
            }
        stages[name] = dict(status=status, count=len(rows), ms=_elapsed(start))
        return classes, rows

    classes, home = listing("home", {"filter": "true"} if kind == 4 else {})
    stages["home"]["classes"] = len(classes)
    category = []
    if classes:
        preferred = site.get("categories")
        by_name = {n: i for i, n, _ in classes}
        choices = preferred if isinstance(preferred, list) else []
        tid = next((by_name[_text(c)] for c in choices if _text(c) in by_name), classes[0][0])
        params = dict(ac=ac, t=tid, pg=1)
        if kind == 4:
            params.update(filter="true", ext="e30=")
        _, category = listing("category", params)
        first = stages["category"]
        if first["status"] == "EMPTY" and (child := _leaf(classes, tid)):
            _, category = listing("category", {**params, "t": child})
            current = stages["category"]
            current.update(
                attempts=2, initialStatus=first["status"], initialCount=first["count"], initialMs=first["ms"]
            )
            current["ms"] += first["ms"]
    else:
        stages["category"] = {"status": "NO_ID"}
    search = []
    if site.get("searchable", 1) in (0, "0", False) or not _text(keyword):
        stages["search"] = {"status": "DISABLED"}
    elif not public_label(keyword) or len(keyword) > 64 or not _allowed(keyword):
        stages["search"] = {"status": "SKIPPED"}
    else:
        params = {"wd": keyword}
        if kind != 0:
            params.update(ac=ac)
        if kind == 4:
            params.update(quick="false", wd=quote_plus(keyword))
        _, search = listing("search", params)
        # A site can ignore wd and return an unrelated homepage. Preserve the
        # number of eligible rows, but only use actual title hits for details.
        result = stages["search"]
        if result["status"] in {"OK", "EMPTY"}:
            search = _matches(search, keyword)
            result["matched"] = len(search)
            if result["count"] and not search:
                result["status"] = "NO_MATCH"
    # Use the same sample preference as the project's existing catalogue audit.
    pool = home + category + search
    selected = choose(pool) or (pool[0] if pool else None)
    if not selected:
        stages.update(detail={"status": "NO_ID"}, resolve={"status": "NO_ID"})
        return stages, []
    _, detail = listing("detail", dict(ac=ac, ids=selected[0]))
    stages["resolve"] = {"status": "NO_ID"}
    if not detail:
        return stages, []
    if len(detail) != 1 or detail[0][:2] != selected[:2]:
        stages["detail"]["status"] = "DETAIL_MISMATCH"
        return stages, []
    start = monotonic()
    count, picks = _episodes(detail[0][3], kind)
    stages["detail"]["episodes"] = count
    parse = bool(site.get("playUrl"))
    if kind == 4 and picks:
        flag, value = picks[0]
        if not _id(flag):
            stages["resolve"] = {"status": "UNSUPPORTED_FLAG"}
            return stages, []
        try:
            links, parse = _player(request(dict(play=value, flag=flag)))
        except Exception as exc:
            stages["resolve"] = dict(status=_error(exc), ms=_elapsed(start))
            return stages, []
    else:
        links = [value for _, value in picks]
    links = list(dict.fromkeys(links))
    direct = 0 if parse else sum(urlsplit(x).path.lower().endswith(_DIRECT) for x in links)
    status = "OK" if direct else ("NEEDS_PARSE" if links else "EMPTY")
    stages["resolve"] = dict(status=status, count=len(links), direct=direct, ms=_elapsed(start))
    return stages, links
