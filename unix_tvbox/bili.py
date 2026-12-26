"""Read the category/search subset of public Bili rules as a Python Spider."""

import re
from time import monotonic

from audit_tools import unix_bili

from .http import Failure


class Spider:
    def __init__(self, fetch):
        self.fetch = fetch
        self.menus = {}
        self.pages = {}

    def init(self, extend):
        self.menus = unix_bili.home(extend)
        self.pages.clear()

    def homeContent(self, filter):
        return {"class": [{"type_id": k, "type_name": k} for k in self.menus]}

    def _listing(self, keyword, pg):
        url = unix_bili.category(keyword)
        if str(pg) != "1" or not url:
            raise Failure("NO_ID")
        data = self.fetch(url)
        ids = dict.fromkeys(re.findall(rb"/video/(BV[0-9a-zA-Z]{10})(?![0-9a-zA-Z])", data))
        videos = []
        for value in list(ids)[:100]:
            key = value.decode("ascii")
            self.pages[key] = "https://www.bilibili.com/video/" + key
            videos.append({"vod_id": key})
        return {"list": videos}

    def categoryContent(self, tid, pg, filter, extend):
        if tid not in self.menus:
            raise Failure("NO_ID")
        return self._listing(tid, pg)

    def searchContent(self, key, quick, pg="1"):
        return self._listing(key, pg)

    def playerContent(self, flag, id, vipFlags):
        # A public watch page is not a stream URL.
        if id not in self.pages:
            raise Failure("NO_ID")
        return {"parse": 1, "url": self.pages[id]}

    def destroy(self):
        self.menus.clear()
        self.pages.clear()


def probe(item, rule, fetch, keyword):
    spider = Spider(fetch)
    spider.init(rule)
    menus = spider.homeContent(True)["class"]
    tid = next((r["type_id"] for r in menus if unix_bili.category(r["type_id"])), None)
    stages = {"home": {"status": "CATEGORIES_ONLY" if menus else "NO_MENU", "classes": len(menus)}}
    for key in ("search", "category"):
        start = monotonic()
        try:
            if key == "search":
                if item.get("searchable", 1) in (0, "0"):
                    raise Failure("DISABLED")
                doc = spider.searchContent(keyword, False)
            else:
                doc = spider.categoryContent(tid, 1, False, {})
            count = len(doc["list"])
            stages[key] = {"status": "IDS_ONLY" if count else "EMPTY", "count": count}
        except Failure as exc:
            stages[key] = {"status": exc.status}
        stages[key]["ms"] = int(1000 * (monotonic() - start))
    if spider.pages:
        spider.playerContent("", next(iter(spider.pages)), [])
        stages["resolve"] = {"status": "NEEDS_PARSE", "count": 1}
    spider.destroy()
    return stages, []
