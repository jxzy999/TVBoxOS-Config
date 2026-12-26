"""Acquire a private X3 snapshot, or verify an existing private run without network access.

python3 -m audit_tools.collect --out /private/fresh --online --dependencies
python3 -m audit_tools.collect --out /private/replay --offline /private/fresh

Use a fresh destination outside the repository. Omitting --dependencies online records
addresses only. Never publish raw inputs, jars.json, or binaries. This script never
imports, extracts or executes the downloaded code. MD5 checks a publisher's declared
checksum only. It establishes neither authenticity nor safety.
"""

import argparse
import hashlib
import io
import json
import re
import time
import zipfile
from pathlib import Path
from urllib.parse import urljoin

from discovery.network import Client, _address, _request
from discovery.public_urls import public_url
from discovery.upstream import _document, _url

ROOT = "http://120.46.39.251/tvbox/duo.json"
# Hash of the ordered, newline-delimited list of 19 reviewed config addresses.
INDEX_SHA = "51f29c7195e94c7ec66819dfa096610bafa33a9133e3b0ae0be464db7ca50ec8"
# SHA-256 of each approved dependency URL as UTF-8 before HTTP percent encoding.
# New or private destinations are never fetched. No mirror or redirect following.
APPROVED = {
    "414f67cd68d541bca3579af1d0a08f455abd2999d608214617fb5cb08b219ebf",  # L05-S001
    "acbf20908133ed3fb2071182e2b8c8e587ec448128e9f888ca310b77082191e9",  # L05-S003
    "5e15faeff1f95e92a9e6e561f3a5e8b4e19bcf5f4d53a3d37328a3b728b02580",  # L05-S005
    "052dcd4edbc708916e0bc09886339069cba9ec765b473a22028527960f5da0ef",  # L05-S016
    "ae3e058032ebe126f70abb903bdef12b984e587282908eb43ef7cfe151df6d90",  # L05-S021
    "214277e0a3279418904bd343a6e2ee3a72f8ad58c79a3a6f90eec017ea0f7b4d",  # L05-S054
    "5c87ac8cb6fc3671884e799d736c3ced1c47cc99deae159a206654abcb5705de",  # L07-S001
    "1b9ed15ccde6fb012593cfe1661e68f9534db7bd41476e162d4823dcd44b5f0b",  # L07-S033
    "bb03420a6a3c0d17644eaac65d038e0c977af54477e9b39bcf74ed6c9292b1f2",  # L08-S001
    "ce034acd6ba643d5f4283f6ad494606913917898bae2b4e9b3d173626183080a",  # L08-S038
    "3201dc2af9992e8439fa2a6044037dc953124e9018c597b7845cfc0e4154917e",  # L09-S001
    "b9d6077830e38fda2cf22547ffe7ad5ad80d695301a126d5249d5757fddccee4",  # L10-S001
    "ddba5ae9d29ddc8a9a23f0f58be0c34832324832888ddf1605d69c54e17ca53b",  # L11-S001
    "beddd24b2806fde526e518914beadcc018e7019676435735f90528a030cbe129",  # L12-S001
    "ef7db983b35190e013dab0c00e980ce94ed286e9e62438053ca134b76a2d6e2c",  # L12-S093
    "b37118b6924852d62dd1273bda82d4764c4ae38838ca36c61ec62628d7c04fe7",  # L13-S001
    "fd7b4d92180c17e55b9e564c9006828d950b7d012261366fdec5cafe13ab2fba",  # L13-S100
    "2e84fc3438ce7360fa37850cff4e5ca55403b052b83d49eb1b14092466689aed",  # L14-S001
    "d62f7d893631465e08a486cc24e5fd1c302ef0b3bd70bc5e41739709e1a6d9b6",  # L14-S002
    "6211d60893178b32872d3b6dd051524b608bba121691a237e26cc2ebd5efd519",  # L14-S092
    "6eda5fee526a931129d0728a125ad41b2b6194734891b720e5e047c3d85ed313",  # L15-S001
    "dfa4d2f4afe4e730ab4e2430eaa0687f930323ee601e17bfcba4bf4eddb37f36",  # L15-S002
    "c06899f0083dc2cbc131c55d777062626fb0471b63351f5240d179ae859bbd17",  # L16-S001
    "866e2f758ecde85861d1ec5577e56595df56174ea775da7fc1c1c346ce64f297",  # L17-S001
    "2a88761f971564d27973838c1a267c634f380654d4311603d0a4a480f24c04f9",  # L18-S001
    "f4c18a016814e829f9d8a5f1324f06c952b5405995bf3ff9de5b1f7056efb4d1",  # L19-S001
    "f4e7b910777f96f96b21ed651fcd86bac687261ef66a2bde11a75c317869b7fb",  # L19-S004
    "1d99cd7acb4cd61002052dba0cda98efa44645f9630a420c85045443113e3b8e",  # L19-S031
}
LIMIT = 32 * 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def dependency(item, default, base):
    api = item.get("api", "")
    if not isinstance(api, str):
        raise ValueError("Invalid API")
    raw = item.get("jar") or (api if api.endswith((".js", ".py")) else default)
    if not isinstance(raw, str) or not raw:
        raise ValueError("Missing dependency")
    path, marker, value = raw.partition(";md5;")
    if not path:
        raise ValueError("Empty dependency URL")
    return urljoin(base, path), value.lower() if marker else None


