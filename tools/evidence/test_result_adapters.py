#!/usr/bin/env python3
import argparse
import json
from pathlib import Path


VALID = {"PASS", "FAIL", "SKIP", "UNSUPPORTED", "ERROR"}


def write_outputs(out_jsonl: Path, out_summary: Path, records):
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    out_summary.parent.mkdir(parents=True, exist_ok=True)
    with out_jsonl.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    counts = {k: 0 for k in VALID}
    for rec in records:
        counts[rec["result"]] += 1
    out_summary.write_text(
        "result\tcount\n"
        + "".join(f"{k}\t{counts[k]}\n" for k in ["PASS", "FAIL", "SKIP", "UNSUPPORTED", "ERROR"]),
        encoding="utf-8",
    )


def parse_tsv(text: str):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return "unsupported", []
    cols = [c.strip().lower() for c in lines[0].split("\t")]
    if "test_id" not in cols or "result" not in cols:
        return "unsupported", []
    id_i = cols.index("test_id")
    res_i = cols.index("result")
    det_i = cols.index("detail") if "detail" in cols else None
    seen = set()
    recs = []
    for ln in lines[1:]:
        c = ln.split("\t")
        if max(id_i, res_i, det_i if det_i is not None else 0) >= len(c):
            return "error", []
        tid = c[id_i].strip()
        res = c[res_i].strip().upper()
        if tid in seen:
            return "error", []
        if res not in VALID:
            return "error", []
        seen.add(tid)
        recs.append({"test_id": tid, "result": res, "detail": c[det_i].strip() if det_i is not None else ""})
    return "ok", recs


def parse_summary(text: str):
    fields = {}
    for ln in text.splitlines():
        if "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        k = k.strip()
        if k.endswith("_PASS") or k.endswith("_FAIL") or k.endswith("_SKIP") or k.endswith("_UNSUPPORTED"):
            try:
                fields[k.rsplit("_", 1)[1]] = int(v.strip())
            except ValueError:
                return None
    if not fields:
        return None
    recs = []
    if fields.get("PASS", 0):
        recs.extend({"test_id": f"pass_{i+1}", "result": "PASS", "detail": "summary"} for i in range(fields["PASS"]))
    if fields.get("FAIL", 0):
        recs.extend({"test_id": f"fail_{i+1}", "result": "FAIL", "detail": "summary"} for i in range(fields["FAIL"]))
    if fields.get("SKIP", 0):
        recs.extend({"test_id": f"skip_{i+1}", "result": "SKIP", "detail": "summary"} for i in range(fields["SKIP"]))
    if fields.get("UNSUPPORTED", 0):
        recs.extend(
            {"test_id": f"unsup_{i+1}", "result": "UNSUPPORTED", "detail": "summary"} for i in range(fields["UNSUPPORTED"])
        )
    return recs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate-id", required=True)
    ap.add_argument("--output-jsonl", required=True)
    ap.add_argument("--output-summary-tsv", required=True)
    ap.add_argument("input")
    ns = ap.parse_args()
    text = Path(ns.input).read_text(encoding="utf-8")

    mode, recs = parse_tsv(text)
    if mode == "error":
        return 1
    if mode == "ok":
        write_outputs(Path(ns.output_jsonl), Path(ns.output_summary_tsv), recs)
        return 0
    summary_recs = parse_summary(text)
    if summary_recs is not None:
        write_outputs(Path(ns.output_jsonl), Path(ns.output_summary_tsv), summary_recs)
        return 0
    write_outputs(
        Path(ns.output_jsonl),
        Path(ns.output_summary_tsv),
        [{"test_id": "unsupported_1", "result": "UNSUPPORTED", "detail": "unsupported input format"}],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
