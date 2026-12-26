"""A one-hop, reviewed player frame for private Linux rules, never an open redirect.

The site, its upstream rule and the destination pattern are all bound. Only
episode URLs issued by the detail page are accepted. External scripts never
receive the host network. A browser candidate still needs media validation.
"""

import re
from urllib.parse import urljoin

from . import browser_video, web_rules
from .http import Failure
from .universal import fingerprint

_PAGE = "https://www.dora-video.cn/"
_PLAYER = "https://us-m3u8.urldwz.com"
_BINDING = "811dd98642a4e1e05d7d59b20e1f6b6802b908fcaf5890e4e2d0386bddb313c3"
_CONTAINER = '//div[contains(concat(" ", normalize-space(@class)," ")," embed-responsive ")]/iframe[@allowfullscreen and @src and not(@srcdoc)]/@src'
_GROUP = '//div[contains(concat(" ", normalize-space(@class)," ")," button-list ")]//a[@href]/@href'


def address(html):
    matches = web_rules._tree(html).xpath(_CONTAINER)
    if len(matches) != 1:
        return None
    link = matches[0].removesuffix("?")
    if not re.fullmatch(re.escape(_PLAYER) + r"/index\.php/play/[0-9]{1,8}\.html", link):
        return None
    return link


def episodes(detail, text):
    if not re.fullmatch(re.escape(_PAGE) + r"archives/[0-9]{1,10}/", detail):
        return []
    links = []
    for href in web_rules._tree(text).xpath(_GROUP)[:512]:
        try:
            link = urljoin(detail, href)
        except ValueError:
            continue
        if re.fullmatch(re.escape(detail) + r"\?action=get&p=[1-9][0-9]{0,3}", link) and link not in links:
            links.append(link)
    return links


def compile_rule(source, data):
    base = web_rules.compile_rule(source, data)
    if not base or source.id != "L12-S059" or fingerprint(base) != _BINDING:
        return None
    return dict(version=1, family="web.embed", profile="fullscreen", base=base, home=_PAGE, player=_PLAYER)


def probe(rule, client, index=0):
    if (
        not isinstance(rule, dict)
        or fingerprint(rule.get("base")) != _BINDING
        or rule
        != dict(
            version=1, family="web.embed", profile="fullscreen", base=rule["base"], home=_PAGE, player=_PLAYER
        )
    ):
        raise ValueError("Unreviewed embedded player")
    if type(index) is not int or not 0 <= index < 512:
        raise ValueError("Invalid episode")
    base = rule["base"]
    parser = web_rules._Static(
        base["id"],
        dict(api=base["profile"], searchable=base["searchable"]),
        dict(base["fields"], 主页url=_PAGE),
        client.scoped({_PAGE.rstrip("/")}, web=True),
    )
    stages = parser.stages
    parser.listing("home", "")
    category = parser.listing("category", "")
    parser.listing("search", "自然")
    for key in ("detail", "episode", "resolve", "manifest", "play"):
        stages[key] = {"status": "SKIPPED"}
    if parser.stopped or not category:
        return stages, []
    detail, title = next(iter(category.items()))
    parser.detail(detail, title)
    if parser.stopped or stages["detail"].get("status") != "OK":
        return stages, []
    t = web_rules._tree(parser.last)
    if not t.xpath('//a[@class="topnav-logo" and @href=$base]', base=_PAGE):
        stages["profile"] = {"status": "SITE_CHANGED"}
        return stages, []
    choices = episodes(detail, parser.last)
    stages["detail"]["episodes"] = len(choices)
    if index >= len(choices):
        stages["episode"] = {"status": "NO_EPISODE"}
        return stages, []
    text = parser._page("episode", "OK", choices[index])
    stages["resolve"] = {"status": "NO_FRAME", "direct": 0}
    if not text:
        return stages, []
    frame = address(text)
    if not frame:
        return stages, []
    stages["resolve"] = {"status": "FRAME_REFERENCE", "direct": 0, "count": 1}
    try:
        payload = client.scoped({_PLAYER}, web=True)(frame)
        links = browser_video.resolve(frame, payload, [_PLAYER])
    except Failure as exc:
        stages["resolve"]["status"] = exc.status
        return stages, []
    stages["resolve"].update(
        status="DIRECT_CANDIDATE" if links else "OFFLINE_DOM_NO_MEDIA", direct=len(links)
    )
    return stages, links
