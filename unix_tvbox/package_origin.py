"""Report only observed package contents and public source associations.

No plugin is loaded. Committed build checksums identify possible versions,
not a licence or proof of a reproducible build.
"""

import argparse
import hashlib
import re
import subprocess
import zipfile
from collections import defaultdict
from pathlib import Path

from audit_tools.stage import sha

from . import history, logic

SOURCE = re.compile(r"\.(java|kt|kts|c|cc|cpp|h|hpp)$", re.I)
NOTICE = re.compile(r"(?:^|/)(?:LICENSE|COPYING|NOTICE|README)(?:[.][^/]*)?$", re.I)
LOCAL = "db4cf26356fa59d1331769f11cbbfb2a779227e6"
MARKET = "edd26315f453a4967a85048dbfd6aaf4537df5b5"


def inspect(path):
    with zipfile.ZipFile(path) as z:
        files = [n for n in z.namelist() if not n.endswith("/")]
    return dict(
        DEX文件=sum(n.endswith(".dex") for n in files),
        原生库文件=sum(n.endswith(".so") for n in files),
        源文件=sum(bool(SOURCE.search(n)) for n in files),
        许可或说明文件=sum(bool(NOTICE.search(n)) for n in files),
    )


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], timeout=40)


def _record(repo, rev):
    path = "jar/custom_spider.jar"
    tree = git(repo, "ls-tree", "-r", rev).decode()
    files = {r.split("\t")[-1]: r.split()[2] for r in tree.splitlines() if "\t" in r}
    check = git(repo, "show", rev + ":" + path + ".md5").strip().decode("ascii").lower()
    if not re.fullmatch("[0-9a-f]{32}", check):
        raise ValueError("Unexpected published checksum")
    return files, files.get(path), check


def build(snapshot, ledger, repo):
    selected = logic.select(snapshot, ledger)
    packages = defaultdict(list)
    for s in selected.values():
        if s.dep and s.dep.get("state") == "DEX":
            packages[s.dep["digest"]].append(s)
    matches = [(rev, *_record(repo, rev)) for rev in (LOCAL, MARKET)]
    rows = []
    for dep, items in sorted(packages.items()):
        if not re.fullmatch("[0-9a-f]{64}", dep):
            raise ValueError("Invalid identity")
        path = snapshot / "deps" / dep
        body = path.read_bytes()
        if sha(body) != dep:
            raise ValueError("Stale package")
        githash = git(repo, "hash-object", str(path.resolve())).decode().strip()
        # Compare with the project's historical release metadata. Trust the SHA-256
        # of the local snapshot for package identity, never this legacy checksum.
        released = hashlib.md5(body, usedforsecurity=False).hexdigest()
        revision = method = names = ""
        for rev, files, artifact, check in matches:
            if check != released:
                continue
            if artifact and artifact != githash:
                raise ValueError("Release identity conflict")
            found = sorted(
                {
                    s.item["api"][4:]
                    for s in items
                    if "app/src/main/java/com/github/catvod/spider/" + s.item["api"][4:] + ".java" in files
                }
            )
            if found:
                revision = rev
                method = "提交中有一致的JAR文件" if artifact else "历史发布校验值一致"
                names = " / ".join(found)
        rows.append(
            dict(
                包指纹=dep,
                待适配数=len(items),
                入口类数=len({s.item["api"] for s in items}),
                **inspect(path),
                来源证据=method or "未匹配到对应源码版本",
                源码提交=revision,
                入口源码=names,
                再分发许可="未核实",
            )
        )
    if not rows:
        raise ValueError("Empty package index")
    history._write(ledger / "插件包来源.csv", rows[0].keys(), rows)
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("snapshot", type=Path)
    p.add_argument("repo", type=Path, help="Local FongMi/CatVodSpider Git history")
    p.add_argument("--ledger", type=Path, default=Path("audit"))
    a = p.parse_args()
    rows = build(a.snapshot, a.ledger, a.repo)
    print(len(rows), sum(r["待适配数"] for r in rows), sum(bool(r["源码提交"]) for r in rows))
