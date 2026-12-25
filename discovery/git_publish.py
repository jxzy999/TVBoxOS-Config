"""Publish a complete generated snapshot without checking out or staging files."""

import os
import re
import subprocess
from pathlib import Path
from typing import Callable


_FILES = {"config.json", "sites.json", "duo.json", "catalog.json", "discovery.m3u"}
_LINE = re.compile(r"lines/[0-9a-f]{24}\.json")
_MESSAGE = b"Publish TVBoxOS-Config static snapshot\n\nTVBoxOS-Config-Publisher: v1"


def _allowed(path):
    return isinstance(path, str) and (path in _FILES or _LINE.fullmatch(path) is not None)


def _read_tree(git, commit):
    if git("show", "-s", "--format=%B", commit).strip() != _MESSAGE:
        raise ValueError("目标分支并非由本发布器生成，已拒绝更新")
    blobs = {}
    for entry in git("ls-tree", "-rz", commit).split(b"\0"):
        if not entry:
            continue
        meta, path = entry.split(b"\t", 1)
        mode, kind, oid = meta.split()
        name = os.fsdecode(path)
        if mode != b"100644" or kind != b"blob" or not _allowed(name):
            raise ValueError("目标分支含未知文件，已拒绝更新")
        blobs[name] = oid
    if "config.json" not in blobs:
        raise ValueError("目标分支缺少主配置，已拒绝更新")
    return blobs


def _write_tree(git, blobs):
    # Only the allowlisted blobs above can enter the tree. No checkout, index or filters.
    root, lines = [], []
    for name, oid in sorted(blobs.items()):
        folder, _, filename = name.rpartition("/")
        target = lines if folder else root
        target.append(b"100644 blob " + oid + b"\t" + filename.encode() + b"\0")
    if lines:
        oid = git("mktree", "-z", data=b"".join(lines)).strip()
        root.append(b"040000 tree " + oid + b"\tlines\0")
    return git("mktree", "-z", data=b"".join(root)).strip()


def publish(files: dict[str, bytes], repo: Path, branch: str = "publish", remote: str = "origin",
            *, dry_run: bool = False, validate_previous: Callable[[bytes | None], None] | None = None) -> dict:
    """Compare with the remote tip. validate_previous receives old config bytes or None."""
    files = dict(files)
    if not files.get("config.json") or any(not _allowed(k) or not isinstance(v, bytes)
                                          for k, v in files.items()):
        raise ValueError("发布内容必须含非空 config.json，且只允许指定的静态文件")
    if not isinstance(remote, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", remote):
        raise ValueError("请指定仓库中已配置的远端名称")
    if not isinstance(branch, str) or not branch or branch.startswith(("-", "refs/")) or "\0" in branch:
        raise ValueError("无效的发布分支名")
    ref = "refs/heads/" + branch
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        env.pop(key, None)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    for role in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{role}_NAME"] = "TVBoxOS-Config"
        env[f"GIT_{role}_EMAIL"] = "publish@tvboxos-config.invalid"

    def git(*args, data=b"", allowed=(0,)):
        try:
            result = subprocess.run(["git", *args], cwd=repo, env=env, input=data,
                                    capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            raise OSError(f"Git {args[0]} 无法执行或超时") from None
        if result.returncode not in allowed:
            # Git stderr can contain a complete remote URL, including credentials.
            raise OSError(f"Git {args[0]} 失败（退出码 {result.returncode}），请检查远端、权限和分支状态")
        return result.stdout

    def tip():
        output = git("ls-remote", "--refs", remote, ref)
        for row in output.splitlines():
            oid, name = row.split(b"\t", 1)
            if name == ref.encode():
                return oid.decode("ascii")
        return None

    if git("check-ref-format", "--normalize", ref, allowed=(0, 1)).strip() != ref.encode():
        raise ValueError("无效的发布分支名")
    if git("symbolic-ref", "-q", "HEAD", allowed=(0, 1)).strip() == ref.encode():
        raise ValueError("发布分支必须与当前开发分支分开")
    fetch_urls = git("remote", "get-url", "--all", remote).splitlines()
    push_urls = git("remote", "get-url", "--push", "--all", remote).splitlines()
    if len(push_urls) != 1 or push_urls != fetch_urls:
        raise ValueError("远端必须只有一个地址，且读写指向同一仓库")

    previous = tip()
    old = {}
    if previous:
        git("fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
            "--refmap=", remote, ref)
        old = _read_tree(git, previous)
    if validate_previous is not None:
        validate_previous(git("cat-file", "blob", previous + ":config.json") if previous else None)

    write = () if dry_run else ("-w",)
    blobs = {name: git("hash-object", *write, "--no-filters", "--stdin", data=data).strip()
             for name, data in files.items()}
    changed = blobs != old
    result = {"changed": changed, "commit": previous, "branch": branch, "dry_run": dry_run}
    if dry_run or not changed:
        return result
    if tip() != previous:
        raise ValueError("发布期间远端分支已变更，请重新同步后重试")
    tree = _write_tree(git, blobs)
    parents = ("-p", previous) if previous else ()
    commit = git("commit-tree", tree.decode(), *parents, data=_MESSAGE + b"\n").strip().decode()
    # A single ordinary fast-forward push rejects competing commits after our last check.
    git("push", "--no-follow-tags", "--recurse-submodules=no", remote, f"{commit}:{ref}")
    result["commit"] = commit
    return result
