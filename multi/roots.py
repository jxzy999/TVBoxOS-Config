"""Rank data documents from published GitHub trees, collapsing identical Git blobs."""

import hashlib
import json
import re
from urllib.parse import quote

from .urls import canon

NON_DATA = re.compile(
    r"(?i)(?:^|/)(?:app|assets/(?:icons|fonts)|node_modules|docs?/(?:images|api)|src|lib|scripts?|dist|examples?|samples?|test[s]?|res|build|site[s]?/java|py|xp|xb|js|jsm|jars?|spiders?|xyq(?:tvbox)?|cat|maoo?xb|xbpq|history|backup|Android|__pycache__|vendor)(?:/|$)|(?:passwd|private|cookie|token|secret|login|user[_-]?data|credential|account|password|密钥|账号|私密|密码|证书|私有|node_modules|\.local\.|\.example\.|/\.|[\\%?#])"
)
MULTI = re.compile(
    r"多仓|多线|线路|仓库|多源|多接口|合集|聚合|多配置|总仓|接口|(?:[a-z]+)?(?:duo|multi|muti|more|duocang|cangku|duoxian|duoyuan|repo|storehouse|dc|boxlist|(?:api|tvbox)[_-]?(?:s|list))[-_0-9a-z]*\.",
    re.I,
)
BASIC = re.compile(
    r"(?i)(?:^|[-_/])(?:tvbox|catvod|影视仓|影视|box|vod|tv|tvb|mao|xy|maoox|影视源|直播|配置|首页|自用|index|api|config|drpy|source|main|playlist|default|app)(?:[.\-_\d]|$)"
)
IGNORE = re.compile(
    r"(?i)^(?:package(-lock)?|tsconfig|lint|lock|requirements|cmakelists|version|update|changes|manifest|token|channels?|lives?|iptv|epg|config[-_]sample|composer|vercel|meta|rules?|robots|headers?|openapi|swagger|logs?|changelog|poetry)\."
)
NON_TEXT = re.compile(r"(?i)\.(?!(?:jsonc?|txt|conf|config|api|jsn|box)$)[^.]+$")


def git_blob_id(body):
    """Git's public file identifier for grouping duplicate text files only."""
    header = b"blob " + str(len(body)).encode() + b"\0"
    return hashlib.sha1(header + body, usedforsecurity=False).hexdigest()


def rank(path, size):
    name = path.rsplit("/", 1)[-1]
    depth = path.count("/")
    if NON_DATA.search(path) or IGNORE.match(name) or depth > 3 or size > 3 * 1024**2:
        return None
    if name.lower() in ("readme.md", "readme.txt", "readme.zh-cn.md") and depth == 0:
        return 2
    if NON_TEXT.search(name) or size < 55:
        return None
    if MULTI.search(name) or "多仓" in path or "多线" in path:
        return 0
    if not depth and BASIC.search(name):
        return 1
    if depth == 0 and (name.lower().endswith((".txt", ".json", ".jsonc")) or "." not in name):
        return 3
    if BASIC.search(name) and depth <= 2:
        return 4
    if depth == 1 and path.split("/")[0].lower() in {
        "仓库",
        "多仓",
        "线路",
        "tv",
        "tvbox",
        "box",
        "api",
        "json",
        "config",
        "configs",
        "duo",
        "dy",
        "vod",
        "接口",
        "源",
        "source",
        "sources",
        "仓",
        "dc",
    }:
        return 5
    return None


def select(trees, preferred, per_repo=24):
    available = {}
    for file in trees.glob("*.json"):
        row = json.loads(file.read_bytes())
        if row["state"] == "OK":
            available[row["repo"]] = row
    order = list(
        dict.fromkeys(
            ["ouomj/my_tvbox", "noimank/tvbox", "qist/tvbox", "2hacc/TVBox", "liu673cn/bug"]
            + [r["repo"] for r in preferred]
            + sorted(available)
        )
    )
    records = {}
    for repo in order:
        if repo not in available or repo.casefold() == "jxzy999/tvboxos-config":
            continue
        row = available[repo]
        items = sorted((r, len(p), p, h, n) for p, h, n in row["files"] if (r := rank(p, n)) is not None)
        for r, _, p, h, n in items[:per_repo]:
            link = canon(
                f"https://raw.githubusercontent.com/{repo}/{row['branch']}/" + quote(p, safe="/.-_~"),
                readme=True,
            )
            if not link:
                continue
            if h in records:
                records[h]["copies"] += 1
                continue
            records[h] = dict(url=link, repo=repo, path=p, blob=h, rank=r, copies=1, size=n)
    return sorted(records.values(), key=lambda r: (r["rank"], -r["copies"], r["size"]))
