"""Small static subset of the reviewed XBPQ / HBPQCAT / XYQHiker templates.

Only the caller's fetch function can request a page. Do not evaluate template
code, build custom headers, load a player, follow redirects or fetch episodes.
"""

import json
import re
from time import monotonic
from urllib.parse import quote, urljoin, urlsplit

from audit_tools import template_probe as template
from discovery.drive import drive_class
from discovery.network import _address
from discovery.public_urls import public_label

from .cms import _allowed, _elapsed, _error, _link, _text

_PHASES = ("home", "category", "search", "detail", "resolve")
_RESTRICTED = re.compile(r"(?i)\b(?:cookie|authorization|password|token|auth)\b")
_SKIP = re.compile(r"儿歌|童谣|歌谣|演唱会|登录|注册|授权|下载|磁力|(?i:music|karaoke)")
_REDIRECT = re.compile(
    r"(?is)<meta\b[^>]*http-equiv\s*=\s*['\"]?refresh|"
    r"(?:window\.)?location\s*(?:\.href\s*=|\.replace\(|=)"
)
_REMOVE = re.compile(r"(?is)<!--.*?(?:-->|$)|<(script|style)\b[^>]*>.*?(?:</\1\s*>|$)")


def _ok_label(value):
    return bool(value and _allowed(value) and not _SKIP.search(value))


def _base(sid, rule):
    pattern = rule.get("分类url") or rule["分类链接"]
    if not urlsplit(pattern).netloc:
        home = rule.get("主页url") or rule["首页推荐链接"]
        pattern = urljoin(home, pattern)
    category = template.category(sid, {**rule, "分类url": pattern})
    _group(sid, rule)
    root = _address(category)[0] + "/"
    if not template.safe_link(root, category):
        raise ValueError
    return root, category


def _group(sid, rule):
    if "分类名称替换词" in rule:
        groups = list(zip(rule.get("分类名称", "").split("&"), rule["分类名称替换词"].split("&")))
    else:
        groups = [c.partition("$")[::2] for c in rule["分类"].split("#")]
    selected = template.CHOICE.get(sid, groups[0][1])
    for name, ident in groups:
        if ident == selected and _ok_label(name):
            return ident, name
    raise ValueError


def _home(root, rule):
    if any(str(rule.get(k)) == "0" for k in ("首页", "是否开启获取首页数据")):
        return "DISABLED", None
    address = rule.get("主页url") or rule.get("首页推荐链接") or root
    link = template.safe_link(root, address)
    return ("OK", link) if link else ("RESTRICTED", None)


def _search(root, site, rule, keyword):
    if not keyword or str(site.get("searchable", 1)) == "0":
        return "DISABLED", None
    pattern = rule.get("搜索url") or rule.get("搜索链接") or rule.get("search_url")
    if not pattern or pattern == "{wd}":
        return "NO_TEMPLATE", None
    method = str(rule.get("搜索请求方式", rule.get("搜索方式", "GET")))
    if (
        method.upper() != "GET"
        or re.search("(?i);post|;put|;patch", pattern)
        or any(rule.get(k) for k in ("sea_PtBody", "POST请求数据", "搜索POST数据"))
    ):
        return "UNSUPPORTED_METHOD", None
    if (
        not public_label(keyword)
        or len(keyword) > 64
        or not _ok_label(keyword)
        or pattern.count("{wd}") != 1
        or "{wd}" in urlsplit(pattern).netloc
        or not re.fullmatch(r"[\w -]+", keyword)
    ):
        return "RESTRICTED", None
    path = pattern.removesuffix(";get").replace("{wd}", quote(keyword, safe=""))
    path = path.replace("{pg}", "1").replace("{page}", "1")
    if "{" in path or "}" in path or path.startswith("?"):
        return "UNSUPPORTED_TEMPLATE", None
    link = template.safe_link(root, path)
    return ("OK", link) if link else ("RESTRICTED", None)


