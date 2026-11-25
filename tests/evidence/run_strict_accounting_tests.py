#!/usr/bin/env python3
import csv
import json
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ADAPTER = ROOT / "tools" / "evidence" / "strict_test_result_adapter_source.py"


def write_tsv(path: Path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(header), delimiter="\t", extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow(row)


def make_rows(ids, default="PASS"):
    return [{"test_id": tid, "result": default, "detail": "ok"} for tid in ids]


def run_adapter(temp_root: Path, suites, exits, inventory, required_suites):
    evid = temp_root / "evidence"
    evid.mkdir(parents=True, exist_ok=True)
    for suite_id, content in suites.items():
        (evid / f"{suite_id}.out").write_text(content, encoding="utf-8")

    exit_tsv = temp_root / "exit_codes.tsv"
    with exit_tsv.open("w", encoding="utf-8", newline="\n") as f:
        for line in exits:
            f.write(line + "\n")

    inv = temp_root / "inventory.json"
    inv.write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")

    req = temp_root / "required.tsv"
    req.write_text("\n".join(required_suites) + ("\n" if required_suites else ""), encoding="utf-8")

    out_jsonl = temp_root / "adapter.jsonl"
    out_summary = temp_root / "adapter_summary.tsv"
    out_disc = temp_root / "adapter_discrepancies.tsv"
    proc = subprocess.run(
        [
            "python3",
            str(ADAPTER),
            "--evidence-dir",
            str(evid),
            "--exit-codes-tsv",
            str(exit_tsv),
            "--output-jsonl",
            str(out_jsonl),
            "--output-summary-tsv",
            str(out_summary),
            "--output-discrepancies-tsv",
            str(out_disc),
            "--suite-inventory-json",
            str(inv),
            "--required-suite-ids-tsv",
            str(req),
        ],
        text=True,
        capture_output=True,
    )
    recs = [json.loads(x) for x in out_jsonl.read_text(encoding="utf-8").splitlines()] if out_jsonl.exists() else []
    by_suite = {r["suite_id"]: r for r in recs}
    return proc, by_suite


def status_has(rec, tag):
    return tag in set((rec.get("accounting_status") or "").split(","))


def main() -> int:
    out = ROOT / "tests" / "evidence" / "strict_accounting_regression_cases.tsv"
    base_suite = "run_slice7x_reconciliation_tests"
    base_ids = [f"R{i:02d}" for i in range(1, 31)]
    suite_b = "run_slice7ab_host_guest_concurrency_tests"
    suite_b_ids = [f"B{i:02d}" for i in range(1, 16)]
    header = ("test_id", "result", "detail")

    rows = [("test_id", "result", "detail")]

    def emit(tid: str, ok: bool, detail: str):
        rows.append((tid, "PASS" if ok else "FAIL", detail))

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)

        def case_content(row_data, order=None, header_override=None):
            p = root / "tmp.tsv"
            write_tsv(p, header_override or header, row_data if order is None else [{k: r[k] for k in order} for r in row_data])
            return p.read_text(encoding="utf-8")

        base_inv = {base_suite: {"expected_case_ids": base_ids, "allowed_unsupported_case_ids": []}}

        # SA01
        proc, by = run_adapter(root / "sa01", {base_suite: case_content(make_rows(base_ids))}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA01", proc.returncode == 0 and r["accounting_status"] == "OK", f"status={r['accounting_status']}")

        # SA02
        proc, by = run_adapter(
            root / "sa02",
            {base_suite: case_content(make_rows(base_ids), order=["detail", "result", "test_id"], header_override=("detail", "result", "test_id"))},
            [f"{base_suite}\t0"],
            base_inv,
            [base_suite],
        )
        r = by[base_suite]
        emit("SA02", r["accounting_status"] == "OK", f"status={r['accounting_status']}")

        # SA03
        d = make_rows(base_ids)
        d[-1]["test_id"] = d[0]["test_id"]
        proc, by = run_adapter(root / "sa03", {base_suite: case_content(d)}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA03", status_has(r, "DUPLICATE_TEST_IDS"), r["accounting_status"])

        # SA04
        d = make_rows(base_ids)
        d[-1]["test_id"] = "RX99"
        proc, by = run_adapter(root / "sa04", {base_suite: case_content(d)}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA04", status_has(r, "UNEXPECTED_IDS"), r["accounting_status"])

        # SA05
        proc, by = run_adapter(root / "sa05", {base_suite: case_content(make_rows(base_ids[:-1]))}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA05", status_has(r, "MISSING_EXPECTED_IDS"), r["accounting_status"])

        # SA06
        bad_inv = {base_suite: {"expected_case_ids": base_ids[:-1] + [base_ids[0]], "allowed_unsupported_case_ids": []}}
        proc = subprocess.run(
            [
                "python3",
                str(ADAPTER),
                "--evidence-dir",
                str((root / "sa06" / "evidence")),
                "--exit-codes-tsv",
                str(root / "sa06" / "exit.tsv"),
                "--output-jsonl",
                str(root / "sa06" / "o.jsonl"),
                "--output-summary-tsv",
                str(root / "sa06" / "o.tsv"),
                "--output-discrepancies-tsv",
                str(root / "sa06" / "d.tsv"),
                "--suite-inventory-json",
                str(root / "sa06" / "inv.json"),
            ],
            text=True,
            capture_output=True,
        )
        # create inputs for SA06
        (root / "sa06").mkdir(exist_ok=True)
        (root / "sa06" / "evidence").mkdir(exist_ok=True)
        (root / "sa06" / "evidence" / f"{base_suite}.out").write_text(case_content(make_rows(base_ids)), encoding="utf-8")
        (root / "sa06" / "exit.tsv").write_text(f"{base_suite}\t0\n", encoding="utf-8")
        (root / "sa06" / "inv.json").write_text(json.dumps(bad_inv), encoding="utf-8")
        proc = subprocess.run(
            [
                "python3",
                str(ADAPTER),
                "--evidence-dir",
                str((root / "sa06" / "evidence")),
                "--exit-codes-tsv",
                str(root / "sa06" / "exit.tsv"),
                "--output-jsonl",
                str(root / "sa06" / "o.jsonl"),
                "--output-summary-tsv",
                str(root / "sa06" / "o.tsv"),
                "--output-discrepancies-tsv",
                str(root / "sa06" / "d.tsv"),
                "--suite-inventory-json",
                str(root / "sa06" / "inv.json"),
            ],
            text=True,
            capture_output=True,
        )
        emit("SA06", proc.returncode != 0 and "suite_expected_case_ids_duplicate" in proc.stderr, proc.stderr.strip())

        # SA07
        empty_inv = {base_suite: {"expected_case_ids": [], "allowed_unsupported_case_ids": []}}
        (root / "sa07").mkdir(exist_ok=True)
        (root / "sa07" / "evidence").mkdir(exist_ok=True)
        (root / "sa07" / "evidence" / f"{base_suite}.out").write_text(case_content(make_rows(base_ids)), encoding="utf-8")
        (root / "sa07" / "exit.tsv").write_text(f"{base_suite}\t0\n", encoding="utf-8")
        (root / "sa07" / "inv.json").write_text(json.dumps(empty_inv), encoding="utf-8")
        proc = subprocess.run(
            [
                "python3",
                str(ADAPTER),
                "--evidence-dir",
                str((root / "sa07" / "evidence")),
                "--exit-codes-tsv",
                str(root / "sa07" / "exit.tsv"),
                "--output-jsonl",
                str(root / "sa07" / "o.jsonl"),
                "--output-summary-tsv",
                str(root / "sa07" / "o.tsv"),
                "--output-discrepancies-tsv",
                str(root / "sa07" / "d.tsv"),
                "--suite-inventory-json",
                str(root / "sa07" / "inv.json"),
            ],
            text=True,
            capture_output=True,
        )
        emit("SA07", proc.returncode != 0 and "suite_expected_case_ids_missing" in proc.stderr, proc.stderr.strip())

        # SA08
        proc, by = run_adapter(root / "sa08", {base_suite: case_content(make_rows(base_ids))}, [f"{base_suite}\t0"], {}, [base_suite])
        r = by[base_suite]
        emit("SA08", status_has(r, "IDENTITY_INVENTORY_MISSING"), r["accounting_status"])

        # SA09
        d = make_rows(base_ids)
        d[3]["result"] = "BOGUS"
        proc, by = run_adapter(root / "sa09", {base_suite: case_content(d)}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA09", status_has(r, "INVALID_RESULT_STATUS"), r["accounting_status"])

        # SA10
        d = [{"test_id": tid, "result": "PASS", "detail": "FAIL"} for tid in base_ids]
        proc, by = run_adapter(root / "sa10", {base_suite: case_content(d)}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA10", r["accounting_status"] == "OK", r["accounting_status"])

        # SA11
        proc, by = run_adapter(
            root / "sa11",
            {base_suite: "test_id\tresult\tdetail\nR01\tPASS\tok\nR02\t"},
            [f"{base_suite}\t0"],
            base_inv,
            [base_suite],
        )
        r = by[base_suite]
        emit("SA11", status_has(r, "TRUNCATED_ROW"), r["accounting_status"])

        # SA12
        proc, by = run_adapter(root / "sa12", {}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA12", status_has(r, "MISSING_OUTPUT"), r["accounting_status"])

        # SA13
        proc, by = run_adapter(root / "sa13", {base_suite: ""}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA13", status_has(r, "UNSUPPORTED_FORMAT"), r["accounting_status"])

        # SA14
        d = make_rows(base_ids)
        d[0]["result"] = "FAIL"
        proc, by = run_adapter(root / "sa14", {base_suite: case_content(d)}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA14", status_has(r, "ASSERTION_FAIL_WITH_EXIT_ZERO"), r["accounting_status"])

        # SA15
        proc, by = run_adapter(root / "sa15", {base_suite: case_content(make_rows(base_ids))}, [f"{base_suite}\t1"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA15", status_has(r, "EXIT_NONZERO_WITHOUT_ASSERTION_FAILURE"), r["accounting_status"])

        # SA16
        proc, by = run_adapter(root / "sa16", {base_suite: case_content(make_rows(base_ids))}, [], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA16", status_has(r, "MISSING_EXIT_CODE_RECORD"), r["accounting_status"])

        # SA17
        proc, by = run_adapter(
            root / "sa17",
            {base_suite: case_content(make_rows(base_ids))},
            [f"{base_suite}\t0", f"{base_suite}\t0"],
            base_inv,
            [base_suite],
        )
        r = by[base_suite]
        emit("SA17", status_has(r, "DUPLICATE_EXIT_CODE_RECORD"), r["accounting_status"])

        # SA18
        d = [{"test_id": tid, "result": "UNSUPPORTED", "detail": "u"} for tid in base_ids]
        inv = {base_suite: {"expected_case_ids": base_ids, "allowed_unsupported_case_ids": base_ids}}
        proc, by = run_adapter(root / "sa18", {base_suite: case_content(d)}, [f"{base_suite}\t0"], inv, [base_suite])
        r = by[base_suite]
        emit("SA18", status_has(r, "ALL_UNSUPPORTED"), r["accounting_status"])

        # SA19
        d = make_rows(base_ids)
        d[0]["result"] = "UNSUPPORTED"
        d[1]["result"] = "UNSUPPORTED"
        inv = {base_suite: {"expected_case_ids": base_ids, "allowed_unsupported_case_ids": [base_ids[0], base_ids[1]]}}
        proc, by = run_adapter(root / "sa19", {base_suite: case_content(d)}, [f"{base_suite}\t0"], inv, [base_suite])
        r = by[base_suite]
        emit("SA19", r["accounting_status"] == "OK", r["accounting_status"])

        # SA20
        inv = {base_suite: {"expected_case_ids": base_ids, "allowed_unsupported_case_ids": [base_ids[0]]}}
        proc, by = run_adapter(root / "sa20", {base_suite: case_content(d)}, [f"{base_suite}\t0"], inv, [base_suite])
        r = by[base_suite]
        emit("SA20", status_has(r, "UNEXPECTED_UNSUPPORTED_IDS"), r["accounting_status"])

        # SA21
        summary = "RUN_PASS=30\nRUN_FAIL=0\nRUN_SKIP=0\n"
        proc, by = run_adapter(root / "sa21", {base_suite: summary}, [f"{base_suite}\t0"], base_inv, [base_suite])
        r = by[base_suite]
        emit("SA21", status_has(r, "IDENTITY_EVIDENCE_MISSING"), r["accounting_status"])

        # SA22
        inv = {
            base_suite: {"expected_case_ids": base_ids, "allowed_unsupported_case_ids": []},
            suite_b: {"expected_case_ids": suite_b_ids, "allowed_unsupported_case_ids": []},
        }
        proc, by = run_adapter(
            root / "sa22",
            {base_suite: case_content(make_rows(base_ids)), suite_b: case_content(make_rows(suite_b_ids))},
            [f"{base_suite}\t0", f"{suite_b}\t0"],
            inv,
            [base_suite, suite_b],
        )
        ok = by[base_suite]["accounting_status"] == "OK" and by[suite_b]["accounting_status"] == "OK"
        emit("SA22", ok, f"a={by[base_suite]['accounting_status']} b={by[suite_b]['accounting_status']}")

        # SA23
        proc, by = run_adapter(root / "sa23", {base_suite: case_content(make_rows(base_ids))}, [f"{base_suite}\t0"], inv, [base_suite, suite_b])
        emit("SA23", status_has(by[suite_b], "MISSING_OUTPUT"), by[suite_b]["accounting_status"])

        # SA24
        hdr = "test_id\tresult\tresult\tdetail\n"
        body = "".join(f"{tid}\tPASS\tPASS\tok\n" for tid in base_ids)
        proc, by = run_adapter(root / "sa24", {base_suite: hdr + body}, [f"{base_suite}\t0"], base_inv, [base_suite])
        emit("SA24", status_has(by[base_suite], "DUPLICATE_HEADER_COLUMNS"), by[base_suite]["accounting_status"])

        # SA25
        d = make_rows(base_ids)
        d[0]["result"] = "UNSUPPORTED"
        inv = {base_suite: {"expected_case_ids": base_ids, "allowed_unsupported_case_ids": [base_ids[0]]}}
        proc, by = run_adapter(root / "sa25", {base_suite: case_content(d)}, [f"{base_suite}\t0"], inv, [base_suite])
        r = by[base_suite]
        ok = r["accounting_status"] == "OK" and int(r["observed_unsupported"]) == 1
        emit("SA25", ok, f"status={r['accounting_status']} unsupported={r['observed_unsupported']}")

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write("\t".join(row) + "\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
