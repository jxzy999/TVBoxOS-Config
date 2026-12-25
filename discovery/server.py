"""Read-only LAN endpoints for the type-1 JSON API used by TVBoxOS."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .catalog import category_id, stable_id
from .merge import merge_config

PAGE_SIZE = 20


def config(base_url, items, grouped=False, records=()):
    sites = []
    sources = sorted({urlsplit(v["source"]).netloc for v in items}) if grouped else ([""] if items else [])
    for source in sources:
        suffix = stable_id(source) if source else "all"
        sites.append({"key": "discovery_" + suffix, "name": source or "发现片库",
                      "type": 1, "api": f"{base_url}/api/{suffix}", "searchable": 1,
                      "quickSearch": 1, "filterable": 0, "playUrl": ""})
    return merge_config({"sites": sites, "parses": [], "lives": []}, records)


def line_path(record):
    return "/lines/" + stable_id(record["entry"]) + ".json"


def index(base_url, records):
    # TVBox may save only the first child URL. Keep the merged feed first.
    urls = [{"name": "合并配置", "url": base_url + "/config.json"}]
    urls.extend({"name": r["name"], "url": base_url + line_path(r)} for r in records)
    return {"urls": urls}


def vod(item):
    return {"vod_id": item["id"], "vod_name": item["title"], "vod_pic": item["cover"],
            "vod_content": item["description"], "vod_remarks": urlsplit(item["source"]).hostname,
            "type_id": category_id(item["category"]), "type_name": item["category"],
            "vod_play_from": "直连", "vod_play_url": "播放$" + item["url"]}


def listing(items, params):
    page = int(params.get("pg") or 1)
    if not 1 <= page <= 1000000:
        raise ValueError("invalid page")
    categories = {v["category"]: category_id(v["category"]) for v in items}
    if params.get("ids"):
        by_id = {v["id"]: v for v in items}
        items = [by_id[key] for key in dict.fromkeys(params["ids"].split(",")) if key in by_id]
    else:
        term = params.get("wd", "").strip().casefold()
        category = params.get("t", "")
        items = [v for v in items if term in v["title"].casefold()
                 and (not category or category == categories[v["category"]])]
    total = len(items)
    start = (page - 1) * PAGE_SIZE
    result = {"code": 1, "msg": "数据列表", "page": page, "pagecount": (total + PAGE_SIZE - 1) // PAGE_SIZE,
              "limit": PAGE_SIZE, "total": total, "list": [vod(v) for v in items[start:start + PAGE_SIZE]]}
    if not any(params.get(k) for k in ("t", "ids", "wd")):
        result["class"] = [{"type_id": key, "type_name": name} for name, key in categories.items()]
    return result


def make_server(host, port, base_url, catalog, fixtures=None):
    fixtures = fixtures or {}

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, *_):
            pass  # Do not log search terms or query strings.

        def send(self, status, payload, mime="application/json; charset=utf-8", headers=None):
            if not isinstance(payload, bytes):
                payload = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def do_GET(self):
            try:
                request = urlsplit(self.path)
                path = request.path
                if path in fixtures:
                    return fixtures[path](self)
                if path == "/robots.txt":
                    return self.send(200, b"User-agent: *\nDisallow: /api/\n", "text/plain")
                if (path not in ("/", "/config.json", "/sites.json", "/duo.json", "/health")
                        and not path.startswith(("/api/", "/lines/"))):
                    return self.send(404, {"error": "not found"})
                version, items, records = catalog.snapshot()
                if path in ("/", "/health"):
                    return self.send(200, {"version": version, "items": len(items),
                                           "lines": len(records), "config": base_url + "/config.json"})
                if not items and not records:
                    return self.send(503, {"error": "no published sources"})
                if path in ("/config.json", "/sites.json"):
                    return self.send(200, config(base_url, items, path == "/sites.json", records))
                if path == "/duo.json":
                    return self.send(200, index(base_url, records))
                if path.startswith("/lines/"):
                    for record in records:
                        if path == line_path(record):
                            return self.send(200, merge_config({}, [record]))
                    return self.send(404, {"error": "unknown line"})
                if not items:
                    return self.send(404, {"error": "no discovered videos"})
                if path != "/api/all":
                    items = [v for v in items if path == "/api/" + stable_id(urlsplit(v["source"]).netloc)]
                    if not items:
                        return self.send(404, {"error": "unknown source"})
                args = parse_qs(request.query, max_num_fields=32)
                return self.send(200, listing(items, {k: v[0] for k, v in args.items()}))
            except (ValueError, UnicodeError):
                self.send(400, {"error": "invalid query"})
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass

        do_HEAD = do_GET

    return ThreadingHTTPServer((host, port), Handler)
