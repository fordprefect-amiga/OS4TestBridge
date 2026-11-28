#!/usr/bin/env python3
import argparse
import json
import os
import re
import secrets
import stat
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
    raise RuntimeError("unsafe_atomic_write_direct_call")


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


def lstat_path(path: Path):
    try:
        return os.lstat(path), None
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "inaccessible"


def ensure_missing_regular(path: Path, label: str) -> None:
    st, state = lstat_path(path)
    if state == "missing":
        return
    if state == "inaccessible":
        raise SystemExit(f"{label}_inaccessible")
    if stat.S_ISLNK(st.st_mode):
        raise SystemExit(f"{label}_symlink_present")
    raise SystemExit(f"{label}_still_present")


def append_audit(state_dir: Path, event: str, detail: str) -> None:
    audit = state_dir / "audit.log"
    safe_append_line(audit, f"epoch={now()} event={event} detail={detail}\n")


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
        try:
            target.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def roots_overlap(left: list[Path], right: list[Path]) -> bool:
    for a in left:
        for b in right:
            if a == b:
                return True
            try:
                a.relative_to(b)
                return True
            except ValueError:
                pass
            try:
                b.relative_to(a)
                return True
            except ValueError:
                pass
    return False


def existing_path_components(path: Path) -> list[Path]:
    parts = []
    cur = path
    while True:
        parts.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    parts.reverse()
    return [p for p in parts if str(p) != ""]


def reject_symlink_components(path: Path, code: str) -> None:
    for p in existing_path_components(path):
        if not p.exists() and not p.is_symlink():
            continue
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode):
            raise SystemExit(code)


def ensure_directory_within(path: Path, allowed_roots: list[Path], protected_roots: list[Path], code_prefix: str) -> Path:
    target = path.resolve(strict=False)
    if path_is_within(target, protected_roots):
        raise SystemExit(f"{code_prefix}_protected_destination")
    if not path_is_within(target, allowed_roots):
        raise SystemExit(f"{code_prefix}_not_authorized")
    reject_symlink_components(target, f"{code_prefix}_symlink_component")
    chain = existing_path_components(target)
    for p in chain:
        if p.exists():
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                raise SystemExit(f"{code_prefix}_symlink_component")
            if not stat.S_ISDIR(st.st_mode):
                raise SystemExit(f"{code_prefix}_non_directory_component")
            continue
        p.mkdir()
    return target


def validate_destination_file(path: Path, allowed_roots: list[Path], protected_roots: list[Path], code_prefix: str) -> Path:
    target = path.resolve(strict=False)
    parent = ensure_directory_within(target.parent, allowed_roots, protected_roots, f"{code_prefix}_parent")
    if path_is_within(target, protected_roots):
        raise SystemExit(f"{code_prefix}_protected_destination")
    if not path_is_within(target, allowed_roots):
        raise SystemExit(f"{code_prefix}_not_authorized")
    reject_symlink_components(parent, f"{code_prefix}_parent_symlink_component")
    if path.exists() or path.is_symlink():
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            raise SystemExit(f"{code_prefix}_symlink_destination")
        if stat.S_ISDIR(st.st_mode):
            raise SystemExit(f"{code_prefix}_destination_is_directory")
        if st.st_nlink > 1:
            raise SystemExit(f"{code_prefix}_hardlink_destination")
    return target


def safe_atomic_write(path: Path, text: str, allowed_roots: list[Path], protected_roots: list[Path], code_prefix: str) -> None:
    target = validate_destination_file(path, allowed_roots, protected_roots, code_prefix)
    parent = target.parent
    tmp = parent / f".{target.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    validate_destination_file(tmp, allowed_roots, protected_roots, f"{code_prefix}_tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, target)
    finally:
        try:
            if tmp.exists() or tmp.is_symlink():
                tmp.unlink()
        except FileNotFoundError:
            pass


