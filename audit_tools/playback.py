"""Check an operator-selected X3 Media3 session in a private, original JSONL export."""

import hashlib
import json
from datetime import UTC, datetime


def check_log(data, proof, live, checked_at, now):
    if hashlib.sha256(data).hexdigest() != proof.get("logSha256"):
        return False
    # The X3 player intentionally omits titles and URLs. A reviewer binds this run
    # and player number to an exact resource and response hash in the review file.
    run, player = proof.get("run"), proof.get("player")
    if not run or type(player) is not int:
        return False
    records = [json.loads(line) for line in data.splitlines() if line.strip()]
    rows = [e for e in records if e.get("run") == run and e.get("player") == player]
    types = [e["type"] for e in rows]
    if (
        not rows
        or types[0] != "playback_start"
        or types[-1] != "playback_end"
        or types.count("playback_start") != 1
        or types.count("playback_end") != 1
        or "first_frame" not in types
        or rows[0].get("engine") != "exo"
        or rows[0].get("live") is not live
        or rows[0].get("sampleId")
        or any(k in types for k in ("load_error", "player_error", "codec_error", "seek"))
    ):
        return False
    started = datetime.fromtimestamp(rows[0]["t"] / 1000, UTC)
    if not checked_at <= started <= now:
        return False
    first = None
    best = 0
    for e in rows[types.index("first_frame") + 1 :]:
        if e["type"] != "video_sample":
            continue
        if e.get("playing") is not True or e.get("state") != "ready" or e.get("rendered", 0) < 1:
            first = None
            continue
        if first is None or e["epoch"] != first["epoch"]:
            first = e
        if e["rendered"] > first["rendered"]:
            best = max(best, min(e["elapsedMs"] - first["elapsedMs"], e["positionMs"] - first["positionMs"]))
    return best >= 30000
