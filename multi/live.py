"""Keep public live subscription references separate. Never fetch a playlist or stream."""

from urllib.parse import urljoin, urlsplit

from .documents import label
from .sites import PRIVATE_KEYS, dependency
from .urls import canon


def playlist(value, base=""):
    if not isinstance(value, str) or not value.strip() or value.startswith("//"):
        return ""
    try:
        raw = urljoin(base, value.strip())
        path = urlsplit(raw).path
        if path.lower().endswith(".m3u") and raw.endswith(".m3u"):
            # The document crawler forbids playlists. This mode only publishes a reference.
            c = canon(raw[:-4] + ".txt")
            return c[:-4] + ".m3u" if c.endswith(".txt") else ""
        if path.lower().endswith(".txt"):
            return canon(raw)
    except (TypeError, ValueError, UnicodeError):
        pass
    return ""


def references(cfg):
    result = {}
    for item in cfg.live:
        if str(item.get("type", 0)) != "0" or any(item.get(k) for k in ("jar", "ext", "proxy", "channels")):
            continue
        if any(v for k, v in item.items() if PRIVATE_KEYS.match(k)):
            continue
        if any(dependency(item)):
            continue
        url = playlist(item.get("url") or item.get("api"), cfg.base)
        if url and playlist(url) == url:
            result[url] = label(item.get("name"), label(urlsplit(url).hostname, "直播订阅", 28), 30)
    return result