def safe_append_line(path: Path, line: str) -> None:
    policy = load_safety_policy(require_share=False)
    target = validate_destination_file(path, policy["allowed_state"], policy["protected_state"], "audit_log")
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(target, flags, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(line)


def load_safety_policy(*, require_share: bool) -> dict:
    protected_share_raw = os.environ.get("OS4TB_PROTECTED_SHARE_ROOTS", "").strip()
    allowed_share_raw = os.environ.get("OS4TB_ALLOWED_MUTABLE_SHARE_ROOTS", "").strip()
    protected_state_raw = os.environ.get("OS4TB_PROTECTED_STATE_ROOTS", "").strip()
    allowed_state_raw = os.environ.get("OS4TB_ALLOWED_MUTABLE_STATE_ROOTS", "").strip()

    if not protected_state_raw or not allowed_state_raw:
        raise SystemExit("missing_state_safety_configuration")
    protected_state = parse_roots_csv(protected_state_raw, "protected_state")
    allowed_state = parse_roots_csv(allowed_state_raw, "allowed_state")
    policy = {
        "protected_state": protected_state,
        "allowed_state": allowed_state,
        "protected_share": [],
        "allowed_share": [],
    }
    if require_share:
        if not protected_share_raw or not allowed_share_raw:
            raise SystemExit("missing_share_safety_configuration")
        protected_share = parse_roots_csv(protected_share_raw, "protected_share")
        allowed_share = parse_roots_csv(allowed_share_raw, "allowed_share")
        policy["protected_share"] = protected_share
        policy["allowed_share"] = allowed_share
    return policy


def enforce_mutation_safety(args: argparse.Namespace, *, require_share: bool) -> None:
    policy = load_safety_policy(require_share=require_share)
    state_dir = Path(args.state_dir).resolve(strict=False)
    if path_is_within(state_dir, policy["protected_state"]):
        raise SystemExit("refusing_protected_state_mutation")
    if not path_is_within(state_dir, policy["allowed_state"]):
        raise SystemExit("state_root_not_authorized")
    if roots_overlap(policy["allowed_state"], policy["protected_state"]):
        raise SystemExit("unsafe_state_root_overlap")
    reject_symlink_components(state_dir, "state_path_symlink_component")
    if require_share:
        share_root = Path(args.share_root).resolve(strict=False)
        if path_is_within(share_root, policy["protected_share"]):
            raise SystemExit("refusing_protected_share_mutation")
        if not path_is_within(share_root, policy["allowed_share"]):
            raise SystemExit("share_root_not_authorized")
        if roots_overlap(policy["allowed_share"], policy["protected_share"]):
            raise SystemExit("unsafe_share_root_overlap")
        reject_symlink_components(share_root, "share_path_symlink_component")


def load_session(state_dir: Path) -> dict:
    p = state_dir / "session.json"
    if not p.exists():
        raise SystemExit("missing_session_prepare")
    data = json.loads(p.read_text(encoding="utf-8"))
    if "resume_requested" not in data:
        data["resume_requested"] = False
    if "resume_requested_epoch" not in data:
        data["resume_requested_epoch"] = None
    if "running_verified_epoch" not in data:
        data["running_verified_epoch"] = None
    if "resume_requested_for_request_id" not in data:
        data["resume_requested_for_request_id"] = None
    if "resume_requested_for_nonce" not in data:
        data["resume_requested_for_nonce"] = None
    if "resume_requested_for_guest_instance_id" not in data:
        data["resume_requested_for_guest_instance_id"] = None
    return data


def save_session(state_dir: Path, data: dict) -> None:
    policy = load_safety_policy(require_share=False)
    safe_atomic_write(
        state_dir / "session.json",
        json.dumps(data, indent=2, sort_keys=True) + "\n",
        policy["allowed_state"],
        policy["protected_state"],
        "session_state",
    )


def cmd_prepare(args: argparse.Namespace) -> None:
    enforce_mutation_safety(args, require_share=False)
    state_dir = Path(args.state_dir).resolve()
    policy = load_safety_policy(require_share=False)
    ensure_directory_within(state_dir, policy["allowed_state"], policy["protected_state"], "state_dir")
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
        "resume_requested": False,
        "resume_requested_epoch": None,
        "running_verified_epoch": None,
        "resume_requested_for_request_id": None,
        "resume_requested_for_nonce": None,
        "resume_requested_for_guest_instance_id": None,
    }
    save_session(state_dir, sess)
    append_audit(state_dir, "prepare", f"request_id={request_id}")
    print(f"MAINTENANCE_REQUEST_ID={request_id}")
    print(f"MAINTENANCE_NONCE={nonce}")


