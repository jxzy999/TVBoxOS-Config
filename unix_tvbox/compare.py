"""Compare a Python-only run with the corresponding subset of a prior report."""

import argparse
import json
from pathlib import Path


def _read(folder):
    rows = {}
    with (folder / "evidence.jsonl").open() as f:
        for line in f:
            row = json.loads(line)
            if row["id"] in rows:
                raise ValueError("Duplicate entry ID")
            rows[row["id"]] = row
    return rows


def _stages(row):
    return {
        stage: {
            k: v for k, v in record.items() if k.lower() != "ms" and not k.endswith("Ms") and k != "decodeFps"
        }
        for stage, record in row["stages"].items()
    }


def compare(folder, replay, plan):
    baseline = _read(folder)
    actual = _read(replay)
    items = json.loads(plan.read_bytes())
    wanted = {r["id"]: r for r in items}
    if not wanted or len(wanted) != len(items) or actual.keys() != wanted.keys():
        raise ValueError("Replay covers different sites from the plan")
    result = {"entries": len(actual), "matches": 0, "jvmRecords": 0, "differences": []}
    for key, row in actual.items():
        ref = baseline[key]
        if row["hash"] != wanted[key]["hash"] or row["hash"] != ref["hash"]:
            raise ValueError("Site configuration changed")
        if "jvm" in row:
            result["jvmRecords"] += 1
        changes = []
        if _stages(row) != _stages(ref):
            changes.append("stages")
        if row.get("route") != ref.get("route"):
            changes.append("route")
        if row.get("error") or ref.get("error"):
            changes.append("adapterError")
        if row.get("pythonPlugin") != wanted[key]["plugin"]:
            changes.append("plugin")

        def media(r):
            return [
                (s["mediaHash"], s["manifest"]["status"], s["play"]["status"]) for s in r.get("samples", [])
            ]

        if media(row) != media(ref):
            changes.append("media")
        if changes:
            result["differences"].append({"id": key, "changes": changes})
        else:
            result["matches"] += 1
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline", type=Path)
    p.add_argument("replay", type=Path)
    p.add_argument("--plan", default="python-plan.json", choices=["python-plan.json", "direct-plan.json"])
    a = p.parse_args()
    result = compare(a.baseline, a.replay, a.baseline / a.plan)
    print(json.dumps(result, indent=2))
    raise SystemExit(int(bool(result["differences"] or result["jvmRecords"])))
