"""Bounded clear-video checks. No network access other than caller-supplied fetch.

The caller reviews the allowed sources (including rights), enforces DNS, robots,
redirect and timeout policies and supplies complete bytes up to limit. Only
same-origin or specifically approved HTTPS playlist children are eligible. Linux decoding requires FFmpeg 7+
with the fd protocol, bubblewrap and prlimit. No URL is ever passed to a tool.
"""

import json
import re
import shutil
import subprocess
import tempfile
from fractions import Fraction
from time import monotonic
from urllib.parse import unquote, urljoin, urlsplit

from audit_tools.unix_decode import frames
from discovery.drive import drive_class
from discovery.network import _address
from discovery.public_urls import public_url

PLAYLIST = 2 * 1024 * 1024
MEDIA = 16 * 1024 * 1024
SEGMENTS = 3
MAX_SECONDS = 15
PIXELS = 4096 * 2160
BLOCK = re.compile(
    r"(?i)(?:^|[./_-])(?:music|audio|song|radio|mp3|m4a|aac|flac|wav|key|login|token|auth|private|"
    r"session|signature|password|cookie|drm|license)(?:[./_=-]|$)|网盘|夸克|音乐|歌曲|授权|登录"
)
EMBEDDED_KEY = re.compile(rb"encv|enca|sinf|pssh|tenc|senc|drms")


class _Stop(Exception):
    pass


def _safe(url, parent=None, cdn=()):
    if not isinstance(url, str) or not url or any(c in url for c in "?#\\") or url.startswith("//"):
        raise _Stop("RESTRICTED")
    try:
        value = urljoin(parent, url) if parent else url
        if not public_url(value) or drive_class({"url": value}) or BLOCK.search(unquote(value)):
            raise _Stop("RESTRICTED")
        if parent and _address(parent)[0] != _address(value)[0] and _address(value)[0] not in cdn:
            raise _Stop("CROSS_ORIGIN")
    except ValueError:
        raise _Stop("RESTRICTED") from None
    return value


def _read(fetch, url, limit):
    try:
        data = fetch(url, limit=limit)
    except Exception as exc:  # noqa: BLE001 - public callback boundary, never expose its message
        status = getattr(exc, "status", None)
        if not isinstance(status, str) or not re.fullmatch("[A-Z][A-Z0-9_]{0,39}", status) or status == "OK":
            status = "FETCH_FAILED"
        raise _Stop(status) from None
    if not isinstance(data, bytes) or not data:
        raise _Stop("EMPTY")
    if len(data) > limit:
        raise _Stop("SIZE_LIMIT")
    return data


def _playlist(data, url, cdn=(), *, isolated=False):
    if len(data) > PLAYLIST:
        raise _Stop("SIZE_LIMIT")
    try:
        lines = data.decode("utf-8-sig").strip().splitlines()
    except UnicodeError:
        raise _Stop("INVALID_HLS") from None
    if not lines or lines[0] != "#EXTM3U":
        raise _Stop("INVALID_HLS")
    entries = []
    master = None
    pending = None
    independent = ended = False
    for line in map(str.strip, lines[1:]):
        if not line:
            continue
        tag, _, value = line.partition(":")
        if tag.strip().upper() in {"#EXT-X-KEY", "#EXT-X-SESSION-KEY"}:
            raise _Stop("ENCRYPTED")
        if tag == "#EXT-X-DISCONTINUITY" and isolated:
            # This mode only decodes individual segments. Never join these
            # timelines. All references and encryption tags are still checked.
            if line != tag or pending is not None or master is True:
                raise _Stop("INVALID_HLS")
            continue
        if tag in {
            "#EXT-X-MAP",
            "#EXT-X-BYTERANGE",
            "#EXT-X-PART",
            "#EXT-X-GAP",
            "#EXT-X-I-FRAMES-ONLY",
            "#EXT-X-DISCONTINUITY",
            "#EXT-X-DEFINE",
        } or (line.startswith("#") and re.search(r"(?i)\bURI\s*=", line)):
            raise _Stop("UNSUPPORTED_HLS")
        if tag == "#EXT-X-INDEPENDENT-SEGMENTS":
            independent = True
        elif tag == "#EXT-X-ENDLIST":
            ended = True
        elif tag in {"#EXT-X-STREAM-INF", "#EXTINF"}:
            variant = tag == "#EXT-X-STREAM-INF"
            if ended or pending is not None or (master is not None and variant != master):
                raise _Stop("INVALID_HLS")
            master = variant
            if master:
                match = re.search(r"(?:^|,)\s*BANDWIDTH=(\d{1,10})(?:,|$)", value)
            else:
                match = re.match(r"(\d{1,5}(?:\.\d{1,9})?)(?:,|$)", value)
            if not match or float(match[1]) <= 0:
                raise _Stop("INVALID_HLS")
            pending = float(match[1])
        elif not line.startswith("#"):
            if ended or pending is None or len(entries) >= 24000:
                raise _Stop("INVALID_HLS")
            child = _safe(line, url, cdn)
            if child == url:
                raise _Stop("PLAYLIST_LOOP")
            entries.append((pending, child))
            pending = None
    if not entries or pending is not None:
        raise _Stop("INVALID_HLS")
    return master, entries, independent


