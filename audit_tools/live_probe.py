"""Check X3 live playlist metadata, never contact listed channels or load plugins.

python3 -m audit_tools.live_probe --configs /private/upstream --out /private/livecheck --online --keep-bodies
Use a fresh private output directory on each run. Without --online, only classify inputs.
Keep raw bodies private for offline Android parsing. Counts here are structural estimates.
"""

import argparse
import hashlib
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin

from discovery.drive import drive_class
from discovery.network import _address, _request
from discovery.public_urls import public_url
from discovery.upstream import _document

# Only manually reviewed playlist paths. Changes need a new review.
APPROVED = {
    "L05-L001": "fc7c5772705384bed988b63506cc0d986e1c9253b4d83248477b9821f64ff279",
    "L05-L002": "4c0b77cb0cf51625c4319cebf493eeffd294326f507ebb4699ec497b9c3bb95f",
    "L05-L004": "eb88a8e54057b43283aa63278e52c21dfb294973c201fe61530c3d00e4eec59f",
    "L05-L005": "9dfaf98f8c673661cc3cac69536aaa5d1bbf4d163dad6b09aeb22d09d3039d9c",
    "L07-L001": "bc08fdfdaf14c613c462ba09d4c83c7bca2dc2dd4ea87bbb500c71cbf070c513",
    "L07-L002": "13095a7665b00a285143227789d74865dd0b2191726a2c6d5707d3f49ee80e6f",
    "L07-L003": "52935d8ad2bfaf32bd5c163e0a4b8007ec3c514ac7382fe3fe7fbc6c1c122936",
    "L07-L004": "d8e4ce98afb9af4b73d0ff156a1ca08c53bcd7f3fee7c16b31535201e61e11f7",
    "L07-L005": "f55ecdea110ebc1c42a1e7034aad53afc893fedf7d053aa7cd481b7dce214f0d",
    "L08-L001": "ea741a0eadfaf23e5ecad11643312596d5ba68cb84bbf888136e9ef904842521",
    "L09-L001": "aaf8f367dc69351abed74b6e3f0aa36cc8b718c550f6402d9d139e07f45e3217",
    "L10-L001": "6067ec39f99cfe297f7773458d59138f85d8ad98896349da28e622d6c8fcba12",
    "L10-L002": "8997cbc23934c29b439258e19a0c6794f5c40a3a4ae8348f97d8746e39c9c688",
    "L11-L001": "a3801d741b63ec7fb85625b2f2d2ca0d6d7f0687dcbb3adf91ac6b5b97cdad77",
    "L14-L001": "539dad73ee937693a50e901fa541887f242bcb34b1f301faa300b04a05937062",
    "L17-L001": "42ee6c9c4075f9169a46876736746ed28062b72a6e0abbc8b62dc18deab5c94a",
    "L17-L002": "c731caecade4dd32157573a4279dd95b05bd02e593cb15391af3b4a86120fc8b",
    "L17-L004": "63fd1b05e611adab3f3d2b0aac7ce3a6851a05821a2d71eaad4db18ae36769f8",
    "L17-L005": "9921ffa0e8ebfe40148c0a335af0bbdde77ec27b8bdc1b0e26cfb1a150294ccf",
    "L17-L006": "e1817685d119a7d354427c343dba51a8633e76f4d2f744aa41dd3a8fc624dcbb",
    "L17-L007": "facfe3dbb6733102479a97e3fbbd6d39f35eaed6e76ec18e71fd1b73903bcbfb",
    "L18-L001": "e3e74cc003ab5220b26d20ae5e13b662b819050ad55eafd9f5e3aebb2ce01e7f",
    "L18-L002": "167db8804a5b6baf12a0fbe3847f6e9479f72114a3269d2423c9f9ce3162b5b9",
    "L18-L003": "3c811ed2eff21cf80919b590791a7e9d344f31734422e3f5d36e03b51875fcf8",
}


def playlist(body):
    """Return private channel URL sets by (group, name), in first-appearance order."""
    text = body.decode("utf-8-sig").strip()
    lines = text.splitlines()
    group, name = "直播", ""
    channels = {}
    m3u = text.startswith("#EXTM3U")
    for raw in lines:
        line = raw.strip()
        if m3u and line.startswith("#EXTINF"):
            match = re.search(r'group-title="([^"]+)"', line)
            group = match[1] if match else "直播"
            name = line.rpartition(",")[2].strip()
            continue
        if not line or line.startswith("#"):
            continue
        if m3u:
            urls = [line.partition("|")[0].strip()]
        else:
            if "," not in line:
                continue
            name, value = line.split(",", 1)
            if "#genre#" in value:
                group = name.strip() or "直播"
                continue
            urls = [link.strip() for link in value.split("#")]
        for link in urls:
            if name.strip() and link.startswith(("http://", "https://", "rtp://", "rtsp://", "rtmp://")):
                channels.setdefault((group, name.strip()), set()).add(link)
        name = ""
    return "m3u" if m3u else "txt", len(lines), channels


def parse(body):
    fmt, lines, channels = playlist(body)
    groups = {group for group, _ in channels}
    public = {url for urls in channels.values() for url in urls if public_url(url)}
    return dict(format=fmt, lines=lines, groups=len(groups), channels=len(channels), publicUrls=len(public))


def check(sid, item, base, args):
    row = dict(
        id=sid,
        checkedAt=datetime.now(UTC).isoformat(timespec="seconds"),
        status="INVALID_ADDRESS",
        http=None,
        contentType=None,
        size=0,
        sha256=None,
        format=None,
        lines=0,
        groups=0,
        channels=0,
        publicUrls=0,
    )
    raw = item.get("url") if isinstance(item, dict) else None
    if isinstance(item, dict) and drive_class(item):
        row["status"] = "SKIPPED_DRIVE"
    elif isinstance(item, dict) and item.get("api"):
        row["status"] = "PLUGIN_REQUIRED"
    elif isinstance(raw, str) and raw.startswith(("https://", "http://", "./lives/")):
        url = urljoin(base, raw)
        if not public_url(url):
            row["status"] = "PRIVATE_OR_SENSITIVE"
        elif APPROVED.get(sid) != hashlib.sha256(url.encode()).hexdigest():
            row["status"] = "UNREVIEWED"
        elif not args.online:
            row["status"] = "DRY_RUN"
        else:
            try:
                code, headers, body = _request(_address(url)[1], 10, 2 * 1024 * 1024)
                row.update(
                    http=code,
                    contentType=headers.get_content_type()[:96],
                    size=len(body),
                    status=f"HTTP_{code}",
                )
                if code == 200:
                    row.update(sha256=hashlib.sha256(body).hexdigest(), status="NOT_PLAYLIST")
                    try:
                        row.update(parse(body))
                    except UnicodeError:
                        return row
                    if row["channels"]:
                        row["status"] = "PLAYLIST"
                        if args.keep_bodies:
                            (args.out / f"{sid}.body").write_bytes(body)
            except OSError:
                row["status"] = "FETCH_ERROR"
            finally:
                time.sleep(1)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--keep-bodies", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, mode=0o700)
    index = _document((args.configs / "duo.json").read_bytes())["urls"]
    results = []
    for path in sorted(args.configs.glob("[0-9][0-9].json")):
        base = index[int(path.stem) - 1]["url"]
        doc = _document(path.read_bytes())
        for n, item in enumerate(doc.get("lives", []), 1):
            row = check(f"L{path.stem}-L{n:03d}", item, base, args)
            results.append(row)
            print(row["id"], row["status"], row["channels"], flush=True)
            (args.out / "results.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
