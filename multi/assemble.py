"""Build a flat phone/TV index, local CMS groups and opt-in third-party indexes."""

import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit

from .ledger import csvfile, iso, jsonlines, previous_checks, read_lines, write
from .live import ready, shortlist
from .report import report
from .search import WORD, published_site

ROOT = "https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/"
BATCH = 20
PAGE = 80
GROUPS = {"original": "原仓", "drive": "网盘提示", "proxy": "代理提示"}


def chunks(items, limit):
    for i in range(0, len(items), limit):
        yield i // limit + 1, items[i : i + limit]


def urlitem(title, path):
    return dict(name=title, url=ROOT + path)


def group_name(num, group):
    # Two short examples make numbered TV groups easier to find with the remote.
    names = []
    for r in group:
        short = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", r["site"]["name"])[:8]
        if short and short not in names and not short.isdigit() and short != "公共接口":
            names.append(short)
        if len(names) == 2:
            break
    hits = sum(r["catalog"]["search"]["status"] == "MATCH" for r in group)
    title = f"{num:02d} · {len(group)}站 · 搜索命中{hits}"
    return title + (" · " + " / ".join(names) if names else "")


def original_entry(s, num):
    hint = "插件" if s["plugin"] else "原仓"
    return dict(name=f"{num:04d} {hint} · {s['name']} · {s['counts']['sites']}站", url=s["url"])


def order(sites):
    """Best evidenced catalogue first. Disperse repeated domains among small TV groups."""

    def priority(i):
        site = i["site"]
        res = i["catalog"]
        return (
            res["search"]["status"] != "MATCH",
            not (res["categories"] and res["items"]),
            not res["categories"],
            not site["searchable"],
            not site["api"].startswith("https://"),
            -len(i["sources"]),
            site["key"],
        )

    counts = Counter()
    rows = []
    for entry in sorted(sites, key=priority):
        host = urlsplit(entry["site"]["api"]).hostname
        rank = priority(entry)
        # Do not bury confirmed searches behind a group of untested hosts.
        # Still spread origins within each level of search evidence.
        bucket = (rank[0], host)
        rows.append((rank[0], counts[bucket], rank, entry))
        counts[bucket] += 1
    return [x for _, _, _, x in sorted(rows)]


