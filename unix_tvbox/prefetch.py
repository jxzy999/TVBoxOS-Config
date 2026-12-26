"""Public API, configuration and rule checks. The caller handles media separately."""

import json
import re
from collections import defaultdict
from urllib.parse import urljoin, urlsplit

from audit_tools import origin_probe, template_probe
from audit_tools.stage import inventory, sha
from discovery.network import _address
from discovery.upstream import _document

from . import bili, cms, hbcms, js, web
from .http import Failure, allowed


def origin(url):
    return _address(url)[0]


class Resources:
    def __init__(self, sources, args):
        self.origins = defaultdict(list)
        self.rules = {}
        self.js = args.scripts or js.PINNED
        self.known = {}
        self.native = {}
        self.tags = {}
        self.bili = {}
        self.cache = args.plugins
        if args.plugins:
            self.known = {sid: (h, pkg) for sid, k, item, h, pkg in inventory(args.plugins) if k == "sites"}
            for item in sources:
                if item.kind != "sites":
                    continue
                if item.id not in self.known or self.known[item.id][0] != item.digest:
                    raise ValueError("Plugin inputs differ from configuration " + item.id)
                item.dep = self.known[item.id][1]
            if args.jvm:
                for line in args.jvm.read_text().splitlines():
                    row = json.loads(line)
                    sid = row["id"]
                    if (
                        sid in self.native
                        or self.known[sid][0] != row["hash"]
                        or self.known[sid][1].get("digest") != row["dep"]
                        or row["keywordHash"] != sha(args.keyword.encode())
                    ):
                        raise ValueError("Stale JVM result " + sid)
                    from .runtime import clean

                    row["jvm"] = clean(json.dumps(row["jvm"]))
                    if not isinstance(row["ms"], int) or not 0 <= row["ms"] <= 3_600_000:
                        raise ValueError("JVM timing")
                    self.native[sid] = row
            if args.configs:
                for folder in [args.configs, args.more]:
                    if folder is None:
                        continue
                    for line in (folder / "configs.jsonl").read_text().splitlines():
                        r = json.loads(line)
                        if r["status"] != "JSON":
                            continue
                        if not re.fullmatch("[0-9a-f]{64}", r["sha256"]):
                            raise ValueError("Bad config digest")
                        data = (folder / r["sha256"]).read_bytes()
                        if sha(data) != r["sha256"]:
                            raise ValueError("Changed external rule")
                        for sid in r["ids"]:
                            self.rules[sid] = _document(data)
            details, plan = origin_probe.collect(args.plugins, args.literals, args.configs)
            self.tags = {sid: record["tags"] for sid, record in details.items()}
            fixed = [j for j in plan if j[1] != "EXTERNAL_BASE"]
            if sha(json.dumps(fixed, separators=(",", ":")).encode()) not in origin_probe.REVIEWED:
                raise ValueError("Changed origin plan")
            for sid, kind, url in plan:
                self.origins[sid].append(url)
        elif any((args.configs, args.literals, args.jvm, args.more)):
            raise ValueError("--plugins is required for cached evidence")


def on_site(s, resources, client, keyword):
    i = s.item
    api = i.get("api", "")
    if cms.supports(i):
        endpoint = i["ext"] if i["type"] == 3 else api
        return ("CMS插件适配" if i["type"] == 3 else "CMS"), *hbcms.probe(
            i, client.scoped([origin(endpoint)]), keyword
        )
    if i.get("type") != 3:
        return "其他接口", {"home": {"status": "UNSUPPORTED"}}, []
    if not isinstance(api, str):
        return "无效入口", {"home": {"status": "INVALID_API"}}, []
    if (api.endswith(".js") or ".js?" in api) and (resources.js != js.PINNED or s.id in js._SITES):
        hosts = {"https://" + x for x in js.hosts_for(s.id)}
        return "JS规则", *js.probe(s.id, i, client.scoped(hosts, web=True), keyword, resources.js)
    ext = i.get("ext")
    rule = (
        ext
        if isinstance(ext, dict) and ("分类" in ext or "分类链接" in ext or "class" in ext)
        else resources.rules.get(s.id)
    )
    if not rule and (api in template_probe.APIS or "bili" in api.lower()):
        target = ext.get("json", "") if isinstance(ext, dict) else ext
        if isinstance(target, str) and target.strip().startswith("{"):
            rule = _document(target.encode())
        elif isinstance(target, str) and target:
            url = urljoin(s.base, target)
            if allowed(url) and urlsplit(url).path.endswith((".json", ".txt")):
                try:
                    rule = _document(client.get(url))
                except (Failure, ValueError) as exc:
                    return "外置规则", {"home": {"status": getattr(exc, "status", "INVALID_RULE")}}, []
    if api in template_probe.APIS and isinstance(rule, dict):
        try:
            host = origin(web._base(s.id, rule)[0])
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            return "网页模板", {"home": {"status": "UNSUPPORTED_TEMPLATE"}}, []
        return "网页模板", *web.probe(s.id, i, rule, client.scoped([host], web=True), keyword)
    if "bili" in api.lower():
        return "B站分类", *bili.probe(i, rule, lambda url: client.get(url, web=True), keyword)
    return "插件", {}, []
