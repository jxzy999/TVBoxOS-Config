"""Canonical public configuration locations. Never try credentials or load code."""

import ipaddress
import re
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from discovery.public_urls import public_url

_RAW = "raw.githubusercontent.com"
MIRRORS = {
    "raw.fastgit.org",
    "raw.fgit.cf",
    "raw.iqiq.io",
    "raw.gitmirror.com",
    "raw.kgithub.com",
    "raw.github.com",
    "raw.staticdn.net",
}
DATA_HOSTS = {
    _RAW,
    "gitee.com",
    "gitlab.com",
    "jihulab.com",
    "codeberg.org",
    "bitbucket.org",
    "gitcode.net",
    "gitlab.cn",
}
BLOCKED = re.compile(
    r"(?i)(?:^|[./_-])(?:admin|login|signout|logout|auth|register|signup|oauth|secret|session|token|passw(?:or)?d|webhook|cookie|passwd|private|credentials?|secretkey|accesskey|bearer|authorization|api[-_]?key|proxy|userpass|wp-login|wp-admin)(?:[./_-]|$)"
    r"|(?:^|/)[0-9a-f]{32,}(?:\W|$)|(?:\d{1,3}\.){3}\d{1,3}:\d+@|[\x00-\x1f\\#?@|<>\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]"
)
BINARY = re.compile(
    r"(?i)\.(?:apk|apks|aab|m3u8?|ts|aac|mp[234]|mkv|mov|avi|mpd|flv|ogg|m4a|rmvb|png|jpe?g|webp|svg|gif|avif|bmp|jar|dex|so|bin|exe|sh|pyc?|cjs|mjs|js|js\.md5|bat|rar|7z|gz|tgz|tar|zip|html?|css|xml|pdf|torrent|db|sqlite|class|keystore|key|pem|md5|log|wasm|dll)(?:$|[/;])"
)
BAD_HOSTS = {
    "github.com",
    "t.me",
    "localhost",
    "api.github.com",
    "www.github.com",
    "telegram.me",
    "download.fastgit.org",
    "youtube.com",
    "youtu.be",
    "www.youtube.com",
    "chatgpt.com",
    "discord.com",
    "qq.com",
    "www.qq.com",
    "pan.baidu.com",
    "pan.quark.cn",
    "drive.uc.cn",
    "www.aliyundrive.com",
    "www.alipan.com",
    "drive.google.com",
    "t.cn",
    "bit.ly",
    "url.cn",
    "tinyurl.com",
    "go.to",
}
COMPONENT = r"[a-zA-Z0-9_.-]+"
SENSITIVE_PATH = re.compile(
    r"(?i)(?:^|/)(?:1[3-9]\d{9}|[a-z0-9_+-]{28,})(?:/|\.\w+$|$)|(?:^|/)(?:user(?:name|id)?|account|ticket|auth|personal|sig|session)(?:\W|_|$)|"
    r"(?:^|/)(?:login|password|pwd|key|private|auth|credential|secret|token|user|sig|ticket|session|header|cookie|passwd|jwt|uid)[=:._-]|(?:^|/)(?:gh[pousr]_|github_pat_|AKIA)[a-zA-Z0-9_]{12,}|(?:[?&=@;]|://)|(?:密码|密钥|私密|账号|个人令牌|加群|微信|手机号|群号|凭据)"
)


