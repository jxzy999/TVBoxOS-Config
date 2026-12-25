#!/usr/bin/env python3
"""Discover, publish, inspect and roll back a TVBox library."""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from discovery import job
from discovery.catalog import Catalog
from discovery.crawl import Settings, sync
from discovery.demo import fixtures
from discovery.network import Client
from discovery.server import config, index, make_server


def show(data):
    print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)


EXPORTS = ("config.json", "sites.json", "duo.json")


def export(settings, catalog):
    version, items, records = catalog.snapshot()
    if not items and not records:
        # A network outage retains the last good snapshot. Empty here with an
        # existing version means all previously published sources were revoked.
        if version:
            for name in EXPORTS:
                (catalog.directory / name).unlink(missing_ok=True)
        print("当前无已发布条目，请通过 report 查看候选和失败记录。", flush=True)
        return
    for name in EXPORTS:
        payload = (index(settings.base_url, records) if name == "duo.json" else
                   config(settings.base_url, items, name == "sites.json", records))
        target = catalog.directory / name
        with NamedTemporaryFile("w", dir=catalog.directory, delete=False, encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(file.name, target)
    print(f"版本 {version}，发现视频 {len(items)} 条，上游配置 {len(records)} 条。配置地址 {settings.base_url}/config.json", flush=True)


def run(args):
    if args.command == "publish":
        show(job.run(args))
        return 0
    demo = args.command == "demo"
    routes = {}
    if demo:
        if args.host == "0.0.0.0" and not args.base_url:
            raise ValueError("监听所有网卡时请通过 --base-url 指定投影仪可访问的局域网地址")
        base = (args.base_url or f"http://{args.host}:{args.port}").rstrip("/")
        settings = Settings(base, [base], seeds=[base + "/demo/"], delay=0)
        print("正在用 FFmpeg 生成本地测试画面", flush=True)
        routes = fixtures(args.x3)
    else:
        settings = Settings(**json.loads(Path(args.config).read_text(encoding="utf-8-sig")))

    directory = Path(args.data or ("data/demo" if demo else "data/library"))
    if not demo and any((directory / n).resolve() == Path(args.config).resolve() for n in EXPORTS):
        raise ValueError("请将输入配置文件放在导出目录外，避免覆盖")
    catalog = Catalog(directory, Client(settings.origins, settings.delay), settings)
    if args.command == "history":
        show(catalog.history())
    elif args.command == "report":
        show(catalog.report())
    elif args.command == "rollback":
        catalog.rollback(args.version)
        export(settings, catalog)
    elif args.command == "sync":
        result = sync(settings, catalog)
        show(result)
        export(settings, catalog)
        return 0 if result["verified"] or result["configs"] else 2
    else:
        with make_server(args.host, args.port, settings.base_url, catalog, routes) as server:
            print(f"正在监听 {args.host}:{args.port}", flush=True)
            if args.command == "serve":
                server.serve_forever()
                return 0
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            watching = args.command == "watch"
            try:
                while True:
                    try:
                        if watching:
                            updated = Settings(**json.loads(Path(args.config).read_text(encoding="utf-8-sig")))
                            if updated.base_url != settings.base_url:
                                raise ValueError("更改 base_url 后需要重启服务")
                            catalog.configure(Client(updated.origins, updated.delay), updated)
                            settings = updated
                        result = sync(settings, catalog)
                        show(result)
                        export(settings, catalog)
                        if demo and result["verified"] != 3:
                            raise RuntimeError("演示采集失败，请检查监听地址和 base_url 是否能在本机访问")
                    except (OSError, ValueError, TypeError, sqlite3.Error) as error:
                        if demo:
                            raise
                        print(f"更新失败，稍后重试。{error}", file=sys.stderr, flush=True)
                    if demo:
                        while thread.is_alive():
                            time.sleep(1)
                        break
                    time.sleep(settings.interval)
            finally:
                server.shutdown()
                thread.join()
    return 0


def main():
    cli = argparse.ArgumentParser(description="TVBox 视频发现、多仓校验和配置发布")
    subs = cli.add_subparsers(dest="command", required=True)
    job.arguments(subs.add_parser("publish", help="采集并生成静态订阅，用 --push 发布到 GitHub"))
    for name, help_text in (("demo", "本地测试画面与示例站点"), ("sync", "采集、校验、发布一次"),
                            ("serve", "仅提供 HTTP 接口"), ("watch", "提供服务并定期采集"),
                            ("report", "查看发现、待审核和失败的地址"), ("history", "查看版本"),
                            ("rollback", "切换到指定版本")):
        sub = subs.add_parser(name, help=help_text)
        sub.add_argument("--data", help="状态目录，演示与正式环境默认隔离")
        if name == "demo":
            sub.add_argument("--x3", action="store_true", help="额外生成 1080p60 和 HEVC 4K30 片段")
            sub.add_argument("--base-url", help="投影仪可访问的演示地址，含端口")
        else:
            sub.add_argument("--config", default="config.json")
        if name in {"watch", "demo", "serve"}:
            sub.add_argument("--host", default="127.0.0.1")
            sub.add_argument("--port", default=8787, type=int)
        if name == "rollback":
            sub.add_argument("version", type=int)
    args = cli.parse_args()
    try:
        return run(args)
    except KeyboardInterrupt:
        return 130 if args.command == "publish" else 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, RuntimeError, subprocess.CalledProcessError) as error:
        cli.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
