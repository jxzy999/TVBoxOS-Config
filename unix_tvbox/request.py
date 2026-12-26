"""One bounded public transport operation, including DNS and the entire response body."""

import json
import re
import subprocess
import sys
from urllib.parse import urlsplit

from discovery.network import _request

from .http import Failure, public_dns


def read_prefix(transport, url, timeout, limit):
    """Validate a response to an explicit initial byte range, without stitching files."""
    if type(limit) is not int or not 1 <= limit <= 16 * 1024 * 1024:
        raise Failure("SIZE_LIMIT")
    code, headers, data = transport(
        url, timeout, limit + 1, headers={"Range": f"bytes=0-{limit - 1}"}, probe=True
    )
    if code not in (200, 206):
        return code, None, b""
    if len(data) > limit:
        raise Failure("SIZE_LIMIT")
    length = headers.get("Content-Length")
    if not data or (length is not None and length != str(len(data))):
        raise Failure("INVALID_RANGE")
    bounds = headers.get("Content-Range")
    if code == 206:
        match = re.fullmatch(r"bytes 0-([0-9]{1,10})/([0-9]{1,17})", bounds or "")
        if not match or int(match[1]) + 1 != len(data) or min(limit, int(match[2])) != len(data):
            raise Failure("INVALID_RANGE")
    elif bounds is not None:
        raise Failure("INVALID_RANGE")
    return code, None, data


def bounded(url, timeout, limit, *, prefix=False):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "unix_tvbox.request"],
            input=json.dumps([url, timeout, limit, prefix]).encode(),
            capture_output=True,
            timeout=timeout + 2,
        )
    except subprocess.TimeoutExpired:
        raise Failure("TIMEOUT") from None
    header, _, data = result.stdout.partition(b"\n")
    if result.returncode or len(data) > limit:
        raise Failure("REQUEST_FAILED")
    if header in (
        b"DNS_ERROR",
        b"NON_PUBLIC_DNS",
        b"TIMEOUT",
        b"SIZE_LIMIT",
        b"REQUEST_FAILED",
        b"INVALID_RANGE",
    ):
        raise Failure(header.decode())
    if not header.isdigit():
        raise Failure("REQUEST_FAILED")
    return int(header), None, data


if __name__ == "__main__":
    url, timeout, limit, prefix = json.load(sys.stdin)
    try:
        public_dns(urlsplit(url).hostname)
        code, _, data = (
            read_prefix(_request, url, timeout, limit) if prefix else _request(url, timeout, limit)
        )
    except Failure as exc:
        print(exc.status)
    except TimeoutError:
        print("TIMEOUT")
    except OSError as exc:
        print("SIZE_LIMIT" if "size limit" in str(exc) else "REQUEST_FAILED")
    else:
        print(code, flush=True)
        sys.stdout.buffer.write(data)
