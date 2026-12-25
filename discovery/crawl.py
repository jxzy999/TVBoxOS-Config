"""Breadth-first discovery with separate budgets for pages and media checks."""

import re
import time
from collections import Counter
from heapq import heappop, heappush
from dataclasses import asdict, dataclass, field
from urllib.parse import unquote, urldefrag, urlsplit

from . import network
from .catalog import stable_id
from .formats import Video, parse


@dataclass
class Settings:
    base_url: str
    origins: list[str]
    seeds: list[str] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    providers: list[str] = field(default_factory=lambda: ["peertube"])
    max_depth: int = 2
    max_pages: int = 60
    max_probes: int = 120
    delay: float = 1.0
    interval: int = 14400
    retain_days: int = 14

    def __post_init__(self):
        if not isinstance(self.base_url, str):
            raise ValueError("base_url 必须是网址")
        self.base_url = self.base_url.rstrip("/")
        parts = urlsplit(self.base_url)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
                or parts.query or parts.fragment or parts.path or parts.port == 0
                or parts.hostname in ("0.0.0.0", "::") or any(c.isspace() for c in self.base_url)):
            raise ValueError("base_url 应为投影仪可访问的 HTTP(S) 地址，不含路径")
        for values in (self.seeds, self.origins, self.queries, self.providers):
            if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
                raise ValueError("来源、入口、关键词及提供方必须是字符串列表")
        if set(self.providers) - {"peertube", "brave"} or (self.queries and not self.providers):
            raise ValueError("搜索提供方可选 peertube、brave")
        if not self.seeds and not self.queries:
            raise ValueError("至少填写一个入口或关键词")
        for key, low, high in (("max_pages", 1, 10000), ("max_probes", 1, 20000),
                               ("max_depth", 0, 10), ("interval", 60, 31536000), ("retain_days", 1, 3650)):
            n = getattr(self, key)
            if type(n) is not int or not low <= n <= high:
                raise ValueError(f"{key} 范围应为 {low}–{high}")
        if type(self.delay) not in (int, float) or not 0 <= self.delay <= 60:
            raise ValueError("delay 范围应为 0–60 秒")


def sync(settings, catalog):
    version, previous = catalog.read()
    client = catalog.client
    queue, queued, candidates = [], set(), {}
    last_seen = {record["url"]: record["last_seen"] for record in catalog.report()}
    observations, fresh = {}, {}
    metrics = Counter()
    now = int(time.time())

    def candidate(video, source):
        media = video.url
        if len(media) > 4096 or media in candidates:
            return
        if not client.allowed(media):
            observations[media] = "review-media"
            return
        # TVBox uses $ and # for episode boundaries. Don't rewrite signed URLs.
        if not urlsplit(media).path.lower().endswith((".mp4", ".m3u8")) or "$" in media or "|" in media:
            observations[media] = "unsupported"
            return
        candidates[media] = video, source

    def enqueue(url, depth):
        if not url or len(url) > 4096:
            return
        try:
            url = urldefrag(url).url
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
                return
        except ValueError:
            return
        if url in queued or len(queued) >= settings.max_pages * 20:
            return
        queued.add(url)
        if parts.path.lower().endswith((".mp4", ".m3u8")):
            candidate(Video(unquote(parts.path.rsplit("/", 1)[-1]), url), url)
        elif not client.allowed(url):
            observations[url] = "review"
        elif depth <= settings.max_depth:
            # Rotate siblings instead of always spending the page budget on the same links.
            heappush(queue, (depth, last_seen.get(url, 0), len(queued), url))

    for seed in settings.seeds:
        enqueue(seed, 0)
    for query in settings.queries:
        for provider in settings.providers:
            try:
                for url in network.search(query, provider):
                    if provider == "peertube":
                        # PeerTube watch pages can be JS shells. Ask for public metadata instead.
                        url = re.sub(r"^((?:https?://)[^/]+)/(?:videos/watch|w)/([A-Za-z0-9-]{8,64})/?(?:[?#].*)?$",
                                     r"\1/api/v1/videos/\2", url)
                    enqueue(url, 0)
            except (OSError, ValueError):
                metrics["search_errors"] += 1

    while queue and metrics["pages"] < settings.max_pages:
        depth, _, _, url = heappop(queue)
        metrics["pages"] += 1
        try:
            data, final, mime = client.get(url)
            page = parse(data, final, mime)
        except (OSError, ValueError):
            observations[url] = "unavailable"
            continue
        observations[url] = page.format
        for link in page.links:
            enqueue(link, depth + 1)
        for video in page.videos:
            candidate(video, final)

    # New media first, then revalidate the oldest checks, including failed checks.
    order = sorted(candidates, key=lambda url: last_seen.get(url, 0))
    metrics["deferred"] = max(0, len(order) - settings.max_probes)
    for media in order[:settings.max_probes]:
        video, source = candidates[media]
        try:
            ok = client.probe(media)
        except (OSError, ValueError):
            ok = False
        if not ok:
            observations[media] = "probe-failed"
            continue
        entry = asdict(video)
        entry.update(id=stable_id(media), source=source, checked=now,
                     title=" ".join(video.title.split())[:160],
                     category=video.category.strip()[:48] or urlsplit(source).hostname,
                     description=video.description[:2048],
                     cover=video.cover if video.cover and client.allowed(video.cover) else "")
        fresh[media] = entry
        observations[media] = "verified"
    catalog.record(observations)

    # A transient outage must not wipe the published catalog. Unseen entries
    # expire only on a successful refresh, even if the crawl was partial.
    active = version
    total = len(previous)
    if fresh:
        cutoff = now - settings.retain_days * 86400
        items = list(fresh.values()) + [old for old in previous
                                       if old["url"] not in fresh and old["checked"] >= cutoff]
        active = catalog.publish(items, version)
        total = len(items)
    return dict(metrics, version=active, total=total, verified=len(fresh), probes=min(len(order), settings.max_probes),
                statuses=dict(Counter(observations.values())))
