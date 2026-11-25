#!/usr/bin/env python3
import argparse
import json
from pathlib import Path
from typing import Dict


def load_inventory(path: Path) -> Dict[str, dict]:
    out = {}
    with path.open("r", encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            rec = json.loads(line)
            rp = rec["relative_path"]
            if rp in out:
                raise ValueError(f"duplicate_relative_path:{rp} line:{i}")
            out[rp] = rec
    return out


def classify(a: dict | None, b: dict | None) -> str:
    if a is None and b is None:
        return "ENTRY_ABSENT_BOTH"
    if a is None:
        return "ENTRY_ADDED"
    if b is None:
        return "ENTRY_REMOVED"
    if a["collection_status"] != "OK" or b["collection_status"] != "OK":
        return "INSUFFICIENT_EVIDENCE"
    if a["entry_type"] != b["entry_type"]:
        return "CONTENT_CHANGED"
    if a["entry_type"] == "file":
        if a.get("sha256") != b.get("sha256"):
            return "CONTENT_CHANGED"
    if a["entry_type"] == "symlink":
        if a.get("symlink_target") != b.get("symlink_target"):
            return "CONTENT_CHANGED"
    metadata_equal = (
        a.get("file_mode") == b.get("file_mode")
        and a.get("size_bytes") == b.get("size_bytes")
        and a.get("mtime_ns") == b.get("mtime_ns")
    )
    return "UNCHANGED" if metadata_equal else "METADATA_ONLY"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    before = load_inventory(Path(args.before))
    after = load_inventory(Path(args.after))
    keys = sorted(set(before) | set(after))
    delta = []
    counts = {}

    for k in keys:
        c = classify(before.get(k), after.get(k))
        counts[c] = counts.get(c, 0) + 1
        delta.append(
            {
                "relative_path": k,
                "classification": c,
                "before_status": before.get(k, {}).get("collection_status"),
                "after_status": after.get(k, {}).get("collection_status"),
            }
        )

    out = {
        "schema_version": "inventory-delta.v1",
        "before": args.before,
        "after": args.after,
        "counts": counts,
        "entries": delta,
        "content_identity_unchanged": counts.get("CONTENT_CHANGED", 0) == 0
        and counts.get("ENTRY_ADDED", 0) == 0
        and counts.get("ENTRY_REMOVED", 0) == 0
        and counts.get("INSUFFICIENT_EVIDENCE", 0) == 0,
    }
    with open(args.output, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, sort_keys=True, indent=2)
        f.write("\n")
    print(f"DELTA_WRITTEN={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
