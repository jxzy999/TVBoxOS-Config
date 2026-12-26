"""Private static web plans for the Unix review queue. Never execute player code."""

import re
from urllib.parse import urlsplit

from audit_tools import template_probe as template

from . import web
from .http import allowed

# Keep only fields consumed by the reviewed implementation. No request headers,
# arbitrary XPath, script bodies, or form payloads are copied to the plan.
_FIELDS = set(
    """分类url 分类链接 分类 分类名称 分类名称替换词 主页url 首页推荐链接 首页 是否开启获取首页数据
    搜索url 搜索链接 search_url 搜索请求方式 搜索方式 数组 标题 链接 分类列表数组规则
    分类Json数据二次截取 分类片单标题 分类片单链接 分类片单链接加前缀 搜索列表数组规则
    搜索片单标题 首页列表数组规则 首页片单列表数组规则 首页片单标题 首页片单链接
    播放列表 播放数组 播放标题 播放链接 选集链接 是否反转选集序列""".split()
) | {phase + key for phase in ("首页", "分类", "搜索") for key in ("数组", "标题", "链接")}
_DETAIL = re.compile(r"/(?:voddetail|index\.php/vod/detail/id)/(\d{1,12})\.html")
_OPAQUE = re.compile(rb'\bvar\s+player_\w+\s*=\s*\{[^{}]{0,500}?"encrypt"\s*:\s*"?[1-9]')


def matches(source):
    api = source.item.get("api")
    return source.kind == "sites" and isinstance(api, str) and api in template.APIS


def compile_rule(source, data=None):
    """data is the verified external ext document, if the template is not inline."""
    site = source.item
    if not matches(source):
        return None
    selectors = site.get("ext") if isinstance(site.get("ext"), dict) else data
    if not isinstance(selectors, dict):
        return None
    try:
        check = web.WebRule(source.id, site, selectors, None)
    except (KeyError, ValueError, TypeError, AttributeError, IndexError, RecursionError):
        return None
    fields = {k: v for k, v in selectors.items() if k in _FIELDS and type(v) in (str, int, bool)}
    if any(selectors.get(k) for k in ("sea_PtBody", "POST请求数据", "搜索POST数据")):
        fields["搜索请求方式"] = "POST"
    if selectors.get("跳转播放链接"):
        fields["跳转播放链接"] = True
    return dict(
        version=1,
        family="web.public",
        id=source.id,
        profile=site["api"],
        endpoint=check.root,
        searchable=int(str(site.get("searchable", 1)) != "0"),
        fields=fields,
    )


def _tree(text):
    from lxml import etree, html

    try:
        return html.fromstring(text)
    except (ValueError, etree.ParserError, etree.XMLSyntaxError):
        return html.Element("html")


def _cards(text, base):

    rows = {}
    for a in _tree(text).xpath("//a[@title and @href and @class]"):
        if not {"hl-item-thumb", "stui-vodlist__thumb"}.intersection(a.get("class").split()):
            continue
        title = template.clean(a.get("title"))
        url = template.safe_link(base, a.get("href"))
        if url and _DETAIL.fullmatch(urlsplit(url).path) and not urlsplit(url).query and web._ok_label(title):
            rows.setdefault(url, title)
    return rows


def _episodes(text, detail):
    match = _DETAIL.fullmatch(urlsplit(detail).path)
    if not match:
        return []
    path = re.compile(r"/vodplay/" + match[1] + r"-\d+-\d+\.html")
    rows = {}
    for a in _tree(text).xpath("//a[@href]"):
        url = template.safe_link(detail, a.get("href"))
        if (
            url
            and not urlsplit(url).query
            and path.fullmatch(urlsplit(url).path)
            and web._ok_label(a.text_content())
        ):
            rows.setdefault(url, None)
    return list(rows)


class _Static(web.WebRule):
    def _page(self, phase, status, url):
        text = super()._page(phase, status, url)
        self.last = text
        return text

    def listing(self, phase, keyword=""):
        rows = super().listing(phase, keyword)
        if phase == "home" and self.api == "csp_HBPQCAT" and self.stages[phase]["status"] == "NO_SELECTOR":
            rows = _cards(self.last, self.root)
            if rows:
                self.stages[phase].update(status="OK", count=len(rows))
        return rows

    def detail(self, detail, title):
        urls = super().detail(detail, title)
        if (
            self.api == "csp_HBPQCAT"
            and not urls
            and self.stages["detail"]["status"] == "OK"
            and not self.rule.get("跳转播放链接")
        ):
            urls = _episodes(self.last, detail)
            if urls:
                self.stages["detail"]["episodes"] = len(urls)
                self.stages["resolve"] = dict(status="NEEDS_PARSE", count=len(urls), direct=0)
        return urls


def probe(rule, client, keyword=""):
    """Inspect one same-origin episode. A page, iframe or opaque player is never a stream."""
    if rule.get("family") != "web.public" or rule.get("version") != 1:
        raise ValueError("Unsupported web plan")
    site = {"api": rule["profile"], "searchable": rule["searchable"]}
    parser = _Static(rule["id"], site, rule["fields"], None)
    if parser.root != rule["endpoint"]:
        raise ValueError("Changed template origin")
    fetch = client.scoped({parser.root.rstrip("/")}, web=True)
    opaque = False

    def read(url):
        nonlocal opaque
        raw = fetch(url)
        opaque = bool(_OPAQUE.search(raw))
        return raw

    parser.fetch = read
    stages = parser.stages
    pages = {phase: parser.listing(phase, keyword) for phase in ("home", "category", "search")}
    chosen = next((pages[k] for k in ("category", "home", "search") if pages[k]), {})
    if parser.stopped or not chosen:
        for phase in ("detail", "resolve"):
            stages[phase] = dict(status="SKIPPED" if parser.stopped else "NO_ID", count=0)
        return stages, []
    urls = parser.detail(*next(iter(chosen.items())))
    stages.setdefault("resolve", dict(status="SKIPPED", count=0))
    direct = [u for u in urls if parser.direct(u) and allowed(u)]
    if direct or not urls:
        return stages, direct
    opaque = False
    text = parser._page("episode", "OK", urls[0])
    if not text:
        if opaque and stages["episode"]["status"] == "EMPTY":
            stages["resolve"]["status"] = "OPAQUE_PLAYER"
        return stages, []
    page = _tree(text)
    for src in page.xpath("//video/@src | //video/source/@src"):
        link = template.safe_link(urls[0], src)
        if link and allowed(link) and parser.direct(link) and link not in direct:
            direct.append(link)
    if direct:
        stages["resolve"].update(status="OK", direct=len(direct))
    elif opaque:
        stages["resolve"]["status"] = "OPAQUE_PLAYER"
    elif page.xpath("//iframe[@src]"):
        stages["resolve"]["status"] = "IFRAME"
    return stages, direct
