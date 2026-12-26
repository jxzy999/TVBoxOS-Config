"""Catalogue-only check of X3's native CMS requests (SourceViewModel, OkGo 3.0.4).

The caller supplies an approved, origin-scoped GET callback. No search, media,
scripts or plugins are requested. The returned evidence contains no addresses.
"""

import json
import re
from collections import Counter
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree

from . import cms, proxy
from .http import allowed

_FIELDS = {"type", "api", "key", "name", "searchable", "quickSearch", "filterable"}
_FAILURES = {
    "CACHE_CHANGED",
    "DNS_ERROR",
    "NON_PUBLIC_DNS",
    "OFFLINE_MISS",
    "REQUEST_FAILED",
    "TIMEOUT",
    "SIZE_LIMIT",
    "HOST_STOPPED",
    "RESTRICTED",
    "INVALID_DATA",
}


def _wire(api, **params):
    # HttpUtils.createUrlFromParams appends, even if the key occurs in api.
    return api + ("&" if "?" in api else "?") + urlencode(params)


def _reason(error):
    value = cms._error(error)
    return value if value in _FAILURES or re.fullmatch(r"HTTP_[1-5][0-9]{2}", value) else "FETCH_FAILED"


def _category_ids(classes, home):
    if not classes:
        return []
    # Test the first category in the unfiltered app. If empty, try at most one
    # category supported by the homepage item types or an explicit parent ID.
    first = classes[0][0]
    result = [first]
    names = {name: tid for tid, name, _ in classes if tid != first}
    observed = Counter(names[r[2]] for r in home if r[2] in names)
    other = observed.most_common(1)[0][0] if observed else cms._leaf(classes, first)
    if other and other not in result:
        result.append(other)
    return result


def _direct(row, kind):
    _, picks = cms._episodes(row[3], kind)
    return any(proxy._direct(url) for _, url in picks)


def check(site, fetch, *, skip_detail=False):
    """Compare native response shapes. Only set skip_detail with existing evidence
    for a matching single-ID request. No media or playback is tested here.
    """
    result = {
        "status": "UNSUPPORTED",
        "checks": 0,
        "notes": ["METADATA_ONLY"],
        **{name: {"status": "NOT_RUN"} for name in ("home", "batch", "detail", "category")},
    }
    if (
        not cms.supports(site)
        or site["type"] not in (0, 1)
        or set(site) - _FIELDS
        or not allowed(site["api"])
        or type(skip_detail) is not bool
    ):
        return result
    kind, api = site["type"], site["api"]
    action = "videolist" if kind == 0 else "detail"
    if urlsplit(api).query:
        result["notes"].append("ORIGINAL_QUERY_PRESERVED")
    responses = {}

    def retrieve(url):
        if url not in responses:
            if not allowed(url):
                raise ValueError("Unsupported request")
            result["checks"] += 1
            data = fetch(url)
            if not isinstance(data, bytes) or len(data) > 2 * 1024 * 1024:
                raise ValueError("Invalid body")
            classes, rows = cms._parse(data, kind)
            # Never silently manufacture a partial ID batch from filtered rows.
            if url == api:
                count = (
                    len(json.loads(data).get("list") or [])
                    if kind == 1
                    else len(ElementTree.fromstring(data.decode("utf-8-sig")).findall("list/video"))
                )
                if len(rows) != count:
                    raise ValueError("Unreviewed home IDs")
            responses[url] = (classes, rows)
        return responses[url]

    def fail(phase, status):
        result[phase]["status"] = status
        result["status"] = phase.upper() + "_" + status
        return result

    phase = "home"
    try:
        classes, home = retrieve(api)
        result["home"] = dict(status="OK", count=len(home), classes=len(classes))
        if not home:
            return fail(phase, "EMPTY")
        if len(home) > 64 or not all(re.fullmatch("[0-9]{1,16}", r[0]) for r in home):
            return fail(phase, "UNSUPPORTED_IDS")

        phase = "batch"
        # Default HOME_REC=1 uses every ID in response order, not just one title.
        ids = ",".join(r[0] for r in home)
        _, batch = retrieve(_wire(api, ac=action, ids=ids))
        expected = {r[:2] for r in home}
        matched = {r[:2] for r in batch if r[:2] in expected}
        result["batch"] = dict(
            status="OK",
            count=len(batch),
            matched=len(matched),
            expected=len(expected),
            direct=sum(_direct(r, kind) for r in batch),
        )
        if not batch:
            return fail(phase, "EMPTY")
        if len(matched) != len(expected) or any(r[:2] not in expected for r in batch):
            return fail(phase, "MISMATCH")

        phase = "detail"
        if skip_detail:
            result["detail"] = {"status": "PREVIOUSLY_CHECKED"}
        else:
            selected = cms.choose(home) or home[0]
            _, rows = retrieve(_wire(api, ac=action, ids=selected[0]))
            result["detail"] = dict(status="OK", count=len(rows))
            if len(rows) != 1 or rows[0][:2] != selected[:2]:
                return fail(phase, "MISMATCH")
            if not _direct(rows[0], kind):
                return fail(phase, "NO_DIRECT_REFERENCE")

        phase = "category"
        attempts = []
        result[phase] = dict(status="NO_ID", attempts=attempts, count=0)
        for tid in _category_ids(classes, home):
            if not re.fullmatch("[0-9]{1,16}", tid):
                return fail(phase, "UNSUPPORTED_ID")
            _, rows = retrieve(_wire(api, ac=action, t=tid, pg=1, f=""))
            attempts.append(len(rows))
            result[phase].update(status="OK" if rows else "EMPTY", count=len(rows))
            if rows:
                break
        if result[phase]["status"] != "OK":
            result["notes"].append("CATEGORY_UNCONFIRMED")
        elif len(attempts) > 1:
            result["notes"].append("FIRST_CATEGORY_EMPTY")
    except Exception as exc:
        return fail(phase, _reason(exc))
    result["status"] = "OK"
    return result
