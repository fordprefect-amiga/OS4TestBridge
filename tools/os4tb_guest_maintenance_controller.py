#!/usr/bin/env python3
import argparse
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

PROTOCOL_VERSION = "1"
MAX_LINE_LEN = 255
MAX_FIELD_LEN = 191
MAX_UINT64 = (1 << 64) - 1
SAFE_FIELD_RE = re.compile(r"^[A-Za-z0-9_.-]{1,72}$")


def now() -> int:
    return int(time.time())


def atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def read_kv_strict(path: Path, allowed_keys: set[str], required_keys: list[str]) -> dict:
    out = {}
    for line in path.read_text(encoding="utf-8", errors="strict").splitlines():
        if not line:
            raise ValueError("blank_line_not_allowed")
        if len(line) > MAX_LINE_LEN:
            raise ValueError("line_too_long")
        if "=" not in line:
            raise ValueError(f"malformed_line:{line}")
        k, v = line.split("=", 1)
        if not k or not v:
            raise ValueError("empty_key_or_value")
        if len(k) > MAX_FIELD_LEN or len(v) > MAX_FIELD_LEN:
            raise ValueError("field_too_long")
        if k in out:
            raise ValueError(f"duplicate_key:{k}")
        if k not in allowed_keys:
            raise ValueError(f"unknown_key:{k}")
        out[k] = v
    for req in required_keys:
        if req not in out:
            raise ValueError(f"missing_key:{req}")
    return out


def parse_uint(value: str, name: str, *, minimum: int = 0) -> int:
    if not value.isdigit():
        raise SystemExit(f"invalid_{name}")
    n = int(value, 10)
    if n < minimum or n > MAX_UINT64:
        raise SystemExit(f"invalid_{name}")
    return n


def parse_safe_field(value: str, name: str) -> str:
    if not SAFE_FIELD_RE.fullmatch(value):
        raise SystemExit(f"invalid_{name}")
    return value


def append_audit(state_dir: Path, event: str, detail: str) -> None:
    audit = state_dir / "audit.log"
    with audit.open("a", encoding="utf-8") as f:
        f.write(f"epoch={now()} event={event} detail={detail}\n")


def parse_roots_csv(value: str, label: str) -> list[Path]:
    items = []
    for part in value.split(","):
        v = part.strip()
        if not v:
            continue
        p = Path(v)
        if not p.is_absolute():
            raise SystemExit(f"invalid_{label}_root_not_absolute")
        items.append(p.resolve(strict=False))
    if not items:
        raise SystemExit(f"missing_{label}_roots")
    return items


def path_is_within(path: Path, roots: list[Path]) -> bool:
    target = path.resolve(strict=False)
    for root in roots:
        if target == root or root in target.parents:
            return True
    return False


def enforce_mutation_safety(args: argparse.Namespace, *, require_share: bool) -> None:
    protected_share_raw = os.environ.get("OS4TB_PROTECTED_SHARE_ROOTS", "").strip()
    allowed_share_raw = os.environ.get("OS4TB_ALLOWED_MUTABLE_SHARE_ROOTS", "").strip()
    protected_state_raw = os.environ.get("OS4TB_PROTECTED_STATE_ROOTS", "").strip()
    allowed_state_raw = os.environ.get("OS4TB_ALLOWED_MUTABLE_STATE_ROOTS", "").strip()

    if not protected_state_raw or not allowed_state_raw:
        raise SystemExit("missing_state_safety_configuration")
    protected_state = parse_roots_csv(protected_state_raw, "protected_state")
    allowed_state = parse_roots_csv(allowed_state_raw, "allowed_state")
    state_dir = Path(args.state_dir).resolve(strict=False)
    if path_is_within(state_dir, protected_state):
        raise SystemExit("refusing_protected_state_mutation")
    if not path_is_within(state_dir, allowed_state):
        raise SystemExit("state_root_not_authorized")

    if require_share:
        if not protected_share_raw or not allowed_share_raw:
            raise SystemExit("missing_share_safety_configuration")
        protected_share = parse_roots_csv(protected_share_raw, "protected_share")
        allowed_share = parse_roots_csv(allowed_share_raw, "allowed_share")
        share_root = Path(args.share_root).resolve(strict=False)
        if path_is_within(share_root, protected_share):
            raise SystemExit("refusing_protected_share_mutation")
        if not path_is_within(share_root, allowed_share):
            raise SystemExit("share_root_not_authorized")


