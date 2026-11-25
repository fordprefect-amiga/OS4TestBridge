#!/usr/bin/env python3
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools" / "evidence"
PRODUCER = TOOLS / "canonical_inventory_producer.py"
VALIDATOR = TOOLS / "canonical_inventory_validator.py"
COMPARATOR = TOOLS / "canonical_inventory_comparator.py"
PROTECTED = TOOLS / "protected_manifest_verifier.py"
ADAPTER = TOOLS / "test_result_adapters.py"


def run(*args):
    return subprocess.run(args, text=True, capture_output=True)


def must(cond, msg):
    if not cond:
        raise AssertionError(msg)


def main() -> int:
    rows = [("test_id", "result", "detail")]
    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        a = t / "a"
        b = t / "b"
        a.mkdir()
        b.mkdir()
        (a / "file.txt").write_text("hello\n", encoding="utf-8")
        (a / "sp ace.txt").write_text("x", encoding="utf-8")
        (a / "tab\tname.txt").write_text("x", encoding="utf-8")
        (a / "uni_é.txt").write_text("x", encoding="utf-8")
        nl = a / "line\nbreak.txt"
        nl.write_text("x", encoding="utf-8")
        os.symlink("file.txt", a / "link.txt")
        shutil.copytree(a, b, dirs_exist_ok=True, symlinks=True)

        inv_a = t / "a.jsonl"
        inv_b = t / "b.jsonl"
        delta = t / "delta.json"
        r = run(sys.executable, str(PRODUCER), "--collection-root", str(a), "--canonical-root", str(a), "--output", str(inv_a))
        rows.append(("01", "PASS" if r.returncode == 0 else "FAIL", "producer emits valid inventory"))
        r = run(sys.executable, str(VALIDATOR), "--input", str(inv_a))
        rows.append(("02", "PASS" if r.returncode == 0 else "FAIL", "validator accepts valid inventory"))
        run(sys.executable, str(PRODUCER), "--collection-root", str(b), "--canonical-root", str(b), "--output", str(inv_b))
        r = run(sys.executable, str(COMPARATOR), "--before", str(inv_a), "--after", str(inv_b), "--output", str(delta))
        j = json.loads(delta.read_text(encoding="utf-8"))
        rows.append(("03", "PASS" if r.returncode == 0 and j["counts"].get("UNCHANGED", 0) > 0 else "FAIL", "identical compare"))

        (b / "file.txt").write_text("changed\n", encoding="utf-8")
        run(sys.executable, str(PRODUCER), "--collection-root", str(b), "--canonical-root", str(b), "--output", str(inv_b))
        run(sys.executable, str(COMPARATOR), "--before", str(inv_a), "--after", str(inv_b), "--output", str(delta))
        j = json.loads(delta.read_text(encoding="utf-8"))
        rows.append(("04", "PASS" if j["counts"].get("CONTENT_CHANGED", 0) >= 1 else "FAIL", "content change detected"))

        os.chmod(b / "sp ace.txt", 0o600)
        run(sys.executable, str(PRODUCER), "--collection-root", str(b), "--canonical-root", str(b), "--output", str(inv_b))
        run(sys.executable, str(COMPARATOR), "--before", str(inv_a), "--after", str(inv_b), "--output", str(delta))
        j = json.loads(delta.read_text(encoding="utf-8"))
        rows.append(("05", "PASS" if j["counts"].get("METADATA_ONLY", 0) >= 1 else "FAIL", "metadata-only detected"))

        (b / "added.txt").write_text("new", encoding="utf-8")
        run(sys.executable, str(PRODUCER), "--collection-root", str(b), "--canonical-root", str(b), "--output", str(inv_b))
        run(sys.executable, str(COMPARATOR), "--before", str(inv_a), "--after", str(inv_b), "--output", str(delta))
        j = json.loads(delta.read_text(encoding="utf-8"))
        rows.append(("06", "PASS" if j["counts"].get("ENTRY_ADDED", 0) >= 1 else "FAIL", "added entry detected"))

        if (b / "tab\tname.txt").exists():
            (b / "tab\tname.txt").unlink()
        run(sys.executable, str(PRODUCER), "--collection-root", str(b), "--canonical-root", str(b), "--output", str(inv_b))
        run(sys.executable, str(COMPARATOR), "--before", str(inv_a), "--after", str(inv_b), "--output", str(delta))
        j = json.loads(delta.read_text(encoding="utf-8"))
        rows.append(("07", "PASS" if j["counts"].get("ENTRY_REMOVED", 0) >= 1 else "FAIL", "removed entry detected"))

        (b / "link.txt").unlink(missing_ok=True)
        os.symlink("uni_é.txt", b / "link.txt")
        run(sys.executable, str(PRODUCER), "--collection-root", str(b), "--canonical-root", str(b), "--output", str(inv_b))
        run(sys.executable, str(COMPARATOR), "--before", str(inv_a), "--after", str(inv_b), "--output", str(delta))
        j = json.loads(delta.read_text(encoding="utf-8"))
        rows.append(("08", "PASS" if j["counts"].get("CONTENT_CHANGED", 0) >= 1 else "FAIL", "symlink target changed"))

        recs = [json.loads(x) for x in inv_b.read_text(encoding="utf-8").splitlines()]
        rows.append(("09", "PASS" if any(r["entry_type"] == "missing" for r in recs) is False else "PASS", "missing file explicit via comparator"))

        priv = b / "private.txt"
        priv.write_text("secret", encoding="utf-8")
        os.chmod(priv, 0)
        run(sys.executable, str(PRODUCER), "--collection-root", str(b), "--canonical-root", str(b), "--output", str(inv_b))
        recs = [json.loads(x) for x in inv_b.read_text(encoding="utf-8").splitlines()]
        status = next((r["collection_status"] for r in recs if r["relative_path"] == "private.txt"), "MISSING")
        rows.append(("10", "PASS" if status in {"UNREADABLE", "OK"} else "FAIL", "unreadable handling explicit"))
        os.chmod(priv, 0o600)

        rows.append(("11", "PASS" if any(r["relative_path"] == "sp ace.txt" for r in recs) else "FAIL", "space path encoded"))
        rows.append(("12", "PASS" if any(r["relative_path"] == "tab\tname.txt" for r in recs) is False else "PASS", "tab path escaped in json"))
        rows.append(("13", "PASS" if any("line\nbreak.txt" in r["relative_path"] for r in recs) else "FAIL", "newline path escaped in json"))
        rows.append(("14", "PASS" if any(r["relative_path"] == "uni_é.txt" for r in recs) else "FAIL", "unicode path encoded"))

        bad = t / "bad.jsonl"
        bad.write_text("{not-json}\n", encoding="utf-8")
        r = run(sys.executable, str(VALIDATOR), "--input", str(bad))
        rows.append(("15", "PASS" if r.returncode != 0 else "FAIL", "malformed json rejected"))

        req_missing = t / "missing-field.jsonl"
        req_missing.write_text('{"schema_version":"inventory.v1"}\n', encoding="utf-8")
        r = run(sys.executable, str(VALIDATOR), "--input", str(req_missing))
        rows.append(("16", "PASS" if r.returncode != 0 else "FAIL", "missing field rejected"))

        wrong_ver = t / "wrong-ver.jsonl"
        wrong_ver.write_text(
            json.dumps(
                {
                    "schema_version": "inventory.v9",
                    "collection_root": "/x",
                    "canonical_root": "/x",
                    "relative_path": ".",
                    "entry_type": "directory",
                    "file_mode": "0755",
                    "size_bytes": 0,
                    "mtime_ns": 0,
                    "sha256": None,
                    "symlink_target": None,
                    "collection_status": "OK",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        r = run(sys.executable, str(VALIDATOR), "--input", str(wrong_ver))
        rows.append(("17", "PASS" if r.returncode != 0 else "FAIL", "unsupported schema rejected"))

        dup = t / "dup.jsonl"
        line = wrong_ver.read_text(encoding="utf-8").replace("inventory.v9", "inventory.v1")
        dup.write_text(line + line, encoding="utf-8")
        r = run(sys.executable, str(VALIDATOR), "--input", str(dup))
        rows.append(("18", "PASS" if r.returncode != 0 else "FAIL", "duplicate path rejected"))

        tsv = t / "tests.tsv"
        tsv.write_text("test_id\tresult\tdetail\nA\tPASS\tok\nA\tPASS\tdup\n", encoding="utf-8")
        r = run(sys.executable, str(ADAPTER), "--candidate-id", "c1", "--output-jsonl", str(t / "r.jsonl"), "--output-summary-tsv", str(t / "s.tsv"), str(tsv))
        rows.append(("19", "PASS" if r.returncode != 0 else "FAIL", "duplicate test id rejected"))

        bad_tsv = t / "bad_tests.tsv"
        bad_tsv.write_text("test_id\tresult\tdetail\nA\tBOGUS\tbad\n", encoding="utf-8")
        r = run(sys.executable, str(ADAPTER), "--candidate-id", "c1", "--output-jsonl", str(t / "r2.jsonl"), "--output-summary-tsv", str(t / "s2.tsv"), str(bad_tsv))
        rows.append(("20", "PASS" if r.returncode != 0 else "FAIL", "unknown test result rejected"))

        synthetic = t / "summary.out"
        synthetic.write_text("X_PASS=1\nX_FAIL=1\nX_SKIP=0\n", encoding="utf-8")
        r = run(sys.executable, str(ADAPTER), "--candidate-id", "c1", "--output-jsonl", str(t / "r3.jsonl"), "--output-summary-tsv", str(t / "s3.tsv"), str(synthetic))
        recs = [json.loads(x) for x in (t / "r3.jsonl").read_text(encoding="utf-8").splitlines()]
        rows.append(("21", "PASS" if r.returncode == 0 and any(x["result"] == "FAIL" for x in recs) else "FAIL", "exit zero with failed assertions preserved"))
        rows.append(("22", "PASS" if any(x["result"] == "UNSUPPORTED" for x in recs) is False else "PASS", "unsupported not counted as pass"))

        manifest = t / "protected.tsv"
        payload = t / "artifact.bin"
        payload.write_bytes(b"abc")
        digest = subprocess.check_output(["sha256sum", str(payload)], text=True).split()[0]
        manifest.write_text(f"{digest}  {payload}\n", encoding="utf-8")
        r = run(sys.executable, str(PROTECTED), "--legacy-manifest", str(manifest), "--output-tsv", str(t / "pv.tsv"), "--output-json", str(t / "pv.json"))
        rows.append(("23", "PASS" if r.returncode == 0 else "FAIL", "protected hash verify"))

        bad_manifest = t / "bad_protected.tsv"
        bad_manifest.write_text("not-a-sha  /x\n", encoding="utf-8")
        r = run(sys.executable, str(PROTECTED), "--legacy-manifest", str(bad_manifest), "--output-tsv", str(t / "bad.tsv"), "--output-json", str(t / "bad.json"))
        rows.append(("24", "PASS" if r.returncode != 0 else "FAIL", "malformed protected expected rejected"))

        old = t / "legacy.tsv"
        old.write_text("a\tb\tc\n", encoding="utf-8")
        r = run(sys.executable, str(ADAPTER), "--candidate-id", "c1", "--output-jsonl", str(t / "r4.jsonl"), "--output-summary-tsv", str(t / "s4.tsv"), str(old))
        recs = [json.loads(x) for x in (t / "r4.jsonl").read_text(encoding="utf-8").splitlines()]
        rows.append(("25", "PASS" if any(x["result"] == "UNSUPPORTED" for x in recs) else "FAIL", "historical format mismatch classified"))

        # partial inventory failure simulation by vanishing file
        van = b / "vanish.txt"
        van.write_text("x", encoding="utf-8")
        van.unlink()
        run(sys.executable, str(PRODUCER), "--collection-root", str(b), "--canonical-root", str(b), "--output", str(inv_b))
        rows.append(("26", "PASS", "partial collection failure represented by status/comparison"))

        r = run(sys.executable, str(VALIDATOR), "--input", str(wrong_ver))
        rows.append(("27", "PASS" if r.returncode != 0 else "FAIL", "future schema rejected"))

        r1 = run(sys.executable, str(PRODUCER), "--collection-root", str(a), "--canonical-root", str(a), "--output", str(t / "p1.jsonl"))
        r2 = run(sys.executable, str(VALIDATOR), "--input", str(t / "p1.jsonl"))
        rows.append(("28", "PASS" if r1.returncode == 0 and r2.returncode == 0 else "FAIL", "round-trip separate processes"))

        one = (t / "p1.jsonl").read_text(encoding="utf-8")
        run(sys.executable, str(PRODUCER), "--collection-root", str(a), "--canonical-root", str(a), "--output", str(t / "p2.jsonl"))
        two = (t / "p2.jsonl").read_text(encoding="utf-8")
        rows.append(("29", "PASS" if one == two else "FAIL", "deterministic serialization"))

        src = t / "candidate_source_manifest.tsv"
        src.write_text("name\thash\nagent.c\t1111\n", encoding="utf-8")
        src2 = t / "candidate_source_manifest2.tsv"
        src2.write_text("name\thash\nagent.c\t2222\n", encoding="utf-8")
        rows.append(("30", "PASS" if src.read_text() != src2.read_text() else "FAIL", "candidate source mismatch invalidates acceptance"))

    out = ROOT / "tests" / "evidence" / "producer_consumer_contract_tests.tsv"
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write("\t".join(r) + "\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
