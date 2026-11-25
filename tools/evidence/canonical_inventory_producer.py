#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

SCHEMA_VERSION = "inventory.v1"


def canonical_rel(path: Path, canonical_root: Path) -> str:
    rel = os.path.relpath(path, canonical_root)
    if rel == ".":
        return "."
    return rel.replace(os.sep, "/")


def mode_string(mode: int) -> str:
    return format(stat.S_IMODE(mode), "04o")


def sha256_file(path: Path) -> Tuple[str, str]:
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            while True:
                block = f.read(1024 * 1024)
                if not block:
                    break
                h.update(block)
    except PermissionError:
        return "", "UNREADABLE"
    except FileNotFoundError:
        return "", "MISSING"
    except OSError:
        return "", "ERROR"
    return h.hexdigest(), "OK"


def entry_for_path(path: Path, collection_root: Path, canonical_root: Path) -> Dict:
    record = {
        "schema_version": SCHEMA_VERSION,
        "collection_root": str(collection_root),
        "canonical_root": str(canonical_root),
        "relative_path": canonical_rel(path, canonical_root),
        "entry_type": "",
        "file_mode": None,
        "size_bytes": None,
        "mtime_ns": None,
        "sha256": None,
        "symlink_target": None,
        "collection_status": "OK",
    }
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        record["entry_type"] = "missing"
        record["collection_status"] = "MISSING"
        return record
    except PermissionError:
        record["entry_type"] = "unknown"
        record["collection_status"] = "UNREADABLE"
        return record
    except OSError:
        record["entry_type"] = "unknown"
        record["collection_status"] = "ERROR"
        return record

    record["file_mode"] = mode_string(st.st_mode)
    record["mtime_ns"] = int(st.st_mtime_ns)

    if stat.S_ISREG(st.st_mode):
        record["entry_type"] = "file"
        record["size_bytes"] = int(st.st_size)
        digest, status = sha256_file(path)
        record["sha256"] = digest if digest else None
        if status != "OK":
            record["collection_status"] = status
    elif stat.S_ISDIR(st.st_mode):
        record["entry_type"] = "directory"
        record["size_bytes"] = int(st.st_size)
    elif stat.S_ISLNK(st.st_mode):
        record["entry_type"] = "symlink"
        record["size_bytes"] = int(st.st_size)
        try:
            record["symlink_target"] = os.readlink(path)
        except OSError:
            record["collection_status"] = "ERROR"
    else:
        record["entry_type"] = "other"
        record["size_bytes"] = int(st.st_size)
    return record


def walk_paths(root: Path) -> Iterable[Path]:
    # deterministic, does not follow symlinks
    yield root
    stack: List[Path] = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except PermissionError:
            continue
        except FileNotFoundError:
            continue
        except NotADirectoryError:
            continue
        entries.sort(key=lambda e: e.name)
        dirs: List[Path] = []
        for entry in entries:
            p = Path(entry.path)
            yield p
            try:
                if entry.is_dir(follow_symlinks=False):
                    dirs.append(p)
            except OSError:
                continue
        for d in reversed(dirs):
            stack.append(d)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--collection-root", required=True)
    ap.add_argument("--canonical-root", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    collection_root = Path(args.collection_root).resolve()
    canonical_root = Path(args.canonical_root).resolve()
    records = [entry_for_path(p, collection_root, canonical_root) for p in walk_paths(collection_root)]
    records.sort(key=lambda r: r["relative_path"])

    with open(args.output, "w", encoding="utf-8", newline="\n") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
