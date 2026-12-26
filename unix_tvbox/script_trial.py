"""Replay non-DEX rows from a private snapshot without granting plugins network access.

The reviewed JS mappings call a Python Spider with a cache-only transport. The
single original Python file runs only in a separate Linux network namespace.
A missing loader never supplies evidence about the availability of a site.
"""

import argparse
import json
from pathlib import Path
from urllib.parse import urljoin

from audit_tools.stage import sha
from discovery.drive import drive_class
from discovery.network import _address

from . import checkpoint, http, js, pending, portable, python_trial, sources
from .rule_spider import Spider
from .universal import fingerprint

# The independently retrieved data file is byte-for-byte the one in L07-S043.
# Keep BOTH the source and the reviewed external file binding. A common title
# or the filename on its own must not select a template.
_STORY = (
    "4e5a8f9bfd594f65804f1fb82f2f6a529a755302dc072b0e3970eeb25c7805fa",
    "ef821d38a3a70b57b49c6800399d639700dad182ca58b86e7e6b2355e66b7842",
    "7173a949be786609d3c16cd02d9797889c6086a485aeff2f29bc77c602dc4676",
)
_MISSING = {"HTTP_302", "HTTP_POLICY", "HTTP_404"}


def replacement(source, data):
    if source.id != "L05-S023" or not isinstance(data, bytes) or len(data) > 65536:
        return None
    u = urljoin(source.base, source.item.get("ext", ""))
    if (source.digest, sha(_address(u)[1].encode()), sha(data)) != _STORY:
        return None
    return portable.compile_rule(source, ["https://www.tuxiaobei.com/"], [])


def _missing(state):
    if state not in _MISSING:
        raise ValueError("Unexpected dependency")
    return {"entry": {"status": state}, **{key: {"status": "NO_LOADER"} for key in js._STAGES}}


def replay(source, client, snapshot, scripts, *, ext=None):
    """Return redacted stage counts. No claims about frame decoding or Android."""
    if (
        source.kind != "sites"
        or drive_class(source.item)
        or type(client) is not pending.Offline
        or client.online
    ):
        raise ValueError("Expected non-drive entry and offline cache")
    sid = source.id
    dep = source.dep or {}
    state = dep.get("state")
    rule = None
    stages = {}
    family = "dependency.missing"
    if state in _MISSING:
        stages = _missing(state)
        if rule := replacement(source, ext):
            family = portable.FAMILY
            new, answer = portable.probe(rule, client)
            stages.update(new)
            if answer.get("parse") == 0:
                try:
                    body = client.get(answer["url"], limit=16 * 1024 * 1024)
                    stages["manifest"] = dict(status="CACHED_BYTES_ONLY", bytes=len(body))
                except http.Failure as exc:
                    stages["manifest"] = dict(status=exc.status)
    elif state == "SCRIPT" and sid == "L12-S093" and dep.get("digest") == python_trial.REVIEWED:
        family = "python.audio"
        stages = python_trial.trial((snapshot / "deps" / python_trial.REVIEWED).read_bytes())
    elif state == "SCRIPT" and sid in js._SITES:
        family = "python.js"
        menu = js._menu(scripts, sid)
        if menu.get("digest") != dep["digest"] or menu != js._menu(js.PINNED, sid):
            raise ValueError("Script changed")
        scope = client.scoped({"https://" + h for h in js.hosts_for(sid)}, web=True)
        stages, _ = js.probe(sid, source.item, scope, "自然", js.PINNED)
        kind, groups = js._verify(sid, source.item, js.PINNED)
        if groups:
            stages["entry"] = {"status": "PINNED_TRANSLATION"}
            if js._GET[kind].get("category", "").startswith("https://"):
                rule = dict(
                    family=family,
                    version=1,
                    site=source.digest,
                    script=dep["digest"],
                    selector=kind,
                    templates=fingerprint(js._GET[kind]),
                    groups=groups,
                )
        else:
            stages["entry"] = {"status": kind}
        if stages.get("detail", {}).get("episodes"):
            stages["episode"] = {
                "status": "LOCAL_REFERENCE" if stages["detail"]["status"] == "LOCAL_DETAIL" else "OK",
                "count": stages["detail"]["episodes"],
            }
        # An independent, cache-only detail call can distinguish a missing
        # recording from a negative server response. Do not retry denied requests.
        if (
            kind == "mgtv"
            and stages["category"]["status"] == "OK"
            and stages["detail"]["status"] == "SKIPPED"
        ):
            sp = Spider(scope, sid=sid, site=source.item, cache=js.PINNED)
            try:
                sp.init()
                group = sp.homeContent(False)["class"][0]["type_id"]
                rows = sp.categoryContent(group, "1", False, {})["list"]
                if rows:
                    sp.detailContent([rows[0]["vod_id"]])
                    for key in ("detail", "resolve"):
                        if key in sp.stages:
                            stages[key] = sp.stages[key]
            finally:
                sp.destroy()
    else:
        raise ValueError("No reviewed script mapping")
    stages.setdefault("episode", {"status": "SKIPPED"})
    stages.update(play={"status": "SKIPPED"}, android={"status": "PAUSED"})
    return family, checkpoint.redact(stages), rule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("scripts", type=Path)
    parser.add_argument("--audit", type=Path, default=Path("audit"))
    parser.add_argument("--cache", type=Path, action="append", required=True)
    parser.add_argument("--site", action="append", default=[])
    parser.add_argument("--story", type=Path, help="Local, previously reviewed L05-S023 rule bytes")
    args = parser.parse_args()
    client = pending.Offline(args.cache)
    queue = pending.pending(args.audit)
    sources_, _ = sources.load(args.snapshot / "upstream/duo.json", None, args.snapshot)
    rows = [
        s
        for s in sources_
        if s.id in queue and (s.dep or {}).get("state") != "DEX" and (not args.site or s.id in args.site)
    ]
    if not rows or set(args.site) - {s.id for s in rows} or any(s.digest != queue[s.id] for s in rows):
        raise ValueError("No matching pending script snapshot")
    for s in rows:
        ext = args.story.read_bytes() if args.story and s.id == "L05-S023" else None
        family, stages, rule = replay(s, client, args.snapshot, args.scripts, ext=ext)
        print(
            json.dumps(
                dict(
                    id=s.id,
                    hash=s.digest,
                    adapter=family,
                    stages=stages,
                    planHash=fingerprint(rule) if rule else "",
                    at=http.timestamp(),
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
