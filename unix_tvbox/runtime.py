"""One sandbox per provider. Return counters only, never trust guest output as a URL."""

import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic

from audit_tools.stage import inventory, sha
from discovery.drive import drive_class

from .sandbox import isolated, reap_children

STAGES = ("home", "recent", "search", "category", "detail", "resolve")
STATUSES = {"OK", "EMPTY", "ROWS", "CATEGORIES_ONLY", "CANDIDATE", "DISABLED", "TOO_LARGE"}
ERRORS = set(
    "GUEST_ERROR RuntimeException IllegalThreadStateException IndexOutOfBoundsException ArithmeticException FileNotFoundException NoSuchElementException UnsupportedEncodingException MalformedURLException TIMEOUT UNSUPPORTED_NAME INVALID_GUEST_OUTPUT GUEST_EXIT NO_CONVERSION ClassNotFoundException NoClassDefFoundError NoSuchFieldError NoSuchMethodError ClassCastException OutOfMemoryError IllegalStateException NullPointerException ExceptionInInitializerError UnsupportedOperationException SecurityException JSONException IllegalAccessError IllegalArgumentException Exception IOException UnknownHostException VerifyError NoSuchMethodException UnsatisfiedLinkError FileNotFoundException StackOverflowError StringIndexOutOfBoundsException SocketException ArrayIndexOutOfBoundsException AbstractMethodError UnsupportedClassVersionError IncompatibleClassChangeError ReflectiveOperationException NumberFormatException ConnectException".split()
)
PRIVATE = re.compile(
    r'cookie|token|password|credential|session|privatekey|bearer|authorization|(?:^|[?&"\s])(?:sign|key|auth|uid|pwd|secret)\s*[" ]*[:=]|://[^/\s]+@',
    re.I,
)


COMPONENTS = frozenset(
    "SDK_DECLARATION_ONLY NATIVE_LINK BYTECODE OFFLINE DALVIK WEBVIEW ANDROID_API PROVIDER_CLASS HTML_API HTTP_API OTHER_DEPENDENCY UNRESOLVED".split()
)


def clean(raw):
    row = json.loads(raw)
    if not isinstance(row, dict):
        raise ValueError()

    def status(x):
        return x if x in STATUSES | ERRORS else "GUEST_ERROR"

    result = {k: status(row[k]) for k in ("entry", "package", "init", "error") if k in row}
    missing = row.get("missingApi")
    if isinstance(missing, str) and re.fullmatch(
        r"(?:android[.]|dalvik[.]system[.]|org[.]jsoup[.]|okhttp3[.])[A-Za-z0-9_.$]{1,112}", missing
    ):
        result["missingApi"] = missing
    for key in ("component", "packageComponent"):
        if row.get(key) in COMPONENTS:
            result[key] = row[key]
    for k in STAGES:
        if k in row:
            value = row[k]
            result[k] = {"status": status(value["status"])}
            if value.get("component") in COMPONENTS:
                result[k]["component"] = value["component"]
            for field in ("count", "groups", "ms", "proxy", "matched", "episodes", "browser", "direct"):
                x = value.get(field)
                if type(x) is int and 0 <= x <= 1000000:
                    result[k][field] = x
    if not result:
        raise ValueError()
    if row.get("extOmitted") is True:
        result["extOmitted"] = True
    return result


def attempts(events):
    """Private, untrusted metadata. Not a list of origins approved for retrieval."""
    filtered = []
    if not isinstance(events, list):
        return filtered
    for event in events[:48]:
        if type(event) is not dict:
            continue
        stage, via, host, count = (event.get(k) for k in ("stage", "via", "host", "count"))
        if (
            stage not in (*STAGES, "package", "entry", "init", "background")
            or via not in ("http", "https", "dns", "browser", "client")
            or type(count) is not int
            or not 1 <= count <= 999
            or not isinstance(host, str)
            or len(host) > 150
            or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,22}[a-z0-9])?[.]){1,6}[a-z]{2,16}", host)
            or host.endswith(
                (
                    ".local",
                    ".internal",
                    ".test",
                    ".invalid",
                    ".private",
                    ".localhost",
                    ".home",
                    ".lan",
                    ".onion",
                )
            )
            or PRIVATE.search(host)
        ):
            continue
        filtered.append(dict(stage=stage, via=via, host=host, count=count))
    return filtered


