"""Merge already validated TVBox lines. No source is fetched or executed here."""

import json
from copy import deepcopy
from hashlib import sha256


def _signature(section, item):
    # Display labels and search switches belong to the first copy of a source.
    # Keep backend inputs, including nested ext, jar checksums and signed queries.
    ignored = {"key", "name"}
    if section == "sites":
        ignored.update(("style", "searchable", "quickSearch", "filterable", "changeable"))
    fields = {k: v for k, v in item.items() if k not in ignored and v not in ("", None)}
    fields["type"] = int(fields.get("type", 0))
    if section == "sites":
        if fields.get("playerType") == -1:
            fields.pop("playerType")
        if fields.get("timeout") == 0:
            fields.pop("timeout")
    elif section == "lives":
        # ApiConfig uses api as a fallback URL for plain playlists. For type 3 the
        # API and the playlist are separate inputs and both affect playback.
        if fields["type"] == 0 and "api" in fields:
            fields.setdefault("url", fields.pop("api"))
        ua = fields.pop("ua", None)
        if "header" in fields:
            fields["header"] = {k.lower(): v for k, v in fields["header"].items()}
        elif ua:
            fields["header"] = {"user-agent": ua}
    elif section == "parses" and isinstance(fields.get("ext", {}).get("flag"), list):
        fields["ext"] = dict(fields["ext"], flag=sorted(set(fields["ext"]["flag"])))
    return json.dumps(fields, sort_keys=True, separators=(",", ":"))


def _unique(value, used, suffix):
    candidate = value
    if candidate in used:
        base = candidate = value + suffix
        while candidate in used:
            used[base] += 1
            candidate = f"{base}_{used[base]}"
    used[candidate] = 1
    return candidate


def merge_config(discovered: dict, records: list[dict]) -> dict:
    """Preserve the local library and input order. The first matching source wins."""
    sources = [("", discovered)] + [(r["name"], r["config"]) for r in records]
    result = {"sites": [], "lives": [], "parses": []}
    for section, entries in result.items():
        seen, keys = set(), {}
        # ApiConfig prepends this built-in parser and remembers selection by name.
        names = {"超级解析": 1} if section == "parses" else {}
        for line, config in sources:
            for original in config.get(section, []):
                signature = _signature(section, original)
                if signature in seen:
                    continue
                seen.add(signature)
                item = deepcopy(original)
                if section == "sites" or item.get("key"):
                    digest = sha256(signature.encode()).hexdigest()[:12]
                    key = (item.get("key") or "").strip() or "site_" + digest
                    # App settings use the key. Keep meaningful prefixes such as py_.
                    item["key"] = _unique(key, keys, "_" + digest)
                name = (item.get("name") or "").strip() or item.get("key") or line or "线路"
                item["name"] = _unique(name, names, f"（{line}）" if line else "")
                entries.append(item)

    flags = dict.fromkeys(flag for _, config in sources for flag in config.get("flags", []))
    if flags:
        result["flags"] = list(flags)
    return result
