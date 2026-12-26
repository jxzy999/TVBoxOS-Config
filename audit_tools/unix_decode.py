"""Parallel FFmpeg software decoding of short, local MP4 fixtures on Unix.

python3 -m audit_tools.unix_decode --out /private/run/unix-probe/decode.json /assets/*.mp4

FFmpeg 7+, FFprobe. Time covers process startup, decoding, 160x90 gray conversion
and frame hashing. Concurrent host throughput does not predict Android playback.
"""

import argparse
import hashlib
import itertools
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

MAX_SIZE = 256 * 1024 * 1024
MAX_FRAMES = 18000
MAX_WORKERS = 2
TIMEOUT = 120
# Force the MP4 demuxer, disallow external references, and reject network protocols.
INPUT = ["-protocol_whitelist", "file", "-enable_drefs", "0", "-use_absolute_path", "0", "-f", "mov"]
FIELDS = "codec_name,width,height,profile,pix_fmt,color_space,color_primaries,color_transfer,avg_frame_rate,duration,nb_frames"


def local_file(path):
    if path.suffix.lower() != ".mp4" or path.is_symlink() or not path.is_file():
        raise ValueError("NOT_LOCAL_MP4")
    if path.stat().st_size > MAX_SIZE:
        raise ValueError("SIZE_LIMIT")
    with path.open("rb") as f:
        if f.read(8)[4:] != b"ftyp":
            raise ValueError("NOT_MP4")
        f.seek(0)
        return hashlib.file_digest(f, "sha256").hexdigest()


def run_cmd(command, timeout):
    return subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=timeout,
        text=True,
        encoding="utf-8",
    ).stdout


def describe(path):
    text = run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            *INPUT,
            "-select_streams",
            "V:0",
            "-show_entries",
            "stream=" + FIELDS,
            "-of",
            "json",
            "-i",
            str(path),
        ],
        12,
    )
    streams = json.loads(text)["streams"]
    if not streams:
        raise ValueError("NO_VIDEO")
    stream = streams[0]
    fps = stream.get("avg_frame_rate", "0/0")
    transfer = stream.get("color_transfer", "unknown")
    hdr = {"smpte2084": "PQ", "arib-std-b67": "HLG", "bt709": "SDR"}.get(transfer, "unknown")
    return {
        "codec": stream["codec_name"],
        "width": stream["width"],
        "height": stream["height"],
        "profile": stream.get("profile"),
        "pixelFormat": stream.get("pix_fmt"),
        "hdr": hdr,
        "colorTransfer": transfer,
        "colorSpace": stream.get("color_space"),
        "colorPrimaries": stream.get("color_primaries"),
        "fps": round(float(Fraction(fps)), 4) if fps not in ("0/0", "N/A") else None,
        "expectedFrames": int(stream.get("nb_frames", 0)),
        "durationMs": round(float(stream["duration"]) * 1000) if "duration" in stream else None,
    }


def frames(text):
    """Count decoded frames and verify presentation timestamps and visual changes."""
    time_base = None
    stamps, hashes = [], set()
    for line in text.splitlines():
        if line.startswith("#tb 0:"):
            time_base = Fraction(line.partition(":")[2].strip())
        if not line or line.startswith("#"):
            continue
        stream, _, pts, _, size, digest = (s.strip() for s in line.split(","))
        if stream != "0" or int(size) != 160 * 90 or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("INVALID_FRAME")
        hashes.add(digest)
        stamps.append(int(pts))
    if not stamps:
        raise ValueError("NO_FRAMES")
    if time_base is None or time_base <= 0:
        raise ValueError("NO_TIMEBASE")
    advancing = len(stamps) > 1 and all(a < b for a, b in itertools.pairwise(stamps))
    status = "OK"
    if len(stamps) > MAX_FRAMES:
        status = "FRAME_LIMIT"
    elif not advancing:
        status = "TIMESTAMPS_NOT_ADVANCING"
    elif len(hashes) == 1:
        status = "NO_VISUAL_CHANGE"
    return {
        "status": status,
        "frames": len(stamps),
        "distinctFrames": len(hashes),
        "ptsAdvanced": advancing,
        "firstPtsUs": round(stamps[0] * time_base * 1000000),
        "lastPtsUs": round(stamps[-1] * time_base * 1000000),
    }


def decode(path):
    # Never include an input path, arbitrary filename, tags or tool stderr in output.
    result = {"status": "INVALID_INPUT", "frames": 0, "ptsAdvanced": False, "elapsedMs": 0}
    started = None
    try:
        digest = local_file(path)
        path = path.resolve(strict=True)
        name = path.name if re.fullmatch(r"(?:[01]|x3_[A-Za-z0-9_-]{1,32})\.mp4", path.name) else digest[:16]
        result.update(id=name, sha256=digest, size=path.stat().st_size)
        result.update(describe(path))
        if result["expectedFrames"] > MAX_FRAMES or result["width"] * result["height"] > 4096 * 2160:
            raise ValueError("VIDEO_LIMIT")
        started = time.monotonic()
        text = run_cmd(
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-xerror",
                *INPUT,
                "-threads",
                "2",
                "-i",
                str(path),
                "-map",
                "0:V:0",
                "-an",
                "-sn",
                "-dn",
                "-filter_threads",
                "1",
                "-vf",
                "scale=160:90:flags=fast_bilinear,format=gray",
                "-fps_mode",
                "passthrough",
                "-enc_time_base:v",
                "filter",
                "-frames:v",
                str(MAX_FRAMES + 1),
                "-f",
                "framehash",
                "-hash",
                "sha256",
                "pipe:1",
            ],
            TIMEOUT,
        )
        result.update(frames(text))
        if result["expectedFrames"] and result["frames"] != result["expectedFrames"]:
            result["status"] = "FRAME_COUNT_MISMATCH"
    except subprocess.TimeoutExpired:
        result["status"] = "DECODE_TIMEOUT" if started is not None else "PROBE_TIMEOUT"
    except subprocess.CalledProcessError:
        result["status"] = "DECODE_FAILED" if started is not None else "PROBE_FAILED"
    except (ValueError, TypeError, LookupError, ArithmeticError, OSError) as exc:
        code = str(exc)
        result["status"] = code if re.fullmatch("[A-Z0-9_]{3,32}", code) else "INVALID_INPUT"
    if started is not None:
        result["elapsedMs"] = max(1, round((time.monotonic() - started) * 1000))
        result["decodeFps"] = round(result["frames"] * 1000 / result["elapsedMs"], 2)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("files", type=Path, nargs="+")
    args = cli.parse_args()
    if args.out.exists() or len(args.files) > 32:
        cli.error("Use a new output file and up to 32 local MP4 fixtures")
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        results = list(pool.map(decode, args.files))
    args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    report = {
        "checkedAt": datetime.now(UTC).isoformat(timespec="seconds"),
        "engine": "FFmpeg software decode + gray frame hashes",
        "workers": MAX_WORKERS,
        "timeoutSeconds": TIMEOUT,
        "results": results,
    }
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    for r in results:
        print(r.get("id", "-"), r["status"], r["frames"], r["elapsedMs"])
    if any(r["status"] != "OK" for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