def cmd_request_pause(args: argparse.Namespace) -> None:
    share_root = Path(args.share_root).resolve()
    enforce_mutation_safety(args, require_share=True)
    policy = load_safety_policy(require_share=True)
    state_dir = Path(args.state_dir).resolve()
    sess = load_session(state_dir)
    maint = share_root / "incoming" / ".os4tb_maintenance"
    ensure_directory_within(maint, policy["allowed_share"], policy["protected_share"], "share_maintenance_dir")
    body = (
        f"protocol_version={PROTOCOL_VERSION}\n"
        f"op=PAUSE\n"
        f"maintenance_request_id={sess['maintenance_request_id']}\n"
        f"maintenance_nonce={sess['maintenance_nonce']}\n"
        f"requested_epoch={now()}\n"
    )
    safe_atomic_write(maint / "pause.request", body, policy["allowed_share"], policy["protected_share"], "pause_request")
    sess["resume_requested"] = False
    sess["resume_requested_epoch"] = None
    sess["running_verified_epoch"] = None
    sess["resume_requested_for_request_id"] = None
    sess["resume_requested_for_nonce"] = None
    sess["resume_requested_for_guest_instance_id"] = None
    save_session(state_dir, sess)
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
    sess["resume_requested"] = False
    sess["resume_requested_epoch"] = None
    sess["running_verified_epoch"] = None
    sess["resume_requested_for_request_id"] = None
    sess["resume_requested_for_nonce"] = None
    sess["resume_requested_for_guest_instance_id"] = None
    save_session(state_dir, sess)
    append_audit(state_dir, "verify_paused", f"guest_instance={guest_instance}")
    print("VERIFY_PAUSED=PASS")
    print(f"GUEST_INSTANCE_ID={guest_instance}")


def cmd_request_resume(args: argparse.Namespace) -> None:
    share_root = Path(args.share_root).resolve()
    enforce_mutation_safety(args, require_share=True)
    policy = load_safety_policy(require_share=True)
    state_dir = Path(args.state_dir).resolve()
    sess = load_session(state_dir)
    if not sess.get("guest_instance_id"):
        raise SystemExit("guest_instance_unknown_verify_paused_first")
    maint = share_root / "incoming" / ".os4tb_maintenance"
    ensure_directory_within(maint, policy["allowed_share"], policy["protected_share"], "share_maintenance_dir")
    requested_epoch = now()
    body = (
        f"protocol_version={PROTOCOL_VERSION}\n"
        f"op=RESUME\n"
        f"maintenance_request_id={sess['maintenance_request_id']}\n"
        f"maintenance_nonce={sess['maintenance_nonce']}\n"
        f"guest_instance_id={sess['guest_instance_id']}\n"
        f"requested_epoch={requested_epoch}\n"
    )
    safe_atomic_write(maint / "resume.request", body, policy["allowed_share"], policy["protected_share"], "resume_request")
    sess["resume_requested"] = True
    sess["resume_requested_epoch"] = requested_epoch
    sess["running_verified_epoch"] = None
    sess["resume_requested_for_request_id"] = sess["maintenance_request_id"]
    sess["resume_requested_for_nonce"] = sess["maintenance_nonce"]
    sess["resume_requested_for_guest_instance_id"] = sess["guest_instance_id"]
    save_session(state_dir, sess)
    append_audit(state_dir, "request_resume", f"guest_instance={sess['guest_instance_id']}")
    print("REQUEST_RESUME=PUBLISHED")


def cmd_verify_running(args: argparse.Namespace) -> None:
    enforce_mutation_safety(args, require_share=False)
    share_root = Path(args.share_root).resolve()
    state_dir = Path(args.state_dir).resolve()
    sess = load_session(state_dir)
    maint = share_root / "incoming" / ".os4tb_maintenance"
    ack = maint / "pause.ack"
    pause_req = maint / "pause.request"
    resume_req = maint / "resume.request"
    st, state = lstat_path(maint)
    if state != None:
        raise SystemExit("maintenance_controls_inaccessible")
    if stat.S_ISLNK(st.st_mode):
        raise SystemExit("maintenance_controls_symlink")
    if not stat.S_ISDIR(st.st_mode):
        raise SystemExit("maintenance_controls_not_directory")
    if not sess.get("guest_instance_id") or sess.get("pause_ack_sequence") is None:
        raise SystemExit("running_verification_without_bound_pause_session")
    if not sess.get("resume_requested"):
        raise SystemExit("resume_not_requested")
    if (
        sess.get("resume_requested_for_request_id") != sess.get("maintenance_request_id")
        or sess.get("resume_requested_for_nonce") != sess.get("maintenance_nonce")
        or sess.get("resume_requested_for_guest_instance_id") != sess.get("guest_instance_id")
    ):
        raise SystemExit("resume_request_not_bound_to_current_session")
    ensure_missing_regular(pause_req, "pause_request")
    ensure_missing_regular(resume_req, "resume_request")
    ensure_missing_regular(ack, "pause_ack")
    sess["running_verified_epoch"] = now()
    save_session(state_dir, sess)
    append_audit(state_dir, "verify_running", "maintenance_controls_cleared")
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
