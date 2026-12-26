"""Check a small prefix of public live subscription text. Never load channel content."""

import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlsplit

from discovery.public_urls import public_url

from .documents import label
from .fetch import Pull, digest, resume_gateway, save_probe
from .sites import PRIVATE_KEYS, dependency
from .urls import canon


def playlist(value, base=""):
    if not isinstance(value, str) or not value.strip() or value.startswith("//"):
        return ""
    try:
        raw = urljoin(base, value.strip())
        path = urlsplit(raw).path
        if path.lower().endswith(".m3u") and raw.endswith(".m3u"):
            # The document crawler forbids playlists. This mode only publishes a reference.
            c = canon(raw[:-4] + ".txt")
            return c[:-4] + ".m3u" if c.endswith(".txt") else ""
        if path.lower().endswith(".txt"):
            return canon(raw)
    except (TypeError, ValueError, UnicodeError):
        pass
    return ""


def references(cfg):
    result = {}
    for item in cfg.live:
        if str(item.get("type", 0)) != "0" or any(item.get(k) for k in ("jar", "ext", "proxy", "channels")):
            continue
        if any(v for k, v in item.items() if PRIVATE_KEYS.match(k)):
            continue
        if any(dependency(item)):
            continue
        url = playlist(item.get("url") or item.get("api"), cfg.base)
        if url and playlist(url) == url:
            result[url] = label(item.get("name"), label(urlsplit(url).hostname, "直播订阅", 28), 30)
    return result


# A public subscription document is not evidence that its channels play.
# The listed channels never enter any fetch queue.
class ListReader(Pull):
    prefix = 64 * 1024

    def read(self, url):
        if not url or playlist(url) != url:
            raise ValueError("invalid list URL")
        return super().read(url)


def inspect_list(prefix):
    if not prefix or b"\x00" in prefix or b"#EXT-X-" in prefix.upper():
        return "NOT_LIST", 0
    try:
        text = prefix.decode("utf-8-sig")
    except UnicodeError:
        try:
            text = prefix.decode("gb18030")
        except UnicodeError:
            text = prefix.decode("utf-8-sig", errors="ignore")
    if text.lstrip().startswith(("<", "{", "[")):
        return "NOT_LIST", 0
    entries = set()
    pending = False
    mode = "TXT"
    for line in text.splitlines():
        v = line.strip()
        if not v or len(v) > 3000:
            continue
        if v.startswith("#EXTINF:"):
            pending = True
            mode = "M3U"
            continue
        if v.startswith("#"):
            continue
        if pending:
            address = v
            pending = False
        elif "," in v and mode == "TXT":
            title, _, address = v.partition(",")
            if not title or len(title) > 100:
                continue
        else:
            continue
        u = address.split("#", 1)[0].split("$", 1)[0].strip()
        if u.startswith(("https://", "http://")) and public_url(u):
            entries.add(u)
    return (mode, len(entries)) if len(entries) >= 2 else ("NO_GROUP", len(entries))


def sample_lists(urls, folder, *, network, workers=6, hold=()):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = ListReader(folder, workers=workers, timeout=9, hold=hold) if network else None

    def get(url):
        if not url or playlist(url) != url:
            raise ValueError("unsafe list")
        path = folder / (digest(url) + ".json")
        previous = None
        if path.exists():
            previous = json.loads(path.read_bytes())
            if not network or not resume_gateway(previous) or urlsplit(url).hostname in client.stop:
                return url, previous
        if not network:
            return url, dict(status="UNCHECKED", sample=0, at=0)
        status, raw = client.read(url)
        state, size = inspect_list(raw) if status == "OK" else (status, 0)
        result = dict(status=state, sample=size, at=int(time.time()))
        return url, save_probe(path, result, previous)

    counts = Counter()
    res = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for index, (url, row) in enumerate(pool.map(get, sorted(set(urls))), 1):
            res[url] = row
            counts[row["status"]] += 1
            if network and index % 250 == 0:
                print("lists", index, counts.most_common(5), flush=True)
    if network:
        print("lists", dict(counts), flush=True)
    return res


def ready(row):
    return row["status"] in ("M3U", "TXT") and row["sample"] >= 2 and row["at"] > 0


def shortlist(lives, receipts, limit=60):
    # Distribute the first page across domains instead of filling it with mirrors.
    hosts = Counter()
    queue = []
    for i, item in enumerate(lives):
        if not ready(receipts[item["url"]]):
            continue
        host = urlsplit(item["url"]).hostname
        queue.append((hosts[host], i, item))
        hosts[host] += 1
    return [item for _, _, item in sorted(queue)[:limit]]
