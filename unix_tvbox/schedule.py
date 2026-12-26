"""Compile a JSON schedule from one reviewed DEX + category-host observation."""

import json

from audit_tools.stage import sha
from discovery.drive import drive_class
from discovery.public_urls import public_label
from player import py_schedule

from . import runtime, universal
from .http import allowed

_BINDING = "bd17f2ba4f2da2a2d9db6682a3ff6074f1270dacec1b59317be7d5d2ef164bbe"


def compile_rule(source, record):
    if (
        source.kind != "sites"
        or source.item.get("api") != "csp_SportsKafei"
        or source.item.get("type") != 3
        or source.digest != _BINDING
        or record.get("hash") != source.digest
        or record.get("id") != source.id
        or not (source.dep or {}).get("digest")
        or record.get("dep") != source.dep["digest"]
        or drive_class(source.item)
    ):
        return None
    hosts = {
        e["host"]
        for e in runtime.attempts(record.get("attempts"))
        if e["stage"] == "category" and e["via"] == "https"
    }
    if len(hosts) != 1:
        return None
    host = hosts.pop()
    if sha(host.encode()) != py_schedule.HOST or not allowed("https://" + host):
        return None
    return py_schedule.create("https://" + host)


def draft(rule, name):
    if not public_label(name) or drive_class({"name": name}) or not name.strip():
        raise ValueError("No public label")
    py_schedule.validate(rule)
    return dict(
        key="py_live_" + universal.fingerprint(rule)[:16],
        name=name,
        type=3,
        api="./py_schedule.py",
        ext=json.dumps(rule, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
        searchable=0,
        quickSearch=0,
        filterable=0,
    )


def spider(item, client):
    raw = item.get("ext", "")
    if not isinstance(raw, str) or len(raw) > 4096:
        raise ValueError("Invalid schedule")
    rule = py_schedule.validate(json.loads(raw))
    if item != draft(rule, item.get("name", "")):
        raise ValueError("Changed schedule configuration")
    player = py_schedule.Spider(client.scoped({rule["origin"]}, web=True))
    player.init(raw)
    return player
