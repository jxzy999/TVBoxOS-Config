"""Run bounded DOM extraction and independent playback in disposable Chromium.

The worker cannot access the network or project files. Only a fixed player
receives decoded/repackaged media. An upstream page can never mark itself OK.
"""

import base64
import json
import shutil
import subprocess
from pathlib import Path

from player.py_universal import _stream

from . import media, sandbox
from .http import Failure, allowed


def _driver():
    try:
        import playwright
    except ImportError:
        raise Failure("BROWSER_MISSING") from None
    return Path(playwright.__file__).parent / "driver"


def _command():
    driver = _driver()
    if not (
        all(shutil.which(key) for key in ("prlimit", "bwrap"))
        and (driver / "node").is_file()
        and Path("/usr/lib/chromium/chromium").is_file()
    ):
        raise Failure("BROWSER_MISSING")
    return [
        "prlimit",
        "--cpu=25",
        "--core=0",
        "--nofile=384",
        "--fsize=16777216",
        f"--nproc={sandbox.budget() + 48}",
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
        "/usr/share/fonts",
        "/usr/share/fonts",
        "--ro-bind-try",
        "/usr/share/fontconfig",
        "/usr/share/fontconfig",
        "--ro-bind-try",
        "/etc/fonts",
        "/etc/fonts",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        "201326592",
        "--tmpfs",
        "/tmp",
        "--chdir",
        "/tmp",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--ro-bind",
        str(driver / "node"),
        "/node",
        "--ro-bind",
        str(driver / "package"),
        "/pw",
        "--ro-bind",
        str(Path(__file__).with_name("video_worker.cjs").resolve()),
        "/worker.cjs",
        "--",
        "/node",
        "--max-old-space-size=224",
        "/worker.cjs",
    ]


def _run(req):
    try:
        proc = subprocess.run(
            _command(),
            input=json.dumps(req).encode(),
            capture_output=True,
            timeout=18 + req.get("seconds", 0),
        )
        if proc.returncode or len(proc.stdout) > 32768:
            raise Failure("BROWSER_FAILED")
        result = json.loads(proc.stdout)
        if isinstance(result, dict):
            return result
    except subprocess.TimeoutExpired:
        raise Failure("BROWSER_TIMEOUT") from None
    except (ValueError, OSError, RecursionError):
        pass
    raise Failure("BROWSER_FAILED")


def resolve(url, html, origins):
    if (
        not allowed(url)
        or "?" in url
        or not url.startswith("https://")
        or not isinstance(html, bytes)
        or not 0 < len(html) <= media.PLAYLIST
    ):
        raise Failure("INVALID_PAGE")
    row = _run(dict(url=url, html=base64.b64encode(html).decode("ascii")))
    candidates = []
    for item in row.get("sources", [])[:8]:
        try:
            link = _stream(item, url, origins)
            if link and allowed(link) and link not in candidates:
                candidates.append(link)
        except ValueError:
            continue
    return candidates


def render(data, seconds):
    if not isinstance(data, bytes) or not 0 < len(data) <= media.MEDIA or data[4:8] != b"ftyp":
        raise Failure("EXPECTED_MP4")
    if type(seconds) is not int or not 1 <= seconds <= media.MAX_SECONDS:
        raise Failure("INVALID_SECONDS")
    row = _run(dict(media=base64.b64encode(data).decode("ascii"), seconds=seconds))
    fields = (
        "positionMs",
        "firstFrameMs",
        "rendered",
        "dropped",
        "frames",
        "light",
        "movement",
        "width",
        "height",
    )
    if any(type(row.get(k)) is not int or not 0 <= row[k] < 10**7 for k in fields):
        raise Failure("INVALID_FRAME_DATA")
    if (
        not row["width"]
        or not row["height"]
        or row["frames"] < 3
        or row.get("advanced") is not True
        or row["positionMs"] < 700
    ):
        status = "NO_PROGRESS"
    elif row["light"] < 2:
        status = "BLACK_FRAMES"
    elif row["movement"] < 2:
        status = "STATIC_FRAMES"
    else:
        status = "RENDERED"
    return dict(status=status, **{k: row[k] for k in fields})
