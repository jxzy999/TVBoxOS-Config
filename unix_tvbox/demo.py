"""Build a TVBox fixture set with synthetic catalogues and a silent HLS clip.

    python3 -m unix_tvbox.demo /tmp/tvbox-demo

Use config.json and --fixtures /tmp/tvbox-demo/replies together. Nothing is
served. Every URL uses a reserved .invalid name and is only a fixture key.
"""

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote_plus, urlencode

ROOT = "https://demo.tvbox.invalid/"
STREAM = ROOT + "video/master.m3u8"
KEYWORD = "自然"
TITLE = "自然 · 动态测试图"
CATEGORY = "纪录片"


def _json(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _video():
    # Only FFmpeg's generated pattern is used as input. The output is video-only.
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=24:duration=6",
                "-an",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-preset",
                "ultrafast",
                "-profile:v",
                "baseline",
                "-pix_fmt",
                "yuv420p",
                "-g",
                "48",
                "-sc_threshold",
                "0",
                "-bf",
                "0",
                "-hls_time",
                "2",
                "-hls_flags",
                "independent_segments",
                "-hls_playlist_type",
                "vod",
                "-hls_segment_filename",
                "part%d.ts",
                "index.m3u8",
            ],
            check=True,
            cwd=tmp,
            timeout=30,
        )
        replies = {
            ROOT + "video/" + name: (Path(tmp) / name).read_bytes()
            for name in ("index.m3u8", "part0.ts", "part1.ts", "part2.ts")
        }
    replies[STREAM] = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1800000,RESOLUTION=320x180\nindex.m3u8\n"
    return replies


def _directory(kind, *, detail=False):
    if kind == 0:
        episode = f'<dl><dd flag="hls">测试片${STREAM}</dd></dl>' if detail else ""
        return (
            '<?xml version="1.0" encoding="UTF-8"?><rss>'
            '<list page="1" pagecount="1" pagesize="1" recordcount="1">'
            f"<video><id>42</id><name>{TITLE}</name><type>{CATEGORY}</type>"
            f'{episode}</video></list><class><ty id="7">{CATEGORY}</ty></class></rss>'
        ).encode("utf-8")
    item = {"vod_id": "42", "vod_name": TITLE, "type_name": CATEGORY}
    if detail:
        reference = "episode42" if kind == 4 else STREAM
        item.update(vod_play_from="hls", vod_play_url="测试片$" + reference)
    return _json(
        {
            "class": [{"type_id": "7", "type_name": CATEGORY}],
            "page": 1,
            "pagecount": 1,
            "limit": 1,
            "total": 1,
            "list": [item],
        }
    )


def _catalogue(kind, api):
    # Keep the expected wire queries independent from the implementation under test.
    listing = _directory(kind)
    action = "videolist" if kind == 0 else "detail"
    category = dict(ac=action, t="7", pg="1")
    search = dict(wd=KEYWORD)
    if kind:
        search.update(ac="detail")
    if kind == 4:
        category.update(filter="true", ext="e30=")
        # The X3 type-4 adapter pre-encodes the keyword before encoding the query.
        search.update(wd=quote_plus(KEYWORD), quick="false")
    replies = {
        api + ("?filter=true" if kind == 4 else ""): listing,
        api + "?" + urlencode(category): listing,
        api + "?" + urlencode(search): listing,
        api + f"?ac={action}&ids=42": _directory(kind, detail=True),
    }
    if kind == 4:
        replies[api + "?play=episode42&flag=hls"] = _json({"parse": 0, "url": STREAM})
    return replies


def generate(directory: Path):
    """Write the fixture files once. Never overwrite a previous run."""
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = directory / "replies"
    config = directory / "config.json"
    if folder.exists() or config.exists():
        raise FileExistsError("Choose a directory without config.json or replies")
    sites = []
    replies = _video()
    for kind, name, path in (
        (0, "XML", "api.php/provide/vod/at/xml/"),
        (1, "JSON", "api.php/provide/vod/"),
        (4, "API", "tvbox/v4"),
    ):
        api = ROOT + path
        sites.append(
            dict(
                key=f"demo_{kind}",
                name="离线测试 " + name,
                type=kind,
                api=api,
                searchable=1,
                quickSearch=0,
                filterable=0,
            )
        )
        replies.update(_catalogue(kind, api))
    folder.mkdir(mode=0o700)
    for url, data in replies.items():
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        with (folder / (key + ".bin")).open("xb") as output:
            output.write(data)
    with config.open("xb") as output:
        output.write(_json({"sites": sites, "parses": [], "lives": []}))
    return config


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        print(generate(args.directory))
    except (OSError, subprocess.SubprocessError) as error:
        parser.error(str(error))
