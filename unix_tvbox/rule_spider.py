"""Python Spider for public, read-only Web and pinned JS rules on Unix.

Use one Spider(fetch, sid=..., site=..., cache=...) per site, then call
init(rule) for Web or init() with the reviewed local snapshot for JS. The
caller must supply an origin-scoped, bounded transport. No plugin execution,
proxy or fallback transport. The returned private titles and links are for
the caller only; only stages are suitable for the redacted audit reports.
"""

from discovery.public_urls import public_label

from . import js, web


class Spider:
    """Only IDs returned by this instance's listing/detail calls may advance."""

    def __init__(self, fetch, *, sid, site, cache=None):
        if not callable(fetch):
            raise TypeError("A scoped fetch callback is required")
        self._fetch = fetch
        self._sid = sid
        self._site = site
        self._cache = cache
        self._serial = 0
        self.destroy()

    def getName(self):
        return "JS规则" if self._cache is not None else "网页模板"

    def getDependence(self):
        return []

    def init(self, extend=""):
        self.destroy()
        if self._cache is None:
            rule = extend if extend != "" else self._site.get("ext")
            self._rule = web.WebRule(self._sid, self._site, rule, self._fetch)
        else:
            if extend != "" and extend != self._site.get("ext"):
                raise ValueError("The pinned JS extension cannot be replaced")
            self._rule = js.JsRule(self._sid, self._site, self._cache, self._fetch)
        self.stages = self._rule.stages

    def _active(self):
        if self._rule is None:
            raise RuntimeError("Initialize the Spider first")
        return self._rule

    def _ref(self, kind):
        self._serial += 1
        return f"{kind}_{self._serial}"

    def _listing(self, phase, keyword=""):
        rule = self._active()
        data = rule.listing(phase, keyword)
        rows = []
        for value, name in data.items():
            key = (phase, value, name)
            if key not in self._refs:
                ref = self._ref("item")
                self._refs[key] = ref
                self._known[ref] = key
            rows.append({"vod_id": self._refs[key], "vod_name": name})
        return rows

    def homeContent(self, filter):
        rule = self._active()
        if self._home is None:
            self._home = self._listing("home")
        classes = []
        if rule.group:
            ident, label = rule.group
            classes.append({"type_id": ident, "type_name": label})
        return {"class": classes, "list": [dict(row) for row in self._home]}

    def homeVideoContent(self):
        return {"list": self.homeContent(False)["list"]}

    def categoryContent(self, tid, pg, filter, extend):
        group = self._active().group
        if str(pg) != "1" or extend not in (None, "", {}) or not group or str(tid) != group[0]:
            raise ValueError("Only the reviewed category and its first page are supported")
        return {"page": 1, "list": self._listing("category")}

    def searchContent(self, key, quick, pg="1"):
        if str(pg) != "1" or not isinstance(key, str):
            raise ValueError("Expected a search term and the first page")
        return {"page": 1, "list": self._listing("search", key)}

    def detailContent(self, ids):
        rule = self._active()
        if not isinstance(ids, (list, tuple)) or len(ids) != 1 or not isinstance(ids[0], str):
            raise ValueError("Choose a single item from this catalogue")
        entry = self._known.get(ids[0])
        if not entry or rule.stopped:
            return {"list": []}
        phase, value, name = entry
        if isinstance(rule, js.JsRule) and rule.kind == "txb" and phase != "category":
            return {"list": []}  # Only the reviewed stories category may advance.
        self.stages.pop("resolve", None)
        episodes = rule.detail(value, name)
        if self.stages["detail"]["status"] not in ("OK", "LOCAL_DETAIL"):
            return {"list": []}
        line = []
        for number, episode in enumerate(episodes, 1):
            ref = self._ref("episode")
            self._episodes[ref] = episode
            label = rule.episode_names.get(episode)
            if not public_label(label) or "$" in label or "#" in label:
                label = str(number)
            line.append(f"{label}${ref}")
        return {
            "list": [
                {
                    "vod_id": ids[0],
                    "vod_name": name,
                    "vod_play_from": self.getName() if line else "",
                    "vod_play_url": "#".join(line),
                }
            ]
        }

    def playerContent(self, flag, id, vipFlags):
        rule = self._active()
        if not isinstance(id, str) or id not in self._episodes or flag != self.getName():
            raise ValueError("Unknown episode or line")
        if rule.stopped:
            return {}
        url, direct = rule.player(self._episodes[id])
        return {"parse": 0 if direct else 1, "jx": 0, "url": url} if url else {}

    def localProxy(self, param):
        return None

    def destroy(self):
        self._rule = None
        self.stages = {}
        self._home = None
        self._known = {}
        self._refs = {}
        self._episodes = {}


def _probe(spider, keyword):
    """Drive the same Spider API as a caller, recording only observed stages."""
    home = spider.homeContent(False)
    stages = spider.stages
    if home["class"]:
        category = spider.categoryContent(home["class"][0]["type_id"], "1", False, {})
    else:
        category = {"list": []}
    search = spider.searchContent(keyword, False)
    blocked = spider._active().stopped
    fallback = (search, home) if spider._cache is not None else (home, search)
    source = next((page for page in (category, *fallback) if page["list"]), None)
    links = []
    if source and not blocked:
        detail = spider.detailContent([source["list"][0]["vod_id"]])
        for row in detail["list"]:
            for episode in row["vod_play_url"].split("#"):
                if not episode:
                    continue
                answer = spider.playerContent(row["vod_play_from"], episode.partition("$")[2], [])
                if answer.get("url"):
                    links.append(answer["url"])
    for phase in ("detail", "resolve"):
        stages.setdefault(phase, {"status": "SKIPPED" if blocked else "NO_ID", "count": 0})
    spider.destroy()
    return stages, links


def probe_web(sid, site, rule, fetch, keyword):
    spider = Spider(fetch, sid=sid, site=site)
    try:
        spider.init(rule)
    except (KeyError, ValueError, TypeError, AttributeError, IndexError, RecursionError):
        return {key: {"status": "UNSUPPORTED"} for key in web._PHASES}, []
    return _probe(spider, keyword)


def probe_js(sid, site, fetch, keyword, cache):
    if cache is None:
        return {key: js._stage("AST_SNAPSHOT_UNAVAILABLE") for key in js._STAGES}, []
    spider = Spider(fetch, sid=sid, site=site, cache=cache)
    spider.init()
    return _probe(spider, keyword)
