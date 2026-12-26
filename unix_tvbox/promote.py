"""Append explicitly selected, decoded native CMS sites to the existing publish branch."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from audit_tools.catalog_probe import APPROVED, digest
from audit_tools.stage import inventory
from discovery import git_publish
from discovery.drive import drive_class
from discovery.public_urls import public_entry, public_url
from discovery.static_feed import encode, raw_base

REPO = Path(__file__).resolve().parents[1]
OWNER = "jxzy999/TVBoxOS-Config"
REF = "refs/heads/publish"
TARGET = raw_base(OWNER) + "/publish/config.json"
_SITE_FIELDS = {"key", "name", "type", "api", "searchable", "quickSearch", "filterable"}
_SITE_KEY = re.compile(r"x3_(?:L[0-9]{2}-S[0-9]{3}|cms_[0-9a-f]{16})")


def direct_playback(row):
    proxy = row.get("proxy", {})
    stages = row.get("stages", {})
    play = stages.get("play", {})
    if (
        proxy.get("status") != "存在直连"
        or proxy.get("proxied") != 0
        or proxy.get("unknown") != 0
        or not proxy.get("direct")
        or proxy.get("declared") is not False
        or proxy.get("entryProxy") is not False
        or any(stages.get(key, {}).get("status") != "OK" for key in ("home", "detail", "resolve", "play"))
        or not stages["resolve"].get("direct")
        or stages.get("manifest", {}).get("status") not in ("OK", "DIRECT")
        or play.get("ptsAdvanced") is not True
        or any(type(play.get(k)) is not int or play[k] < 2 for k in ("frames", "distinctFrames"))
        or not any(
            s.get("play") == play
            and s.get("manifest") == stages["manifest"]
            and re.fullmatch("[0-9a-f]{64}", s.get("mediaHash", ""))
            for s in row.get("samples", [])
        )
    ):
        return False
    return True


def _verified(site, sid, fingerprint, row):
    api = site.get("api")
    if (
        type(site.get("type")) is not int
        or site["type"] not in (0, 1)
        or drive_class(site)
        or not public_url(api)
        or digest(api.encode()) != APPROVED.get(sid)
        or row.get("kind") != "sites"
        or row.get("hash") != fingerprint
        or row.get("adapter") != "CMS"
        or row.get("error")
        or row.get("excluded")
        or row.get("route") != "样本直连出帧"
    ):
        raise ValueError("未验证的原生点播入口 " + sid)
    if not direct_playback(row):
        raise ValueError("缺少无代理解码证据 " + sid)
    result = dict(
        key="x3_" + sid,
        name=site.get("name"),
        type=site["type"],
        api=api,
        searchable=0,
        quickSearch=0,
        filterable=0,
    )
    if not public_entry(result) or row.get("name") != result["name"]:
        raise ValueError("公开字段不符合要求 " + sid)
    return result


def select(work, report, entries):
    if not entries or len(set(entries)) != len(entries) or any(not APPROVED.get(sid) for sid in entries):
        raise ValueError("请选择不重复的已审核编号")
    evidence = {}
    with (report / "evidence.jsonl").open(encoding="utf-8-sig") as src:
        for line in src:
            row = json.loads(line)
            if row["id"] in entries:
                if row["id"] in evidence:
                    raise ValueError("证据编号重复")
                evidence[row["id"]] = row
    selected = {
        sid: _verified(site, sid, fp, evidence.get(sid, {}))
        for sid, kind, site, fp, _ in inventory(work)
        if kind == "sites" and sid in entries
    }
    if len(selected) != len(entries):
        raise ValueError("原始快照缺少所选条目")
    return [selected[sid] for sid in entries]


def append(files, sites, *, allow_managed_update=False):
    files = dict(files)
    raw = files["config.json"]
    doc = json.loads(raw)
    if (
        raw != files.get("sites.json")
        or raw != encode(doc)
        or not isinstance(doc.get("sites"), list)
        or json.loads(files["duo.json"])["urls"][0].get("url") != TARGET
    ):
        raise ValueError("线上配置、别名或多仓入口与发布格式不匹配")
    added = []
    for site in sites:
        matches = [r for r in doc["sites"] if r.get("key") == site["key"] or r.get("api") == site["api"]]
        if matches == [site]:
            continue
        if matches:
            if allow_managed_update and len(matches) == 1:
                from .patrol import _managed

                original = matches[0]
                if (
                    _managed(original)
                    and _managed(site)
                    and original["api"] == site["api"]
                    and original["key"] == site["key"]
                ):
                    doc["sites"][doc["sites"].index(original)] = site
                    continue
            raise ValueError("线上已存在相同键或接口，拒绝覆盖")
        doc["sites"].append(site)
        added.append(site["key"])
    files["config.json"] = files["sites.json"] = encode(doc)
    if len(files["config.json"]) > 4 * 1024 * 1024:
        raise ValueError("超出静态配置容量")
    return files, added


def _git(*args):
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_COMMON_DIR",
            "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        }
    }
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    result = subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, env=env, stdin=subprocess.DEVNULL, timeout=120
    )
    if result.returncode:
        raise OSError("Git 操作失败 " + args[0])
    return result.stdout


def _tip():
    fetch = _git("remote", "get-url", "--all", "origin").splitlines()
    push = _git("remote", "get-url", "--push", "--all", "origin").splitlines()
    if (
        len(fetch) != 1
        or fetch != push
        or fetch[0]
        not in {
            (prefix + OWNER + suffix).encode()
            for prefix in ("https://github.com/", "git@github.com:")
            for suffix in ("", ".git")
        }
    ):
        raise ValueError("远端必须为指定 GitHub 仓库")
    lines = _git("ls-remote", "--refs", "origin", REF).splitlines()
    if len(lines) != 1 or not re.fullmatch(rb"[0-9a-f]{40}\trefs/heads/publish", lines[0]):
        raise ValueError("未找到唯一的正式发布分支")
    return lines[0][:40].decode()


def promote(work, report, entries, *, push=False):
    if push:
        raise ValueError("请通过 unix_tvbox.pipeline 完成安卓验收后发布")
    return promote_sites(select(work, report, entries), push=push)


def _validated_sites(sites):
    """Snapshot and validate each accepted CMS site before any remote operation."""
    if not isinstance(sites, list):
        raise ValueError("待发布站点必须是数组")
    keys, apis = {}, {}
    for raw in sites:
        if not isinstance(raw, dict) or set(raw) != _SITE_FIELDS:
            raise ValueError("待发布站点包含缺失或额外字段")
        site = dict(raw)
        if (
            not public_entry(site)
            or not _SITE_KEY.fullmatch(site["key"])
            or not public_url(site["api"])
            or drive_class(site)
            or any(
                type(site[k]) is not int or site[k] not in (0, 1)
                for k in ("type", "searchable", "quickSearch")
            )
            or type(site["filterable"]) is not int
            or site["filterable"] != 0
        ):
            raise ValueError("只允许有效的公开原生点播站点")
        if keys.setdefault(site["key"], site) != site or apis.setdefault(site["api"], site) != site:
            raise ValueError("新增条目的键或接口冲突")
    return list(keys.values())


def promote_sites(sites, *, push=False, retire_state=None):
    """Append caller-verified public TVBox sites. Preview unless push is explicitly True."""
    if type(push) is not bool:
        raise ValueError("push 必须是布尔值")
    selected = _validated_sites(sites)
    tip = _tip()
    _git("fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules", "--refmap=", "origin", REF)
    tree = git_publish._read_tree(_git, tip)
    old = {name: _git("cat-file", "blob", oid.decode()) for name, oid in tree.items()}
    files, added = append(old, selected, allow_managed_update=True)
    previous_sites = json.loads(old["config.json"])["sites"]
    updated = [r["key"] for r in selected if r["key"] not in added and r not in previous_sites]
    removed = []
    if retire_state is not None:
        from .patrol import confirmed_retirements

        original = json.loads(old["config.json"])["sites"]
        doomed = confirmed_retirements(retire_state, original)
        removed = [s["key"] for s in doomed if s["key"] not in {i["key"] for i in selected}]
        if removed:
            doc = json.loads(files["config.json"])
            doc["sites"] = [r for r in doc["sites"] if r["key"] not in removed]
            if (
                not doc["sites"]
                or len(original) - len(doc["sites"]) > len(removed)
                or 4 * len(removed) > len(original)
            ):
                raise ValueError("站点缩减超限")
            files["config.json"] = files["sites.json"] = encode(doc)

    def validate(previous):
        # Guard the entire snapshot, including concurrent changes to side files.
        if previous != old["config.json"] or _tip() != tip:
            raise ValueError("远端已有更新，请重新预览")

    result = git_publish.publish(files, REPO, dry_run=not push, validate_previous=validate)
    return dict(result, added=added, updated=updated, removed=removed, preservedFiles=len(old) - 2, base=tip)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument("report", type=Path)
    p.add_argument("--entry", action="append", required=True)
    a = p.parse_args()
    print(json.dumps(promote(a.work, a.report, a.entry), ensure_ascii=False, indent=2))