def snapshot(out, offline):
    folder = out / "upstream"
    folder.mkdir()
    previous = {}
    if offline:
        source = offline / "upstream"
        raw = (source / "duo.json").read_bytes()
        report = source / "live/results.json"
        if report.exists():
            previous = {r["line"]: r for r in json.loads(report.read_text())}
    else:
        raw = Client([_address(ROOT)[0]]).get(ROOT)[0]
    addresses = [_url(ROOT, x["url"]) for x in _document(raw)["urls"]]
    if sha("\n".join(addresses).encode()) != INDEX_SHA or not all(map(public_url, addresses)):
        raise ValueError("Upstream index changed. Review before contacting child addresses.")
    (folder / "duo.json").write_bytes(raw)
    records, mapping, checks = [], {}, {}
    clients = {}
    for number, base in enumerate(addresses, 1):
        record = {"line": number}
        records.append(record)
        name = f"{number:02d}.json"
        if offline:
            if not (source / name).is_file():
                if previous.get(number, {}).get("state") == "json":
                    raise ValueError(f"Missing cached line {number}")
                record.update(previous.get(number, {"state": "missing"}))
                continue
            data = (source / name).read_bytes()
            expected = previous.get(number, {}).get("sha256")
            if expected and sha(data) != expected:
                raise ValueError(f"Changed cached line {number}")
        else:
            origin = _address(base)[0]
            if origin not in clients:
                clients[origin] = Client([origin])
            try:
                data = clients[origin].get(base)[0]
            except (OSError, ValueError) as exc:
                record.update(state="fetch-failed", err=str(exc)[:100])
                continue
        record.update(size=len(data), sha256=sha(data))
        try:
            doc = _document(data)
            if not isinstance(doc, dict) or not all(
                isinstance(doc.get(k, []), list) for k in ("sites", "lives", "parses", "urls")
            ):
                raise ValueError("Invalid config structure")
        except (ValueError, RecursionError):
            record.update(state="not-json")
            continue
        (folder / name).write_bytes(data)
        record.update(
            state="json",
            sites=len(doc.get("sites", [])),
            lives=len(doc.get("lives", [])),
            subs=len(doc.get("urls", [])),
        )
        for n, item in enumerate(doc.get("sites", []), 1):
            if str(item.get("type")) == "3":
                sid = f"L{number:02d}-S{n:03d}"
                url, checks[sid] = dependency(item, doc.get("spider"), base)
                mapping.setdefault(url, []).append(sid)
    (folder / "live").mkdir()
    save(folder / "live/results.json", records)
    save(out / "jars.json", mapping)
    return mapping, checks


def classify(url, data):
    if data.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                return "DEX" if "classes.dex" in package.namelist() else "NO_DEX"
        except (zipfile.BadZipFile, ValueError, NotImplementedError):
            return "INVALID_ZIP"
    if url.endswith((".js", ".py")) and data and b"<html" not in data[:512].lower():
        return "SCRIPT"
    return "NOT_JAR"


def acquire(url, key, args, cached):
    if not public_url(url) or key not in APPROVED:
        return "HTTP_POLICY", b""
    if args.offline:
        item = cached[key]
        digest = item["digest"]
        if not digest:
            if item["size"] or item["state"] in ("DEX", "SCRIPT"):
                raise ValueError("Inconsistent cached status")
            return item["state"], b""
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid cached digest")
        path = args.offline / "deps" / digest
        if path.stat().st_size != item["size"] or item["size"] > LIMIT:
            raise ValueError("Invalid cached package size")
        body = path.read_bytes()
        if sha(body) != digest:
            raise ValueError("Cached package hash mismatch")
    elif args.dependencies:
        try:
            code, _, body = _request(_address(url)[1], 18, LIMIT)
        except OSError:
            return "FETCH_ERROR", b""
        finally:
            time.sleep(1)
        if code != 200:
            return f"HTTP_{code}", b""
    else:
        return "NOT_REQUESTED", b""
    return classify(url, body), body


def collect(args):
    out = args.out
    out.mkdir(mode=0o700, parents=True)
    (out / "deps").mkdir()
    mapping, checks = snapshot(out, args.offline)
    cached, packages, integrity = {}, [], {}
    if args.offline:
        cached = {p["urlSha"]: p for p in json.loads((args.offline / "packages.json").read_text())}
    for url, ids in mapping.items():
        key = sha(url.encode())
        state, body = acquire(url, key, args, cached)
        digest = sha(body) if body else ""
        if body:
            (out / "deps" / digest).write_bytes(body)
        md5 = hashlib.md5(body, usedforsecurity=False).hexdigest() if body else None
        for sid in ids:
            declared = checks[sid]
            if declared is None:
                result = "UNDECLARED"
            elif not re.fullmatch("[a-f0-9]{32}", declared):
                result = "UNSUPPORTED"
            elif not body:
                result = "UNAVAILABLE"
            else:
                result = "MATCH" if declared == md5 else "MISMATCH"
            integrity[sid] = result
        # A bad declaration blocks the whole package until it is reviewed.
        if any(integrity[sid] in ("MISMATCH", "UNSUPPORTED") for sid in ids):
            state = "INTEGRITY_BLOCKED"
        packages.append(dict(urlSha=key, ids=ids, state=state, digest=digest, size=len(body)))
        print(ids[0], len(ids), state, len(body), flush=True)
    save(out / "packages.json", packages)
    save(out / "integrity.json", integrity)
    if args.offline and (
        mapping != json.loads((args.offline / "jars.json").read_text()) or packages != list(cached.values())
    ):
        raise ValueError("Regenerated dependency map or package inspections differ from cache")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--online", action="store_true")
    mode.add_argument("--offline", type=Path)
    parser.add_argument("--dependencies", action="store_true")
    args = parser.parse_args()
    if args.offline and args.dependencies:
        parser.error("--dependencies requires --online")
    collect(args)


if __name__ == "__main__":
    main()
