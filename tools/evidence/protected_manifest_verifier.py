#!/usr/bin/env python3
import argparse
import hashlib
import json
import re
from pathlib import Path

SCHEMA_VERSION = "protected-artifact.v1"
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def parse_legacy(path: Path):
    records = []
    with path.open("r", encoding="utf-8") as f:
        for i, raw in enumerate(f, 1):
            line = raw.rstrip("\n")
            if not line.strip():
                continue
            m = re.match(r"^([0-9a-f]{64})\s{2}(.+)$", line)
            if not m:
                raise ValueError(f"malformed_entry line {i}: expected '<sha><2 spaces><path>'")
            sha = m.group(1)
            p = m.group(2)
            if not SHA_RE.match(sha):
                raise ValueError(f"invalid_sha line {i}")
            records.append((i, sha, p))
    return records


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--legacy-manifest", required=True)
    ap.add_argument("--output-tsv", required=True)
    ap.add_argument("--output-json", required=True)
    args = ap.parse_args()
    legacy = Path(args.legacy_manifest)
    entries = parse_legacy(legacy)
    rows = []
    for idx, expected, p in entries:
        item = {
            "schema_version": SCHEMA_VERSION,
            "artifact_id": f"legacy_line_{idx}",
            "canonical_path": p,
            "expected_sha256": expected,
            "actual_sha256": None,
            "verification_status": None,
            "source_manifest": str(legacy),
        }
        target = Path(p)
        if not target.exists():
            item["verification_status"] = "MISSING"
        elif not target.is_file():
            item["verification_status"] = "UNREADABLE"
        else:
            try:
                actual = sha256_file(target)
                item["actual_sha256"] = actual
                item["verification_status"] = "MATCH" if actual == expected else "MISMATCH"
            except PermissionError:
                item["verification_status"] = "UNREADABLE"
            except OSError:
                item["verification_status"] = "UNREADABLE"
        rows.append(item)

    with open(args.output_tsv, "w", encoding="utf-8", newline="\n") as f:
        f.write(
            "schema_version\tartifact_id\tcanonical_path\texpected_sha256\tactual_sha256\tverification_status\tsource_manifest\n"
        )
        for r in rows:
            f.write(
                f"{r['schema_version']}\t{r['artifact_id']}\t{r['canonical_path']}\t{r['expected_sha256']}\t"
                f"{r['actual_sha256'] or ''}\t{r['verification_status']}\t{r['source_manifest']}\n"
            )

    with open(args.output_json, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"schema_version": SCHEMA_VERSION, "items": rows}, f, ensure_ascii=False, sort_keys=True, indent=2)
        f.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
