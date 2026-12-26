"""Build a flat phone/TV index, local CMS groups and opt-in third-party indexes."""

from collections import Counter
from urllib.parse import urlsplit

from .ledger import csvfile, iso, jsonlines, read_lines, write

ROOT = "https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/"
BATCH = 20
PAGE = 80
GROUPS = {"original": "原仓", "drive": "网盘提示", "proxy": "代理提示"}


def chunks(items, limit):
    for i in range(0, len(items), limit):
        yield i // limit + 1, items[i : i + limit]


def urlitem(title, path):
    return dict(name=title, url=ROOT + path)


def original_entry(s, num):
    hint = "插件" if s["plugin"] else "原仓"
    return dict(name=f"{num:04d} {hint} · {s['name']} · {s['counts']['sites']}站", url=s["url"])


def order(sites):
    """Best evidenced catalogue first. Disperse repeated domains among small TV groups."""

    def priority(i):
        site = i["site"]
        res = i["catalog"]
        return (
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
        rows.append((counts[host], priority(entry), entry))
        counts[host] += 1
    return [x for _, _, x in sorted(rows)]


def build(folder, inventory, results, records, edges, stats, started_at, *, batch=BATCH):
    if not 1 <= batch <= 40:
        raise ValueError("group size outside 1-40")
    led = folder / "ledger"
    changes = inventory.log(folder, records, edges)
    sites = [
        dict(site=site, sources=sources, catalog=results[key])
        for key, site, sources in inventory.native.groups()
    ]
    direct = [s for s in sites if s["catalog"]["status"] == "CATALOG"]
    if not direct:
        raise ValueError("no confirmed catalogue; preserving previous feed")
    jsonlines(led / "native.jsonl", sites)
    index = []
    publication = {}
    for num, group in chunks(order(direct), batch):
        filename = f"lines/cms-{num:03d}.json"
        plain = []
        for i, row in enumerate(group, 1):
            s = row["site"]
            plain.append(dict(s, name=f"{i:02d} {s['name']}"))
            publication[s["key"]] = filename
        write(folder / filename, dict(sites=plain, lives=[], parses=[], flags=[]))
        index.append(
            urlitem(f"{num:02d} 目录可读 · {len(plain)} 站 · {group[0]['site']['name'][:14]}", filename)
        )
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
            "声明来源数",
            "收录分组",
            "接口地址",
            "原仓编号示例",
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
                len(obj["sources"]),
                publication.get(s["key"], ""),
                s["api"],
                obj["sources"][0],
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
    lives = [
        dict(type=0, name=min(by_id.values(), key=lambda x: (len(x), x)), url=url)
        for url, by_id in sorted(inventory.live.items(), key=lambda x: (-len(x[1]), x[0]))
    ]
    write(folder / "live.json", dict(lives=lives))
    csvfile(
        led / "live.csv",
        ["名称", "引用来源数", "公开订阅地址", "来源编号示例"],
        (
            (row["name"], len(inventory.live[row["url"]]), row["url"], min(inventory.live[row["url"]]))
            for row in lives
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
        native_hosts=len({urlsplit(s["site"]["api"]).hostname for s in sites}),
        catalogue=dict(sorted(Counter(x["status"] for x in results.values()).items())),
        catalogue_sites=len(direct),
        catalogue_hosts=len({urlsplit(s["site"]["api"]).hostname for s in direct}),
        native_groups=len(index),
        all_lines=len(full),
        live_subscriptions=len(lives),
        **{cat + "_lines": len(original.get(cat, [])) for cat in GROUPS},
    )
    return ledger


def finish(folder, previous, summary, completed_at):
    summary["completed_at"] = iso(completed_at)
    write(folder / "ledger/current.json", summary)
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
                "live_subscriptions",
                "changes",
            )
        }
    )
    jsonlines(folder / "ledger/history.jsonl", history)
