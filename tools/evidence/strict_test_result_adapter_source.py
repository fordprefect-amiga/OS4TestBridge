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
    with path.open("r", encoding="utf-8") as f:
        for row in csv.reader(f, delimiter="\t"):
            if len(row) >= 2:
                try:
                    out[row[0]] = int(row[1])
                except ValueError:
                    out[row[0]] = 999
    return out


def parse_summary_counter(text: str):
    m_pass = re.search(r"_PASS=(\d+)", text)
    m_fail = re.search(r"_FAIL=(\d+)", text)
    m_skip = re.search(r"_SKIP=(\d+)", text)
    if m_pass and m_fail and m_skip:
        return int(m_pass.group(1)), int(m_fail.group(1)), int(m_skip.group(1)), 0, 0, "SUMMARY_COUNTERS"
    return None


def parse_table_counts(text: str):
    p = f = s = u = e = 0
    seen = set()
    dup = False
    result_index = None
    test_index = 0
    for line in text.splitlines():
        cols = line.split("\t")
        if len(cols) < 2:
            continue
        header = [c.strip().lower() for c in cols]
        if "result" in header:
            result_index = header.index("result")
            if "test_id" in header:
                test_index = header.index("test_id")
            elif "testid" in header:
                test_index = header.index("testid")
            continue

        candidates = []
        if result_index is not None and result_index < len(cols):
            candidates.append(cols[result_index].strip().upper())
        for c in cols:
            candidates.append(c.strip().upper())
        result = next((c for c in candidates if c in {"PASS", "FAIL", "SKIP", "UNSUPPORTED", "ERROR"}), None)
        if result:
            tid = cols[test_index].strip() if test_index < len(cols) else cols[0].strip()
            if tid in seen:
                dup = True
            seen.add(tid)
            if result == "PASS":
                p += 1
            elif result == "FAIL":
                f += 1
            elif result == "SKIP":
                s += 1
            elif result == "UNSUPPORTED":
                u += 1
            elif result == "ERROR":
                e += 1
    if p + f + s + u + e > 0:
        return p, f, s, u, e, ("DUPLICATE_TEST_IDS" if dup else "TABLE_ROWS")
    return None


def accounting_status(exit_code: int, observed_fail: int, parser: str, expected: int | None, observed_total: int):
    tags = []
    if parser in {"UNSUPPORTED_FORMAT", "MISSING_OUTPUT", "TRUNCATED_OUTPUT"}:
        tags.append("UNSUPPORTED_FORMAT")
    if parser == "MISSING_OUTPUT":
        tags.append("MISSING_OUTPUT")
    if exit_code != 0:
        tags.append("EXIT_NONZERO")
    if observed_fail > 0:
        tags.append("ASSERTION_FAIL")
    if expected is not None and observed_total != expected:
        tags.append("COUNT_MISMATCH")
    if not tags:
        return "OK"
    return ",".join(tags)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence-dir", required=True)
    ap.add_argument("--exit-codes-tsv", required=True)
    ap.add_argument("--output-jsonl", required=True)
    ap.add_argument("--output-summary-tsv", required=True)
    ap.add_argument("--output-discrepancies-tsv", required=True)
    args = ap.parse_args()

    evid = Path(args.evidence_dir)
    exit_codes = load_exit_codes(Path(args.exit_codes_tsv))
    execution_id = time.strftime("exec_%Y%m%dT%H%M%SZ", time.gmtime())

    rows = []
    suite_ids = set(out.stem for out in evid.glob("run_slice7*.out"))
    suite_ids.update(k for k in exit_codes.keys() if k.startswith("run_slice7"))
    for suite_id in sorted(suite_ids):
        out = evid / f"{suite_id}.out"
        if not out.exists():
            ec = exit_codes.get(suite_id, 999)
            status = accounting_status(ec, 0, "MISSING_OUTPUT", BASELINE_EXPECTED.get(suite_id), 0)
            rows.append(
                {
                    "schema_version": "test-accounting.v1",
                    "suite_id": suite_id,
                    "execution_id": execution_id,
                    "command": f"{suite_id}.sh",
                    "working_directory": str(evid),
                    "exit_code": ec,
                    "observed_pass": 0,
                    "observed_fail": 0,
                    "observed_skip": 0,
                    "observed_unsupported": 1,
                    "observed_error": 0,
                    "expected_cases": BASELINE_EXPECTED.get(suite_id),
                    "accounting_status": status,
                    "raw_output_sha256": "",
                    "parser": "MISSING_OUTPUT",
                    "raw_output_path": str(out),
                }
            )
            continue
        suite_id = out.stem
        text = out.read_text(encoding="utf-8", errors="replace")
        parsed = parse_table_counts(text)
        parser_name = "UNSUPPORTED_FORMAT"
        if parsed is None:
            parsed = parse_summary_counter(text)
            parser_name = "SUMMARY_COUNTERS" if parsed else "UNSUPPORTED_FORMAT"
        else:
            parser_name = parsed[5]
        if parsed is None:
            p = f = s = 0
            u = 1
            e = 0
        else:
            p, f, s, u, e, _ = parsed
        expected = BASELINE_EXPECTED.get(suite_id)
        total = p + f + s + u + e
        ec = exit_codes.get(suite_id, 999)
        status = accounting_status(ec, f, parser_name, expected, total)
        rows.append(
            {
                "schema_version": "test-accounting.v1",
                "suite_id": suite_id,
                "execution_id": execution_id,
                "command": f"{suite_id}.sh",
                "working_directory": str(evid),
                "exit_code": ec,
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