def invoke(w, jdk, path, site, keyword, *, sdk=None, observe=None):
    api = site.get("api", "")
    if not re.fullmatch("csp_[A-Za-z0-9_]{1,100}", api):
        return {"error": "UNSUPPORTED_NAME"}
    ext = site.get("ext") or ""
    if not isinstance(ext, str):
        ext = json.dumps(ext, ensure_ascii=False, separators=(",", ":"))
    omit = len(ext) > 50000 or bool(PRIVATE.search(ext))
    payload = dict(
        api=api[4:],
        observe=observe is not None,
        keyword=keyword,
        key=str(site.get("key", ""))[:160],
        ext="" if omit else ext,
        searchable=site.get("searchable", 1) not in (False, 0, "0", "false"),
    )
    try:
        mounts = [(w / "libs", "/libraries"), (w / "host", "/host"), (path, "/plugin.jar")]
        cp = "/host:/libraries/*:/plugin.jar"
        if sdk is not None:
            # Android SDK declarations only, no ART process or system services.
            mounts.append((sdk, "/sdk.jar"))
            cp += ":/sdk.jar"
        rc, raw, _ = isolated(
            jdk,
            mounts,
            ["-cp", cp, "Probe"],
            json.dumps(payload, ensure_ascii=False).encode(),
            timeout=6,
        )
        row = clean(raw) if rc == 0 and raw else {"error": "GUEST_EXIT"}
        if observe is not None and rc == 0 and raw:
            observe.extend(attempts(json.loads(raw).get("attempts")))
        if omit:
            row["extOmitted"] = True
        return row
    except subprocess.TimeoutExpired:
        return {"error": "TIMEOUT"}
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        return {"error": "INVALID_GUEST_OUTPUT"}


def run(work, w, output, keyword, workers):
    jdk = Path(os.environ["JAVA_HOME"]).resolve()
    folder = w / "translated"
    table = json.loads((folder / "index.json").read_text())
    paths = {}
    for key, expected in table.items():
        if not re.fullmatch(r"[a-f0-9]{64}", key):
            raise ValueError("Invalid hash")
        path = folder / (key + ".jar")
        if sha(path.read_bytes()) != expected or sha((work / "deps" / key).read_bytes()) != key:
            raise ValueError("Package changed")
        paths[key] = path
    items = [
        (sid, item, h, p["digest"])
        for sid, k, item, h, p in inventory(work)
        if k == "sites" and p.get("state") == "DEX" and not drive_class(item)
    ]

    def probe(item):
        sid, site, h, dep = item
        start = monotonic()
        row = invoke(w, jdk, paths[dep], site, keyword) if dep in paths else {"error": "NO_CONVERSION"}
        return dict(
            id=sid,
            hash=h,
            dep=dep,
            keywordHash=sha(keyword.encode()),
            jvm=row,
            ms=int(1000 * (monotonic() - start)),
        )

    with output.open("x", encoding="utf-8") as f, ThreadPoolExecutor(max_workers=workers) as pool:
        for i, r in enumerate(pool.map(probe, items), 1):
            f.write(json.dumps(r, sort_keys=True) + "\n")
            f.flush()
            if i % 50 == 0 or i == len(items):
                print(i, len(items), flush=True)


if __name__ == "__main__":
    import argparse

    arg = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "runtime", "output"):
        arg.add_argument(name, type=Path)
    arg.add_argument("--keyword", default="自然")
    arg.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    args = arg.parse_args()
    with reap_children():
        run(args.work, args.runtime, args.output, args.keyword, args.workers)
