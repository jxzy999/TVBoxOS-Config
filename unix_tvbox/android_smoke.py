"""Exercise the native, browse-only X3 driver with an offline generated two-card catalogue."""

import argparse
import json
import tempfile
from pathlib import Path

from audit_tools.stage import sha
from discovery.static_feed import encode

from . import android_replay, demo, emulator, universal
from .http import Fixtures
from .x3_wire import _wire


def prepare(root):
    api = demo.ROOT + "cms/fixture"
    rule = universal.create("X3 通用规则测试", api, search=False)
    listing = json.loads(demo._directory(1))
    listing["list"].append(dict(listing["list"][0], vod_id="43", vod_name="测试图二"))
    batch = json.loads(demo._directory(1, detail=True))
    batch["list"].append(dict(batch["list"][0], vod_id="43", vod_name="测试图二"))
    for doc in [listing, batch]:
        doc.update(total=2, limit=2)
        for row in doc["list"]:
            row.update(vod_remarks="演示", vod_pic="", vod_content="无声测试图", type_id=7)
    data = demo._video()
    data[api] = encode(listing)
    data[_wire(api, ac="detail", ids="42,43")] = encode(batch)
    for row in batch["list"]:
        data[_wire(api, ac="detail", ids=row["vod_id"])] = encode(dict(batch, list=[row], total=1))
    for url, body in data.items():
        (root / (sha(url.encode()) + ".bin")).write_bytes(body)
    proof = dict(
        id="TEST",
        hash=universal.fingerprint(rule),
        stages={"search": {"matched": 0}},
        samples=[dict(mediaHash=sha(demo.STREAM.encode()), play=dict(status="OK"))],
    )
    bundle = android_replay.Bundle(rule, proof, [Fixtures(root)])
    return bundle, rule, proof


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        instance, site, evidence = prepare(Path(tmp))
        logs = emulator.run(instance, args.serial)
        record = android_replay.summarize(site, evidence, instance.events, logs)
        record["synthetic"] = True
        print(json.dumps(record, indent=2, ensure_ascii=False))
        raise SystemExit(int(record["status"] != "PASS"))