def load_session(state_dir: Path) -> dict:
    p = state_dir / "session.json"
    if not p.exists():
        raise SystemExit("missing_session_prepare")
    return json.loads(p.read_text(encoding="utf-8"))


def save_session(state_dir: Path, data: dict) -> None:
    atomic_write(state_dir / "session.json", json.dumps(data, indent=2, sort_keys=True) + "\n")


def cmd_prepare(args: argparse.Namespace) -> None:
    enforce_mutation_safety(args, require_share=False)
    state_dir = Path(args.state_dir).resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    request_id = f"maint_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_{secrets.token_hex(4)}"
    nonce = secrets.token_hex(16)
    sess = {
        "protocol_version": PROTOCOL_VERSION,
        "maintenance_request_id": request_id,
        "maintenance_nonce": nonce,
        "share_root": str(Path(args.share_root).resolve()),
        "prepared_epoch": now(),
        "guest_instance_id": None,
        "pause_ack_epoch": None,
        "pause_ack_sequence": None,
    }
    save_session(state_dir, sess)
    append_audit(state_dir, "prepare", f"request_id={request_id}")
    print(f"MAINTENANCE_REQUEST_ID={request_id}")
    print(f"MAINTENANCE_NONCE={nonce}")


def cmd_request_pause(args: argparse.Namespace) -> None:
    share_root = Path(args.share_root).resolve()
    enforce_mutation_safety(args, require_share=True)
    state_dir = Path(args.state_dir).resolve()
    sess = load_session(state_dir)
    maint = share_root / "incoming" / ".os4tb_maintenance"
    maint.mkdir(parents=True, exist_ok=True)
    body = (
        f"protocol_version={PROTOCOL_VERSION}\n"
        f"op=PAUSE\n"
        f"maintenance_request_id={sess['maintenance_request_id']}\n"
        f"maintenance_nonce={sess['maintenance_nonce']}\n"
        f"requested_epoch={now()}\n"
    )
    atomic_write(maint / "pause.request", body)
    append_audit(state_dir, "request_pause", f"share_root={share_root}")
    print("REQUEST_PAUSE=PUBLISHED")


