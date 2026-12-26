"""Parse public text. JSONC is data: never evaluate scripts or install dependencies."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from discovery.public_urls import public_label
from discovery.upstream import _document

from .fetch import digest
from .urls import canon

SOURCES = (
    "urls",
    "storeHouse",
    "storehouse",
    "storeHouses",
    "storehouses",
    "repositories",
    "sources",
    "store",
)
TEXT_LINK = re.compile(r'https?://[^\s<>\x60\[\](){}"\x27，。；：】【（）<>]+', re.I)
KEYWORDS = re.compile(
    "多仓|仓库|多线|接口|配置|订阅|备用|影视源|单仓|线路|自用|源地址|TVBox|影视仓|猫影视|聚合|影视盒子|影视接口|点播|TV源",
    re.I,
)
NOTCONFIG = re.compile(
    "更新日志|issue|软件下载|Telegram|安装包|教程|群聊|群组|直播源|tg群|赞赏|捐赠|说明书|免责|微信公众号|开源地址|新闻|频道地址|token|password|cookie|密钥|授权码|密码|^\\[!\\[",
    re.I,
)
SECRET = re.compile(
    r"(?i)(://|cookie|passwd|password|secret|token|授权码|密钥|看片群|加群|加微|联系|电报群|[0-9]{8,}|[a-z0-9+._-]+@[a-z0-9]+|www\.|t\.me/|vx[:：]|QQ[:：])"
)
CONTROL = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


@dataclass
class Config:
    url: str
    state: str
    sha: str = ""
    base: str = ""
    children: list = field(default_factory=list)
    providers: list = field(default_factory=list)
    live: list = field(default_factory=list)
    parsers: int = 0
    plugin: bool = False
    strict: bool = False
    blocked: int = 0
    compatible: bool = False
    relative: bool = False
    normalized: str = ""


def label(value, fallback="", width=36):
    if not isinstance(value, str) or not value:
        return fallback
    value = " ".join(CONTROL.sub(" ", value).split()).strip(" =+@-#|丨")
    if (
        not public_label(value)
        or SECRET.search(value)
        or value[:1] in {"=", "@", "+", "-"}
        or re.search(r"[<>]|广告|联系方式|微信|公众号|加群|群号|扫码|推广|电报|微[信♥]|Q群", value, re.I)
    ):
        return fallback
    return value[:width].rstrip(" =+@-#|丨") or fallback


def strip_comments(text):
    """Remove JSON comments only outside strings. Refuse an unfinished block."""
    start = i = 0
    buf = []
    while i < len(text):
        if text[i] == '"':
            _, i = json.decoder.scanstring(text, i + 1, False)
        elif text.startswith(("//", "/*"), i):
            buf.extend((text[start:i], " "))
            if text[i + 1] == "/":
                end = text.find("\n", i)
                i = end if end != -1 else len(text)
            else:
                end = text.find("*/", i + 2)
                if end == -1:
                    raise ValueError("unterminated comment")
                i = end + 2
            start = i
        else:
            i += 1
    return "".join(buf) + text[start:]


def obj(text):
    try:
        return json.loads(text), True, True
    except (ValueError, RecursionError):
        pass
    if not text.startswith(("{", "[", "/*", "//")) and "{" not in text[:501]:
        return None, False, False
    try:
        # Gson's JsonParser accepts JSON with comments. Only mark these files
        # eligible if removing comments alone yields a valid document.
        return json.loads(strip_comments(text)), False, True
    except (ValueError, RecursionError):
        pass
    try:
        return _document(text.encode()), False, False
    except (UnicodeError, ValueError, RecursionError):
        pass
    try:
        # Some older public text includes raw newlines inside strings. Extract
        # the fields for local checks only. Never link this whole file in X3.
        return json.loads(strip_comments(text), strict=False), False, False
    except (ValueError, RecursionError):
        pass
    # Some files add a text description before a literal object. Accept only
    # a standalone data block. No assignment, function call or embedded JS.
    p = text.find("{")
    if 0 < p <= 500 and text.rstrip().endswith("}") and not re.search(r"[=();<>]", text[:p]):
        try:
            return _document(text[p:].encode()), False, False
        except (ValueError, UnicodeError, RecursionError):
            pass
    return None, False, False


def clean_refs(s):
    return [w for w in s if isinstance(w, dict)] if isinstance(s, list) else []


def _children(cfg, seq):
    seen = set()
    for name, raw in seq:
        url = canon(raw, cfg.base)
        if not url:
            cfg.blocked += 1
            continue
        if url != cfg.url and url not in seen:
            cfg.children.append((label(name), url))
            seen.add(url)
        if len(seen) >= 1500:
            break


def _links(doc):
    for kind in SOURCES:
        array = doc.get(kind)
        if not isinstance(array, list):
            continue
        for z in array:
            if isinstance(z, str):
                yield "", z
            elif isinstance(z, dict):
                yield (
                    z.get("name") or z.get("sourceName") or z.get("title"),
                    z.get("url") or z.get("sourceUrl") or z.get("api"),
                )


def readme_refs(data):
    topic = False
    for line in data.splitlines():
        if len(line) > 2000 or NOTCONFIG.search(line):
            continue
        if line.startswith("#"):
            topic = bool(KEYWORDS.search(line))
        for m in TEXT_LINK.finditer(line):
            value = m[0].rstrip("!。，:;.,*_~")
            try:
                path = unquote(urlsplit(value).path or "/")
            except ValueError:
                continue
            if not path.lower().endswith(
                (".json", ".jsonc", ".txt", ".config", ".conf", ".box", "/tv", "/tv/", "/tvbox", "/duo")
            ):
                continue
            prefix = line[: m.start()]
            if not (
                KEYWORDS.search(prefix)
                or KEYWORDS.search(path)
                or topic
                or re.search(r"/(?:dc|duo|tvbox|config|api|duocang|box|multi)\.", path, re.I)
            ):
                continue
            yield "", value


def parse(row, raw):
    cfg = Config(row["url"], "UNRECOGNIZED", row.get("sha") or digest(raw), row.get("target") or row["url"])
    utf = True
    try:
        source = raw.decode("utf-8-sig")
    except UnicodeError:
        utf = False
        try:
            source = raw.decode("gb18030")
        except UnicodeError:
            return cfg
    if cfg.url.lower().endswith(("/readme.md", "/readme.zh-cn.md", "/readme.txt")):
        _children(cfg, readme_refs(source))
        cfg.state = "README"
        return cfg
    d, strict, gson = obj(source.strip())
    if (
        isinstance(d, list)
        and d
        and len(d) <= 1500
        and all(isinstance(i, dict) and "sourceUrl" in i for i in d)
    ):
        d = {"storeHouse": d}
    if not isinstance(d, dict):
        if KEYWORDS.search(source[:100]) and "#genre#" not in source.lower() and len(source) <= 180000:
            _children(cfg, readme_refs(source))
            if cfg.children:
                cfg.state = "LINKS"
        return cfg
    try:
        cfg.normalized = digest(
            json.dumps(d, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        )
    except (UnicodeError, ValueError, RecursionError):
        return cfg
    cfg.strict = strict
    _children(cfg, _links(d))
    cfg.providers = [
        s
        for s in clean_refs(d.get("sites"))
        if isinstance(s.get("api"), str) and s["api"].strip() and (s.get("name") or s.get("key"))
    ]
    cfg.live = [s for s in clean_refs(d.get("lives")) if s.get("url") or s.get("api") or s.get("channels")]
    cfg.parsers = len([s for s in clean_refs(d.get("parses")) if s.get("url")])
    cfg.plugin = bool(
        d.get("spider") or any(s.get("jar") or str(s.get("type")) == "3" for s in cfg.providers)
    )
    cfg.compatible = bool(utf and gson and cfg.providers and x3_shape(d))
    cfg.relative = bool(
        re.search(r'"(?:spider|ext|api|jar|url)"\s*:\s*"(?![a-z]+://|csp_|[{}])[^"]+', source, re.I)
    )
    if cfg.providers:
        cfg.state = "SITES"
    elif cfg.children:
        cfg.state = "INDEX"
    elif cfg.live:
        cfg.state = "LIVE"
    elif cfg.parsers:
        cfg.state = "PARSERS"
    return cfg


def x3_shape(doc):
    """Conservative subset of the X3 ConfigDocument/ApiConfig checks.

    The app may accept more. This does not test plugin execution or playback.
    """

    def text(o, k):
        return isinstance(o.get(k), str) and bool(o[k].strip())

    def strings(o, keys):
        return all(
            isinstance(o.get(k, []), list) and all(isinstance(e, str) for e in o.get(k, [])) for k in keys
        )

    for key in ("sites", "doh", "rules", "lives", "parses"):
        if not isinstance(doc.get(key, []), list) or not all(isinstance(s, dict) for s in doc.get(key, [])):
            return False
    if not doc.get("sites") or not strings(doc, ("hosts", "ads", "flags")):
        return False
    keys = set()
    for s in doc["sites"]:
        if not text(s, "api") or not text(s, "key") or str(s.get("type")) not in ("0", "1", "3", "4", "-1"):
            return False
        if "name" in s and not text(s, "name"):
            return False
        if not strings(s, ("categories",)):
            return False
        if s["key"].strip() in keys:
            return False
        keys.add(s["key"].strip())
    for entry in doc.get("parses", []):
        if not text(entry, "name") or not text(entry, "url") or not isinstance(entry.get("ext", {}), dict):
            return False
    if any("name" in e and not text(e, "name") for e in doc.get("doh", [])):
        return False
    for rule in doc.get("rules", []):
        if "host" in rule and (not text(rule, "host") or not strings(rule, ("rule", "filter"))):
            return False
        if "hosts" in rule and not strings(rule, ("hosts", "script", "regex")):
            return False
    if doc.get("lives") and not all(
        text(live, "url") or text(live, "api") or "proxy://" in json.dumps(live) for live in doc["lives"]
    ):
        return False
    return True
