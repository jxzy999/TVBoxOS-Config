"""Offline triage of App-labelled CSP sources. No plugin, bootstrap or media is executed.

Compiled rules are private cache locators. They are never TVBox subscription entries.
Only explicit, bounded public addresses are retained, never authentication fields.
"""

import json
import re
from urllib.parse import urlsplit

from discovery.drive import drive_class
from discovery.network import _address

from . import cms
from .http import Failure, allowed


def matches(source):
    item = source.item
    api = item.get("api")
    return (
        source.kind == "sites"
        and item.get("type") == 3
        and isinstance(api, str)
        and api.startswith("csp_")
        and "app" in api.lower()
    )


def _endpoint(value):
    if not allowed(value):
        return None
    parsed = urlsplit(value)
    if parsed.port or "?" in value or "#" in value:
        return None
    if parsed.path not in ("", "/", "/api.php/v1.vod") and not re.fullmatch(
        r"/(?:[\w-]+/)*[\w.-]+\.txt", parsed.path, re.ASCII
    ):
        return None
    return _address(value)[1]


def _inspect(source, data):
    if not matches(source):
        return "NOT_APP", None
    if drive_class(source.item) or (isinstance(data, dict) and drive_class(data)):
        return "DRIVE", None
    ext = data if data is not None else source.item.get("ext")
    if not ext:
        return "NO_EXT", None
    if isinstance(ext, dict):
        values = [ext.get(field) for field in ("site", "url", "host", "apiDomain")]
    else:
        values = [ext]
    endpoints = {url for value in values if (url := _endpoint(value))}
    if len(endpoints) > 1:
        return "AMBIGUOUS_ENTRY", None
    if endpoints:
        return "CACHE_ENTRY", endpoints.pop()
    if isinstance(ext, str) and re.fullmatch(r"[\w.-]{1,64}", ext):
        return "ALIAS_ONLY", None
    return "PLUGIN_REQUIRED", None


def classify(source, data=None):
    return _inspect(source, data)[0]


def compile_rule(source, data=None):
    """Select a previously captured public response, ignoring all other parameters."""
    _, endpoint = _inspect(source, data)
    if endpoint:
        return {"version": 1, "family": "app.cache", "endpoint": endpoint}
    return None


def _shape(body):
    text = body.decode("utf-8-sig", errors="replace").strip()
    if text.startswith(("http://", "https://")):
        return "BOOTSTRAP_URL", 0
    if text.startswith("<"):
        return "HTML", 0
    if not text.startswith(("[", "{")):
        return "OPAQUE", 0
    doc = json.loads(text)
    if isinstance(doc, dict):
        if isinstance(doc.get("list"), list) or isinstance(doc.get("class"), list):
            groups, rows = cms._parse(body, 1)
            if rows:
                return "CATALOGUE_ONLY", len(rows)
            if groups:
                return "CATEGORIES_ONLY", len(groups)
            return "EMPTY", 0
        if any(doc.get(k) for k in ("domain", "apiDomain", "host", "url")):
            return "BOOTSTRAP_JSON", 0
    return "OTHER_JSON", 0


def probe(rule, client, keyword=""):
    """Replay an offline cache entry. A bootstrap response does not identify a usable API."""
    if getattr(client, "online", True):
        raise ValueError("App cache review requires an offline client")
    endpoint = rule.get("endpoint") if isinstance(rule, dict) else None
    if (
        not endpoint
        or _endpoint(endpoint) != endpoint
        or rule != {"version": 1, "family": "app.cache", "endpoint": endpoint}
    ):
        raise ValueError("Invalid App cache rule")
    try:
        body = client.get(endpoint, web=urlsplit(endpoint).path == "/")
        status, count = _shape(body)
    except Failure as exc:
        status, count = exc.status, 0
    except (ValueError, RecursionError):
        status, count = "INVALID_DATA", 0
    return {"home": {"status": status, "count": count, "offline": True}}, []
