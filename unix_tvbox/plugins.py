"""Optional Linux JDK 17 compatibility host. Only verified dependency files enter the sandbox."""

import argparse
import io
import json
import os
import re
import subprocess
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

from audit_tools.stage import inventory, sha
from discovery.drive import drive_class

from .sandbox import isolated, reap_children

SRC = Path(__file__).resolve().parent / "jvm"


def prepare(w, jdk, download):
    for line in (SRC / "maven.lock").read_text().splitlines():
        expected, kind, path = line.split()
        dest = w / kind / Path(path).name
        dest.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
        if not dest.exists() and download:
            with urlopen("https://repo.maven.apache.org/maven2/" + path, timeout=20) as res:
                data = res.read(12 * 1024 * 1024)
            if sha(data) != expected:
                raise ValueError("Dependency mismatch")
            dest.write_bytes(data)
        if sha(dest.read_bytes()) != expected:
            raise ValueError("Dependency mismatch")
    d = w / "host"
    d.mkdir(exist_ok=True, mode=0o700)
    subprocess.run(
        [
            str(jdk / "bin/javac"),
            "-encoding",
            "UTF-8",
            "-cp",
            str(w / "translator/*") + ":" + str(w / "libs/*"),
            "-d",
            str(d),
            *map(str, SRC.rglob("*.java")),
        ],
        check=True,
    )


def convert(work, w, jdk):
    dest = w / "translated"
    dest.mkdir(exist_ok=True, mode=0o700)
    hashes = {
        pkg["digest"]
        for _, k, i, h, pkg in inventory(work)
        if k == "sites" and not drive_class(i) and pkg.get("state") == "DEX"
    }

    def one(digest):
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Bad hash")
        path = work / "deps" / digest
        if path.stat().st_size > 32 * 1024 * 1024 or sha(path.read_bytes()) != digest:
            raise ValueError("Source changed")
        target = dest / (digest + ".jar")
        try:
            rc, data, err = isolated(
                jdk,
                [(w / "translator", "/tool"), (w / "host", "/host"), (path, "/plugin.jar")],
                ["-cp", "/tool/*:/host", "Convert"],
                timeout=120,
                capacity=64 * 1024 * 1024,
            )
            if rc or not zipfile.is_zipfile(io.BytesIO(data)):
                print(digest[:8], "CONVERSION_FAILED", rc, flush=True)
                return
            target.write_bytes(data)
            print(digest[:8], "CONVERTED", len(data), flush=True)
            return digest, sha(data)
        except subprocess.TimeoutExpired:
            print(digest[:8], "TIMEOUT", flush=True)

    with ThreadPoolExecutor(max_workers=3) as pool:
        converted = dict(row for row in pool.map(one, sorted(hashes)) if row)
    (dest / "index.json").write_text(json.dumps(converted, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--convert", action="store_true")
    a = parser.parse_args()
    jdk = Path(os.environ["JAVA_HOME"]).resolve()
    prepare(a.runtime, jdk, a.download)
    if a.convert:
        convert(a.work, a.runtime, jdk)


if __name__ == "__main__":
    with reap_children():
        main()
