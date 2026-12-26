"""Recognise OTT playlists which a CSP entry presents as video on demand.

This adapter has no plugin runtime. The public input is the list URL. Only the
stable list itself can become a native X3 live entry, never its redirect targets.
"""

import re
from urllib.parse import urlsplit

from discovery.drive import drive_class
from discovery.public_urls import public_label

from . import channels
from .http import allowed

FAMILY = "live.m3u"
_OPERATIONS = {"home": "m3u", "category": "group-title", "play": "native-live"}


def create(name, url):
    if (
        not public_label(name)
        or not channels._name(name)
        or not allowed(url)
        or drive_class({"url": url})
        or channels.AUDIO.search(name)
    ):
        raise ValueError("Invalid live playlist")
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.port
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.m3u", parts.path)
    ):
        raise ValueError("Unsupported live playlist location")
    return dict(version=1, family=FAMILY, name=name, endpoint=url, operations=_OPERATIONS.copy())


def compile_rule(source, data=None):
    item = source.item
    if (
        source.kind != "sites"
        or item.get("type") != 3
        or item.get("api") != "csp_HBOttLiveCAT"
        or drive_class(item)
        or channels._protected(item)
        or set(item) - {"key", "name", "type", "api", "playerType", "ext"}
    ):
        return None
    try:
        return create(item["name"], item["ext"])
    except (KeyError, ValueError):
        return None


def native(rule):
    if (
        type(rule) is not dict
        or type(rule.get("version")) is not int
        or rule != create(rule.get("name"), rule.get("endpoint"))
    ):
        raise ValueError("Invalid live operations")
    return dict(name=rule["name"], type=0, url=rule["endpoint"], playerType=2)


def inspect(rule, client):
    item = native(rule)

    def read(url, limit):
        if url != item["url"]:
            raise ValueError("Unexpected secondary request")
        return client.get(url, limit=limit)

    groups, blocked = channels._load(item, "", read)
    if blocked:
        raise ValueError("Playlist requires custom headers")
    return groups


def probe(rule, client, keyword=""):
    """Resolve group membership and count distinct routes, excluding diagnostic clips."""
    groups = inspect(rule, client)
    routes = set()
    clips = set()
    for group, bucket in groups.items():
        for (title, _), links in bucket.items():
            if group == "列表更新时间":
                continue
            if "测试" in title or "测试" in group:
                clips.update(links)
                continue
            if channels.AUDIO.search(group + title) or channels.PRIVATE.search(title):
                continue
            routes.update(link for link in links if allowed(link))
    count = sum(map(len, groups.values()))
    stages = dict(
        home=dict(status="OK" if count else "EMPTY", count=count),
        category=dict(status="OK" if groups else "EMPTY", count=len(groups)),
        search=dict(status="NOT_APPLICABLE"),
        detail=dict(status="NOT_APPLICABLE"),
        resolve=dict(status="LIST_ONLY" if routes else "NO_ROUTE", count=len(routes), tests=len(clips)),
    )
    # A channel name, test clip or a redirect is insufficient evidence of live playback.
    return stages, []
