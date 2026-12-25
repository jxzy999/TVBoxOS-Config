"""Run one publication for an external scheduler. Never starts a daemon."""

import json
import os
import sqlite3
import subprocess
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from .catalog import Catalog
from .crawl import Settings, sync
from .git_publish import publish
from .network import Client
from .public_urls import public_url
from .static_feed import check_change, encode, raw_base, render

ROOT = Path(__file__).resolve().parents[1]


def arguments(parser):
    parser.add_argument("--config", default="config.publish.example.json", help="静态分发的输入配置")
    parser.add_argument("--data", default="data/publish", help="持久化目录，不要与局域网服务混用")
    parser.add_argument("--push", action="store_true", help="将通过检查的静态文件推到 origin/publish")
    parser.add_argument("--allow-shrink", action="store_true", help="人工确认缩减后允许发布")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--history", action="store_true", help="查看本地可回退的版本")
    mode.add_argument("--candidates", action="store_true", help="仅查看本地待审核的页面、媒体和上游地址")
    mode.add_argument("--from-version", type=int, help="从指定版本重建，跳过采集")


def _check_remote(repository):
    try:
        remote = subprocess.check_output(["git", "remote", "get-url", "--push", "--all", "origin"],
                                         cwd=ROOT, timeout=10, stderr=subprocess.DEVNULL, text=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        raise ValueError("推送需要完整的 Git 工作副本和 origin 远端") from None
    value = remote.strip().removesuffix(".git").lower()
    if value not in [p + repository.lower() for p in
                     ("https://github.com/", "git@github.com:", "ssh://git@github.com/")]:
        raise ValueError("origin 必须匹配配置中的 GitHub 仓库，请检查 repository")


def _preview(path, files):
    # Build one complete artifact for review, never stage or scan the data directory.
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
            for name, data in sorted(files.items()):
                archive.writestr(name, data)
    os.replace(stream.name, path)


def _pending(catalog):
    for row in catalog.report():
        if (row["status"] in ("review", "review-media", "config-review")
                and not catalog.client.allowed(row["url"]) and public_url(row["url"])):
            yield row


def _execute(args, directory, report):
    options = json.loads(Path(args.config).read_text("utf-8-sig"))
    if not isinstance(options, dict) or "repository" not in options:
        raise ValueError("请使用包含 repository 的静态发布配置")
    repository = options.pop("repository")
    raw = raw_base(repository)
    adapter = options.pop("adapter_commit", None)
    # Crawling has no dependency on the LAN server. Its base_url is not exported.
    settings = Settings(base_url="https://raw.githubusercontent.com", **options)
    catalog = Catalog(directory, Client(settings.origins, settings.delay), settings)
    if args.history or args.candidates:
        if args.push:
            raise ValueError("查看历史或待审核地址时不可使用 --push")
        if args.candidates:
            return {"status": "candidates", "pending": list(_pending(catalog))}
        return {"status": "history", "versions": catalog.history()}
    if not settings.max_checks:
        raise ValueError("静态发布必须启用接口检查，max_checks 至少为 1")
    if args.push:
        _check_remote(repository)

    if args.from_version is None:
        refresh = sync(settings, catalog)
        report["sync"] = refresh
        candidates = Counter(r["origin"] for r in _pending(catalog) if r["status"] != "config-review")
        (directory / "candidates.json").write_bytes(encode(dict(candidates.most_common())))
        report["candidate_hosts"] = len(candidates)
        if settings.upstreams and not refresh["configs"]:
            raise ValueError("本轮没有通过检查的上游配置，保留线上版本")
        if not refresh["configs"] and not refresh["verified"]:
            raise ValueError("本轮没有新的验证结果，保留线上版本")
        version = refresh["version"]
    else:
        version = args.from_version

    _, items, records = catalog.snapshot(version)
    files, counts = render(repository, items, records, adapter)
    report.update(version=version, counts=counts, subscription=raw + "/publish/config.json")
    if records and not counts["lines"]:
        raise ValueError("上游配置未通过公开地址检查，停止发布")
    _preview(directory / "preview.zip", files)
    if not args.push:
        return {"status": "preview"}

    previous_guard = None if args.allow_shrink else lambda old: check_change(old, files["config.json"])
    result = publish(files, ROOT, validate_previous=previous_guard)
    if args.from_version is not None:
        catalog.rollback(version)
    return {"status": "published" if result["changed"] else "unchanged", "commit": result["commit"]}


def run(args):
    directory = Path(args.data)
    if Path(args.config).resolve() in {(directory / name).resolve() for name in
                                      ("last-run.json", "candidates.json", "preview.zip")}:
        raise ValueError("请将发布配置放在输出目录外，避免覆盖")
    directory.mkdir(parents=True, exist_ok=True)
    # The lock is released by the OS on crashes. Do not hold a catalog write lock during HTTP.
    with closing(sqlite3.connect(directory / "job.lock.sqlite3", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise ValueError("无法锁定状态目录，请确认上次任务已经结束") from exc
        report = {"started": int(time.time()), "status": "failed"}
        try:
            report.update(_execute(args, directory, report))
        finally:
            if not (args.history or args.candidates):
                report["finished"] = int(time.time())
                (directory / "last-run.json").write_bytes(encode(report))
        return report
