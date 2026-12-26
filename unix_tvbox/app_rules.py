"""Offline triage of App-labelled CSP sources. No plugin, bootstrap or media is executed.

Compiled rules are private cache locators. They are never TVBox subscription entries.
Only explicit, bounded public addresses are retained, never authentication fields.
"""

import json
import re
from urllib.parse import urlsplit

from discovery.drive import drive_class
from discovery.network import _address

from . import cms, proxy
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
    if parsed.path not in ("", "/", "/api.php/v1.vod", "/api.php/provide/vod", "/api.php/provide/vod/") and not re.fullmatch(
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


_NATIVE_PATHS = frozenset(("/api.php/v1.vod", "/api.php/provide/vod", "/api.php/provide/vod/"))
# Only plain explicit endpoint declarations, not opaque bootstraps, headers or
# private protocol parameters. Unknown fields must not silently be dropped.
_ENDPOINT_FIELDS = frozenset(("site", "url", "host", "apiDomain"))


def _plain_cms(source, data, endpoint):
    ext = data if data is not None else source.item.get("ext")
    if urlsplit(endpoint).path not in _NATIVE_PATHS or urlsplit(endpoint).scheme != "https":
        return False
    if any(isinstance(value, dict) and not set(value) <= _ENDPOINT_FIELDS
           for value in (source.item.get("ext"), ext)):
        return False
    if not isinstance(ext, (str, dict)):
        return False
    if any(source.item.get(k) for k in ("header", "headers", "cookie", "token", "authorization", "password", "playUrl")):
        return False
    route = proxy.inspect(source.item, rule=data)
    return not route["declared"] and not route["entryProxy"]


def compile_rule(source, data=None):
    """Select a previously captured public response, ignoring all other parameters."""
    _, endpoint = _inspect(source, data)
    if endpoint:
        if _plain_cms(source, data, endpoint):
            return {
                "version": 1, "family": "app.cms_cache", "endpoint": endpoint,
                "searchable": source.item.get("searchable", 1) not in (0, False, "0"),
            }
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
    native = isinstance(rule, dict) and rule.get("family") == "app.cms_cache"
    if not endpoint or _endpoint(endpoint) != endpoint:
        raise ValueError("Invalid App cache rule")
    if native:
        if (type(rule.get("searchable")) is not bool or urlsplit(endpoint).scheme != "https"
                or urlsplit(endpoint).path not in _NATIVE_PATHS
                or rule != {"version": 1, "family": "app.cms_cache", "endpoint": endpoint,
                            "searchable": rule.get("searchable")}):
            raise ValueError("Invalid App CMS cache rule")
    elif rule != {"version": 1, "family": "app.cache", "endpoint": endpoint}:
        raise ValueError("Invalid App cache rule")
    try:
        body = client.get(endpoint, web=urlsplit(endpoint).path == "/")
        status, count = _shape(body)
    except Failure as exc:
        status, count = exc.status, 0
    except (ValueError, RecursionError):
        status, count = "INVALID_DATA", 0
    if native and status in ("CATALOGUE_ONLY", "CATEGORIES_ONLY"):
        # Read only captured replies for the declared endpoint. A bootstrap,
        # denial or a different origin is never followed. Return no URLs as
        # playable: no item-level distribution permission or decoder evidence.
        site = {"type": 1, "api": endpoint, "searchable": rule["searchable"]}
        def read(url):
            if _address(url)[0] != _address(endpoint)[0] or urlsplit(url).path != urlsplit(endpoint).path:
                raise Failure("RESTRICTED")
            return body if url == endpoint else client.get(url, web=False)
        stages, _ = cms.probe(site, read, keyword)
        detail = stages.get("detail", {})
        stages["episode"] = {"status": "OK" if detail.get("episodes", 0) else "NO_ID",
                             "count": detail.get("episodes", 0)}
        for stage in stages.values():
            stage["offline"] = True
        # Preserve useful structure evidence while explicitly denying promotion.
        if stages.get("resolve", {}).get("direct"):
            stages["resolve"]["status"] = "DIRECT_UNVERIFIED"
        return stages, []
    return {"home": {"status": status, "count": count, "offline": True}}, []
