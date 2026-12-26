"""A deliberately finite JSON rule language. Only built-in operations can be selected."""

import json
import re
from urllib.parse import urlsplit

from audit_tools.stage import sha
from discovery.drive import drive_class
from discovery.public_urls import public_label

from . import cms, proxy
from .engine import label
from .http import allowed
from .sources import Source

VERSION = 1
FAMILIES = {0: "cms.xml", 1: "cms.json", 4: "tvbox.v4"}
KINDS = {name: kind for kind, name in FAMILIES.items()}


def fingerprint(value):
    return sha(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    )


def _operations(kind, search):
    return dict(
        home="filter" if kind == 4 else "list",
        category="videolist" if kind == 0 else "detail",
        search=("wd" if kind == 0 else "wd.detail") if search else "disabled",
        detail="videolist.ids" if kind == 0 else "detail.ids",
        episodes="dl.dd" if kind == 0 else "vod_play_url",
        play="play.flag" if kind == 4 else "direct",
    )


def create(name, endpoint, family="cms.json", search=True):
    """Also the constructor used by our own discovery importer."""
    if not isinstance(family, str) or family not in KINDS or type(search) is not bool:
        raise ValueError("Unsupported rule family or search setting")
    if (
        not public_label(name)
        or label(name) != name
        or name == "已隐藏"
        or not allowed(endpoint)
        or not cms.supports(dict(name=name, api=endpoint, type=KINDS[family]))
    ):
        raise ValueError("Invalid public CMS rule")
    target = urlsplit(endpoint)
    # Only support known public provider options. Never propagate opaque query data.
    if (
        target.query not in ("", "ac=list")
        or ".." in target.path
        or not re.fullmatch(r"/[A-Za-z0-9_./-]{0,240}", target.path)
    ):
        raise ValueError("Unsupported CMS options")
    return dict(
        version=VERSION,
        family=family,
        name=name,
        endpoint=endpoint,
        operations=_operations(KINDS[family], search),
    )


def validate(rule):
    if (
        not isinstance(rule, dict)
        or type(rule.get("version")) is not int
        or not isinstance(rule.get("operations"), dict)
    ):
        raise ValueError("Invalid rule document")
    expected = create(
        rule.get("name"),
        rule.get("endpoint"),
        rule.get("family"),
        rule["operations"].get("search") != "disabled",
    )
    if rule != expected:
        raise ValueError("Unsupported rule version, operation or extra field")
    return rule


def compile_site(rule, *, search_ok=False):
    """Lower the rule into a native TVBox entry. Android already implements these operations."""
    validate(rule)
    enabled = int(search_ok and rule["operations"]["search"] != "disabled")
    return dict(
        key="x3_cms_" + sha(rule["endpoint"].encode())[:16],
        name=rule["name"],
        type=KINDS[rule["family"]],
        api=rule["endpoint"],
        searchable=enabled,
        quickSearch=0,
        filterable=0,
    )


def convert(item):
    if drive_class(item):
        return None, "网盘单列"
    route = proxy.inspect(item)
    if route["entryProxy"] or route["declared"] or item.get("playUrl"):
        return None, "代理或外部解析"
    if not cms.supports(item):
        return None, "尚无对应的原生模板"
    kind = item["type"]
    if kind == 4 and item.get("ext") in ("{}", {}):
        return None, "需要 V4 扩展参数"
    endpoint = item["ext"] if kind == 3 else item["api"]
    try:
        return create(
            item.get("name"),
            endpoint,
            FAMILIES[1 if kind == 3 else kind],
            item.get("searchable", 1) not in (0, False, "0"),
        ), ""
    except ValueError:
        return None, "公开字段或规则不兼容"


def own(path):
    """Our own sources can be concise declarations or the exact generated v1 JSON."""
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Own configuration too large")
    doc = json.loads(path.read_bytes())
    if (
        not isinstance(doc, dict)
        or set(doc) != {"version", "rules"}
        or type(doc["version"]) is not int
        or doc["version"] != VERSION
        or not isinstance(doc["rules"], list)
        or len(doc["rules"]) > 20000
    ):
        raise ValueError("Expected a v1 rules document")
    for i, spec in enumerate(doc["rules"], 1):
        if not isinstance(spec, dict):
            raise ValueError("Bad rule")
        if "operations" in spec:
            rule = validate(spec)
        else:
            if set(spec) - {"name", "endpoint", "family", "search"} or not {"name", "endpoint"} <= set(spec):
                raise ValueError("Invalid site fields")
            rule = create(**spec)
        yield Source(f"OWN-S{i:03d}", "sites", compile_site(rule, search_ok=True), fingerprint(rule))