def _selector(api, rule, phase):
    """Only adapt declared aliases to the pre-reviewed selector set."""
    if api != "csp_XYQHiker":
        label = {"home": "首页", "category": "分类", "search": "搜索"}[phase]
        selectors = dict(rule)
        for key in ("数组", "标题", "链接"):
            if rule.get(label + key):
                selectors[key] = rule[label + key]
        if "数组" not in selectors or "标题" not in selectors:
            return None
        return selectors
    if phase == "category":
        return rule if rule.get("分类列表数组规则") else None
    if phase == "search" and rule.get("搜索列表数组规则") == ".list-con&&.items":
        return {"分类列表数组规则": ".list-con&&.items", "分类片单标题": rule["搜索片单标题"]}
    if (
        phase == "home"
        and rule.get("首页列表数组规则") == "body&&.globalPicList"
        and rule.get("首页片单列表数组规则") == "li:has(img)"
    ):
        return {"分类列表数组规则": ".globalPicList&&li", "分类片单标题": rule["首页片单标题"]}
    return None


def _home_cards(rule, text, url):
    from lxml import html

    # The only reviewed alternative with a compound home selection. Do not
    # traverse song, dance or music sections. Never execute dynamic XPath.
    groups = rule.get("首页列表数组规则", "").removeprefix("body&&").split("||")
    tree = html.fromstring(text)
    rows = {}
    for name in (".pub-hotplay-main", ".pub-toy-play", ".pub-describe-story", ".pub-child-eduction"):
        if name not in groups:
            continue
        for a in tree.xpath(
            '//body//*[contains(concat(" ",normalize-space(@class)," "),$name)]//a[.//img]',
            name=" " + name[1:] + " ",
        ):
            link = template.safe_link(url, a.get("href"), True)
            label = template.clean(a.xpath("string((.//img)[1]/@alt)"))
            if link and _ok_label(label):
                rows.setdefault(link, label)
    return rows


def _items(api, rule, phase, text, url):
    if (
        api == "csp_XYQHiker"
        and phase == "home"
        and (rule.get("首页片单列表数组规则"), rule.get("首页片单标题"), rule.get("首页片单链接"))
        == ("a:has(img)", "img&&alt", "a&&href")
    ):
        return _home_cards(rule, text, url)
    selector = _selector(api, rule, phase)
    if selector is None:
        return None
    if phase == "home" and rule.get("首页片单列表数组规则") == "li:has(img)":
        from lxml import html

        tree = html.fromstring(text)
        for li in tree.xpath("//li[not(.//img)]"):
            li.drop_tree()
        text = html.tostring(tree, encoding="unicode")
    rows = template.listing(api, selector, text, url)
    return {link: title for link, title in rows.items() if _ok_label(title)}


def _links(rule, text, url):
    if rule.get("跳转播放链接"):
        return {}

    def candidates():
        if "播放列表" in rule:
            for group in template.pieces(text, rule.get("播放数组", "")):
                for part in template.pieces(group, rule["播放列表"]):
                    label = template.one(part, rule.get("播放标题", ">&&<"))
                    if _ok_label(label) and not template.SKIP.search(label):
                        yield template.one(part, rule.get("播放链接", 'href="&&"')), label
        elif rule.get("选集链接") in ("a&&href", "mip-search-video&&video-src"):
            from lxml import html

            tree = html.fromstring(text)
            if rule["选集链接"] == "a&&href":
                anchors = tree.xpath(
                    '//*[@id="leftTabBox"]//*[contains(concat(" ",normalize-space(@class)," ")," numList ")]//li/a[@href]'
                )
                if str(rule.get("是否反转选集序列")) == "1":
                    anchors.reverse()
                for a in anchors:
                    if _ok_label(a.text_content().strip()):
                        yield a.get("href"), a.text_content().strip()
            else:
                for src in tree.xpath(
                    '//body//*[contains(concat(" ",normalize-space(@class)," ")," video ")]//mip-search-video/@video-src'
                ):
                    yield src, ""

    links = {}
    for value, label in candidates():
        link = template.safe_link(url, value)
        if link and link != url and _link(link) and not _SKIP.search(link):
            links.setdefault(link, label)
    return links


