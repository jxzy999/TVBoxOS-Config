"""Translate the public menu subset of Bili configs without loading their DEX.

Rules are private audit inputs. A video page still requires a player and is never
returned to the release pipeline as a playable URL.
"""

import re

from audit_tools import unix_bili
from discovery.drive import drive_class

from . import bili
from .http import Failure

_FAMILY = "bili.public"
_APIS = frozenset(
    "csp_Bili csp_BiliGuard csp_BiliAmns csp_BiliYsGuard csp_BiliYS "
    "csp_HBBiliYSCAT csp_BiliCAT csp_BiliFilm csp_BiliYsAmns".split()
)
_MUSIC = re.compile("音乐|歌曲|演唱会|舞曲|戏曲|MV|翻唱|听歌", re.I)
_PRIVATE = re.compile(r"登录|登陆|授权|账户|历史|收藏|配置|扫码|会员|cookie|token|peizhi|[a-z0-9]{24}", re.I)


def _text(value):
    if type(value) not in (str, int):
        return ""
    value = str(value).strip()
    if not re.fullmatch(r"[\w\u4e00-\u9fff ·《》、，（）()+\-]{1,80}", value):
        return ""
    return "" if _PRIVATE.search(value) or drive_class({"name": value}) else value


def _filters(fields, keys):
    result = []
    for field in fields[:32] if isinstance(fields, list) else []:
        if not isinstance(field, dict) or not isinstance(field.get("value"), list):
            continue
        key = field.get("key")
        if not isinstance(key, str) or key not in keys:
            continue
        options = []
        for option in field["value"][:256]:
            if not isinstance(option, dict):
                continue
            name, value = _text(option.get("n")), _text(option.get("v"))
            if name and (value or option.get("v") == ""):
                options.append({"n": name, "v": value})
        if options:
            result.append({"key": key, "name": _text(field.get("name")) or key, "value": options})
    return result


def compile_rule(source, data):
    """Keep only menu data. Discard cookies, profiles, scripts and URLs."""
    item = source.item
    if (
        source.kind != "sites"
        or item.get("type") != 3
        or not isinstance(item.get("api"), str)
        or item["api"] not in _APIS
        or drive_class(item)
    ):
        return None
    if data is None:
        data = item.get("ext")
    entries = unix_bili.home(data)
    if not entries:
        return None
    groups = data.get("class") or data.get("classes")
    raw_filters = data.get("filters") or data.get("filter")
    filters = raw_filters if isinstance(raw_filters, dict) else {}
    titles = {}
    for group in groups[:512]:
        if isinstance(group, dict):
            key, title = _text(group.get("type_id")), _text(group.get("type_name"))
            if key in entries and title:
                titles.setdefault(key, title)
    if not titles:
        return None
    return {
        "version": 1,
        "family": _FAMILY,
        "searchable": item.get("searchable", 1) not in (0, "0", False),
        "class": [{"type_id": k, "type_name": v} for k, v in titles.items()],
        "filters": {k: options for k in titles if (options := _filters(filters.get(k), entries[k]))},
    }


def probe(rule, client, keyword):
    """Test a menu and public searches; never infer playback from a watch page."""
    if not isinstance(rule, dict) or rule.get("version") != 1 or rule.get("family") != _FAMILY:
        raise Failure("INVALID_RULE")
    entries = unix_bili.home(rule)
    if not entries:
        raise Failure("INVALID_RULE")
    selectable = [
        row
        for row in rule["class"]
        if isinstance(row, dict)
        and _text(row.get("type_id")) in entries
        and _text(row.get("type_name"))
        and not _MUSIC.search(str(row["type_id"]) + row["type_name"])
    ]
    search = bool(selectable) and rule.get("searchable") is True and not _MUSIC.search(keyword)
    stages, _ = bili.probe(
        {"searchable": search},
        {"class": selectable},
        client.scoped({unix_bili.HOST}, web=True),
        keyword,
    )
    stages["home"] = {
        "status": "CATEGORIES_ONLY",
        "classes": len(entries),
        "filters": sum(bool(keys) for keys in entries.values()),
    }
    stages.setdefault("resolve", {"status": "NO_ITEM"})
    stages["detail"] = {"status": "NOT_TESTED"}
    return stages, []
