"""Headless TVBox QA for local configurations and captured multi-source indexes."""

import argparse
import json
import re
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path

from .engine import run
from .http import Client, Fixtures, timestamp
from .plans import select
from .report import save
from .sources import load


def cli(argv=None, *, on_load=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "config",
        type=lambda value: value if value.startswith(("http://", "https://")) else Path(value),
        help="TVBox JSON, JSONC or multi-repository index",
    )
    p.add_argument("--out", type=Path, required=True, help="New redacted report directory")
    p.add_argument("--python-plan", type=Path, help="Replay only matched Python sites in a previous report")
    p.add_argument("--entry", action="append", default=[], help="Run just one entry ID (repeatable)")
    p.add_argument("--keyword", default="自然")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--timeout", type=int, default=10)
    p.add_argument("--samples", type=int, default=2)
    p.add_argument(
        "--live-limit", type=int, default=1, help="Maximum reviewed unique HLS samples per playlist (1..250)"
    )
    p.add_argument("--seconds", type=int, default=5)
    p.add_argument(
        "--media-host", action="append", default=[], help="Additional reviewed HTTPS media hostname"
    )
    p.add_argument("--decode", action="store_true", help="Decode bounded public non-music video samples")
    p.add_argument(
        "--parser-sample",
        default="",
        help="Public HTTPS video URL you are authorized and agree to disclose to configured parsers",
    )
    m = p.add_mutually_exclusive_group()
    m.add_argument("--online", action="store_true", help="Request public URLs. Default is offline.")
    m.add_argument("--fixtures", type=Path, help="Offline only, SHA256(url).bin responses")
    p.add_argument("--http-cache", type=Path, help="Private run-specific HTTP cache for replay")
    for name in ("snapshot", "plugins", "configs", "more", "scripts", "literals", "jvm"):
        p.add_argument("--" + name, type=Path)
    a = p.parse_args(argv)
    if not (1 <= a.workers <= 32 and 1 <= a.samples <= 5 and 1 <= a.seconds <= 15 and 1 <= a.timeout <= 60):
        p.error("workers 1..32, samples 1..5, seconds 1..15, timeout 1..60")
    if not 1 <= a.live_limit <= 250:
        p.error("live-limit 1..250")
    if not a.keyword.strip() or not re.fullmatch(r"[\w -]{1,64}", a.keyword):
        p.error("Use a short public search term")
    if a.fixtures and a.http_cache:
        p.error("Use one replay source")
    if a.http_cache and a.http_cache.resolve().is_relative_to(a.out.resolve()):
        p.error("Keep private cache outside the exported report")
    if a.out.exists():
        p.error("Output directory already exists")
    started = timestamp()
    with tempfile.TemporaryDirectory() as tmp:
        client = (
            Fixtures(a.fixtures)
            if a.fixtures
            else Client(a.http_cache or Path(tmp), a.online, timeout=a.timeout)
        )
        sources, lines = load(a.config, client, a.snapshot)
        sources = select(sources, a)
        if on_load:
            on_load(sources, lines)
        if not lines:
            raise ValueError("Empty configuration")
        a.out.mkdir(mode=0o700, parents=True, exist_ok=False)
        if a.decode and sys.platform == "linux":
            from .sandbox import reap_children

            scope = reap_children()
        else:
            scope = nullcontext()
        with scope:
            rows, channels = run(sources, a, client)
        summary = save(rows, channels, lines, a, client, started)
        from .html_report import write

        write(a.out)
        print(
            json.dumps(
                {k: summary[k] for k in ("kinds", "outcomes", "channels", "adapterErrors")},
                ensure_ascii=False,
            )
        )
        return 1 if summary["adapterErrors"] or not sources else 0


if __name__ == "__main__":
    raise SystemExit(cli())
