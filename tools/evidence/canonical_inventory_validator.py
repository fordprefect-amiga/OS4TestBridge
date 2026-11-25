#!/usr/bin/env python3
import argparse
import json
from pathlib import Path

SUPPORTED_SCHEMA = "inventory.v1"
ENTRY_TYPES = {"file", "directory", "symlink", "other", "missing", "unknown"}
STATUSES = {"OK", "MISSING", "UNREADABLE", "ERROR"}
REQUIRED = [
    "schema_version",
    "collection_root",
    "canonical_root",
    "relative_path",
    "entry_type",
    "file_mode",
    "size_bytes",
    "mtime_ns",
    "sha256",
    "symlink_target",
    "collection_status",
]


def validate_line(line: str, line_no: int, seen_paths: set) -> str | None:
    try:
        rec = json.loads(line)
    except json.JSONDecodeError as e:
        return f"line {line_no}: malformed_json:{e.msg}"
    for key in REQUIRED:
        if key not in rec:
            return f"line {line_no}: missing_field:{key}"
    if rec["schema_version"] != SUPPORTED_SCHEMA:
        return f"line {line_no}: unsupported_schema:{rec['schema_version']}"
    if rec["entry_type"] not in ENTRY_TYPES:
        return f"line {line_no}: invalid_entry_type:{rec['entry_type']}"
    if rec["collection_status"] not in STATUSES:
        return f"line {line_no}: invalid_collection_status:{rec['collection_status']}"
    rp = rec["relative_path"]
    if not isinstance(rp, str) or rp == "":
        return f"line {line_no}: invalid_relative_path"
    if rp in seen_paths:
        return f"line {line_no}: duplicate_relative_path:{rp}"
    seen_paths.add(rp)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    args = ap.parse_args()

    p = Path(args.input)
    errors = []
    seen = set()
    with p.open("r", encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.rstrip("\n")
            if line == "":
                errors.append(f"line {i}: empty_line")
                continue
            err = validate_line(line, i, seen)
            if err:
                errors.append(err)
    if errors:
        for e in errors:
            print(e)
        return 1
    print(f"VALID={p}")
    print(f"ENTRY_COUNT={len(seen)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
