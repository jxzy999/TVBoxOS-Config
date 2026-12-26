"""Import TVBox JSON as data. Only index/config documents enter the fetch queue."""

import json
import re
import time
from collections import deque
from urllib.parse import unquote, urljoin, urlsplit

from .drive import drive_class
from .network import _CODE, _address


_CLASS = re.compile(r"csp_[\w.$]+")
_UNSAFE = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")


def _document(data):
    """Drop JSONC comments, then trailing commas, without touching quoted strings."""
    text = data.decode("utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    tokens = []
    start = i = 0
    while i < len(text):
        if text[i] == '"':
            _, i = json.decoder.scanstring(text, i + 1)
            continue
        if text.startswith(("//", "/*"), i):
            tokens.append(text[start:i])
            tokens.append(" ")
            if text[i + 1] == "/":
                i = text.find("\n", i + 2)
                if i < 0:
                    i = len(text)
            else:
                i = text.find("*/", i + 2)
                if i < 0:
                    raise ValueError("Unterminated comment")
                i += 2
            start = i
        else:
            i += 1
    tokens.append(text[start:])
    text = "".join(tokens)
    # A comma inside a string can also precede a closing bracket.
    text = re.sub(r'"(?:[^"\\]|\\.)*"|,\s*(?=[]}])',
                  lambda m: m[0] if m[0].startswith('"') else "", text)
    return json.loads(text)


def _text(value, limit=160):
    if not isinstance(value, str) or len(value) > limit or _UNSAFE.search(value):
        raise ValueError("Invalid text field")
    value = value.strip()
    if not value or "proxy://" in value:
        raise ValueError("Missing or unsupported field")
    return value


def _number(value, choices):
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,4}", value):
        value = int(value)
    if type(value) is not int or value not in choices:
        raise ValueError("Invalid numeric field")
    return value


def _strings(values):
    if not isinstance(values, list):
        raise ValueError("Expected list")
    return list(dict.fromkeys(_text(x) for x in values))


def _url(base, value):
    raw = _text(value, 4096)
    parts = urlsplit(raw)
    if (parts.scheme and not parts.netloc or raw.startswith(("#", "///"))
            or (not raw.isascii() and "/" not in raw and "." not in raw)
            or "://" in parts.path or ";md5;" in raw
            or any(c in raw for c in ('\\', '|', '"', '<', '>'))):
        raise ValueError("Unsupported address")
    parts = urlsplit(urljoin(base, raw))
    if not parts.netloc.isascii():
        parts = parts._replace(netloc=parts.netloc.encode("idna").decode("ascii"))
    url = parts._replace(fragment="").geturl()
    if len(url) > 4096:
        raise ValueError("URL too long")
    _address(url)
    return url


class _Policy:
    def __init__(self, client, allow_plugins, observations):
        self.client = client
        self.plugins = allow_plugins is True
        self.observations = observations

    def link(self, base, raw, *, plugin=False):
        url = _url(base, raw)
        if not self.client.allowed(url):
            self.observations.setdefault(url, "config-review")
            raise ValueError("Unapproved origin")
        if _CODE.search(unquote(url)) and not (self.plugins and plugin):
            self.observations.setdefault(url, "config-unsupported")
            raise ValueError("Plugin not permitted")
        return url

    def jar(self, base, value):
        path, sep, digest = _text(value, 4096).partition(";md5;")
        url = self.link(base, path, plugin=True)
        if sep and not re.fullmatch(r"[0-9a-fA-F]{32}", digest):
            if not digest.startswith(("https://", "http://", "./", "../", "/")):
                raise ValueError("Invalid checksum")
            digest = self.link(base, digest)
        return url + sep + digest

    def extension(self, base, ext):
        # Reject opaque blobs, inline rules, headers and credentials. An object may
        # contain only explicit resource references, each checked independently.
        if isinstance(ext, dict):
            if not ext.keys() <= {"url", "api", "host", "site", "siteUrl", "json", "config"}:
                raise ValueError("Unsupported extension object")
            return {k: self.link(base, v, plugin=True) for k, v in ext.items()}
        value = _text(ext, 4096)
        if not (value.startswith(("https://", "http://", "./", "../", "/"))
                or re.fullmatch(r"[\w./-]+\.[a-zA-Z0-9]{1,8}", value)):
            raise ValueError("Unsupported extension")
        return self.link(base, value, plugin=True)

    def entry(self, kind, item, base, spider):
        if not isinstance(item, dict):
            raise ValueError("Expected an object")
        if kind == "parses":
            parser = dict(name=_text(item.get("name")), type=_number(item.get("type", 0), (0, 1)),
                          url=self.link(base, item.get("url")))
            if "ext" in item:
                ext = item["ext"]
                if not isinstance(ext, dict):
                    raise ValueError("Invalid parser extension")
                if "flag" in ext:
                    parser["ext"] = {"flag": _strings(ext["flag"])}
            return parser

        if drive_class(item):
            raise ValueError("网盘授权类，单独归档")
        live = kind == "lives"
        if live:
            api = _text(item.get("api") or item.get("url"), 4096)
            typ = _number(item.get("type", 3 if _CODE.search(api) else 0), (0, 3))
            result = {"name": _text(item.get("name", "直播")), "type": typ}
        else:
            key = _text(item.get("key"))
            typ = _number(item.get("type"), (0, 1, 3, 4))
            api = _text(item.get("api"), 4096)
            result = {"name": _text(item.get("name", key)), "key": key, "type": typ}
            for field in ("searchable", "quickSearch", "filterable", "changeable"):
                if field in item:
                    result[field] = _number(item[field], (0, 1))
            if "categories" in item:
                result["categories"] = _strings(item["categories"])
            if item.get("playUrl"):
                result["playUrl"] = self.link(base, item["playUrl"])

        if typ == 3:
            if not self.plugins:
                dependency = (item.get("jar") or spider) if _CLASS.fullmatch(api) else api
                if isinstance(dependency, str):
                    link = self.link(base, dependency.partition(";md5;")[0])
                    self.observations.setdefault(link, "config-unsupported")
                raise ValueError("Plugins disabled")
            if _CLASS.fullmatch(api):
                result["api"] = api
                result["jar"] = self.jar(base, item.get("jar") or spider)
            elif re.search(r"\.(?:js|py)(?:\?|$)", api):
                result["api"] = self.link(base, api, plugin=True)
                if item.get("jar"):
                    result["jar"] = self.jar(base, item["jar"])
            elif live and item.get("url"):
                result["jar"] = self.jar(base, item.get("jar") or spider)
            else:
                raise ValueError("Unsupported plugin")
        elif item.get("jar") or _CLASS.fullmatch(api):
            raise ValueError("Unexpected plugin")

        if live:
            if typ == 0 or item.get("url"):
                result["url"] = self.link(base, item.get("url") or api, plugin=typ == 3)
            if item.get("ua"):
                ua = _text(item["ua"], 512)
                if ua.isascii() and "://" not in ua:
                    result["ua"] = ua
            if item.get("epg"):
                try:
                    result["epg"] = self.link(base, item["epg"])
                except ValueError:
                    pass  # An optional guide can't block an approved channel list.
        elif typ != 3:
            result["api"] = self.link(base, api)
        if item.get("ext") not in (None, ""):
            result["ext"] = self.extension(base, item["ext"])
        if "playerType" in item:
            result["playerType"] = _number(item["playerType"], (-1, 0, 1, 2))
        if "timeout" in item:
            result["timeout"] = _number(item["timeout"], range(0, 121))
        return result

    def config(self, doc, base):
        if not isinstance(doc, dict):
            return None
        clean = {}
        for kind in ("sites", "lives", "parses"):
            entries = doc.get(kind, [])
            if not isinstance(entries, list):
                return None
            clean[kind] = []
            for item in entries:
                try:
                    clean[kind].append(self.entry(kind, item, base, doc.get("spider")))
                except ValueError:
                    continue
        if not clean["sites"] and not clean["lives"]:
            return None
        if "flags" in doc:
            try:
                clean["flags"] = _strings(doc["flags"])
            except ValueError:
                pass
        return clean


