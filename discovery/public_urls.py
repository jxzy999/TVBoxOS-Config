"""Conservative, offline checks for entries destined for a public static feed."""

import ipaddress
import re
from urllib.parse import parse_qsl, unquote, urlsplit

from .network import _address


_LOCAL = (".localhost", ".local", ".lan", ".home", ".home.arpa", ".localdomain",
          ".internal", ".intranet", ".corp", ".private")
_PRIVATE = {
    "accesskeyid", "account", "apikey", "auth", "authorization", "authkey", "authsign",
    "bearer", "cookie", "cookies", "credential", "email", "header", "headers", "hdnea",
    "hdnts", "jwt", "key", "keypairid", "login", "pass", "password", "passwd", "phone", "pwd",
    "secret", "session", "sessionid", "sid", "sig", "sign", "signature", "ticket", "authcode",
    "token", "uid", "user", "userid", "username", "wssecret",
}
_URL_FIELDS = {"url", "api", "epg", "logo", "playUrl"}
_EXT_URLS = {"url", "api", "host", "site", "siteUrl", "json", "config"}
_NUMBERS = {"type", "searchable", "quickSearch", "filterable", "changeable", "playerType", "timeout"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff\\]")
_SECRET_TEXT = re.compile(r"(?i)://|(?:cookie|authorization|token|password|secret)\s*[:=]|bearer\s+|\S+@\S+")


def public_url(value: str) -> bool:
    """Check URLs literally, without resolving DNS or making requests."""
    if not isinstance(value, str) or len(value) > 4096:
        return False
    try:
        _address(value)
        parts = urlsplit(value)
        host = parts.hostname
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host or host.endswith(_LOCAL):
                return False
        else:
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                return False

        decoded = unquote(value)
        if (_CONTROL.search(decoded) or "|" in decoded or parts.fragment or _SECRET_TEXT.search(unquote(parts.path))
                or re.search(r"/(?:live|movie|series)/[^/]+/[^/]+/\d+\.(?:ts|m3u8|mp4)$", parts.path, re.I)):
            return False
        for name, field in parse_qsl(parts.query.replace(";", "&"), keep_blank_values=True):
            key = re.sub(r"[^a-z0-9]", "", unquote(name).lower())
            if (key in _PRIVATE or key.startswith(("xamz", "xgoog", "xoss"))
                    or key.endswith(("credential", "token", "signature", "accesskey", "secret",
                                     "apikey", "authorization", "password", "cookie", "authkey"))
                    or _SECRET_TEXT.search(unquote(field)) or unquote(field).startswith("//")):
                return False
        return True
    except ValueError:
        return False


def public_label(value):
    return (isinstance(value, str) and bool(value.strip()) and not _CONTROL.search(value)
            and not _SECRET_TEXT.search(value))


def public_entry(item: dict) -> bool:
    """Recheck all fields emitted by upstream. Reject new/opaque fields by default."""
    if not isinstance(item, dict) or not ("url" in item or "api" in item):
        return False
    for key, value in item.items():
        if key in _URL_FIELDS:
            if key == "api" and item.get("type") == 3 and isinstance(value, str) and re.fullmatch(r"csp_[\w.$]+", value):
                continue
            valid = public_url(value)
        elif key == "jar" and isinstance(value, str):
            path, sep, digest = value.partition(";md5;")
            valid = public_url(path) and (not sep or re.fullmatch(r"[a-fA-F0-9]{32}", digest) or public_url(digest))
        elif key == "ext" and isinstance(value, dict):
            valid = all((k in _EXT_URLS and public_url(v)) or
                        (k == "flag" and isinstance(v, list) and all(map(public_label, v))) for k, v in value.items())
        elif key == "ext":
            valid = public_url(value)
        elif key in {"key", "name", "ua"}:
            valid = public_label(value)
        elif key == "categories":
            valid = isinstance(value, list) and all(map(public_label, value))
        elif key in _NUMBERS:
            valid = type(value) is int
        else:
            return False
        if not valid:
            return False
    return True
