"""Stage exact JS bytes and syntax-check Python via AST, without executing any script."""

import ast
import hashlib
import json
import re
import sys
from pathlib import Path


def stage(work):
    assets = work / "scriptcheck/assets"
    assets.mkdir(parents=True, exist_ok=False)
    suffixes = {
        hashlib.sha256(url.encode()).hexdigest(): Path(url).suffix
        for url in json.loads((work / "jars.json").read_text())
    }
    js, py = [], []
    for package in json.loads((work / "packages.json").read_text()):
        if package["state"] != "SCRIPT":
            continue
        digest = package["digest"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid digest")
        data = (work / "deps" / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest or len(data) > 2**20:
            raise ValueError("Invalid script bytes or over 1 MiB")
        for sid in package["ids"]:
            if not re.fullmatch("L[0-9]+-S[0-9]+", sid):
                raise ValueError("Invalid site ID")
            ext = suffixes[package["urlSha"]]
            if ext == ".js":
                (assets / digest).write_bytes(data)
                js.append(f"{sid} {digest}\n")
            elif ext == ".py":
                try:
                    ast.parse(data.decode("utf-8-sig"), mode="exec")
                    status = "AST_PARSED"
                except (SyntaxError, UnicodeDecodeError, ValueError):
                    status = "AST_ERROR"
                py.append(
                    json.dumps(
                        dict(
                            id=sid,
                            digest=digest,
                            status=status,
                            engine="Host CPython " + sys.version.split()[0],
                        )
                    )
                    + "\n"
                )
            else:
                raise ValueError("Unexpected extension")
    (assets / "items").write_text("".join(js))
    (assets.parent / "python.jsonl").write_text("".join(py))
    print(len(js), "JS rows and", len(py), "Python rows")


if __name__ == "__main__":
    stage(Path(sys.argv[1]))
