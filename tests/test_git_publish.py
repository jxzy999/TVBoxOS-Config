"""Git integration tests use private local repositories and file transport only."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from discovery.git_publish import publish


CONFIG = b'{"sites":[{"key":"demo"}]}\n'
LINE = "lines/" + "abcdef01" * 3 + ".json"
FILES = {"config.json": CONFIG, "duo.json": b"{}", "sites.json": CONFIG, LINE: CONFIG,
         "catalog.json": "中文\n".encode(), "discovery.m3u": b"#EXTM3U\r\n"}


class GitPublishTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        local_only = patch.dict(os.environ, GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_NOSYSTEM="1",
                                GIT_CONFIG_GLOBAL=os.devnull)
        local_only.start()
        self.addCleanup(local_only.stop)
        self.repo = Path(folder.name) / "source"
        self.remote = Path(folder.name) / "published.git"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("init", "-q", "--bare", "-b", "main", str(self.remote))
        self.git("remote", "add", "origin", str(self.remote))
        self.git("config", "user.name", "Local tests")
        self.git("config", "user.email", "tests@example.invalid")
        (self.repo / "app.py").write_bytes(b"original")
        self.git("add", "app.py")
        self.git("commit", "-qm", "Initial code")
        (self.repo / "app.py").write_bytes(b"staged")
        self.git("add", "app.py")
        (self.repo / "app.py").write_bytes(b"unstaged")
        (self.repo / "config.json").write_bytes(b"must stay local")

    def git(self, *args, remote=False):
        return subprocess.check_output(["git", *args], cwd=self.remote if remote else self.repo,
                                       stderr=subprocess.PIPE)

    def tip(self):
        return self.git("rev-parse", "refs/heads/publish", remote=True).decode().strip()

    def state(self):
        return (self.git("symbolic-ref", "HEAD"), self.git("rev-parse", "HEAD"),
                (self.repo / ".git/index").read_bytes(), (self.repo / "app.py").read_bytes(),
                (self.repo / "config.json").read_bytes())

    def test_orphan_snapshot_noop_update_and_rollback(self):
        before = self.state()
        previous = []
        result = publish(FILES, self.repo, validate_previous=previous.append)
        first = self.tip()
        self.assertTrue(result["changed"])
        self.assertEqual(result["commit"], first)
        self.assertEqual(self.git("rev-list", "--parents", "publish", remote=True).split(), [first.encode()])
        paths = self.git("ls-tree", "-r", "--name-only", "publish", remote=True).decode().splitlines()
        self.assertEqual(sorted(FILES), paths)
        for name, data in FILES.items():
            self.assertEqual(self.git("show", "publish:" + name, remote=True), data)

        with patch("discovery.git_publish.subprocess.run", wraps=subprocess.run) as calls:
            same = publish(dict(reversed(list(FILES.items()))), self.repo, validate_previous=previous.append)
        self.assertFalse(same["changed"])
        self.assertEqual(same["commit"], first)
        self.assertEqual(previous, [None, CONFIG])
        commands = [c.args[0][1] for c in calls.call_args_list]
        self.assertNotIn("push", commands)
        self.assertNotIn("commit-tree", commands)

        # A fresh checkout must fetch the remote parent even with no tracking ref.
        fresh = self.repo.parent / "fresh"
        self.git("init", "-q", "-b", "main", str(fresh))
        self.git("-C", str(fresh), "remote", "add", "origin", str(self.remote))
        changed = publish({"config.json": b"new"}, fresh)
        self.assertEqual(changed["commit"], self.tip())
        self.assertEqual(self.git("rev-parse", "publish^", remote=True).decode().strip(), first)
        self.assertEqual(self.git("ls-tree", "--name-only", "publish", remote=True), b"config.json\n")
        rollback = publish(FILES, self.repo)
        self.assertEqual(rollback["commit"], self.tip())
        self.assertEqual(self.git("rev-list", "--count", "publish", remote=True), b"3\n")
        self.assertEqual(self.git("diff", "publish", first, remote=True), b"")
        self.assertEqual(self.state(), before)

    def test_preview_does_not_create_commit_or_branch(self):
        before = self.state()
        preview = publish(FILES, self.repo, dry_run=True)
        self.assertTrue(preview["changed"])
        self.assertIsNone(preview["commit"])
        self.assertEqual(self.git("branch", "--list", remote=True), b"")
        self.assertEqual(before, self.state())
        first = publish(FILES, self.repo)["commit"]
        self.assertFalse(publish(FILES, self.repo, dry_run=True)["changed"])
        preview = publish({"config.json": b"new"}, self.repo, dry_run=True)
        self.assertTrue(preview["changed"])
        self.assertEqual(preview["commit"], first)
        self.assertEqual(self.tip(), first)

    def test_rejects_unmanaged_branch_even_with_allowed_filenames(self):
        self.git("add", "config.json")
        self.git("rm", "--cached", "-f", "app.py")
        self.git("commit", "-qm", "Manual snapshot")
        self.git("push", "origin", "HEAD:refs/heads/publish")
        old = self.tip()
        with self.assertRaises(ValueError):
            publish(FILES, self.repo)
        self.assertEqual(self.tip(), old)

    def test_only_allowed_static_paths_and_independent_target(self):
        for path in ("../config.json", "lines/a.json", "lines/" + "A" * 24 + ".json",
                     ".github/workflows/run.yml", "py_discovery.py", ".env", "lines/../config.json"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                publish({"config.json": CONFIG, path: b"no"}, self.repo)
        for snapshot in ({}, {"config.json": b""}, {"config.json": "not bytes"}):
            with self.assertRaises(ValueError):
                publish(snapshot, self.repo)
        for args in ({"branch": "main"}, {"branch": "-bad"}, {"branch": "refs/heads/main"},
                     {"branch": "release:main"}, {"branch": "release//candidate"},
                     {"remote": "--all"}, {"remote": "https://example.invalid/"}):
            with self.assertRaises(ValueError):
                publish(FILES, self.repo, **args)
        self.assertEqual(self.git("branch", "--list", remote=True), b"")

    def test_remote_push_target_must_match_reviewed_branch(self):
        self.git("remote", "set-url", "--push", "origin", str(self.repo / "different"))
        with self.assertRaises(ValueError):
            publish(FILES, self.repo)
        self.assertEqual(self.git("branch", "--list", remote=True), b"")

    def test_marker_does_not_authorize_removing_other_files(self):
        publish(FILES, self.repo)
        message = self.git("show", "-s", "--format=%B", "publish", remote=True).decode()
        self.git("commit", "-qm", message)
        self.git("push", "origin", "HEAD:refs/heads/unmanaged")
        with self.assertRaisesRegex(ValueError, "未知文件"):
            publish(FILES, self.repo, "unmanaged")

    def test_guard_and_concurrent_update(self):
        first = publish(FILES, self.repo)["commit"]

        def reject(data):
            self.assertEqual(data, CONFIG)
            raise ValueError("shrink")

        for dry_run in (True, False):
            with self.assertRaisesRegex(ValueError, "shrink"):
                publish({"config.json": b"new"}, self.repo, dry_run=dry_run, validate_previous=reject)
        self.assertEqual(self.tip(), first)

        def compete(data):
            self.assertEqual(data, CONFIG)
            publish({"config.json": b"competing"}, self.repo)

        with self.assertRaises(ValueError):
            publish({"config.json": b"stale"}, self.repo, validate_previous=compete)
        self.assertEqual(self.git("show", "publish:config.json", remote=True), b"competing")

    def test_remote_error_is_sanitized(self):
        # Missing local target whose path must not be echoed through Git stderr.
        self.git("remote", "set-url", "origin", str(self.repo / "private-marker"))
        with self.assertRaises(OSError) as error:
            publish(FILES, self.repo)
        self.assertNotIn("private-marker", str(error.exception))