def _kind(data):
    if data.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"#EXTM3U"):
        return "HLS"
    if data[4:8] == b"ftyp" and len(data) >= 16:
        if EMBEDDED_KEY.search(data):
            raise _Stop("ENCRYPTED")
        return "MP4"
    if len(data) >= 564 and len(data) % 188 == 0 and data[:564:188] == b"GGG":
        for i in range(0, len(data), 188):
            if data[i] != 0x47 or data[i + 1] & 0x80:
                raise _Stop("INVALID_TS")
            if data[i + 3] & 0xC0:
                raise _Stop("ENCRYPTED")
        return "TS"
    raise _Stop("UNSUPPORTED_MEDIA")


def _tool(tool, args, source, timeout, *, binary_output=False):
    # A seekable anonymous descriptor works even when the MP4 moov atom is last.
    # No project, user directory or writable host path is mounted in the child.
    binary = shutil.which(tool)
    if not binary or not shutil.which("bwrap") or not shutil.which("prlimit"):
        raise _Stop("TOOLS_MISSING")
    capacity = MEDIA if binary_output else 524288
    command = [
        "prlimit",
        "--as=1073741824",
        "--nofile=64",
        f"--fsize={capacity}",
        "--core=0",
        f"--cpu={timeout}",
        "--",
        "bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        "/usr/lib",
        "/usr/lib",
        "--symlink",
        "usr/lib",
        "/lib",
        "--ro-bind-try",
        "/lib64",
        "/lib64",
        "--ro-bind-try",
        "/etc/alternatives",
        "/etc/alternatives",
        "--ro-bind",
        binary,
        "/tool",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--dir",
        "/tmp",
        "--chdir",
        "/tmp",
        "--",
        "/tool",
        "-v",
        "error",
        "-max_alloc",
        "67108864",
        *args,
    ]
    source.seek(0)
    try:
        with tempfile.TemporaryFile() as out:
            subprocess.run(
                command, stdin=source, stdout=out, stderr=subprocess.DEVNULL, timeout=timeout, check=True
            )
            out.seek(0)
            data = out.read(capacity)
            return data if binary_output else data.decode("ascii")
    except subprocess.TimeoutExpired:
        raise _Stop("TOOL_TIMEOUT") from None
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        raise _Stop("PROBE_FAILED" if tool == "ffprobe" else "DECODE_FAILED") from None


def _input(kind):
    options = [
        "-protocol_whitelist",
        "fd",
        "-threads",
        "1",
        "-max_pixels",
        str(PIXELS),
        "-probesize",
        "2097152",
        "-analyzeduration",
        "3000000",
        "-fd",
        "0",
    ]
    if kind == "MP4":
        options += ["-f", "mov", "-enable_drefs", "0", "-use_absolute_path", "0"]
    elif kind == "TS":
        options += ["-f", "mpegts"]
    else:
        raise _Stop("UNSUPPORTED_MEDIA")
    return [*options, "-i", "fd:"]


