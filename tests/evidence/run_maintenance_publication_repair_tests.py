#!/usr/bin/env python3
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CONTROLLER = ROOT / "tools" / "os4tb_guest_maintenance_controller.py"
GUEST_SRC = ROOT / "guest" / "os4tb_guest_agent.c"
GUEST_BIN = ROOT / "build" / "guest_agent_linux_b3e_r1_faults"

CASES_OUT = ROOT / "tests" / "evidence" / "maintenance_publication_repair_cases.tsv"
OPS_OUT = ROOT / "tests" / "evidence" / "maintenance_publication_operation_evidence.tsv"

EXPECTED_CASE_IDS = [f"R{i:02d}" for i in range(1, 30)]
NATIVE_PENDING_IDS = {"R17"}
OLD_ACK_BYTES = (
    "protocol_version=1\n"
    "maintenance_request_id=old\n"
    "maintenance_nonce=old\n"
    "guest_instance_id=old\n"
    "guest_state=PAUSED\n"
    "ack_epoch=1\n"
    "ack_sequence=1\n"
)


def run(cmd, env=None):
    return subprocess.run(cmd, text=True, capture_output=True, env=env)


def wait_until(predicate, timeout_s=4.0, interval_s=0.05):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval_s)
    return predicate()


def setup_share(base: Path):
    (base / "incoming/.os4tb_maintenance").mkdir(parents=True, exist_ok=True)
    (base / "processed").mkdir(parents=True, exist_ok=True)
    (base / "results").mkdir(parents=True, exist_ok=True)
    (base / "logs").mkdir(parents=True, exist_ok=True)
    payload = base / "incoming/deterministic_payload.sh"
    payload.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "rid=\"${1:-}\"\n"
        "payload_name=\"${2:-}\"\n"
        "artifact_name=\"${3:-}\"\n"
        "inv_log=\"${4:-}\"\n"
        "artifact_path=\"${5:-}\"\n"
        "if [[ -z \"$rid\" || -z \"$payload_name\" || -z \"$artifact_name\" || -z \"$inv_log\" || -z \"$artifact_path\" ]]; then\n"
        "  exit 10\n"
        "fi\n"
        "printf '%s\\n' \"$rid\" >> \"$inv_log\"\n"
        "printf 'payload_request_id=%s\\npayload_name=%s\\nartifact_name=%s\\n' \"$rid\" \"$payload_name\" \"$artifact_name\" > \"$artifact_path\"\n"
        "exit 0\n",
        encoding="utf-8",
    )
    os.chmod(payload, 0o755)
    runner = base / "incoming/fake_runner.sh"
    runner.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "claim_file=\"${1:-}\"\n"
        "if [[ -z \"$claim_file\" ]]; then\n"
        "  exit 2\n"
        "fi\n"
        "incoming_dir=\"$(cd \"$(dirname \"$0\")\" && pwd)\"\n"
        "share_root=\"$(cd \"$incoming_dir/..\" && pwd)\"\n"
        "request_path=\"$incoming_dir/$claim_file\"\n"
        "if [[ ! -f \"$request_path\" ]]; then\n"
        "  exit 3\n"
        "fi\n"
        "rid_from_claim=\"${claim_file#claimed_}\"\n"
        "rid_from_claim=\"${rid_from_claim%.req}\"\n"
        "if [[ -z \"$rid_from_claim\" || \"$claim_file\" != \"claimed_${rid_from_claim}.req\" ]]; then\n"
        "  exit 5\n"
        "fi\n"
        "proto=\"$(awk -F= '$1==\"protocol_version\"{print $2; exit}' \"$request_path\")\"\n"
        "op=\"$(awk -F= '$1==\"operation\"{print $2; exit}' \"$request_path\")\"\n"
        "rid=\"$(awk -F= '$1==\"request_id\"{print $2; exit}' \"$request_path\")\"\n"
        "payload=\"$(awk -F= '$1==\"payload_name\"{print $2; exit}' \"$request_path\")\"\n"
        "artifact=\"$(awk -F= '$1==\"expected_artifact_name\"{print $2; exit}' \"$request_path\")\"\n"
        "if [[ -z \"$rid\" || -z \"$payload\" || -z \"$artifact\" ]]; then\n"
        "  exit 4\n"
        "fi\n"
        "if [[ \"$proto\" != \"1\" || \"$op\" != \"RUN_BINARY\" || \"$rid\" != \"$rid_from_claim\" ]]; then\n"
        "  exit 6\n"
        "fi\n"
        "expected_payload=\"payload_${rid}.sh\"\n"
        "expected_artifact=\"artifact_${rid}.out\"\n"
        "if [[ \"$payload\" != \"$expected_payload\" || \"$artifact\" != \"$expected_artifact\" ]]; then\n"
        "  exit 7\n"
        "fi\n"
        "payload_path=\"$incoming_dir/$payload\"\n"
        "if [[ ! -x \"$payload_path\" ]]; then\n"
        "  exit 8\n"
        "fi\n"
        "printf '%s\\n' \"$rid\" >> \"$share_root/results/runner_invocations.log\"\n"
        "printf 'runner_start=%s\\n' \"$rid\" > \"$share_root/results/runner_start_${rid}.marker\"\n"
        "\"$payload_path\" \"$rid\" \"$payload\" \"$artifact\" \"$share_root/results/payload_invocations.log\" \"$share_root/results/$artifact\"\n"
        "exit $?\n",
        encoding="utf-8",
    )
    os.chmod(runner, 0o755)


def controller_env(share: Path, state: Path):
    env = os.environ.copy()
    env["OS4TB_PROTECTED_SHARE_ROOTS"] = "/home/ford/AmigaVM/smb"
    env["OS4TB_ALLOWED_MUTABLE_SHARE_ROOTS"] = str(share.resolve())
    env["OS4TB_PROTECTED_STATE_ROOTS"] = "/home/ford/jed-bridge-tests/.os4tb_experimental_gate_state"
    env["OS4TB_ALLOWED_MUTABLE_STATE_ROOTS"] = str(state.resolve())
    return env


def guest_env(share: Path, events_file: Path, fault: str | None = None):
    env = os.environ.copy()
    env["OS4TB_INCOMING_PATH"] = str(share / "incoming")
    env["OS4TB_PROCESSED_PATH"] = str(share / "processed")
    env["OS4TB_MAINTENANCE_DIR"] = str(share / "incoming/.os4tb_maintenance")
    env["OS4TB_RUNNER_PATH_OVERRIDE"] = str(share / "incoming/fake_runner.sh")
    env["OS4TB_POLL_INTERVAL_SECONDS"] = "1"
    env["OS4TB_TEST_EVENTS_FILE"] = str(events_file)
    if fault:
        env["OS4TB_TEST_FAULT"] = fault
    return env


