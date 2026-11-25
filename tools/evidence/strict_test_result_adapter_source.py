#!/usr/bin/env python3
import argparse
import csv
import hashlib
import json
import re
import time
from pathlib import Path

BASELINE_EXPECTED = {
    "run_slice7f_synthetic_tests": 43,
    "run_slice7l_recovery_tests": 31,
    "run_slice7n_durability_tests": 28,
    "run_slice7p_migration_tests": 43,
    "run_slice7x_reconciliation_tests": 30,
    "run_slice7z_failed_prepublication_tests": 30,
    "run_slice7z_combined_integration_tests": 9,
    "run_slice7ab_durability_fault_matrix": 20,
    "run_slice7ab_host_guest_concurrency_tests": 15,
}

VALID_STATUSES = {"PASS", "FAIL", "SKIP", "UNSUPPORTED", "ERROR"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def load_exit_codes(path: Path):
    out = {}
    issues = {}
    with path.open("r", encoding="utf-8") as f:
        for line_no, row in enumerate(csv.reader(f, delimiter="\t"), 1):
            if not row or all(not c.strip() for c in row):
                continue
            if len(row) != 2:
                suite = row[0].strip() if row else f"line_{line_no}"
                issues.setdefault(suite, set()).add("MALFORMED_EXIT_CODE_RECORD")
                continue
            suite_id = row[0].strip()
            exit_raw = row[1].strip()
            if not suite_id:
                issues.setdefault(f"line_{line_no}", set()).add("MALFORMED_EXIT_CODE_RECORD")
                continue
            if suite_id in out:
                issues.setdefault(suite_id, set()).add("DUPLICATE_EXIT_CODE_RECORD")
                continue
            try:
                out[suite_id] = int(exit_raw)
            except ValueError:
                issues.setdefault(suite_id, set()).add("MALFORMED_EXIT_CODE_RECORD")
    return out, issues


def parse_summary_counter(text: str):
    m_pass = re.search(r"_PASS=(\d+)", text)
    m_fail = re.search(r"_FAIL=(\d+)", text)
    m_skip = re.search(r"_SKIP=(\d+)", text)
    if m_pass and m_fail and m_skip:
        return {
            "observed_pass": int(m_pass.group(1)),
            "observed_fail": int(m_fail.group(1)),
            "observed_skip": int(m_skip.group(1)),
            "observed_unsupported": 0,
            "observed_error": 0,
            "parser": "SUMMARY_COUNTERS",
            "issues": {"IDENTITY_EVIDENCE_MISSING"},
            "observed_ids": [],
            "unsupported_ids": [],
        }
    return None


def parse_table_counts(text: str):
    lines = text.splitlines()
    if not lines:
        return None
    header = [c.strip().lower() for c in lines[0].split("\t")]
    issues = set()
    observed_ids = []
    unsupported_ids = []
    counts = {k: 0 for k in VALID_STATUSES}

    if header.count("result") != 1:
        issues.add("DUPLICATE_HEADER_COLUMNS" if header.count("result") > 1 else "MISSING_RESULT_COLUMN")
    if header.count("test_id") + header.count("testid") != 1:
        if header.count("test_id") + header.count("testid") > 1:
            issues.add("DUPLICATE_HEADER_COLUMNS")
        else:
            issues.add("MISSING_TEST_ID_COLUMN")
    if issues:
        return {
            "observed_pass": 0,
            "observed_fail": 0,
            "observed_skip": 0,
            "observed_unsupported": 0,
            "observed_error": 0,
            "parser": "TABLE_ROWS",
            "issues": issues,
            "observed_ids": [],
            "unsupported_ids": [],
        }

    result_index = header.index("result")
    test_index = header.index("test_id") if "test_id" in header else header.index("testid")
    expected_col_count = len(header)
    seen = set()
    for raw in lines[1:]:
        if not raw.strip():
            continue
        cols = raw.split("\t")
        if len(cols) != expected_col_count:
            issues.add("TRUNCATED_ROW")
            continue
        test_id = cols[test_index].strip()
        result = cols[result_index].strip().upper()
        if not test_id:
            issues.add("EMPTY_TEST_ID")
            continue
        if test_id in seen:
            issues.add("DUPLICATE_TEST_IDS")
            continue
        seen.add(test_id)
        observed_ids.append(test_id)
        if result not in VALID_STATUSES:
            issues.add("INVALID_RESULT_STATUS")
            continue
        counts[result] += 1
        if result == "UNSUPPORTED":
            unsupported_ids.append(test_id)

    if not observed_ids and not issues:
        issues.add("EMPTY_OUTPUT")

    return {
        "observed_pass": counts["PASS"],
        "observed_fail": counts["FAIL"],
        "observed_skip": counts["SKIP"],
        "observed_unsupported": counts["UNSUPPORTED"],
        "observed_error": counts["ERROR"],
        "parser": "TABLE_ROWS",
        "issues": issues,
        "observed_ids": observed_ids,
        "unsupported_ids": unsupported_ids,
    }


def load_suite_inventory(path: Path | None):
    if path is None:
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("suite_inventory_must_be_object")
    inv = {}
    for suite_id, meta in raw.items():
        if not isinstance(meta, dict):
            raise ValueError(f"suite_inventory_invalid:{suite_id}")
        expected_ids = meta.get("expected_case_ids", [])
        allowed_unsup = meta.get("allowed_unsupported_case_ids", [])
        if not expected_ids or not isinstance(expected_ids, list):
            raise ValueError(f"suite_expected_case_ids_missing:{suite_id}")
        if len(set(expected_ids)) != len(expected_ids):
            raise ValueError(f"suite_expected_case_ids_duplicate:{suite_id}")
        if any((not isinstance(x, str) or not x.strip()) for x in expected_ids):
            raise ValueError(f"suite_expected_case_ids_invalid:{suite_id}")
        if not isinstance(allowed_unsup, list):
            raise ValueError(f"suite_allowed_unsupported_invalid:{suite_id}")
        if len(set(allowed_unsup)) != len(allowed_unsup):
            raise ValueError(f"suite_allowed_unsupported_duplicate:{suite_id}")
        inv[suite_id] = {
            "expected_case_ids": expected_ids,
            "allowed_unsupported_case_ids": allowed_unsup,
        }
    return inv


def load_required_suites(path: Path | None):
    if path is None:
        return set()
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        v = line.strip()
        if not v or v.startswith("#"):
            continue
        out.add(v)
    return out


def accounting_status(
    *,
    parser: str,
    issues: set[str],
    exit_code: int | None,
    observed_fail: int,
    observed_error: int,
    observed_unsupported: int,
    expected: int | None,
    observed_total: int,
):
    tags = set(issues)
    if parser in {"UNSUPPORTED_FORMAT", "MISSING_OUTPUT"}:
        tags.add("UNSUPPORTED_FORMAT")
    if parser == "MISSING_OUTPUT":
        tags.add("MISSING_OUTPUT")
    if exit_code is None:
        tags.add("MISSING_EXIT_CODE_RECORD")
    else:
        if exit_code == 0 and (observed_fail > 0 or observed_error > 0):
            tags.add("ASSERTION_FAIL_WITH_EXIT_ZERO")
        if exit_code != 0 and observed_fail == 0 and observed_error == 0:
            tags.add("EXIT_NONZERO_WITHOUT_ASSERTION_FAILURE")
    if expected is not None and observed_total != expected:
        tags.add("COUNT_MISMATCH")
    if observed_unsupported > 0:
        if observed_total == observed_unsupported:
            tags.add("ALL_UNSUPPORTED")
    if not tags:
        return "OK"
    return ",".join(sorted(tags))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence-dir", required=True)
    ap.add_argument("--exit-codes-tsv", required=True)
    ap.add_argument("--output-jsonl", required=True)
    ap.add_argument("--output-summary-tsv", required=True)
    ap.add_argument("--output-discrepancies-tsv", required=True)
    ap.add_argument("--suite-inventory-json")
    ap.add_argument("--required-suite-ids-tsv")
    ap.add_argument("--identity-policy", choices=["required", "allow_count_only"], default="required")
    args = ap.parse_args()

    evid = Path(args.evidence_dir)
    suite_inventory = load_suite_inventory(Path(args.suite_inventory_json)) if args.suite_inventory_json else {}
    required_suite_ids = load_required_suites(Path(args.required_suite_ids_tsv)) if args.required_suite_ids_tsv else set()
    exit_codes, exit_code_issues = load_exit_codes(Path(args.exit_codes_tsv))
    execution_id = time.strftime("exec_%Y%m%dT%H%M%SZ", time.gmtime())

    rows = []
    suite_ids = set(out.stem for out in evid.glob("run_slice7*.out"))
    suite_ids.update(k for k in exit_codes.keys() if k.startswith("run_slice7"))
    suite_ids.update(required_suite_ids)
    suite_ids.update(k for k in suite_inventory.keys() if k.startswith("run_slice7"))
    for suite_id in sorted(suite_ids):
        out = evid / f"{suite_id}.out"
        inventory = suite_inventory.get(suite_id)
        issues = set(exit_code_issues.get(suite_id, set()))
        observed_ids = []
        unsupported_ids = []
        parsed = None
        if not out.exists():
            ec = exit_codes.get(suite_id)
            issues.add("MISSING_OUTPUT")
            if inventory is not None and not inventory.get("expected_case_ids"):
                issues.add("IDENTITY_INVENTORY_MISSING")
            status = accounting_status(
                parser="MISSING_OUTPUT",
                issues=issues,
                exit_code=ec,
                observed_fail=0,
                observed_error=0,
                observed_unsupported=0,
                expected=BASELINE_EXPECTED.get(suite_id),
                observed_total=0,
            )
            rows.append(
                {
                    "schema_version": "test-accounting.v1",
                    "suite_id": suite_id,
                    "execution_id": execution_id,
                    "command": f"{suite_id}.sh",
                    "working_directory": str(evid),
                    "exit_code": ec if ec is not None else 999,
                    "observed_pass": 0,
                    "observed_fail": 0,
                    "observed_skip": 0,
                    "observed_unsupported": 0,
                    "observed_error": 0,
                    "expected_cases": BASELINE_EXPECTED.get(suite_id),
                    "accounting_status": status,
                    "raw_output_sha256": "",
                    "parser": "MISSING_OUTPUT",
                    "raw_output_path": str(out),
                }
            )
            continue

        text = out.read_text(encoding="utf-8", errors="replace")
        parsed = parse_table_counts(text)
        parser_name = "UNSUPPORTED_FORMAT"
        if parsed is None:
            parsed = parse_summary_counter(text)
            parser_name = "SUMMARY_COUNTERS" if parsed else "UNSUPPORTED_FORMAT"
        if parsed is None:
            p = f = s = u = e = 0
            issues.add("UNSUPPORTED_FORMAT")
        else:
            parser_name = parsed["parser"]
            p = parsed["observed_pass"]
            f = parsed["observed_fail"]
            s = parsed["observed_skip"]
            u = parsed["observed_unsupported"]
            e = parsed["observed_error"]
            issues.update(parsed["issues"])
            observed_ids = parsed["observed_ids"]
            unsupported_ids = parsed["unsupported_ids"]

        if args.identity_policy == "required":
            if inventory is None:
                issues.add("IDENTITY_INVENTORY_MISSING")
            elif observed_ids:
                expected_set = set(inventory["expected_case_ids"])
                observed_set = set(observed_ids)
                if len(observed_ids) != len(observed_set):
                    issues.add("DUPLICATE_TEST_IDS")
                if expected_set != observed_set:
                    if expected_set - observed_set:
                        issues.add("MISSING_EXPECTED_IDS")
                    if observed_set - expected_set:
                        issues.add("UNEXPECTED_IDS")
                allowed_unsup = set(inventory.get("allowed_unsupported_case_ids", []))
                observed_unsup = set(unsupported_ids)
                if observed_unsup:
                    if not allowed_unsup:
                        issues.add("UNSUPPORTED_POLICY_MISSING")
                    elif not observed_unsup.issubset(allowed_unsup):
                        issues.add("UNEXPECTED_UNSUPPORTED_IDS")
            else:
                issues.add("IDENTITY_EVIDENCE_MISSING")

        expected = BASELINE_EXPECTED.get(suite_id)
        total = p + f + s + u + e
        ec = exit_codes.get(suite_id)
        status = accounting_status(
            parser=parser_name,
            issues=issues,
            exit_code=ec,
            observed_fail=f,
            observed_error=e,
            observed_unsupported=u,
            expected=expected,
            observed_total=total,
        )
        rows.append(
            {
                "schema_version": "test-accounting.v1",
                "suite_id": suite_id,
                "execution_id": execution_id,
                "command": f"{suite_id}.sh",
                "working_directory": str(evid),
                "exit_code": ec if ec is not None else 999,
                "observed_pass": p,
                "observed_fail": f,
                "observed_skip": s,
                "observed_unsupported": u,
                "observed_error": e,
                "expected_cases": expected,
                "accounting_status": status,
                "raw_output_sha256": sha256(out),
                "parser": parser_name,
                "raw_output_path": str(out),
            }
        )

    with open(args.output_jsonl, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")

    with open(args.output_summary_tsv, "w", encoding="utf-8", newline="\n") as f:
        f.write(
            "suite_id\texecution_id\tcommand\tworking_directory\texit_code\tobserved_pass\tobserved_fail\tobserved_skip\tobserved_unsupported\tobserved_error\texpected_cases\taccounting_status\traw_output_sha256\n"
        )
        for r in rows:
            f.write(
                f"{r['suite_id']}\t{r['execution_id']}\t{r['command']}\t{r['working_directory']}\t{r['exit_code']}\t"
                f"{r['observed_pass']}\t{r['observed_fail']}\t{r['observed_skip']}\t{r['observed_unsupported']}\t"
                f"{r['observed_error']}\t{r['expected_cases'] if r['expected_cases'] is not None else ''}\t"
                f"{r['accounting_status']}\t{r['raw_output_sha256']}\n"
            )

    with open(args.output_discrepancies_tsv, "w", encoding="utf-8", newline="\n") as f:
        f.write("suite_id\taccounting_status\texit_code\tobserved_total\texpected_cases\n")
        for r in rows:
            total = r["observed_pass"] + r["observed_fail"] + r["observed_skip"] + r["observed_unsupported"] + r["observed_error"]
            if r["accounting_status"] != "OK":
                f.write(f"{r['suite_id']}\t{r['accounting_status']}\t{r['exit_code']}\t{total}\t{r['expected_cases'] if r['expected_cases'] is not None else ''}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
