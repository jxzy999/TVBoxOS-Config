"""One bounded public transport operation, including DNS and the entire response body."""

import json
import subprocess
import sys
from urllib.parse import urlsplit

from discovery.network import _request

from .http import Failure, public_dns


def bounded(url, timeout, limit):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "unix_tvbox.request"],
            input=json.dumps([url, timeout, limit]).encode(),
            capture_output=True,
            timeout=timeout + 2,
        )
    except subprocess.TimeoutExpired:
        raise Failure("TIMEOUT") from None
    header, _, data = result.stdout.partition(b"\n")
    if result.returncode or len(data) > limit:
        raise Failure("REQUEST_FAILED")
    if header in (b"DNS_ERROR", b"NON_PUBLIC_DNS", b"TIMEOUT", b"SIZE_LIMIT", b"REQUEST_FAILED"):
        raise Failure(header.decode())
    if not header.isdigit():
        raise Failure("REQUEST_FAILED")
    return int(header), None, data


if __name__ == "__main__":
    url, timeout, limit = json.load(sys.stdin)
    try:
        public_dns(urlsplit(url).hostname)
        code, _, data = _request(url, timeout, limit)
    except Failure as exc:
        print(exc.status)
    except TimeoutError:
        print("TIMEOUT")
    except OSError as exc:
        print("SIZE_LIMIT" if "size limit" in str(exc) else "REQUEST_FAILED")
    else:
        print(code, flush=True)
        sys.stdout.buffer.write(data)