def start_guest(share: Path, events_file: Path, fault: str | None = None):
    return subprocess.Popen(
        [str(GUEST_BIN)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=guest_env(share, events_file, fault),
    )


def c(op: str, share: Path, state: Path):
    return run(
        ["python3", str(CONTROLLER), op, "--share-root", str(share), "--state-dir", str(state)],
        env=controller_env(share, state),
    )


def write_pause_request(maint: Path, rid: str, nonce: str):
    (maint / "pause.request").write_text(
        f"protocol_version=1\nop=PAUSE\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\nrequested_epoch=1\n",
        encoding="utf-8",
    )


def write_resume_request(maint: Path, rid: str, nonce: str, gid: str):
    (maint / "resume.request").write_text(
        f"protocol_version=1\nop=RESUME\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\nguest_instance_id={gid}\nrequested_epoch=2\n",
        encoding="utf-8",
    )


def read_events(path: Path):
    if not path.exists():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def event_seen(path: Path, name: str):
    return name in read_events(path)


def count_event(path: Path, name: str):
    return sum(1 for x in read_events(path) if x == name)


def count_events_since(path: Path, name: str, prior_count: int):
    return max(0, count_event(path, name) - prior_count)


def has_new_blocked_event(path: Path, prior_len: int):
    ev = read_events(path)
    if len(ev) <= prior_len:
        return False
    return any(x.startswith("maintenance_blocked_") for x in ev[prior_len:])


def load_session(state: Path):
    return json.loads((state / "session.json").read_text(encoding="utf-8"))


def ack_guest_instance(ack_path: Path):
    m = re.search(r"^guest_instance_id=(.+)$", ack_path.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


def append_case(rows, test_id, result, detail):
    rows.append((test_id, result, detail))


def append_op(op_rows, test_id, op, value):
    op_rows.append((test_id, op, value))


def cmd_ok(result):
    return result.returncode == 0


def result_reason_line(result):
    lines = [line.strip() for line in (result.stderr + "\n" + result.stdout).splitlines() if line.strip()]
    return lines[-1] if lines else ""


def exact_reject(result, expected_reason):
    return result.returncode == 1 and result_reason_line(result) == expected_reason


def request_body_for(rid: str):
    return (
        f"protocol_version=1\n"
        f"request_id={rid}\n"
        "operation=RUN_BINARY\n"
        f"payload_name=payload_{rid}.sh\n"
        f"expected_artifact_name=artifact_{rid}.out\n"
    )


def request_bytes_for(rid: str):
    return request_body_for(rid).encode("utf-8")


def queue_valid_request(share: Path, rid: str):
    payload_name = f"payload_{rid}.sh"
    payload = share / "incoming" / payload_name
    payload.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "incoming_dir=\"$(cd \"$(dirname \"$0\")\" && pwd)\"\n"
        "\"$incoming_dir/deterministic_payload.sh\" \"$@\"\n",
        encoding="utf-8",
    )
    os.chmod(payload, 0o755)
    req = share / f"incoming/request_{rid}.req"
    req.write_text(request_body_for(rid), encoding="utf-8")
    return req


def runner_marker_exists(share: Path, rid: str):
    return (share / f"results/runner_start_{rid}.marker").exists()


def runner_invocation_count(share: Path, rid: str):
    log = share / "results/runner_invocations.log"
    if not log.exists():
        return 0
    return sum(1 for line in log.read_text(encoding="utf-8").splitlines() if line.strip() == rid)


def payload_invocation_count(share: Path, rid: str):
    log = share / "results/payload_invocations.log"
    if not log.exists():
        return 0
    return sum(1 for line in log.read_text(encoding="utf-8").splitlines() if line.strip() == rid)


def request_preserved_exact(share: Path, rid: str, expected_bytes: bytes):
    incoming = share / f"incoming/request_{rid}.req"
    claimed = share / f"incoming/claimed_{rid}.req"
    return incoming.exists() and not claimed.exists() and incoming.read_bytes() == expected_bytes


def processed_done_bytes_match(share: Path, rid: str, expected_bytes: bytes):
    done = share / f"processed/request_{rid}.req.done"
    return done.exists() and done.read_bytes() == expected_bytes


def expected_artifact_content(rid: str):
    return (
        f"payload_request_id={rid}\n"
        f"payload_name=payload_{rid}.sh\n"
        f"artifact_name=artifact_{rid}.out\n"
    )


def execution_evidence_ok(share: Path, rid: str, expected_request_bytes: bytes):
    marker = share / f"results/runner_start_{rid}.marker"
    artifact = share / f"results/artifact_{rid}.out"
    done = share / f"processed/request_{rid}.req.done"
    rejected = share / f"processed/request_{rid}.req.rejected"
    if not marker.exists() or not artifact.exists() or not done.exists() or rejected.exists():
        return False
    if artifact.read_text(encoding="utf-8") != expected_artifact_content(rid):
        return False
    if done.read_bytes() != expected_request_bytes:
        return False
    return runner_invocation_count(share, rid) == 1 and payload_invocation_count(share, rid) == 1


def compile_guest():
    GUEST_BIN.parent.mkdir(parents=True, exist_ok=True)
    r = run(
        [
            "gcc",
            "-O2",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DOS4TB_TEST_FAULTS",
            "-o",
            str(GUEST_BIN),
            str(GUEST_SRC),
        ]
    )
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "").strip()
    return True, "compiled"


def publish_case_with_fault(t: Path, test_id: str, fault: str | None, preexisting_ack: bool, expect_publish: bool):
    share = t / f"{test_id}_share"
    state = t / f"{test_id}_state"
    events = t / f"{test_id}.events.log"
    setup_share(share)
    state.mkdir(parents=True, exist_ok=True)
    maint = share / "incoming/.os4tb_maintenance"
    ack = maint / "pause.ack"
    if preexisting_ack:
        ack.write_text(OLD_ACK_BYTES, encoding="utf-8")
    proc = start_guest(share, events, fault=fault)
    try:
        write_pause_request(maint, f"rid_{test_id}", f"nonce_{test_id}")
        saw_attempt = wait_until(lambda: events.exists() and len(read_events(events)) > 0, timeout_s=3.5)
        if expect_publish:
            saw_ack = wait_until(lambda: ack.exists() and f"maintenance_request_id=rid_{test_id}" in ack.read_text(encoding="utf-8"), timeout_s=3.5)
            return saw_attempt and saw_ack, share, state, events
        saw_failclosed = wait_until(
            lambda: event_seen(events, "maintenance_blocked_ack_publish_fail")
            or event_seen(events, "maintenance_blocked_orphan_ack")
            or event_seen(events, "maintenance_blocked_orphan_resume"),
            timeout_s=3.5,
        )
        return saw_attempt and saw_failclosed, share, state, events
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)


