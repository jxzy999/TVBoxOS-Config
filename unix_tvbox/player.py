"""Select a sample from the available public video routes and preserve failures."""

import re
from urllib.parse import urlsplit

from audit_tools.stage import sha
from audit_tools.unix_manifest import LIVE_HOSTS, VOD_HOSTS

from . import media
from .http import allowed
from .prefetch import origin

VIDEO_HOSTS = (
    VOD_HOSTS
    | LIVE_HOSTS
    | {
        "vip.dytt-live.com",
        "tyyszywvod1.com",
        "v.lzv41.com",
        "play.modujx15.com",
        "vip.ffzy-online1.com",
        "vod1.maowushi.com",
        "play.modujx17.com",
        "svip.ryiplay18.com",
    }
)

CDN = {
    "v15.rstu6.com": {"https://snv15.tscjzy.com"},
    "v15.qqqrst.com": {"https://snv15.tscjzy.com", "https://yyv15.qwe132456.cc"},
    "b3.bdzybf22.com": {"https://tsb3.bdzybf22.com"},
}


def candidates(urls, hosts):
    """Eligible direct links only. A UTF-8 episode name is a normal path part."""
    eligible = []
    for url in dict.fromkeys(urls):
        if not allowed(url):
            continue
        p = urlsplit(url)
        if (
            p.hostname not in hosts
            or p.scheme != "https"
            or p.query
            or p.port not in (None, 443)
            or not re.fullmatch(r"/[A-Za-z0-9_./\u3400-\u9fff-]+\.(?:m3u8|mp4|ts)", p.path, re.I)
            or ".." in p.path
        ):
            continue
        eligible.append(url)
    eligible.sort(key=lambda v: not v.lower().endswith(".m3u8"))
    return eligible


def sample(urls, client, seconds, hosts, decode, maximum):
    eligible = candidates(urls, hosts)
    if not eligible:
        return {"manifest": {"status": "NO_APPROVED_MEDIA"}, "play": {"status": "SKIPPED"}}, []
    observations = []
    chosen = None
    for url in eligible[:maximum]:
        cdn = CDN.get(urlsplit(url).hostname, set())
        test = media.check(url, client.scoped({origin(url), *cdn}), seconds, decode, cdn=cdn)
        observations.append({"mediaHash": sha(url.encode()), **test})
        if not chosen or test["manifest"]["status"] in {"OK", "DIRECT"}:
            chosen = test
        if test["play"]["status"] == "OK" or (not decode and test["manifest"]["status"] == "OK"):
            break
        if test["manifest"]["status"] in ("HTTP_403", "HTTP_401", "HTTP_429", "ENCRYPTED"):
            break
    return chosen, observations