def _decode(data, kind, seconds):
    options = _input(kind)
    with tempfile.TemporaryFile() as source:
        source.write(data)
        probe = _tool(
            "ffprobe",
            [
                *options,
                "-select_streams",
                "V:0",
                "-show_entries",
                "stream=width,height,avg_frame_rate,r_frame_rate",
                "-of",
                "json",
            ],
            source,
            6,
        )
        streams = json.loads(probe)["streams"]
        if not streams:
            raise _Stop("NO_VIDEO")
        stream = streams[0]
        w, h = stream["width"], stream["height"]
        if not (0 < w <= 4096 and 0 < h <= 4096 and w * h <= PIXELS):
            raise _Stop("VIDEO_LIMIT")
        rate = stream.get("avg_frame_rate", "0/0")
        if rate == "0/0":
            rate = stream.get("r_frame_rate", "0/0")
        fps = float(Fraction(rate)) if rate != "0/0" else 0.0
        if not 0 <= fps <= 120:
            raise _Stop("VIDEO_LIMIT")
        started = monotonic()
        text = _tool(
            "ffmpeg",
            [
                "-nostdin",
                "-xerror",
                *options,
                "-map",
                "0:V:0",
                "-an",
                "-sn",
                "-dn",
                "-t",
                str(seconds),
                "-threads",
                "1",
                "-filter_threads",
                "1",
                "-vf",
                "scale=160:90:flags=fast_bilinear,format=gray",
                "-fps_mode",
                "passthrough",
                "-enc_time_base:v",
                "filter",
                "-frames:v",
                str(seconds * 120),
                "-f",
                "framehash",
                "-hash",
                "sha256",
                "pipe:1",
            ],
            source,
            15,
        )
        ms = max(1, round((monotonic() - started) * 1000))
    result = frames(text)
    span = (result["lastPtsUs"] - result["firstPtsUs"]) / 1_000_000
    if span >= 1 and result["ptsAdvanced"]:
        measured = (result["frames"] - 1) / span
        result["ptsFps"] = round(measured, 3)
        if fps and abs(measured / fps - 1) > 0.20:
            result["warning"] = "FRAME_RATE_MISMATCH"
    return dict(
        result,
        width=w,
        height=h,
        fps=round(fps, 3),
        elapsedMs=ms,
        decodeFps=round(result["frames"] * 1000 / ms, 2),
        bytes=len(data),
    )


def _duration(seconds):
    if type(seconds) is not int or not 1 <= seconds <= MAX_SECONDS:
        raise _Stop("INVALID_SECONDS")


def decode_bytes(data: bytes, seconds: int = 5) -> dict:
    """Decode a bounded self-contained MP4 or TS sample, without receiving a path."""
    try:
        _duration(seconds)
        if not isinstance(data, bytes) or not data:
            raise _Stop("EMPTY")
        if len(data) > MEDIA:
            raise _Stop("SIZE_LIMIT")
        return _decode(data, _kind(data), seconds)
    except _Stop as exc:
        return {"status": str(exc), "frames": 0}
    except (ValueError, TypeError, ArithmeticError, LookupError, OSError):
        return {"status": "INVALID_VIDEO", "frames": 0}


def _segment(data):
    """Validate a complete clear TS payload. FFmpeg gets the unmodified bytes."""
    offset = 0
    if data.startswith(b"\xff\xd8\xff\xe0") and data[6:11] == b"JFIF\x00":
        # Some HLS variants carry a small JFIF preamble. A standalone image,
        # opaque data or even one damaged/scrambled TS packet must not pass.
        end = data.find(b"\xff\xd9", 11, 1024)
        if end < 0:
            raise _Stop("UNSUPPORTED_SEGMENT")
        offset = end + 2
    if _kind(data[offset:]) != "TS":
        raise _Stop("UNSUPPORTED_SEGMENT")
    return offset


def _parts(entries, independent, seconds, fetch):
    parts = []
    remaining = MEDIA
    duration = 0.0
    for length, url in entries[: SEGMENTS if independent else 1]:
        if not remaining or duration >= seconds:
            break
        if not urlsplit(url).path.lower().endswith((".ts", ".jpg", ".jpeg")):
            raise _Stop("UNSUPPORTED_SEGMENT")
        data = _read(fetch, url, remaining)
        offset = _segment(data)
        if offset and parts:
            break
        parts.append(data)
        duration += length
        remaining -= len(data)
        if offset:
            break
    return b"".join(parts), len(parts)


def _sample(entries, independent, seconds, fetch):
    data, count = _parts(entries, independent, seconds, fetch)
    if offset := _segment(data):
        try:
            return dict(_decode(data, "TS", seconds), segments=count, preambleBytes=offset)
        except (ValueError, TypeError, ArithmeticError, LookupError, OSError):
            raise _Stop("INVALID_VIDEO") from None
    return dict(decode_bytes(data, seconds), segments=count)


def _video(url, fetch, decode, cdn, *, isolated=False):
    _safe(url)
    path = urlsplit(url).path.lower()
    if not decode and path.endswith((".mp4", ".ts")):
        raise _Stop("NOT_HLS")
    data = _read(fetch, url, PLAYLIST if not decode or path.endswith(".m3u8") else MEDIA)
    kind = _kind(data)
    if kind != "HLS":
        if not decode:
            raise _Stop("NOT_HLS")
        return dict(status="DIRECT", kind=kind), data, [], False
    master, entries, independent = _playlist(data, url, cdn, isolated=isolated)
    variants = len(entries) if master else 0
    if master:
        _, child = min(entries, key=lambda item: item[0])
        if urlsplit(child).path.lower().endswith((".ts", ".mp4")):
            raise _Stop("INVALID_HLS")
        nested, entries, child_independent = _playlist(
            _read(fetch, child, PLAYLIST), child, cdn, isolated=isolated
        )
        if nested:
            raise _Stop("UNSUPPORTED_HLS")
        independent = independent or child_independent
    return (
        dict(status="OK", kind="HLS", count=len(entries), variants=variants),
        b"",
        entries,
        independent and not isolated,
    )