def filter_record(record, client, allow_plugins):
    """Recheck the entire index path and rebuild the allowlisted payload on every read."""
    policy = _Policy(client, allow_plugins, {})
    if not isinstance(record, dict) or not isinstance(record.get("chain", []), list):
        return None
    try:
        root = record["root"]
        policy.link("", root)
        chain = [policy.link("", url) for url in record.get("chain", [])]
        url = policy.link("", record["url"])
        entry = _address(policy.link("", record.get("entry", url)))[1]
        name = _text(record["name"])
        checked = record["checked"]
    except (ValueError, KeyError):
        return None
    config = policy.config(record.get("config"), url)
    if not config or type(checked) is not int or checked < 0:
        return None
    return dict(root=root, chain=chain, entry=entry, url=url, name=name, checked=checked, config=config)


def collect(settings, client, observations):
    """Breadth-first walk. Failures and redirects count against the per-sync request budget."""
    policy = _Policy(client, settings.allow_plugins, observations)
    pending, seen, fetched = deque(), set(), set()
    records = []
    remaining = settings.max_configs

    def enqueue(base, raw, name, path, depth):
        try:
            url = policy.link(base, raw)
            label = _text(name) if name else urlsplit(url).hostname
        except ValueError:
            return False
        key = _address(url)[1]
        if key not in seen:
            seen.add(key)
            if depth > settings.max_depth:
                observations[url] = "config-depth"
            elif len(pending) >= remaining:
                observations[url] = "config-deferred"
            else:
                pending.append((url, label, path, depth, raw if not path else path[0]))
        return True

    for root in settings.upstreams:
        enqueue("", root, "", [], 0)
    while pending and remaining:
        url, name, path, depth, root = pending.popleft()
        if _address(url)[1] in fetched:
            continue
        remaining -= 1
        try:
            data, final, _ = client.get(url)
            final = policy.link("", final)
        except (ValueError, OSError):
            observations[url] = "config-unavailable"
            continue
        key = _address(final)[1]
        if key in fetched:
            observations[url] = "config-duplicate"
            continue
        fetched.add(key)
        seen.add(key)
        try:
            doc = _document(data)
        except (ValueError, RecursionError, OverflowError):
            observations[url] = "config-invalid"
            continue
        if not isinstance(doc, dict):
            observations[url] = "config-unsupported"
            continue
        trail = (path + [url] if path else [root]) + ([final] if final != url else [])
        status = "config-unsupported"
        if "urls" in doc or "storeHouse" in doc:
            status = "config-invalid"
            for field in ("urls", "storeHouse"):
                children = doc.get(field)
                if not isinstance(children, list):
                    continue
                for child in children:
                    if isinstance(child, dict):
                        raw = child.get("url") or child.get("api") or child.get("sourceUrl")
                        label = child.get("name") or child.get("sourceName")
                    else:
                        raw, label = child, ""
                    if enqueue(final, raw, label, trail, depth + 1):
                        status = "config-index"
        if "sites" in doc or "lives" in doc:
            config = policy.config(doc, final)
            if config:
                records.append(dict(root=trail[0], chain=trail[1:-1], entry=_address(url)[1], url=final, name=name,
                                    checked=int(time.time()), config=config))
                status = "config-ok"
            elif status != "config-index":
                status = "config-filtered"
        observations[_address(url)[1]] = status
    return records
