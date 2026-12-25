"""Bounded checks for public catalog responses and playlists, never plugin execution."""

import json
import re
from xml.etree import ElementTree as ET


def _valid(kind, data):
    text = data.decode("utf-8-sig").strip()
    if kind == "live":
        if text.startswith("#EXTM3U"):
            return any(s.startswith(("#EXTINF:", "#EXT-X-")) for s in text.splitlines())
        return any(re.match(r"^[^,<>]+,\s*(https?|rtmp|rtsp|udp|rtp)://\S+", s)
                   for s in text.splitlines())
    if kind == "xml":
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            return False
        root = ET.fromstring(text)
        return root.tag == "rss" and (root.find("list/video") is not None or root.find("class/ty") is not None)
    obj = json.loads(text)
    return (isinstance(obj, dict) and obj.get("code", 1) in (0, 1, 200, "0", "1", "200")
            and any(isinstance(obj.get(k), list) and any(isinstance(row, dict) and field in row
                    for row in obj[k]) for k, field in (("list", "vod_id"), ("class", "type_id"))))


def _target(section, entry):
    kind = int(entry.get("type", 0))
    if section == "sites" and kind in (0, 1):
        return ("xml" if kind == 0 else "json", entry["api"])
    if section == "lives" and kind == 0:
        return "live", entry.get("url") or entry.get("api")
    return None


def check_sources(records, client, budget, observations, history):
    """Verify direct APIs once per URL. No incoming headers or cookies are forwarded."""
    if not budget:
        return records
    targets = {}
    for record in records:
        for section in ("sites", "lives"):
            for entry in record["config"][section]:
                target = _target(section, entry)
                if target:
                    targets.setdefault(target[1], set()).add(target[0])
    passed = set()
    # Keep the last check for deferred URLs. Don't count a deferral as a successful probe.
    def priority(url):
        old = history.get(url, {})
        return 0 if old.get("status") == "check-deferred" else old.get("last_seen", 0)

    ordered = sorted(targets, key=priority)
    for index, url in enumerate(ordered):
        kinds = targets[url]
        if index >= budget:
            previous = history.get(url, {}).get("status", "")
            for kind in kinds:
                if previous == "checked-" + kind:
                    passed.add((kind, url))
            if not previous:
                observations[url] = "check-deferred"
            continue
        observations[url] = "check-failed"
        try:
            data, _, _ = client.get(url)
            for kind in sorted(kinds):
                try:
                    if _valid(kind, data):
                        passed.add((kind, url))
                        observations[url] = "checked-" + kind
                except (ValueError, ET.ParseError, RecursionError):
                    continue
        except (OSError, ValueError):
            continue

    valid = []
    for record in records:
        config = record["config"]
        for section in ("sites", "lives"):
            config[section] = [entry for entry in config[section]
                               if (target := _target(section, entry)) is None or target in passed]
        if config["sites"] or config["lives"]:
            valid.append(record)
        else:
            observations[record["entry"]] = "config-no-valid-sources"
    return valid
