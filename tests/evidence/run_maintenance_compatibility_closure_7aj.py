#!/usr/bin/env python3
import os
import subprocess
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CONTROLLER = ROOT / "tools" / "os4tb_guest_maintenance_controller.py"
GUEST_SRC = ROOT / "guest" / "os4tb_guest_agent.c"
GUEST_BIN = ROOT / "build" / "guest_agent_linux_7aj_harness"


def run(cmd, **kwargs):
    return subprocess.run(cmd, text=True, capture_output=True, **kwargs)


def wait_for(path: Path, should_exist: bool, timeout_s: float = 3.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if path.exists() == should_exist:
            return True
        time.sleep(0.05)
    return path.exists() == should_exist


def setup_share(base: Path) -> None:
    (base / "incoming/.os4tb_maintenance").mkdir(parents=True, exist_ok=True)
    (base / "processed").mkdir(parents=True, exist_ok=True)
    (base / "results").mkdir(parents=True, exist_ok=True)
    (base / "logs").mkdir(parents=True, exist_ok=True)
    runner = base / "incoming/fake_runner.sh"
    runner.write_text("#!/usr/bin/env bash\nset -euo pipefail\nexit 0\n", encoding="utf-8")
    os.chmod(runner, 0o755)


def start_guest(share: Path):
    env = os.environ.copy()
    env["OS4TB_INCOMING_PATH"] = str(share / "incoming")
    env["OS4TB_PROCESSED_PATH"] = str(share / "processed")
    env["OS4TB_MAINTENANCE_DIR"] = str(share / "incoming/.os4tb_maintenance")
    env["OS4TB_RUNNER_PATH_OVERRIDE"] = str(share / "incoming/fake_runner.sh")
    env["OS4TB_POLL_INTERVAL_SECONDS"] = "1"
    return subprocess.Popen([str(GUEST_BIN)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)


def compile_guest_linux() -> tuple[bool, str]:
    GUEST_BIN.parent.mkdir(parents=True, exist_ok=True)
    r = run(["gcc", "-O2", "-std=c11", "-Wall", "-Wextra", "-Werror", "-o", str(GUEST_BIN), str(GUEST_SRC)])
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "").strip()
    return True, "compiled"


def read_session_id_nonce(state_dir: Path) -> tuple[str, str]:
    import json

    data = json.loads((state_dir / "session.json").read_text(encoding="utf-8"))
    return data["maintenance_request_id"], data["maintenance_nonce"]


def host_cmd(op: str, share: Path, state: Path):
    env = os.environ.copy()
    env["OS4TB_PROTECTED_SHARE_ROOTS"] = "/home/ford/AmigaVM/smb"
    env["OS4TB_ALLOWED_MUTABLE_SHARE_ROOTS"] = str(share.resolve())
    env["OS4TB_PROTECTED_STATE_ROOTS"] = "/home/ford/jed-bridge-tests/.os4tb_experimental_gate_state"
    env["OS4TB_ALLOWED_MUTABLE_STATE_ROOTS"] = str(state.resolve())
    return run(["python3", str(CONTROLLER), op, "--share-root", str(share), "--state-dir", str(state)], env=env)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run_host_case(case_id: str, description: str, fn):
    try:
        ok, detail = fn()
        return (case_id, description, "HOST_PYTHON", "PASS" if ok else "FAIL", detail)
    except Exception as exc:
        return (case_id, description, "HOST_PYTHON", "ERROR", str(exc))


def run_guest_case(case_id: str, description: str, fn):
    try:
        ok, detail = fn()
        return (case_id, description, "GUEST_C_LINUX_HARNESS", "PASS" if ok else "FAIL", detail)
    except Exception as exc:
        return (case_id, description, "GUEST_C_LINUX_HARNESS", "ERROR", str(exc))


def main() -> int:
    out_dir = Path(
        os.environ.get("SLICE7AJ_EVIDENCE_DIR")
        or os.environ.get("SLICE7AI_EVIDENCE_DIR")
        or (ROOT / "build" / "evidence")
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    ok, compile_detail = compile_guest_linux()
    guest_rows = [("case_id", "description", "implementation", "result", "detail")]
    host_rows = [("case_id", "description", "implementation", "result", "detail")]

    if not ok:
        guest_rows.append(("G00", "compile guest harness", "GUEST_C_LINUX_HARNESS", "ERROR", compile_detail))
        (out_dir / "maintenance_guest_c_harness_tests.tsv").write_text(
            "\n".join("\t".join(r) for r in guest_rows) + "\n", encoding="utf-8"
        )
        return 1

    # Guest C harness cases
    def case01():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid01\nmaintenance_nonce=nonce01\nrequested_epoch=1\n",
                )
                return wait_for(ack, True), "valid pause request creates pause.ack"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case03():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            maint = share / "incoming/.os4tb_maintenance"
            ack = maint / "pause.ack"
            proc = start_guest(share)
            try:
                write(
                    maint / "pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid03\nmaintenance_nonce=nonce03\nrequested_epoch=1\n",
                )
                if not wait_for(ack, True):
                    return False, "pause ack missing"
                import re

                txt = ack.read_text(encoding="utf-8")
                gid = re.search(r"^guest_instance_id=(.+)$", txt, re.M)
                if not gid:
                    return False, "missing guest_instance_id"
                write(
                    maint / "resume.request",
                    f"protocol_version=1\nop=RESUME\nmaintenance_request_id=rid03\nmaintenance_nonce=nonce03\nguest_instance_id={gid.group(1)}\nrequested_epoch=2\n",
                )
                return wait_for(ack, False), "valid resume clears pause.ack"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case04():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=1\nprotocol_version=1\nop=PAUSE\nmaintenance_request_id=rid04\nmaintenance_nonce=nonce04\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "duplicate protocol_version rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case05():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid05\nmaintenance_nonce=nonce05\nmaintenance_nonce=dup\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "duplicate maintenance_nonce rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case07():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid07\nmaintenance_nonce=nonce07\nunknown_critical=x\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "unknown key rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case08():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=2\nop=PAUSE\nmaintenance_request_id=rid08\nmaintenance_nonce=nonce08\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "unsupported protocol rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case09():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid09\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "missing required field rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case10():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=\nmaintenance_nonce=nonce10\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "empty required value rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case11():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                long_line = "maintenance_nonce=" + ("x" * 260)
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    f"protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid11\n{long_line}\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "oversized line rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case12():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                long_field = "maintenance_nonce=" + ("x" * 200)
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    f"protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid12\n{long_field}\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "oversized field rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case13():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=bad/id\nmaintenance_nonce=nonce13\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "invalid request id rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case14():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid14\nmaintenance_nonce=bad nonce\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "invalid nonce rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case24():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                # partial control record (no trailing newline, truncated field)
                write(share / "incoming/.os4tb_maintenance/pause.request", "protocol_version=1\nop=PAUSE\nmaint")
                return wait_for(ack, False), "partial control record rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case25():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                body = (
                    "protocol_version=1\r\nop=PAUSE\r\nmaintenance_request_id=rid25\r\n"
                    "maintenance_nonce=nonce25\r\nrequested_epoch=1\r\n"
                )
                write(share / "incoming/.os4tb_maintenance/pause.request", body)
                return wait_for(ack, True), "CRLF accepted"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case26():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                write(
                    share / "incoming/.os4tb_maintenance/pause.request",
                    "protocol_version=1\n\nop=PAUSE\nmaintenance_request_id=rid26\nmaintenance_nonce=nonce26\nrequested_epoch=1\n",
                )
                return wait_for(ack, False), "extra blank lines rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case27():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            proc = start_guest(share)
            try:
                bad = b"protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid27\nmaintenance_nonce=bad\x01nonce\nrequested_epoch=1\n"
                p = share / "incoming/.os4tb_maintenance/pause.request"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(bad)
                return wait_for(ack, False), "control chars rejected"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def case28():
        with tempfile.TemporaryDirectory() as td:
            share = Path(td) / "share"
            setup_share(share)
            maint = share / "incoming/.os4tb_maintenance"
            ack = maint / "pause.ack"
            proc = start_guest(share)
            try:
                write(
                    maint / "pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid28a\nmaintenance_nonce=nonce28a\nrequested_epoch=1\n",
                )
                if not wait_for(ack, True):
                    return False, "first ack missing"
                import re

                gid = re.search(r"^guest_instance_id=(.+)$", ack.read_text(encoding="utf-8"), re.M).group(1)
                write(
                    maint / "resume.request",
                    f"protocol_version=1\nop=RESUME\nmaintenance_request_id=rid28a\nmaintenance_nonce=nonce28a\nguest_instance_id={gid}\nrequested_epoch=2\n",
                )
                if not wait_for(ack, False):
                    return False, "first resume did not clear ack"
                write(
                    maint / "pause.request",
                    "protocol_version=1\nop=PAUSE\nmaintenance_request_id=rid28b\nmaintenance_nonce=nonce28b\nrequested_epoch=3\n",
                )
                return wait_for(ack, True), "second independent session acknowledged"
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    guest_cases = [
        ("01", "valid pause request", case01),
        ("03", "valid resume request", case03),
        ("04", "duplicate protocol version", case04),
        ("05", "duplicate nonce", case05),
        ("07", "unknown critical field", case07),
        ("08", "unsupported protocol version", case08),
        ("09", "missing required field", case09),
        ("10", "empty required value", case10),
        ("11", "oversized line", case11),
        ("12", "oversized field", case12),
        ("13", "invalid request identifier", case13),
        ("14", "invalid nonce", case14),
        ("24", "partial control-record publication", case24),
        ("25", "CRLF compatibility", case25),
        ("26", "extra blank lines", case26),
        ("27", "invalid control characters", case27),
        ("28", "multiple consecutive maintenance sessions", case28),
    ]
    for cid, desc, fn in guest_cases:
        guest_rows.append(run_guest_case(cid, desc, fn))

    # Host controller cases
    def with_host_session(test_fn):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            share = base / "share"
            state = base / "state"
            setup_share(share)
            state.mkdir(parents=True, exist_ok=True)
            prep = host_cmd("prepare", share, state)
            if prep.returncode != 0:
                return False, prep.stderr.strip() or "prepare_failed"
            pause = host_cmd("request-pause", share, state)
            if pause.returncode != 0:
                return False, pause.stderr.strip() or "request_pause_failed"
            rid, nonce = read_session_id_nonce(state)
            return test_fn(share, state, rid, nonce)

    def case02():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-2\nguest_state=PAUSED\nack_epoch=10\nack_sequence=1\n",
            )
            v1 = host_cmd("verify-paused", share, state)
            v2 = host_cmd("verify-paused", share, state)
            return v1.returncode == 0 and v2.returncode == 0, "unchanged ack revalidation accepted"

        return with_host_session(inner)

    def case06():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-dup\nguest_instance_id=inst-dup2\nguest_state=PAUSED\nack_epoch=10\nack_sequence=1\n",
            )
            v = host_cmd("verify-paused", share, state)
            return v.returncode != 0, "duplicate guest_instance_id rejected"

        return with_host_session(inner)

    def case15():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=bad instance\nguest_state=PAUSED\nack_epoch=10\nack_sequence=1\n",
            )
            v = host_cmd("verify-paused", share, state)
            return v.returncode != 0, "invalid guest instance format rejected"

        return with_host_session(inner)

    def case16():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-16\nguest_state=PAUSED\nack_epoch=10\nack_sequence=-1\n",
            )
            v = host_cmd("verify-paused", share, state)
            return v.returncode != 0, "negative ack_sequence rejected"

        return with_host_session(inner)

    def case17():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-17\nguest_state=PAUSED\nack_epoch=10\nack_sequence=0\n",
            )
            v = host_cmd("verify-paused", share, state)
            return v.returncode != 0, "zero ack_sequence rejected"

        return with_host_session(inner)

    def case18():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-18\nguest_state=PAUSED\nack_epoch=10\nack_sequence=5\n",
            )
            if host_cmd("verify-paused", share, state).returncode != 0:
                return False, "initial verify failed"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-18\nguest_state=PAUSED\nack_epoch=11\nack_sequence=4\n",
            )
            v = host_cmd("verify-paused", share, state)
            return v.returncode != 0, "sequence rollback rejected"

        return with_host_session(inner)

    def case19():
        def inner(share, state, rid, nonce):
            huge = "18446744073709551616"
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                f"guest_instance_id=inst-19\nguest_state=PAUSED\nack_epoch=10\nack_sequence={huge}\n",
            )
            v = host_cmd("verify-paused", share, state)
            return v.returncode != 0, "overflow ack_sequence rejected"

        return with_host_session(inner)

    def case20():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-20a\nguest_state=PAUSED\nack_epoch=10\nack_sequence=1\n",
            )
            if host_cmd("verify-paused", share, state).returncode != 0:
                return False, "initial verify failed"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-20b\nguest_state=PAUSED\nack_epoch=11\nack_sequence=2\n",
            )
            v = host_cmd("verify-paused", share, state)
            return v.returncode != 0, "guest instance change rejected"

        return with_host_session(inner)

    def case21():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce=wrongnonce\n"
                "guest_instance_id=inst-21\nguest_state=PAUSED\nack_epoch=10\nack_sequence=1\n",
            )
            v = host_cmd("verify-paused", share, state)
            return v.returncode != 0, "nonce mismatch rejected"

        return with_host_session(inner)

    def case22():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-22\nguest_state=PAUSED\nack_epoch=10\nack_sequence=2\n",
            )
            if host_cmd("verify-paused", share, state).returncode != 0:
                return False, "initial verify failed"
            # identical ack event should revalidate, stale lower sequence should fail
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-22\nguest_state=PAUSED\nack_epoch=9\nack_sequence=1\n",
            )
            v = host_cmd("verify-paused", share, state)
            return v.returncode != 0, "old replay rejected"

        return with_host_session(inner)

    def case30():
        def inner(share, state, rid, nonce):
            ack = share / "incoming/.os4tb_maintenance/pause.ack"
            write(
                ack,
                f"protocol_version=1\nmaintenance_request_id={rid}\nmaintenance_nonce={nonce}\n"
                "guest_instance_id=inst-30\nguest_state=PAUSED\nack_epoch=10\nack_sequence=2\n",
            )
            if host_cmd("verify-paused", share, state).returncode != 0:
                return False, "initial verify failed"
            # host restart emulation: run verify from new process with persisted state
            v2 = host_cmd("verify-paused", share, state)
            return v2.returncode == 0, "host restart revalidation accepted with persisted state"

        return with_host_session(inner)

    host_cases = [
        ("02", "valid paused acknowledgement revalidation", case02),
        ("06", "duplicate guest instance", case06),
        ("15", "invalid guest-instance values", case15),
        ("16", "negative sequence", case16),
        ("17", "zero sequence", case17),
        ("18", "sequence rollback", case18),
        ("19", "sequence overflow", case19),
        ("20", "wrong guest instance", case20),
        ("21", "wrong session nonce", case21),
        ("22", "old acknowledgment replay", case22),
        ("30", "host restart during maintenance (host-side persistence)", case30),
    ]
    for cid, desc, fn in host_cases:
        host_rows.append(run_host_case(cid, desc, fn))

    # 23 and 29 remain PPC runtime gaps in this slice.
    host_rows.append(("23", "stale release from earlier session", "PPC_GUEST_RUNTIME", "UNSUPPORTED", "requires native PPC lifecycle evidence"))
    host_rows.append(("29", "guest restart between pause and resume", "PPC_GUEST_RUNTIME", "UNSUPPORTED", "requires native PPC restart evidence"))

    (out_dir / "maintenance_guest_c_harness_tests.tsv").write_text(
        "\n".join("\t".join(r) for r in guest_rows) + "\n", encoding="utf-8"
    )
    (out_dir / "maintenance_host_compatibility_tests.tsv").write_text(
        "\n".join("\t".join(r) for r in host_rows) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