def main() -> int:
    case_rows = [("test_id", "result", "detail")]
    op_rows = [("test_id", "operation", "value")]

    ok, detail = compile_guest()
    if not ok:
        append_case(case_rows, "R00", "FAIL", detail)
        CASES_OUT.write_text("\n".join("\t".join(r) for r in case_rows) + "\n", encoding="utf-8")
        OPS_OUT.write_text("\n".join("\t".join(r) for r in op_rows) + "\n", encoding="utf-8")
        return 1

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)

        # R01-R03 publish and replacement payload checks.
        for tid, fault, preexisting_ack in (
            ("R01", None, False),
            ("R02", "rename_eexist_once", True),
            ("R03", "rename_eexist_once", True),
        ):
            success, _, _, events = publish_case_with_fault(t, tid, fault, preexisting_ack, expect_publish=True)
            if tid == "R03" and success:
                share = t / f"{tid}_share"
                ack = share / "incoming/.os4tb_maintenance/pause.ack"
                txt = ack.read_text(encoding="utf-8")
                required = [
                    "protocol_version=1",
                    "guest_state=PAUSED",
                    f"maintenance_request_id=rid_{tid}",
                    f"maintenance_nonce=nonce_{tid}",
                    "guest_instance_id=",
                    "ack_epoch=",
                    "ack_sequence=",
                ]
                success = all(k in txt for k in required)
            append_case(case_rows, tid, "PASS" if success else "FAIL", "publication path validated")
            append_op(op_rows, tid, "events", ",".join(read_events(events)))

        # R04-R10 fault-path reachability + fail-closed checks.
        fault_matrix = [
            ("R04", "rename_eio", True, "retained_old", "rename_non_eexist_fail"),
            ("R05", "open_fail", False, "missing", "open_fail"),
            ("R06", "short_write", False, "missing", "short_write_fault"),
            ("R07", "fflush_fail", False, "missing", "fflush_fail_fault"),
            ("R07", "close_fail", False, "missing", "close_fail_fault"),
            ("R08", "rename_eio_tmp_unlink_fail", False, "missing", "tmp_unlink_fail"),
            ("R09", "rename_eexist_unlink_fail", True, "retained_old", "ack_unlink_fail"),
            ("R10", "rename_eexist_second_rename_fail", True, "missing", "rename_second_fail"),
        ]
        r07_parts = []
        for tid, fault, preexisting_ack, ack_expectation, expected_event in fault_matrix:
            success, share, _, events = publish_case_with_fault(t, f"{tid}_{fault}", fault, preexisting_ack, expect_publish=False)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            ev = read_events(events)
            reached = expected_event in ev
            retained_old_exact = ack.exists() and ack.read_bytes() == OLD_ACK_BYTES.encode("utf-8")
            missing_ack = not ack.exists()
            ack_state_ok = retained_old_exact if ack_expectation == "retained_old" else missing_ack
            replacement_gap_seen = ack_expectation == "missing" and preexisting_ack and missing_ack
            if tid == "R07":
                one_close = count_event(events, "fclose_called") == 1
                r07_parts.append(success and reached and one_close and ack_state_ok)
                append_op(op_rows, tid, f"{fault}_close_count", str(count_event(events, "fclose_called")))
                append_op(op_rows, tid, f"{fault}_ack_state_ok", "1" if ack_state_ok else "0")
                append_op(op_rows, tid, f"{fault}_events", ",".join(ev))
                continue
            final_ok = success and reached and ack_state_ok
            append_case(case_rows, tid, "PASS" if final_ok else "FAIL", f"fault={fault}")
            append_op(op_rows, tid, f"{fault}_ack_state", ack_expectation)
            append_op(op_rows, tid, f"{fault}_ack_state_ok", "1" if ack_state_ok else "0")
            append_op(op_rows, tid, f"{fault}_replacement_gap", "1" if replacement_gap_seen else "0")
            append_op(op_rows, tid, f"{fault}_events", ",".join(ev))
        append_case(case_rows, "R07", "PASS" if all(r07_parts) and len(r07_parts) == 2 else "FAIL", "flush+close failure paths exercised with single-close evidence")

        # Host/controller contract path with deterministic fabricated fixtures (no live guest race).
        base = t / "host_contract"
        share = base / "share"
        state = base / "state"
        setup_share(share)
        state.mkdir(parents=True, exist_ok=True)
        maint = share / "incoming/.os4tb_maintenance"
        prep = c("prepare", share, state)
        pause = c("request-pause", share, state)
        if not cmd_ok(prep) or not cmd_ok(pause):
            append_case(case_rows, "R11", "FAIL", "host_prepare_or_pause_failed")
        else:
            sess = load_session(state)
            rid = sess["maintenance_request_id"]
            nonce = sess["maintenance_nonce"]

            r11 = c("verify-paused", share, state)
            append_case(case_rows, "R11", "PASS" if r11.returncode != 0 and "pause_ack_missing" in (r11.stdout + r11.stderr) else "FAIL", "verify-paused rejects gap")

            ack = maint / "pause.ack"
            ack.write_text(
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-a\nguest_state=PAUSED\nack_epoch=10\nack_sequence=2\n",
                encoding="utf-8",
            )
            r18a = c("verify-paused", share, state)
            r18b = c("verify-paused", share, state)
            append_case(case_rows, "R18", "PASS" if cmd_ok(r18a) and cmd_ok(r18b) else "FAIL", "identical ack revalidation")

            ack.write_text(
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-b\nguest_state=PAUSED\nack_epoch=11\nack_sequence=3\n",
                encoding="utf-8",
            )
            r16 = c("verify-paused", share, state)
            append_case(case_rows, "R16", "PASS" if r16.returncode != 0 and "pause_ack_guest_instance_changed" in (r16.stdout + r16.stderr) else "FAIL", "changed guest identity rejected")

            ack.write_text(
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-a\nguest_state=PAUSED\nack_epoch=12\nack_sequence=4\n",
                encoding="utf-8",
            )
            _ = c("verify-paused", share, state)

            ack.write_text(
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-a\nguest_state=PAUSED\nack_epoch=12\nack_sequence=3\n",
                encoding="utf-8",
            )
            roll = c("verify-paused", share, state)
            ack.write_text(
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-a\nguest_state=PAUSED\nack_epoch=13\nack_sequence=18446744073709551616\n",
                encoding="utf-8",
            )
            ov = c("verify-paused", share, state)
            append_case(case_rows, "R19", "PASS" if roll.returncode != 0 and ov.returncode != 0 else "FAIL", "rollback+overflow rejected")

            (maint / "pause.ack").unlink(missing_ok=True)
            req_resume = c("request-resume", share, state)
            r12 = c("verify-running", share, state)
            r12_exact = exact_reject(r12, "pause_request_still_present")
            append_case(case_rows, "R12", "PASS" if cmd_ok(req_resume) and r12_exact else "FAIL", "running rejects gap")
            append_case(case_rows, "R13", "PASS" if r12_exact else "FAIL", "remaining pause.request rejected")
            append_op(op_rows, "R12", "reason_line", result_reason_line(r12))

            (maint / "pause.request").unlink(missing_ok=True)
            r14 = c("verify-running", share, state)
            r14_exact = exact_reject(r14, "resume_request_still_present")
            append_case(case_rows, "R14", "PASS" if r14_exact else "FAIL", "remaining resume.request rejected")
            append_op(op_rows, "R14", "reason_line", result_reason_line(r14))

            (maint / "resume.request").unlink(missing_ok=True)
            state2 = base / "state2"
            state2.mkdir(parents=True, exist_ok=True)
            prep2 = c("prepare", share, state2)
            r15 = c("verify-running", share, state2)
            r15_exact = exact_reject(r15, "running_verification_without_bound_pause_session")
            append_case(case_rows, "R15", "PASS" if cmd_ok(prep2) and r15_exact else "FAIL", "absence only is insufficient")
            append_op(op_rows, "R15", "reason_line", result_reason_line(r15))

            append_case(case_rows, "R17", "NATIVE_PENDING", "native restart acceptance pending; host stale-release gate preserved")

        # R20 cleanup failure blocks claims after fresh queued request for each cleanup step.
        r20_faults = [
            ("unlink_pause_ack_fail", "cleanup_pause_ack"),
            ("unlink_pause_request_fail", "cleanup_pause_request"),
            ("unlink_resume_request_fail", "cleanup_resume_request"),
        ]
        r20_parts = []
        for fault, label in r20_faults:
            share = t / f"R20_{label}_share"
            state = t / f"R20_{label}_state"
            events = t / f"R20_{label}.events.log"
            setup_share(share)
            state.mkdir(parents=True, exist_ok=True)
            maint = share / "incoming/.os4tb_maintenance"
            proc = start_guest(share, events, fault=fault)
            try:
                prep = c("prepare", share, state)
                pause = c("request-pause", share, state)
                ack = maint / "pause.ack"
                ack_ready = wait_until(ack.exists, timeout_s=4)
                verify_paused = c("verify-paused", share, state) if ack_ready else None
                req_resume = c("request-resume", share, state) if verify_paused and cmd_ok(verify_paused) else None
                wrote_resume = cmd_ok(prep) and cmd_ok(pause) and ack_ready and verify_paused is not None and cmd_ok(verify_paused) and req_resume is not None and cmd_ok(req_resume)
                initial_fail_seen = wait_until(lambda: event_seen(events, "maintenance_blocked_cleanup_fail"), timeout_s=4) if wrote_resume else False
                pre_blocked_count = count_event(events, "maintenance_blocked_cleanup_fail")
                pre_claim_count = count_event(events, "request_claimed")
                pre_runner_count = count_event(events, "runner_launch")
                req_id = f"r20_{label}"
                req_bytes = request_bytes_for(req_id)
                queue_valid_request(share, req_id)
                fresh_blocked = wait_until(lambda: count_events_since(events, "maintenance_blocked_cleanup_fail", pre_blocked_count) > 0, timeout_s=4) if wrote_resume else False
                no_claim = count_event(events, "request_claimed") == pre_claim_count
                no_runner = count_event(events, "runner_launch") == pre_runner_count
                preserved_before_recovery = request_preserved_exact(share, req_id, req_bytes)
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)

                clean_events = t / f"R20_{label}_clean.events.log"
                recover_state = t / f"R20_{label}_recover_state"
                recover_state.mkdir(parents=True, exist_ok=True)
                prep2 = c("prepare", share, recover_state)
                pause2 = c("request-pause", share, recover_state)
                sess2 = load_session(recover_state) if cmd_ok(prep2) else None
                expected_rid = sess2["maintenance_request_id"] if sess2 else ""
                expected_nonce = sess2["maintenance_nonce"] if sess2 else ""
                pre_launch_claim = count_event(clean_events, "request_claimed")
                pre_launch_runner = count_event(clean_events, "runner_launch")
                pre_launch_payload = payload_invocation_count(share, req_id)
                proc_recover = start_guest(share, clean_events, fault=None)
                try:
                    ack2 = maint / "pause.ack"
                    ack2_ready = wait_until(
                        lambda: ack2.exists()
                        and f"maintenance_request_id={expected_rid}" in ack2.read_text(encoding="utf-8")
                        and f"maintenance_nonce={expected_nonce}" in ack2.read_text(encoding="utf-8"),
                        timeout_s=4,
                    ) if sess2 and cmd_ok(pause2) else False
                    verify2 = c("verify-paused", share, recover_state) if ack2_ready else None
                    blocked_before_resume = wait_until(
                        lambda: count_events_since(clean_events, "maintenance_blocked_pause_active", 0) >= 2,
                        timeout_s=4,
                    )
                    no_claim_before_resume = count_event(clean_events, "request_claimed") == pre_launch_claim
                    no_runner_before_resume = count_event(clean_events, "runner_launch") == pre_launch_runner
                    no_payload_before_resume = payload_invocation_count(share, req_id) == pre_launch_payload == 0
                    preserved_pre_auth = request_preserved_exact(share, req_id, req_bytes)
                    resume2 = c("request-resume", share, recover_state) if verify2 and cmd_ok(verify2) else None
                    released = wait_until(lambda: c("verify-running", share, recover_state).returncode == 0, timeout_s=4) if resume2 and cmd_ok(resume2) else False
                    claimed_after_recovery = wait_until(lambda: count_event(clean_events, "request_claimed") > pre_launch_claim, timeout_s=8)
                    executed_after_recovery = wait_until(lambda: execution_evidence_ok(share, req_id, req_bytes), timeout_s=8)
                    done_bytes_match = processed_done_bytes_match(share, req_id, req_bytes)
                    artifact_match = (share / f"results/artifact_{req_id}.out").exists() and (share / f"results/artifact_{req_id}.out").read_text(encoding="utf-8") == expected_artifact_content(req_id)
                    exactly_once = runner_invocation_count(share, req_id) == 1 and payload_invocation_count(share, req_id) == 1
                finally:
                    if proc_recover.poll() is None:
                        proc_recover.terminate()
                        proc_recover.wait(timeout=5)

                part_ok = (
                    cmd_ok(prep)
                    and cmd_ok(pause)
                    and ack_ready
                    and verify_paused is not None
                    and cmd_ok(verify_paused)
                    and req_resume is not None
                    and cmd_ok(req_resume)
                    and initial_fail_seen
                    and fresh_blocked
                    and no_claim
                    and no_runner
                    and preserved_before_recovery
                    and cmd_ok(prep2)
                    and cmd_ok(pause2)
                    and ack2_ready
                    and verify2 is not None
                    and cmd_ok(verify2)
                    and blocked_before_resume
                    and no_claim_before_resume
                    and no_runner_before_resume
                    and no_payload_before_resume
                    and preserved_pre_auth
                    and resume2 is not None
                    and cmd_ok(resume2)
                    and released
                    and claimed_after_recovery
                    and executed_after_recovery
                    and done_bytes_match
                    and artifact_match
                    and exactly_once
                )
                r20_parts.append(part_ok)
                append_op(op_rows, "R20", f"{label}_fresh_blocked", "1" if fresh_blocked else "0")
                append_op(op_rows, "R20", f"{label}_no_claim", "1" if no_claim else "0")
                append_op(op_rows, "R20", f"{label}_no_runner", "1" if no_runner else "0")
                append_op(op_rows, "R20", f"{label}_preserved_before_recovery", "1" if preserved_before_recovery else "0")
                append_op(op_rows, "R20", f"{label}_blocked_before_resume", "1" if blocked_before_resume else "0")
                append_op(op_rows, "R20", f"{label}_no_claim_before_resume", "1" if no_claim_before_resume else "0")
                append_op(op_rows, "R20", f"{label}_no_runner_before_resume", "1" if no_runner_before_resume else "0")
                append_op(op_rows, "R20", f"{label}_no_payload_before_resume", "1" if no_payload_before_resume else "0")
                append_op(op_rows, "R20", f"{label}_preserved_pre_auth", "1" if preserved_pre_auth else "0")
                append_op(op_rows, "R20", f"{label}_claimed_after_recovery", "1" if claimed_after_recovery else "0")
                append_op(op_rows, "R20", f"{label}_executed_after_recovery", "1" if executed_after_recovery else "0")
                append_op(op_rows, "R20", f"{label}_done_bytes_match", "1" if done_bytes_match else "0")
                append_op(op_rows, "R20", f"{label}_artifact_match", "1" if artifact_match else "0")
                append_op(op_rows, "R20", f"{label}_exactly_once", "1" if exactly_once else "0")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
        append_case(case_rows, "R20", "PASS" if len(r20_parts) == 3 and all(r20_parts) else "FAIL", "cleanup failure blocks claims after fresh queue across all remove steps")

        # R21 interrupted cleanup after ack remove and pause remove must recover only via explicit valid session.
        r21_faults = [
            ("interrupt_after_ack_remove", 88, False, True, True),
            ("interrupt_after_pause_remove", 89, True, True, True),
        ]
        r21_parts = []
        for fault, expected_exit, expect_pause_missing, expect_resume_present, expect_ack_missing in r21_faults:
            share = t / f"R21_{fault}_share"
            state = t / f"R21_{fault}_state"
            events = t / f"R21_{fault}.events.log"
            restart_events = t / f"R21_{fault}_restart.events.log"
            recover_state = t / f"R21_{fault}_recover_state"
            setup_share(share)
            state.mkdir(parents=True, exist_ok=True)
            recover_state.mkdir(parents=True, exist_ok=True)
            maint = share / "incoming/.os4tb_maintenance"
            proc = start_guest(share, events, fault=fault)
            ack = maint / "pause.ack"
            pause_req = maint / "pause.request"
            resume_req = maint / "resume.request"
            try:
                prep = c("prepare", share, state)
                pause = c("request-pause", share, state)
                ack_ready = wait_until(ack.exists, timeout_s=4)
                verify_paused = c("verify-paused", share, state) if ack_ready else None
                req_resume = c("request-resume", share, state) if verify_paused and cmd_ok(verify_paused) else None
                wrote_resume = cmd_ok(prep) and cmd_ok(pause) and ack_ready and verify_paused is not None and cmd_ok(verify_paused) and req_resume is not None and cmd_ok(req_resume)
                interrupted = wait_until(lambda: event_seen(events, fault), timeout_s=4) if wrote_resume else False
                if wrote_resume:
                    proc.wait(timeout=5)
                exited = wrote_resume and proc.returncode == expected_exit
                ack_missing = (not ack.exists()) if expect_ack_missing else ack.exists()
                pause_missing = (not pause_req.exists()) if expect_pause_missing else pause_req.exists()
                resume_present = resume_req.exists() if expect_resume_present else (not resume_req.exists())

                req_id = f"r21_{fault}"
                req_bytes = request_bytes_for(req_id)
                queue_valid_request(share, req_id)
                pre_restart_claim = count_event(restart_events, "request_claimed")
                pre_restart_runner = count_event(restart_events, "runner_launch")
                pre_restart_payload = payload_invocation_count(share, req_id)
                proc2 = start_guest(share, restart_events, fault=None)
                try:
                    blocked_event = "maintenance_blocked_pause_active" if fault == "interrupt_after_ack_remove" else "maintenance_blocked_orphan_resume"
                    blocked_start = count_event(restart_events, blocked_event)
                    fresh_blocked = wait_until(
                        lambda: count_event(restart_events, blocked_event) > blocked_start,
                        timeout_s=4,
                    )
                    blocked_polling = wait_until(
                        lambda: count_event(restart_events, blocked_event) >= blocked_start + 2,
                        timeout_s=4,
                    )
                    no_claim = wait_until(lambda: count_event(restart_events, "request_claimed") == pre_restart_claim, timeout_s=3)
                    no_runner = count_event(restart_events, "runner_launch") == pre_restart_runner
                    no_payload = payload_invocation_count(share, req_id) == pre_restart_payload == 0
                    preserved_before_recovery = request_preserved_exact(share, req_id, req_bytes)

                    prep2 = c("prepare", share, recover_state)
                    pause2 = c("request-pause", share, recover_state)
                    sess2 = load_session(recover_state) if cmd_ok(prep2) else None
                    expected_rid = sess2["maintenance_request_id"] if sess2 else ""
                    expected_nonce = sess2["maintenance_nonce"] if sess2 else ""
                    ack_match = wait_until(
                        lambda: ack.exists()
                        and f"maintenance_request_id={expected_rid}" in ack.read_text(encoding="utf-8")
                        and f"maintenance_nonce={expected_nonce}" in ack.read_text(encoding="utf-8"),
                        timeout_s=4,
                    ) if sess2 and cmd_ok(pause2) else False
                    verify2 = c("verify-paused", share, recover_state) if ack_match else None
                    preserved_pre_auth = request_preserved_exact(share, req_id, req_bytes)
                    resume2 = c("request-resume", share, recover_state) if verify2 and cmd_ok(verify2) else None
                    recovered = wait_until(lambda: c("verify-running", share, recover_state).returncode == 0, timeout_s=4) if resume2 and cmd_ok(resume2) else False
                    claimed_after_recovery = wait_until(lambda: count_event(restart_events, "request_claimed") > pre_restart_claim, timeout_s=8)
                    executed_after_recovery = wait_until(lambda: execution_evidence_ok(share, req_id, req_bytes), timeout_s=8)
                    exactly_once = runner_invocation_count(share, req_id) == 1 and payload_invocation_count(share, req_id) == 1
                    cleared = (not ack.exists()) and (not pause_req.exists()) and (not resume_req.exists())
                    part_ok = (
                        cmd_ok(prep)
                        and cmd_ok(pause)
                        and ack_ready
                        and verify_paused is not None
                        and cmd_ok(verify_paused)
                        and req_resume is not None
                        and cmd_ok(req_resume)
                        and interrupted
                        and exited
                        and ack_missing
                        and pause_missing
                        and resume_present
                        and fresh_blocked
                        and blocked_polling
                        and no_claim
                        and no_runner
                        and no_payload
                        and preserved_before_recovery
                        and cmd_ok(prep2)
                        and cmd_ok(pause2)
                        and ack_match
                        and verify2 is not None
                        and cmd_ok(verify2)
                        and preserved_pre_auth
                        and resume2 is not None
                        and cmd_ok(resume2)
                        and recovered
                        and claimed_after_recovery
                        and executed_after_recovery
                        and exactly_once
                        and cleared
                    )
                    r21_parts.append(part_ok)
                    append_op(op_rows, "R21", f"{fault}_interrupted", "1" if interrupted else "0")
                    append_op(op_rows, "R21", f"{fault}_exited_expected", "1" if exited else "0")
                    append_op(op_rows, "R21", f"{fault}_ack_shape_ok", "1" if ack_missing else "0")
                    append_op(op_rows, "R21", f"{fault}_pause_shape_ok", "1" if pause_missing else "0")
                    append_op(op_rows, "R21", f"{fault}_resume_shape_ok", "1" if resume_present else "0")
                    append_op(op_rows, "R21", f"{fault}_fresh_blocked", "1" if fresh_blocked else "0")
                    append_op(op_rows, "R21", f"{fault}_blocked_event", blocked_event or "none")
                    append_op(op_rows, "R21", f"{fault}_blocked_polling", "1" if blocked_polling else "0")
                    append_op(op_rows, "R21", f"{fault}_preserved_before_recovery", "1" if preserved_before_recovery else "0")
                    append_op(op_rows, "R21", f"{fault}_no_payload_before_resume", "1" if no_payload else "0")
                    append_op(op_rows, "R21", f"{fault}_preserved_pre_auth", "1" if preserved_pre_auth else "0")
                    append_op(op_rows, "R21", f"{fault}_recovered", "1" if recovered else "0")
                    append_op(op_rows, "R21", f"{fault}_claimed_after_recovery", "1" if claimed_after_recovery else "0")
                    append_op(op_rows, "R21", f"{fault}_executed_after_recovery", "1" if executed_after_recovery else "0")
                    append_op(op_rows, "R21", f"{fault}_exactly_once", "1" if exactly_once else "0")
                    append_op(op_rows, "R21", f"{fault}_controls_cleared", "1" if cleared else "0")
                    append_op(op_rows, "R21", f"{fault}_part_ok", "1" if part_ok else "0")
                finally:
                    proc2.terminate()
                    proc2.wait(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
        append_case(case_rows, "R21", "PASS" if len(r21_parts) == 2 and all(r21_parts) else "FAIL", "interrupted cleanup restart recovery requires valid explicit release")

        # R22 normal cleanup and verify-running.
        share = t / "R22_share"
        state = t / "R22_state"
        events = t / "R22.events.log"
        setup_share(share)
        state.mkdir(parents=True, exist_ok=True)
        maint = share / "incoming/.os4tb_maintenance"
        proc = start_guest(share, events, fault=None)
        try:
            prep = c("prepare", share, state)
            pause = c("request-pause", share, state)
            ack = maint / "pause.ack"
            ack_ready = wait_until(ack.exists, timeout_s=4)
            verify_paused = c("verify-paused", share, state) if ack_ready else None
            req_resume = c("request-resume", share, state) if verify_paused and cmd_ok(verify_paused) else None
            wrote_resume = cmd_ok(prep) and cmd_ok(pause) and ack_ready and verify_paused is not None and cmd_ok(verify_paused) and req_resume is not None and cmd_ok(req_resume)
            released = wait_until(lambda: c("verify-running", share, state).returncode == 0, timeout_s=4) if wrote_resume else False
            append_case(case_rows, "R22", "PASS" if cmd_ok(prep) and cmd_ok(pause) and ack_ready and verify_paused is not None and cmd_ok(verify_paused) and req_resume is not None and cmd_ok(req_resume) and released else "FAIL", "normal cleanup + verify-running")
        finally:
            proc.terminate()
            proc.wait(timeout=5)

        # R23 explicit restart recovery and stale old binding rejection across fresh processing.
        share = t / "R23_share"
        old_state = t / "R23_old_state"
        new_state = t / "R23_new_state"
        events = t / "R23.events.log"
        setup_share(share)
        old_state.mkdir(parents=True, exist_ok=True)
        new_state.mkdir(parents=True, exist_ok=True)
        maint = share / "incoming/.os4tb_maintenance"
        ack = maint / "pause.ack"
        proc = start_guest(share, events, fault=None)
        try:
            prep_old = c("prepare", share, old_state)
            pause_old = c("request-pause", share, old_state)
            if not cmd_ok(prep_old) or not cmd_ok(pause_old) or not wait_until(ack.exists, timeout_s=4):
                append_case(case_rows, "R23", "FAIL", "old-state pause ack missing")
            else:
                verify_old_initial = c("verify-paused", share, old_state)
                old = load_session(old_state)
                old_gid = old["guest_instance_id"]
                proc.terminate()
                proc.wait(timeout=5)
                proc = start_guest(share, events, fault=None)
                new_ack = wait_until(lambda: ack.exists() and old_gid not in ack.read_text(encoding="utf-8"), timeout_s=4)
                old_reject = c("verify-paused", share, old_state).returncode != 0
                stale_release = c("request-resume", share, old_state)
                stale_reject = c("verify-running", share, old_state).returncode != 0
                before_len = len(read_events(events))
                req_id = "r23"
                req_bytes = request_bytes_for(req_id)
                queue_valid_request(share, req_id)
                blocked_after_request = wait_until(lambda: has_new_blocked_event(events, before_len), timeout_s=3)
                no_claim = request_preserved_exact(share, req_id, req_bytes)
                ack_text = ack.read_text(encoding="utf-8") if ack.exists() else ""
                ack_still_valid = (
                    ack.exists()
                    and "protocol_version=1" in ack_text
                    and f"maintenance_request_id={old['maintenance_request_id']}" in ack_text
                    and f"maintenance_nonce={old['maintenance_nonce']}" in ack_text
                    and "guest_instance_id=" in ack_text
                    and old_gid not in ack_text
                )

                prep_new = c("prepare", share, new_state)
                pause_new = c("request-pause", share, new_state)
                sess_new = load_session(new_state) if cmd_ok(prep_new) else None
                expected_rid = sess_new["maintenance_request_id"] if sess_new else ""
                expected_nonce = sess_new["maintenance_nonce"] if sess_new else ""
                ack_match_new = wait_until(
                    lambda: ack.exists()
                    and f"maintenance_request_id={expected_rid}" in ack.read_text(encoding="utf-8")
                    and f"maintenance_nonce={expected_nonce}" in ack.read_text(encoding="utf-8"),
                    timeout_s=4,
                ) if sess_new and cmd_ok(pause_new) else False
                verify_new = c("verify-paused", share, new_state) if ack_match_new else None
                resume_new = c("request-resume", share, new_state) if verify_new and cmd_ok(verify_new) else None
                released_new = wait_until(lambda: c("verify-running", share, new_state).returncode == 0, timeout_s=4) if resume_new and cmd_ok(resume_new) else False
                executed_new = wait_until(lambda: execution_evidence_ok(share, req_id, req_bytes), timeout_s=8)
                exactly_once_new = runner_invocation_count(share, req_id) == 1 and payload_invocation_count(share, req_id) == 1
                append_op(op_rows, "R23", "blocked_after_stale_release", "1" if blocked_after_request else "0")
                append_op(op_rows, "R23", "ack_still_valid", "1" if ack_still_valid else "0")
                append_op(op_rows, "R23", "no_claim", "1" if no_claim else "0")
                append_op(op_rows, "R23", "executed_after_recovery", "1" if executed_new else "0")
                append_op(op_rows, "R23", "exactly_once_after_recovery", "1" if exactly_once_new else "0")
                append_case(
                    case_rows,
                    "R23",
                    "PASS"
                    if cmd_ok(verify_old_initial)
                    and new_ack
                    and old_reject
                    and cmd_ok(stale_release)
                    and stale_reject
                    and blocked_after_request
                    and no_claim
                    and ack_still_valid
                    and cmd_ok(prep_new)
                    and cmd_ok(pause_new)
                    and ack_match_new
                    and verify_new is not None
                    and cmd_ok(verify_new)
                    and resume_new is not None
                    and cmd_ok(resume_new)
                    and released_new
                    and executed_new
                    and exactly_once_new
                    else "FAIL",
                    "explicit recovery flow executed",
                )
        finally:
            proc.terminate()
            proc.wait(timeout=5)

        # R24 containment and maintenance-dir probe semantics preserved.
        bad_share = t / "R24_bad_share"
        bad_state = t / "R24_bad_state"
        setup_share(bad_share)
        bad_state.mkdir(parents=True, exist_ok=True)
        env = controller_env(bad_share, bad_state)
        env["OS4TB_ALLOWED_MUTABLE_SHARE_ROOTS"] = str((t / "different_root").resolve())
        r24 = run(
            ["python3", str(CONTROLLER), "request-pause", "--share-root", str(bad_share), "--state-dir", str(bad_state)],
            env=env,
        )
        # Absent maintenance dir should allow ordinary startup/claim processing.
        absent_share = t / "R24_absent_share"
        absent_events = t / "R24_absent.events.log"
        setup_share(absent_share)
        absent_maint = absent_share / "incoming/.os4tb_maintenance"
        absent_maint.rmdir()
        absent_rid = "r24_absent"
        absent_req_bytes = request_bytes_for(absent_rid)
        queue_valid_request(absent_share, absent_rid)
        proc_absent = start_guest(absent_share, absent_events, fault=None)
        try:
            absent_claimed = wait_until(lambda: event_seen(absent_events, "request_claimed"), timeout_s=4)
            absent_executed = wait_until(lambda: execution_evidence_ok(absent_share, absent_rid, absent_req_bytes), timeout_s=8)
            absent_exactly_once = runner_invocation_count(absent_share, absent_rid) == 1 and payload_invocation_count(absent_share, absent_rid) == 1
        finally:
            proc_absent.terminate()
            proc_absent.wait(timeout=5)

        # Non-directory maintenance object must fail closed.
        obj_share = t / "R24_object_share"
        obj_events = t / "R24_object.events.log"
        setup_share(obj_share)
        obj_maint = obj_share / "incoming/.os4tb_maintenance"
        obj_maint.rmdir()
        obj_maint.write_text("not-a-directory\n", encoding="utf-8")
        proc_obj = start_guest(obj_share, obj_events, fault=None)
        try:
            exited_obj = wait_until(lambda: proc_obj.poll() is not None, timeout_s=3)
            object_failclosed = exited_obj and proc_obj.returncode != 0
        finally:
            if proc_obj.poll() is None:
                proc_obj.terminate()
                proc_obj.wait(timeout=5)

        # Inaccessible maintenance dir must fail closed.
        inac_share = t / "R24_inaccessible_share"
        inac_events = t / "R24_inaccessible.events.log"
        setup_share(inac_share)
        inac_maint = inac_share / "incoming/.os4tb_maintenance"
        os.chmod(inac_maint, 0)
        proc_inac = start_guest(inac_share, inac_events, fault=None)
        try:
            exited_inac = wait_until(lambda: proc_inac.poll() is not None, timeout_s=3)
            inaccessible_failclosed = exited_inac and proc_inac.returncode != 0
        finally:
            os.chmod(inac_maint, 0o755)
            if proc_inac.poll() is None:
                proc_inac.terminate()
                proc_inac.wait(timeout=5)

        append_op(op_rows, "R24", "absent_dir_claimed", "1" if absent_claimed else "0")
        append_op(op_rows, "R24", "absent_dir_executed", "1" if absent_executed else "0")
        append_op(op_rows, "R24", "absent_dir_exactly_once", "1" if absent_exactly_once else "0")
        append_op(op_rows, "R24", "object_type_failclosed", "1" if object_failclosed else "0")
        append_op(op_rows, "R24", "inaccessible_failclosed", "1" if inaccessible_failclosed else "0")
        append_case(
            case_rows,
            "R24",
            "PASS" if (r24.returncode != 0 and "share_root_not_authorized" in (r24.stdout + r24.stderr) and absent_claimed and absent_executed and absent_exactly_once and object_failclosed and inaccessible_failclosed) else "FAIL",
            "containment checks and maintenance-dir probe semantics preserved",
        )

        # R25 regular lifecycle compatibility.
        share = t / "R25_share"
        state = t / "R25_state"
        events = t / "R25.events.log"
        setup_share(share)
        state.mkdir(parents=True, exist_ok=True)
        proc = start_guest(share, events, fault=None)
        try:
            ok_cycle = (
                c("prepare", share, state).returncode == 0
                and c("request-pause", share, state).returncode == 0
                and wait_until(lambda: (share / "incoming/.os4tb_maintenance/pause.ack").exists(), timeout_s=4)
                and c("verify-paused", share, state).returncode == 0
                and c("request-resume", share, state).returncode == 0
                and wait_until(lambda: c("verify-running", share, state).returncode == 0, timeout_s=4)
            )
            append_case(case_rows, "R25", "PASS" if ok_cycle else "FAIL", "idle lifecycle remains compatible")
        finally:
            proc.terminate()
            proc.wait(timeout=5)

        # R26 established pause + maintenance dir disappearance must remain fail-closed until explicit authorized resume.
        share = t / "R26_share"
        state = t / "R26_state"
        events = t / "R26.events.log"
        setup_share(share)
        state.mkdir(parents=True, exist_ok=True)
        maint = share / "incoming/.os4tb_maintenance"
        maint_gone = share / "incoming/.os4tb_maintenance.gone"
        proc = start_guest(share, events, fault=None)
        try:
            prep = c("prepare", share, state)
            pause = c("request-pause", share, state)
            ack_ready = wait_until(lambda: (maint / "pause.ack").exists(), timeout_s=4)
            verify_paused = c("verify-paused", share, state) if ack_ready else None
            req_id = "r26_hold"
            req_bytes = request_bytes_for(req_id)
            queue_valid_request(share, req_id)
            pre_claim = count_event(events, "request_claimed")
            pre_runner = count_event(events, "runner_launch")
            if maint_gone.exists():
                if maint_gone.is_dir():
                    for p in sorted(maint_gone.iterdir()):
                        p.unlink(missing_ok=True)
                    maint_gone.rmdir()
                else:
                    maint_gone.unlink(missing_ok=True)
            os.rename(maint, maint_gone)
            blocked_missing = wait_until(lambda: event_seen(events, "maintenance_blocked_dir_missing_with_obligation"), timeout_s=4)
            no_claim_while_missing = count_event(events, "request_claimed") == pre_claim
            no_runner_while_missing = count_event(events, "runner_launch") == pre_runner and not runner_marker_exists(share, req_id)
            preserved_before_authorization = request_preserved_exact(share, req_id, req_bytes)
            os.rename(maint_gone, maint)
            req_resume = c("request-resume", share, state) if verify_paused and cmd_ok(verify_paused) else None
            released = wait_until(lambda: c("verify-running", share, state).returncode == 0, timeout_s=4) if req_resume and cmd_ok(req_resume) else False
            claimed_after_resume = wait_until(lambda: count_event(events, "request_claimed") > pre_claim, timeout_s=4)
            runner_after_resume = wait_until(lambda: execution_evidence_ok(share, req_id, req_bytes), timeout_s=8)
            exactly_once = runner_invocation_count(share, req_id) == 1 and payload_invocation_count(share, req_id) == 1
            append_op(op_rows, "R26", "blocked_missing_with_obligation", "1" if blocked_missing else "0")
            append_op(op_rows, "R26", "preserved_before_authorization", "1" if preserved_before_authorization else "0")
            append_op(op_rows, "R26", "no_claim_while_missing", "1" if no_claim_while_missing else "0")
            append_op(op_rows, "R26", "no_runner_while_missing", "1" if no_runner_while_missing else "0")
            append_op(op_rows, "R26", "claimed_after_resume", "1" if claimed_after_resume else "0")
            append_op(op_rows, "R26", "runner_after_resume", "1" if runner_after_resume else "0")
            append_op(op_rows, "R26", "exactly_once_after_resume", "1" if exactly_once else "0")
            append_case(
                case_rows,
                "R26",
                "PASS" if cmd_ok(prep) and cmd_ok(pause) and ack_ready and verify_paused is not None and cmd_ok(verify_paused) and blocked_missing and preserved_before_authorization and no_claim_while_missing and no_runner_while_missing and req_resume is not None and cmd_ok(req_resume) and released and claimed_after_resume and runner_after_resume and exactly_once else "FAIL",
                "maintenance dir disappearance during pause remains fail-closed; resume releases queued valid work",
            )
        finally:
            if maint_gone.exists() and not maint.exists():
                os.rename(maint_gone, maint)
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)

        # R27 established pause + invalid maintenance object must remain fail-closed until restored and authorized resume.
        share = t / "R27_share"
        state = t / "R27_state"
        events = t / "R27.events.log"
        setup_share(share)
        state.mkdir(parents=True, exist_ok=True)
        maint = share / "incoming/.os4tb_maintenance"
        maint_saved = share / "incoming/.os4tb_maintenance.saved"
        proc = start_guest(share, events, fault=None)
        try:
            prep = c("prepare", share, state)
            pause = c("request-pause", share, state)
            ack_ready = wait_until(lambda: (maint / "pause.ack").exists(), timeout_s=4)
            verify_paused = c("verify-paused", share, state) if ack_ready else None
            req_id = "r27_hold"
            req_bytes = request_bytes_for(req_id)
            queue_valid_request(share, req_id)
            pre_claim = count_event(events, "request_claimed")
            pre_runner = count_event(events, "runner_launch")
            os.rename(maint, maint_saved)
            maint.write_text("not-a-directory\n", encoding="utf-8")
            blocked_object = wait_until(lambda: event_seen(events, "maintenance_blocked_dir_object_type"), timeout_s=4)
            no_claim_object = count_event(events, "request_claimed") == pre_claim
            no_runner_object = count_event(events, "runner_launch") == pre_runner and not runner_marker_exists(share, req_id)
            preserved_before_authorization = request_preserved_exact(share, req_id, req_bytes)
            maint.unlink(missing_ok=True)
            os.rename(maint_saved, maint)
            req_resume = c("request-resume", share, state) if verify_paused and cmd_ok(verify_paused) else None
            released = wait_until(lambda: c("verify-running", share, state).returncode == 0, timeout_s=4) if req_resume and cmd_ok(req_resume) else False
            claimed_after_resume = wait_until(lambda: count_event(events, "request_claimed") > pre_claim, timeout_s=4)
            runner_after_resume = wait_until(lambda: execution_evidence_ok(share, req_id, req_bytes), timeout_s=8)
            exactly_once = runner_invocation_count(share, req_id) == 1 and payload_invocation_count(share, req_id) == 1
            append_op(op_rows, "R27", "blocked_dir_object_type", "1" if blocked_object else "0")
            append_op(op_rows, "R27", "preserved_before_authorization", "1" if preserved_before_authorization else "0")
            append_op(op_rows, "R27", "no_claim_while_invalid", "1" if no_claim_object else "0")
            append_op(op_rows, "R27", "no_runner_while_invalid", "1" if no_runner_object else "0")
            append_op(op_rows, "R27", "exactly_once_after_resume", "1" if exactly_once else "0")
            append_case(
                case_rows,
                "R27",
                "PASS" if cmd_ok(prep) and cmd_ok(pause) and ack_ready and verify_paused is not None and cmd_ok(verify_paused) and blocked_object and preserved_before_authorization and no_claim_object and no_runner_object and req_resume is not None and cmd_ok(req_resume) and released and claimed_after_resume and runner_after_resume and exactly_once else "FAIL",
                "maintenance invalid object during pause remains fail-closed; restore+authorized resume recovers",
            )
        finally:
            if maint_saved.exists() and not maint.exists():
                os.rename(maint_saved, maint)
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)

        # R28 restored empty dir and stale resume request must still block claimable work until legitimate release.
        share = t / "R28_share"
        state = t / "R28_state"
        events = t / "R28.events.log"
        setup_share(share)
        state.mkdir(parents=True, exist_ok=True)
        maint = share / "incoming/.os4tb_maintenance"
        maint_saved = share / "incoming/.os4tb_maintenance.saved"
        proc = start_guest(share, events, fault=None)
        try:
            prep = c("prepare", share, state)
            pause = c("request-pause", share, state)
            ack_ready = wait_until(lambda: (maint / "pause.ack").exists(), timeout_s=4)
            verify_paused = c("verify-paused", share, state) if ack_ready else None
            req_id = "r28_hold"
            req_bytes = request_bytes_for(req_id)
            queue_valid_request(share, req_id)
            pre_claim = count_event(events, "request_claimed")
            pre_runner = count_event(events, "runner_launch")
            os.rename(maint, maint_saved)
            maint.mkdir(parents=True, exist_ok=True)
            blocked_waiting_resume = wait_until(lambda: event_seen(events, "maintenance_blocked_waiting_resume"), timeout_s=4)
            write_resume_request(maint, "stale_rid", "stale_nonce", "stale_gid")
            blocked_mismatch = wait_until(lambda: event_seen(events, "maintenance_blocked_resume_mismatch"), timeout_s=4)
            no_claim_stale = count_event(events, "request_claimed") == pre_claim
            no_runner_stale = count_event(events, "runner_launch") == pre_runner and not runner_marker_exists(share, req_id)
            preserved_before_authorization = request_preserved_exact(share, req_id, req_bytes)
            for p in maint.iterdir():
                p.unlink(missing_ok=True)
            maint.rmdir()
            os.rename(maint_saved, maint)
            req_resume = c("request-resume", share, state) if verify_paused and cmd_ok(verify_paused) else None
            released = wait_until(lambda: c("verify-running", share, state).returncode == 0, timeout_s=4) if req_resume and cmd_ok(req_resume) else False
            claimed_after_resume = wait_until(lambda: count_event(events, "request_claimed") > pre_claim, timeout_s=4)
            runner_after_resume = wait_until(lambda: execution_evidence_ok(share, req_id, req_bytes), timeout_s=8)
            exactly_once = runner_invocation_count(share, req_id) == 1 and payload_invocation_count(share, req_id) == 1
            append_op(op_rows, "R28", "blocked_waiting_resume", "1" if blocked_waiting_resume else "0")
            append_op(op_rows, "R28", "blocked_resume_mismatch", "1" if blocked_mismatch else "0")
            append_op(op_rows, "R28", "preserved_before_authorization", "1" if preserved_before_authorization else "0")
            append_op(op_rows, "R28", "no_claim_before_legit_resume", "1" if no_claim_stale else "0")
            append_op(op_rows, "R28", "no_runner_before_legit_resume", "1" if no_runner_stale else "0")
            append_op(op_rows, "R28", "exactly_once_after_resume", "1" if exactly_once else "0")
            append_case(
                case_rows,
                "R28",
                "PASS" if cmd_ok(prep) and cmd_ok(pause) and ack_ready and verify_paused is not None and cmd_ok(verify_paused) and blocked_waiting_resume and blocked_mismatch and preserved_before_authorization and no_claim_stale and no_runner_stale and req_resume is not None and cmd_ok(req_resume) and released and claimed_after_resume and runner_after_resume and exactly_once else "FAIL",
                "restored empty dir and stale resume rejected; only legitimate resume releases claimable work",
            )
        finally:
            if maint_saved.exists() and not maint.exists():
                os.rename(maint_saved, maint)
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)

        # R29 verify-running must reject unbound session while paused with claimable queued work; valid bound resume releases work.
        share = t / "R29_share"
        state_unbound = t / "R29_state_unbound"
        state_bound = t / "R29_state_bound"
        events = t / "R29.events.log"
        setup_share(share)
        state_unbound.mkdir(parents=True, exist_ok=True)
        state_bound.mkdir(parents=True, exist_ok=True)
        proc = start_guest(share, events, fault=None)
        try:
            prep_bound = c("prepare", share, state_bound)
            pause_bound = c("request-pause", share, state_bound)
            ack_ready = wait_until(lambda: (share / "incoming/.os4tb_maintenance/pause.ack").exists(), timeout_s=4)
            verify_bound = c("verify-paused", share, state_bound) if ack_ready else None
            req_id = "r29_claimable"
            req_bytes = request_bytes_for(req_id)
            queue_valid_request(share, req_id)
            pre_claim = count_event(events, "request_claimed")
            pre_runner = count_event(events, "runner_launch")
            prep_unbound = c("prepare", share, state_unbound)
            reject_unbound = c("verify-running", share, state_unbound)
            unbound_exact = exact_reject(reject_unbound, "running_verification_without_bound_pause_session")
            preserved_unbound = request_preserved_exact(share, req_id, req_bytes)
            no_claim_unbound = count_event(events, "request_claimed") == pre_claim
            no_runner_unbound = count_event(events, "runner_launch") == pre_runner and not runner_marker_exists(share, req_id)

            maint = share / "incoming/.os4tb_maintenance"
            maint_saved = share / "incoming/.os4tb_maintenance.saved"
            os.rename(maint, maint_saved)
            maint.mkdir(parents=True, exist_ok=True)
            bound_no_resume = c("verify-running", share, state_bound)
            bound_no_resume_rejected = exact_reject(bound_no_resume, "resume_not_requested")
            preserved_after_empty = request_preserved_exact(share, req_id, req_bytes)
            no_runner_after_empty = count_event(events, "runner_launch") == pre_runner and runner_invocation_count(share, req_id) == 0 and payload_invocation_count(share, req_id) == 0
            for p in maint.iterdir():
                p.unlink(missing_ok=True)
            maint.rmdir()
            os.rename(maint_saved, maint)

            resume_bound = c("request-resume", share, state_bound) if verify_bound and cmd_ok(verify_bound) else None
            released = wait_until(lambda: c("verify-running", share, state_bound).returncode == 0, timeout_s=4) if resume_bound and cmd_ok(resume_bound) else False
            claimed_after_resume = wait_until(lambda: count_event(events, "request_claimed") > pre_claim, timeout_s=4)
            runner_after_resume = wait_until(lambda: execution_evidence_ok(share, req_id, req_bytes), timeout_s=8)
            exactly_once = runner_invocation_count(share, req_id) == 1 and payload_invocation_count(share, req_id) == 1
            append_op(op_rows, "R29", "unbound_rejected", "1" if unbound_exact else "0")
            append_op(op_rows, "R29", "unbound_reason_line", result_reason_line(reject_unbound))
            append_op(op_rows, "R29", "preserved_before_authorization", "1" if preserved_unbound else "0")
            append_op(op_rows, "R29", "unbound_no_claim", "1" if no_claim_unbound else "0")
            append_op(op_rows, "R29", "unbound_no_runner", "1" if no_runner_unbound else "0")
            append_op(op_rows, "R29", "bound_no_resume_empty_dir_rejected", "1" if bound_no_resume_rejected else "0")
            append_op(op_rows, "R29", "bound_no_resume_reason_line", result_reason_line(bound_no_resume))
            append_op(op_rows, "R29", "preserved_after_empty_dir", "1" if preserved_after_empty else "0")
            append_op(op_rows, "R29", "no_invocations_after_empty_dir", "1" if no_runner_after_empty else "0")
            append_op(op_rows, "R29", "exactly_once_after_resume", "1" if exactly_once else "0")
            append_case(
                case_rows,
                "R29",
                "PASS" if cmd_ok(prep_bound) and cmd_ok(pause_bound) and ack_ready and verify_bound is not None and cmd_ok(verify_bound) and cmd_ok(prep_unbound) and unbound_exact and preserved_unbound and no_claim_unbound and no_runner_unbound and bound_no_resume_rejected and preserved_after_empty and no_runner_after_empty and resume_bound is not None and cmd_ok(resume_bound) and released and claimed_after_resume and runner_after_resume and exactly_once else "FAIL",
                "verify-running rejects unbound session with claimable work; bound resume required",
            )
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    # Strict accounting for this focused suite.
    result_by_id = {}
    duplicate_ids = set()
    for tid, result, detail in case_rows[1:]:
        if tid in result_by_id:
            duplicate_ids.add(tid)
        result_by_id[tid] = (result, detail)
    missing = [tid for tid in EXPECTED_CASE_IDS if tid not in result_by_id]
    unexpected = [tid for tid in result_by_id if tid not in EXPECTED_CASE_IDS]
    bad_status = [tid for tid, (res, _) in result_by_id.items() if res not in {"PASS", "FAIL", "NATIVE_PENDING"}]
    bad_pending = [tid for tid, (res, _) in result_by_id.items() if res == "NATIVE_PENDING" and tid not in NATIVE_PENDING_IDS]
    missing_pending = [tid for tid in NATIVE_PENDING_IDS if result_by_id.get(tid, ("", ""))[0] != "NATIVE_PENDING"]
    host_required_ids = [tid for tid in EXPECTED_CASE_IDS if tid not in NATIVE_PENDING_IDS]
    host_fails = [tid for tid in host_required_ids if result_by_id.get(tid, ("FAIL", ""))[0] != "PASS"]

    CASES_OUT.write_text("\n".join("\t".join(r) for r in case_rows) + "\n", encoding="utf-8")
    OPS_OUT.write_text("\n".join("\t".join(r) for r in op_rows) + "\n", encoding="utf-8")

    if duplicate_ids or missing or unexpected or bad_status or bad_pending or missing_pending or host_fails:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