def cmd_verify_paused(args: argparse.Namespace) -> None:
    enforce_mutation_safety(args, require_share=False)
    share_root = Path(args.share_root).resolve()
    state_dir = Path(args.state_dir).resolve()
    sess = load_session(state_dir)
    ack = share_root / "incoming" / ".os4tb_maintenance" / "pause.ack"
    if not ack.exists():
        raise SystemExit("pause_ack_missing")
    required = [
        "protocol_version",
        "maintenance_request_id",
        "maintenance_nonce",
        "guest_instance_id",
        "guest_state",
        "ack_epoch",
        "ack_sequence",
    ]
    allowed = set(required)
    kv = read_kv_strict(ack, allowed, required)
    if kv["protocol_version"] != PROTOCOL_VERSION:
        raise SystemExit("pause_ack_protocol_mismatch")
    if kv["maintenance_request_id"] != sess["maintenance_request_id"]:
        raise SystemExit("pause_ack_request_id_mismatch")
    if kv["maintenance_nonce"] != sess["maintenance_nonce"]:
        raise SystemExit("pause_ack_nonce_mismatch")
    if kv["guest_state"] != "PAUSED":
        raise SystemExit("pause_ack_state_mismatch")
    guest_instance = parse_safe_field(kv["guest_instance_id"], "guest_instance_id")
    ack_epoch = parse_uint(kv["ack_epoch"], "ack_epoch", minimum=0)
    ack_sequence = parse_uint(kv["ack_sequence"], "ack_sequence", minimum=1)
    if sess["guest_instance_id"] is not None and guest_instance != sess["guest_instance_id"]:
        raise SystemExit("pause_ack_guest_instance_changed")
    if sess["pause_ack_sequence"] is not None:
        prev_seq = int(sess["pause_ack_sequence"])
        prev_epoch = int(sess["pause_ack_epoch"]) if sess["pause_ack_epoch"] is not None else 0
        if ack_sequence < prev_seq:
            raise SystemExit("pause_ack_sequence_replay_or_rollback")
        if ack_sequence == prev_seq:
            if ack_epoch != prev_epoch:
                raise SystemExit("pause_ack_epoch_mismatch_for_same_sequence")
        else:
            if ack_epoch < prev_epoch:
                raise SystemExit("pause_ack_replay_or_stale")
    sess["guest_instance_id"] = guest_instance
    sess["pause_ack_epoch"] = ack_epoch
    sess["pause_ack_sequence"] = ack_sequence
    save_session(state_dir, sess)
    append_audit(state_dir, "verify_paused", f"guest_instance={guest_instance}")
    print("VERIFY_PAUSED=PASS")
    print(f"GUEST_INSTANCE_ID={guest_instance}")


def cmd_request_resume(args: argparse.Namespace) -> None:
    share_root = Path(args.share_root).resolve()
    enforce_mutation_safety(args, require_share=True)
    state_dir = Path(args.state_dir).resolve()
    sess = load_session(state_dir)
    if not sess.get("guest_instance_id"):
        raise SystemExit("guest_instance_unknown_verify_paused_first")
    maint = share_root / "incoming" / ".os4tb_maintenance"
    maint.mkdir(parents=True, exist_ok=True)
    body = (
        f"protocol_version={PROTOCOL_VERSION}\n"
        f"op=RESUME\n"
        f"maintenance_request_id={sess['maintenance_request_id']}\n"
        f"maintenance_nonce={sess['maintenance_nonce']}\n"
        f"guest_instance_id={sess['guest_instance_id']}\n"
        f"requested_epoch={now()}\n"
    )
    atomic_write(maint / "resume.request", body)
    append_audit(state_dir, "request_resume", f"guest_instance={sess['guest_instance_id']}")
    print("REQUEST_RESUME=PUBLISHED")


def cmd_verify_running(args: argparse.Namespace) -> None:
    enforce_mutation_safety(args, require_share=False)
    share_root = Path(args.share_root).resolve()
    state_dir = Path(args.state_dir).resolve()
    _ = load_session(state_dir)
    maint = share_root / "incoming" / ".os4tb_maintenance"
    ack = maint / "pause.ack"
    if ack.exists():
        raise SystemExit("pause_ack_still_present")
    append_audit(state_dir, "verify_running", "pause_ack_absent")
    print("VERIFY_RUNNING=PASS")


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="op", required=True)
    for name in ("prepare", "request-pause", "verify-paused", "request-resume", "verify-running"):
        sp = sub.add_parser(name)
        sp.add_argument("--share-root", required=True)
        sp.add_argument("--state-dir", required=True)
    args = p.parse_args()
    try:
        if args.op == "prepare":
            cmd_prepare(args)
        elif args.op == "request-pause":
            cmd_request_pause(args)
        elif args.op == "verify-paused":
            cmd_verify_paused(args)
        elif args.op == "request-resume":
            cmd_request_resume(args)
        elif args.op == "verify-running":
            cmd_verify_running(args)
        else:
            return 2
    except Exception as e:
        print(f"CONTROLLER_FAIL={e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
