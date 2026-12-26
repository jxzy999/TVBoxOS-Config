"""Acquire only two fixed NOAA clips, or verify their isolated Android evidence."""

import argparse
import json
import shutil
import subprocess
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
BASE = "https://www.star.nesdis.noaa.gov/data/Eclipse2024/GOESSite/"
APPROVED = {
    BASE
    + "Eclipse_CONUS_GEOCOLOR_Cities_Umbra.mp4": "cb3136174429749968d28de77bd6846cdb1c6f5aaf5d94b0e13aa4f15092dd44",
    BASE
    + "Eclipse_CONUS_Band3_Cities_Umbra.mp4": "f80fed9f4fdf4dd84851784710778d0416b5174bbed2b6b7c10a6ab89834f1d3",
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(valid, why):
    if not valid:
        raise ValueError(why)


def fetch(work):
    seeds = json.loads((ROOT / "config.publish.reviewed.json").read_text(encoding="utf-8"))["seeds"]
    require(all(url in seeds for url in APPROVED), "Missing reviewed seed")
    dest = work / "assets"
    dest.mkdir(parents=True, exist_ok=False)
    for idx, (url, checksum) in enumerate(APPROVED.items()):
        path = dest / f"{idx}.mp4"
        # No redirects, no crawling, no arbitrary origins. Re-review on any file change.
        output = subprocess.check_output(
            [
                "curl",
                "-q",
                "-fsS",
                "--proto",
                "=https",
                "--max-filesize",
                "8000000",
                "--max-time",
                "60",
                "-w",
                "%{http_code}",
                "-o",
                path,
                url,
            ],
            text=True,
        )
        require(output == "200" and digest(path) == checksum, f"{idx}: source changed or blocked")


def gray(path):
    import numpy as np

    data = subprocess.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-threads",
            "2",
            "-i",
            path,
            "-filter_threads",
            "1",
            "-vf",
            "scale=320:180:flags=area,format=gray",
            "-vsync",
            "0",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    return np.frombuffer(data, np.uint8).reshape(-1, 320 * 180).astype(np.int16)


def evidence(work, dest):
    import numpy as np

    lines = (work / "trace.log").read_text(encoding="utf-8").splitlines()
    events = [s for s in lines if not s.startswith("---------") and s]
    require(len(events) == 5 and events[::2] == ["BEGIN 0", "BEGIN 1", "END"], "Incomplete run")
    clock = (work / "clock.txt").read_text().strip()
    require(datetime.fromisoformat(clock).utcoffset() is not None, "Missing timezone")
    results = []
    dest.mkdir(parents=True, exist_ok=False)
    apk = work / "probe.apk"
    apk_sha = digest(apk)
    with ZipFile(apk) as app:
        for idx, (url, checksum) in enumerate(APPROVED.items()):
            asset = f"assets/{idx}.mp4"
            require(
                digest(work / asset) == checksum and sha256(app.read(asset)).hexdigest() == checksum,
                "Unexpected or mismatched video",
            )
            row = json.loads(events[2 * idx + 1])
            require(row["index"] == idx, "Unexpected asset index")
            row["codecStatus"] = row.pop("status")
            row.update(
                urlSha256=sha256(url.encode()).hexdigest(),
                contentSha256=checksum,
                apkSha256=apk_sha,
                startedAt=clock,
                androidApi=23,
                engine="MediaExtractor + MediaCodec + SurfaceView",
                transport="offline_apk_asset",
                sourceFps=6,
                screenshots=[],
            )
            ref = gray(work / asset)
            require(len(ref) == 48, "Unexpected frame count")
            for j in range(2):
                shot = work / f"{idx}-{j}.png"
                screen = gray(shot)
                require(len(screen) == 1, "Not a single screenshot")
                errors = np.mean(np.abs(ref - screen), axis=1)
                row["screenshots"].append(
                    dict(
                        file=shot.name,
                        sha256=digest(shot),
                        frameIndex=int(errors.argmin()),
                        mae=round(float(errors.min()), 4),
                    )
                )
                shutil.copyfile(shot, dest / shot.name)
            a, b = row["screenshots"]
            ok = (
                row.get("eos")
                and row["framesSubmitted"] == len(ref)
                and row["lastPtsUs"] - row["firstPtsUs"] >= 7000000
                and max(a["mae"], b["mae"]) < 10
                and b["frameIndex"] - a["frameIndex"] >= 6
            )
            row["status"] = "visible_progress" if ok else "not_verified"
            results.append(row)
    (dest / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    (dest / "trace.log.txt").write_text("\n".join(events) + "\n")
    for item in results:
        print(item["urlSha256"], item["status"], item.get("framesSubmitted"))
    require(all(r["status"] == "visible_progress" for r in results), "Missing playback evidence")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["fetch", "evidence"])
    parser.add_argument("work", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.stage == "fetch":
        fetch(args.work)
    else:
        evidence(args.work, args.output or args.work / "evidence")


if __name__ == "__main__":
    main()