def points(url, fetch, seconds=3, *, cdn=(), decode=True):
    """Test 0%, 50% and 90% by segment index. Never claim continuous playback."""
    result = {"manifest": {"status": "SKIPPED"}, "points": []}
    try:
        _duration(seconds)
        if type(decode) is not bool:
            raise _Stop("INVALID_MODE")
        info, _, entries, _ = _video(url, fetch, False, cdn, isolated=True)
        result["manifest"] = info
        if not decode:
            return result
        seen = set()
        for n in dict.fromkeys((0, len(entries) // 2, len(entries) * 9 // 10)):
            if entries[n][1] in seen:
                result["points"].append(dict(index=n, status="SHARED_SEGMENT"))
                continue
            seen.add(entries[n][1])
            try:
                row = _sample([entries[n]], False, seconds, fetch)
            except _Stop as exc:
                row = {"status": str(exc)}
            except (ValueError, TypeError, ArithmeticError, LookupError, OSError):
                row = {"status": "INVALID_VIDEO"}
            result["points"].append(dict(index=n, **row))
            if row["status"] in {"HTTP_401", "HTTP_403", "HTTP_429", "HTTP_451", "ENCRYPTED", "HOST_STOPPED"}:
                break
    except _Stop as exc:
        result["manifest"] = {"status": str(exc)}
    return result


def preview(url, fetch, seconds=5, *, cdn=(), segment=None):
    """Decode into a short muted 720p-or-smaller MP4 for the display test.

    The caller owns the short-lived output. Raw media never reaches the
    browser or the repository. Rendering is measured separately from decode.
    """
    _duration(seconds)
    if segment is not None and (type(segment) is not int or segment < 0):
        raise _Stop("INVALID_SEGMENT")
    info, data, entries, independent = _video(url, fetch, True, cdn, isolated=segment is not None)
    if segment is not None:
        if segment >= len(entries):
            raise _Stop("INVALID_SEGMENT")
        entries = [entries[segment]]
        info["index"] = segment
    if entries:
        data, info["segments"] = _parts(entries, independent, seconds, fetch)
    kind = "TS" if entries else _kind(data)
    info.update(bytes=len(data))
    with tempfile.TemporaryFile() as source:
        source.write(data)
        args = [
            "-nostdin",
            "-xerror",
            *_input(kind),
            "-map",
            "0:V:0",
            "-an",
            "-sn",
            "-dn",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-t",
            str(seconds),
            "-filter_threads",
            "1",
            "-vf",
            "fps=24,scale=w=min(1280\\,iw):h=min(720\\,ih):force_original_aspect_ratio=decrease:force_divisible_by=2:flags=fast_bilinear,format=yuv420p",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-g",
            "24",
            "-bf",
            "0",
            "-maxrate",
            "3000k",
            "-bufsize",
            "3000k",
            "-frames:v",
            str(24 * seconds),
            "-movflags",
            "+frag_keyframe+empty_moov+default_base_moof",
            "-f",
            "mp4",
            "pipe:1",
        ]
        raw = _tool("ffmpeg", args, source, 40, binary_output=True)
    if _kind(raw) != "MP4":
        raise _Stop("BAD_RENDER_INPUT")
    return info, raw


def check(url: str, fetch, seconds: int = 5, decode: bool = False, *, cdn=()) -> dict:
    """Inspect one homepage-authorized media URL. Only decode=True follows segment links."""
    started = monotonic()
    manifest = {"status": "SKIPPED", "count": 0}
    play = {"status": "SKIPPED" if decode else "NOT_REQUESTED", "frames": 0}
    try:
        _duration(seconds)
        if type(decode) is not bool:
            raise _Stop("INVALID_MODE")
        info, data, entries, independent = _video(url, fetch, decode, cdn)
        manifest.update(info)
        manifest["ms"] = round((monotonic() - started) * 1000)
        if decode:
            play = _sample(entries, independent, seconds, fetch) if entries else decode_bytes(data, seconds)
    except _Stop as exc:
        if manifest["status"] == "OK":
            play["status"] = str(exc)
        else:
            manifest["status"] = str(exc)
    elapsed = round((monotonic() - started) * 1000)
    manifest.setdefault("ms", elapsed)
    play["ms"] = elapsed - manifest["ms"]
    return {"manifest": manifest, "play": play}
