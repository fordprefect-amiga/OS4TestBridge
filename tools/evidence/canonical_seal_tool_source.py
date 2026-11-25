#!/usr/bin/env python3
import argparse
import hashlib
import os
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def listed_files(root: Path, manifest_name: str, verify_name: str):
    out = []
    for p in sorted(root.iterdir(), key=lambda x: x.name):
        if not p.is_file() and not p.is_symlink():
            continue
        if p.name in {manifest_name, verify_name}:
            continue
        if p.is_symlink():
            raise RuntimeError(f"symlink_not_allowed:{p.name}")
        out.append(p.name)
    return out


def load_required(path: Path | None):
    if path is None:
        return []
    req = []
    for line in path.read_text(encoding="utf-8").splitlines():
        v = line.strip()
        if v:
            req.append(v)
    return req


def write_manifest(root: Path, manifest_name: str, verify_name: str, required_file: Path | None):
    files = listed_files(root, manifest_name, verify_name)
    req = load_required(required_file)
    missing = [f for f in req if not (root / f).is_file()]
    if missing:
        raise RuntimeError("missing_required:" + ",".join(missing))
    lines = []
    for name in files:
        lines.append(f"{sha256(root / name)}  {name}\n")
    (root / manifest_name).write_text("".join(lines), encoding="utf-8", newline="\n")
    return files


def verify_manifest(root: Path, manifest_name: str, verify_name: str, strict_extra: bool):
    manifest = root / manifest_name
    if not manifest.is_file():
        raise RuntimeError("missing_manifest")
    declared = {}
    for i, line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), 1):
        if not line:
            continue
        parts = line.split("  ", 1)
        if len(parts) != 2:
            raise RuntimeError(f"malformed_manifest_line:{i}")
        declared[parts[1]] = parts[0]

    results = []
    failed = False
    for name, expected in sorted(declared.items()):
        p = root / name
        if not p.exists():
            results.append(f"{name}: MISSING")
            failed = True
            continue
        if p.is_symlink():
            results.append(f"{name}: SYMLINK_REJECTED")
            failed = True
            continue
        actual = sha256(p)
        if actual == expected:
            results.append(f"{name}: OK")
        else:
            results.append(f"{name}: MISMATCH")
            failed = True

    if strict_extra:
        current = set(listed_files(root, manifest_name, verify_name))
        extra = sorted(current - set(declared))
        if extra:
            failed = True
            results.append("EXTRA_UNMANIFESTED=" + ",".join(extra))

    status = "FAILED" if failed else "OK"
    (root / verify_name).write_text("\n".join(results) + f"\nSEAL_VERIFY_STATUS={status}\n", encoding="utf-8", newline="\n")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence-dir", required=True)
    ap.add_argument("--manifest-name", default="SHA256SUMS")
    ap.add_argument("--verify-name", default="SHA256SUMS.verify")
    ap.add_argument("--required-list")
    ap.add_argument("--op", choices=["seal", "verify"], required=True)
    ap.add_argument("--strict-extra", choices=["yes", "no"], default="yes")
    args = ap.parse_args()

    root = Path(args.evidence_dir).resolve()
    req = Path(args.required_list).resolve() if args.required_list else None
    if args.op == "seal":
        write_manifest(root, args.manifest_name, args.verify_name, req)
        return verify_manifest(root, args.manifest_name, args.verify_name, args.strict_extra == "yes")
    return verify_manifest(root, args.manifest_name, args.verify_name, args.strict_extra == "yes")


if __name__ == "__main__":
    raise SystemExit(main())