def build(folder, inventory, results, records, edges, stats, started_at, *, lists, batch=BATCH):
    if not 1 <= batch <= 40:
        raise ValueError("group size outside 1-40")
    led = folder / "ledger"
    sites = [
        dict(site=site, sources=sources, catalog=results[key])
        for key, site, sources in inventory.native.groups()
    ]
    direct = [s for s in sites if s["catalog"]["status"] == "CATALOG"]
    if not direct:
        raise ValueError("no confirmed catalogue; preserving previous feed")
    ready_sites = defaultdict(set)
    for r in direct:
        for rid in r["sources"]:
            ready_sites[rid].add(r["site"]["key"])
    changes = inventory.log(folder, records, edges, started_at, ready_sites)
    jsonlines(led / "native.jsonl", sites)
    csvfile(
        led / "probes.csv",
        ["站点编号", "同轮序号", "检查 UTC", "目录结果"],
        (
            (r["site"]["key"], number, iso(probe["at"]), probe["status"])
            for r in sites
            for number, probe in enumerate([*r["catalog"]["prior"], r["catalog"]], 1)
        ),
    )
    index = []
    publication = {}
    for num, group in chunks(order(direct), batch):
        filename = f"lines/cms-{num:03d}.json"
        plain = []
        for i, row in enumerate(group, 1):
            s = published_site(row["site"], row["catalog"])
            plain.append(dict(s, name=f"{i:02d} {s['name']}"))
            publication[s["key"]] = filename
        write(folder / filename, dict(sites=plain, lives=[], parses=[], flags=[]))
        index.append(urlitem(group_name(num, group), filename))
    write(folder / "duo.json", dict(urls=index))
    csvfile(
        led / "native.csv",
        [
            "站点编号",
            "名称",
            "类型",
            "目录检查 UTC",
            "目录结果",
            "分类数",
            "条目数",
            "搜索 UTC",
            "搜索结果",
            "匹配数",
            "声明来源数",
            "收录分组",
            "接口地址",
            "原仓编号示例",
            "本轮更早的目录检查 UTC 与状态",
            "本轮更早的搜索 UTC 与状态",
        ],
        (
            (
                s["key"],
                s["name"],
                s["type"],
                iso(r["at"]),
                r["status"],
                r["categories"],
                r["items"],
                iso(r["search"]["at"]),
                r["search"]["status"],
                r["search"]["matches"],
                len(obj["sources"]),
                publication.get(s["key"], ""),
                s["api"],
                obj["sources"][0],
                previous_checks(r),
                previous_checks(r["search"]),
            )
            for obj in sites
            for s, r in [(obj["site"], obj["catalog"])]
        ),
    )
    original = inventory.public_originals()
    houses = [dict(sourceName="本仓 · 目录可读", sourceUrl=ROOT + "duo.json")]
    full = index.copy()
    for category, title in GROUPS.items():
        lines = [original_entry(row, i) for i, row in enumerate(original.get(category, []), 1)]
        write(folder / (category + ".json"), dict(urls=lines))
        if category == "original":
            full.extend(lines)
        for i, part in chunks(lines, PAGE):
            path = category + ".json"
            if len(lines) > PAGE:
                path = f"pages/{category}-{i:03d}.json"
                write(folder / path, dict(urls=part))
            houses.append(dict(sourceName=f"{title} {i:02d} · {len(part)} 条", sourceUrl=ROOT + path))
    write(folder / "all.json", dict(urls=full))
    write(folder / "storehouse.json", dict(storeHouse=houses))
    ranked_lists = sorted(
        inventory.live.items(),
        key=lambda x: (
            not ready(lists[x[0]]),
            not x[0].startswith("https://"),
            -len(x[1]),
            -lists[x[0]]["sample"],
            x[0],
        ),
    )
    # X3 shows the upstream name alone in its remote-control menu. Identical
    # labels must be distinguishable in both the long list and the shortlist.
    lives = [
        dict(type=0, name=f"{num:04d} " + min(by_id.values(), key=lambda x: (len(x), x)), url=url)
        for num, (url, by_id) in enumerate(ranked_lists, 1)
    ]
    write(folder / "live.json", dict(lives=lives))
    short = shortlist(lives, lists)
    write(folder / "live-lite.json", dict(lives=short))
    jsonlines(led / "live.jsonl", (dict(url=u, **lists[u]) for u in sorted(lists)))
    csvfile(
        led / "live.csv",
        [
            "名称",
            "引用来源数",
            "检查 UTC",
            "抽样状态",
            "开头匹配的频道地址数",
            "公开订阅地址",
            "来源编号示例",
            "本轮更早的清单检查 UTC 与状态",
        ],
        (
            (
                row["name"],
                len(inventory.live[u]),
                iso(lists[u]["at"]),
                lists[u]["status"],
                lists[u]["sample"],
                u,
                min(inventory.live[u]),
                previous_checks(lists[u]),
            )
            for row in lives
            for u in [row["url"]]
        ),
    )
    fresh = [r for r in inventory.sources.values() if not r["retained"]]
    active = [r for r in fresh if r["kind"] in {"SITES", "LIVE", "INDEX"}]
    ledger = dict(
        schema=1,
        base=ROOT,
        started_at=iso(started_at),
        interval_hours=72,
        crawl=stats,
        fetch=dict(sorted(Counter(r["status"] for r in records.values()).items())),
        parse=dict(sorted(Counter(r["kind"] for r in records.values() if r.get("kind")).items())),
        projects=len({s["project"] for s in active}),
        github_projects=len({s["project"] for s in active if s["project"].startswith("github.com/")}),
        active_documents=len(active),
        fresh_sites=sum(s["kind"] == "SITES" for s in active),
        distinct_site_bodies=len({s["sha"] for s in active if s["kind"] == "SITES"}),
        declarations=dict(inventory.classifications),
        x3_shapes=sum(s["x3"] for s in fresh),
        retained_documents=len(inventory.retained),
        changes=changes,
        native_candidates=len(sites),
        catalogue_retries=sum(len(r["prior"]) for r in results.values()),
        catalogue_recoveries=sum(bool(r["prior"]) and r["status"] == "CATALOG" for r in results.values()),
        native_hosts=len({urlsplit(s["site"]["api"]).hostname for s in sites}),
        catalogue=dict(sorted(Counter(x["status"] for x in results.values()).items())),
        catalogue_sites=len(direct),
        search_word=WORD,
        search_retries=sum(len(x["search"].get("prior", ())) for x in results.values()),
        search_recoveries=sum(
            bool(x["search"].get("prior")) and x["search"]["status"] == "MATCH" for x in results.values()
        ),
        search=dict(sorted(Counter(r["catalog"]["search"]["status"] for r in direct).items())),
        quick_search_sites=sum(published_site(r["site"], r["catalog"])["quickSearch"] for r in direct),
        catalogue_hosts=len({urlsplit(s["site"]["api"]).hostname for s in direct}),
        native_groups=len(index),
        all_lines=len(full),
        live_subscriptions=len(lives),
        live_retries=sum(len(x.get("prior", ())) for x in lists.values()),
        live_recoveries=sum(bool(x.get("prior")) and ready(x) for x in lists.values()),
        live_text_ok=sum(ready(r) for r in lists.values()),
        live_shortlist=len(short),
        live_sample=dict(sorted(Counter(r["status"] for r in lists.values()).items())),
        **{cat + "_lines": len(original.get(cat, [])) for cat in GROUPS},
    )
    return ledger


def finish(folder, previous, summary, completed_at):
    summary["completed_at"] = iso(completed_at)
    write(folder / "ledger/current.json", summary)
    (folder / "README.md").write_text(report(summary, ROOT), encoding="utf8")
    history = list(read_lines(previous / "ledger/history.jsonl"))
    history.append(
        {
            k: summary[k]
            for k in (
                "started_at",
                "completed_at",
                "projects",
                "fresh_sites",
                "native_candidates",
                "catalogue_sites",
                "native_groups",
                "original_lines",
                "all_lines",
                "search",
                "live_subscriptions",
                "live_text_ok",
                "changes",
            )
        }
    )
    jsonlines(folder / "ledger/history.jsonl", history)