class WebRule:
    """One reviewed template and one scoped transport, driven by Spider methods."""

    def __init__(self, sid, site, rule, fetch):
        self.stages = {}
        self.episode_names = {}
        self.stopped = False
        self.fetch = fetch
        self.site = site
        self.rule = rule
        self.api = site["api"]
        if (
            site.get("type", 3) != 3
            or self.api not in template.APIS
            or drive_class(site)
            or not _allowed(_text(site.get("name")))
            or drive_class({"ext": rule})
            or any(site.get(k) for k in ("headers", "cookie", "token", "authorization", "password"))
            or _RESTRICTED.search(json.dumps(rule, ensure_ascii=False))
        ):
            raise ValueError
        self.root, self.category = _base(sid, rule)
        self.group = _group(sid, rule)

    def _page(self, phase, status, url):
        if not url or self.stopped:
            self.stages[phase] = {"status": status if not url else "SKIPPED"}
            return ""
        start = monotonic()
        text = ""
        try:
            raw = self.fetch(url)
            if not isinstance(raw, bytes) or len(raw) > template.LIMIT:
                status = "SIZE_LIMIT"
            else:
                body = raw.decode("utf-8-sig", errors="replace")
                if template.BLOCK.search(body):
                    status = "CHALLENGE"
                elif _REDIRECT.search(body) and (
                    len(body) < 2048 or re.search(r"(?i)<meta[^>]*http-equiv\s*=\s*['\"]?refresh", body)
                ):
                    status = "REDIRECT_SCRIPT"
                else:
                    text = _REMOVE.sub("", body).strip()
                    if not text:
                        status = "EMPTY"
        except Exception as exc:  # noqa: BLE001 - arbitrary transport errors must stay private
            status = _error(exc)
        self.stages[phase] = {"status": status, "count": 0, "ms": _elapsed(start)}
        self.stopped = status in {
            "CHALLENGE",
            "AUTH_REQUIRED",
            "BLOCKED",
            "HTTP_401",
            "HTTP_403",
            "HTTP_429",
            "HTTP_451",
        }
        return text

    def listing(self, phase, keyword=""):
        try:
            if phase == "home":
                status, url = _home(self.root, self.rule)
            elif phase == "category":
                status, url = "OK", self.category
            else:
                status, url = _search(self.root, self.site, self.rule, keyword)
            text = self._page(phase, status, url)
            if text:
                rows = _items(self.api, self.rule, phase, text, url)
                if rows:
                    self.stages[phase]["count"] = len(rows)
                    return rows
                self.stages[phase]["status"] = "NO_SELECTOR" if rows is None else "EMPTY"
        except (KeyError, ValueError, TypeError, AttributeError, IndexError, RecursionError):
            self.stages[phase] = {"status": "INVALID_DATA"}
        return {}

    def detail(self, detail, title):
        text = self._page("detail", "OK", detail)
        if not text:
            return []
        headings = re.findall(r"(?is)<(?:title|h1)\b[^>]*>(.*?)</(?:title|h1)>", text)
        if not any(title in template.clean(h) for h in headings):
            self.stages["detail"]["status"] = "DETAIL_MISMATCH"
            return []
        start = monotonic()
        self.stages["detail"]["count"] = 1
        try:
            self.episode_names = _links(self.rule, text, detail)
        except (KeyError, ValueError, TypeError, AttributeError, IndexError, RecursionError):
            self.stages["resolve"] = {"status": "INVALID_DATA"}
            return []
        self.stages["detail"]["episodes"] = len(self.episode_names)
        links = list(self.episode_names)[:8]
        direct = sum(self.direct(link) for link in links)
        status = "OK" if direct else ("NEEDS_PARSE" if links else "EMPTY")
        self.stages["resolve"] = {
            "status": status,
            "count": len(links),
            "direct": direct,
            "ms": _elapsed(start),
        }
        return links

    @staticmethod
    def direct(link):
        return bool(template.MEDIA.search(urlsplit(link).path))

    def player(self, value):
        return value, self.direct(value)


def probe(sid: str, site: dict, rule: dict, fetch, keyword: str) -> tuple[dict, list[str]]:
    """Use the Python Spider. No media requests or dynamic rule execution."""
    from .rule_spider import probe_web

    return probe_web(sid, site, rule, fetch, keyword)