def canon(raw, base="", *, readme=False):
    if not isinstance(raw, str) or not 0 < len(raw) <= 1200:
        return ""
    raw = raw.strip()
    if not raw or re.search(r"[\x00-\x1f\\\x7f\ud800-\udfff]", raw) or raw.startswith(("#", "?", "//")):
        return ""
    try:
        value = urljoin(base, raw)
        p = urlsplit(value)
        if (
            p.scheme not in {"http", "https"}
            or not p.hostname
            or p.username is not None
            or p.password is not None
            or p.port not in (None, 80, 443)
            or "%" in p.netloc
        ):
            return ""
        host = p.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if p.port is not None and p.port != {"http": 80, "https": 443}[p.scheme]:
            return ""
        if p.query or p.fragment or ":" in host or ".." in host:
            return ""
        path = unquote(p.path or "/", errors="strict")
        if "%" in path or "/.." in path or re.search(r"(?i)%(?:2f|5c|3f|23|00|26|3a|40)", p.path):
            return ""
        # Resolve explicit mirrors to the project's own public raw URL, never
        # send a nested address to a third-party proxy or relay.
        m = re.fullmatch(r"/(?:https?://)?raw\.githubusercontent\.com/(.+)", path, re.I)
        js = re.fullmatch(r"/gh/(" + COMPONENT + r"/" + COMPONENT + r")@(" + COMPONENT + r")/(.+)", path)
        if m:
            host, path = _RAW, "/" + m[1]
        elif host in MIRRORS:
            host = _RAW
        elif js and (host == "jsdelivr.net" or host.endswith(".jsdelivr.net")):
            host, path = _RAW, f"/{js[1]}/{js[2]}/{js[3]}"
        elif host in {"github.com", "www.github.com"}:
            hit = re.fullmatch(
                r"/(" + COMPONENT + r"/" + COMPONENT + r")/(?:blob|raw)/(?:refs/heads/)?(.+)", path
            )
            if not hit:
                return ""
            host, path = _RAW, "/" + hit[1] + "/" + hit[2]
        elif host == "gitee.com":
            path = path.replace("/blob/", "/raw/", 1)
        elif host in ("gitlab.com", "jihulab.com", "gitlab.cn"):
            path = path.replace("/-/blob/", "/-/raw/", 1)
        if host == _RAW:
            path = re.sub(r"^(/[^/]+/[^/]+/)refs/heads/", r"\1", path)
            if not re.fullmatch("/" + COMPONENT + "/" + COMPONENT + r"/[^/]+/.+", path):
                return ""
            if path.lower().startswith("/jxzy999/tvboxos-config/"):
                return ""
        if (
            ":" in path
            or host in BAD_HOSTS
            or host.endswith(
                (".onion", ".invalid", ".test", ".example", ".internal", ".arpa", ".localdomain")
            )
        ):
            return ""
        if re.search(
            r"(?i)(?:^|[.\-])(?:ghproxy|ghfast|gh-proxy|proxy|localhost|localtest|nip\.io|sslip\.io|ip6-localhost|local)(?:[.\-]|$)",
            host,
        ):
            return ""
        if (
            BLOCKED.search(path)
            or re.search(r"(?i)(?:^|\.)[0-9a-f]{32,}(?:\.|$)", host)
            or re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)", host + path)
            or SENSITIVE_PATH.search(path)
            or BINARY.search(path)
            or "/." in path
            or "//" in path
        ):
            return ""
        if path.lower().endswith(".md") and (
            not readme
            or host not in DATA_HOSTS
            or not path.lower().endswith(("/readme.md", "/readme.zh-cn.md"))
        ):
            return ""
        if (
            host in DATA_HOSTS - {"raw.githubusercontent.com"}
            and "/raw/" not in path
            and "/src/branch/" not in path
        ):
            return ""
        if host == _RAW and re.search(
            r"(?i)/(?:\.env|id_rsa|credentials|apikey|toolchains?|node_modules|\.git|auth|private|cookies?|secrets?)(?:/|\.|$)",
            path,
        ):
            return ""
        if not re.fullmatch(r"[a-z0-9.-]+", host):
            return ""
        url = urlunsplit(
            ("https" if host in DATA_HOSTS else p.scheme, host, quote(path, safe="/-_.~"), "", "")
        )
        return url if len(url) <= 1200 and public_url(url) else ""
    except (ValueError, UnicodeError, TypeError, RecursionError):
        return ""


def public_ip(text):
    value = ipaddress.ip_address(text)
    return (
        value.is_global
        and not value.is_multicast
        and not value.is_reserved
        and not value.is_loopback
        and not value.is_link_local
    )
