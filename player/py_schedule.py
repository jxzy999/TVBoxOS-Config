"""Read-only TVBox-compatible Python Spider for an explicitly reviewed live schedule.

Only injected Linux host I/O. No plugin code in the rule, automatic networking,
accounts, redirects, page scripts or access-controlled streams. The subscription
pipeline and the Android build do not consume this draft.
"""

import hashlib
import json
import re
from urllib.parse import urlsplit

HOST = "d54a8308c418d5f021c41cd556f876f00b8732200f378b0c72a4b0b378bce3e8"
MEDIA = "add2d0fe1e2106fc8e377ae699371cc8db9946455a51d49a5d706949cc988325"
GROUPS = (("hot", "热门"), ("1", "足球"), ("2", "篮球"))
LIMIT = 2 * 1024 * 1024


def _digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _origin(value):
    return isinstance(value, str) and re.fullmatch(r"https://(?:[a-z0-9-]+\.){1,5}[a-z]{2,16}", value)


def create(origin):
    if not _origin(origin) or _digest(origin[8:]) != HOST:
        raise ValueError("Unreviewed service")
    return dict(
        version=1,
        family="public.schedule",
        origin=origin,
        operations={
            "category": "/api/v1/schedule?type={group}&page=1&size=30",
            "detail": "/api/v1/room/{room}",
            "player": "live.current",
            "mediaHash": MEDIA,
        },
        groups=[dict(type_id=k, type_name=v) for k, v in GROUPS],
        searchable=False,
    )


def validate(rule):
    if (
        type(rule) is not dict
        or type(rule.get("version")) is not int
        or rule.get("searchable") is not False
        or rule != create(rule.get("origin"))
    ):
        raise ValueError("Invalid schedule")
    return rule


def _room(value):
    return str(value) if type(value) in (str, int) and re.fullmatch(r"[1-9][0-9]{0,11}", str(value)) else ""


def _name(text):
    if not isinstance(text, str) or any(c in text for c in "$#|<>\\\0") or "://" in text:
        return ""
    label = " ".join(text.split())
    return label if 0 < len(label) <= 80 else ""


def _link(url):
    if (
        type(url) is not str
        or not 1 <= len(url) < 480
        or not re.fullmatch(r"https://[a-z0-9.-]+/[a-zA-Z0-9._/-]+[.]m3u8", url)
        or ".." in url
        or "//" in url[8:]
    ):
        return ""
    host = urlsplit(url).hostname
    return url if host and _digest(host) == MEDIA else ""


class Spider:
    def __init__(self, fetch):
        if not callable(fetch):
            raise ValueError("Scoped transport required")
        self.fetch = fetch
        self.destroy()

    def getName(self):
        return "公开赛程"

    def getDependence(self):
        return []

    def init(self, extend):
        self.destroy()
        if not isinstance(extend, str) or len(extend) > 4096:
            raise ValueError("Rule too large")
        self.rule = validate(json.loads(extend))

    def _data(self, op, **args):
        u = self.rule["origin"] + self.rule["operations"][op].format(**args)
        raw = self.fetch(u)
        if not isinstance(raw, bytes) or not 0 < len(raw) <= LIMIT:
            raise ValueError("Invalid response")
        obj = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(obj, dict) or str(obj.get("code")) != "200":
            raise ValueError("Unavailable feed")
        return obj["data"]

    def homeContent(self, filter):
        return {"class": [dict(row) for row in self.rule["groups"]], "list": []}

    def homeVideoContent(self):
        return self.categoryContent("hot", "1", False, {})

    def categoryContent(self, tid, pg, filter, extend):
        if tid not in dict(GROUPS) or str(pg) != "1" or extend not in (None, {}, ""):
            raise ValueError("Unknown group")
        self.live.clear()
        self.urls.clear()
        feed = self._data("category", group=tid)
        if not isinstance(feed, list) or len(feed) > 64:
            raise ValueError("Unexpected schedule")
        online = set()
        for match in feed:
            if not isinstance(match, dict) or match.get("status") != "live":
                continue
            teams = [_name(match.get(k)) for k in ("home_team", "away_team")]
            if not all(teams):
                continue
            people = match.get("archors")
            people = people if isinstance(people, list) else []
            for signal in [match.get("archor")] + people[:64]:
                if not isinstance(signal, dict) or signal.get("status") != "online":
                    continue
                room = _room(signal.get("room_id"))
                if not room:
                    continue
                online.add(room)
                url = _link(signal.get("stream_url"))
                if not url:
                    continue
                label = " VS ".join(teams)
                if len(label) > 128:
                    continue
                self.live.setdefault(room, (label, url))
        self.stats = dict(scheduled=len(feed), online=len(online), candidates=len(self.live))
        return dict(
            page=1, list=[dict(vod_id=k, vod_name=value[0], vod_pic="") for k, value in self.live.items()]
        )

    def searchContent(self, key, quick, pg="1"):
        return {"list": []}

    def detailContent(self, ids):
        if (
            not isinstance(ids, (list, tuple))
            or len(ids) != 1
            or not isinstance(ids[0], str)
            or ids[0] not in self.live
        ):
            raise ValueError("Choose a listed live room")
        room = ids[0]
        label, expected = self.live[room]
        self.urls.pop(room, None)
        obj = self._data("detail", room=room)
        if not isinstance(obj, dict):
            raise ValueError("Invalid room")
        info = obj.get("room_info")
        signals = obj.get("signals")
        if (
            not isinstance(info, dict)
            or _room(info.get("room_id")) != room
            or info.get("broadcast_status") != "live"
            or not isinstance(signals, list)
        ):
            return {"list": []}
        current = [v for v in signals[:64] if isinstance(v, dict) and v.get("is_current") is True]
        if len(current) != 1:
            return {"list": []}
        row = current[0]
        if (
            _room(row.get("room_id")) != room
            or row.get("status") != "online"
            or _link(row.get("stream_url")) != expected
        ):
            return {"list": []}
        self.urls[room] = expected
        return {
            "list": [dict(vod_id=room, vod_name=label, vod_play_from="x3_live", vod_play_url="直播$" + room)]
        }

    def playerContent(self, flag, id, vipFlags):
        if flag != "x3_live" or not isinstance(id, str) or id not in self.urls:
            raise ValueError("Unconfirmed room")
        return {"parse": 0, "jx": 0, "url": self.urls[id]}

    def localProxy(self, params):
        return None

    def destroy(self):
        self.rule = {}
        self.live = {}
        self.urls = {}
        self.stats = {}
