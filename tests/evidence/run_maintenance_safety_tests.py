#!/usr/bin/env python3
import json
import os
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CONTROLLER = ROOT / "tools" / "os4tb_guest_maintenance_controller.py"


def run(cmd, env=None):
    return subprocess.run(cmd, text=True, capture_output=True, env=env)


def setup_share(base: Path):
    (base / "incoming/.os4tb_maintenance").mkdir(parents=True, exist_ok=True)
    (base / "processed").mkdir(parents=True, exist_ok=True)
    (base / "results").mkdir(parents=True, exist_ok=True)
    (base / "logs").mkdir(parents=True, exist_ok=True)


def safety_env(*, protected_share, allowed_share, protected_state, allowed_state, home=None):
    env = os.environ.copy()
    if protected_share is not None:
        env["OS4TB_PROTECTED_SHARE_ROOTS"] = protected_share
    if allowed_share is not None:
        env["OS4TB_ALLOWED_MUTABLE_SHARE_ROOTS"] = allowed_share
    if protected_state is not None:
        env["OS4TB_PROTECTED_STATE_ROOTS"] = protected_state
    if allowed_state is not None:
        env["OS4TB_ALLOWED_MUTABLE_STATE_ROOTS"] = allowed_state
    if home is not None:
        env["HOME"] = str(home)
    return env


def c(op: str, share: Path, state: Path, env):
    return run(["python3", str(CONTROLLER), op, "--share-root", str(share), "--state-dir", str(state)], env=env)


def main() -> int:
    out = ROOT / "tests" / "evidence" / "maintenance_safety_regression_cases.tsv"
    rows = [("test_id", "result", "detail")]

    def emit(tid, ok, detail):
        rows.append((tid, "PASS" if ok else "FAIL", detail))

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)

        # MS01
        share = t / "ms01_share"
        state = t / "ms01_state"
        setup_share(share)
        state.mkdir()
        env = safety_env(
            protected_share=str((t / "prod_share").resolve()),
            allowed_share=str(share.resolve()),
            protected_state=str((t / "prod_state").resolve()),
            allowed_state=str(state.resolve()),
        )
        r1 = c("prepare", share, state, env)
        r2 = c("request-pause", share, state, env)
        emit("MS01", r1.returncode == 0 and r2.returncode == 0 and (share / "incoming/.os4tb_maintenance/pause.request").exists(), "isolated target allowed")

        # MS02
        share = t / "ms02_share"
        state = t / "ms02_state"
        setup_share(share)
        state.mkdir()
        r = c("prepare", share, state, os.environ.copy())
        emit("MS02", r.returncode != 0 and "missing_state_safety_configuration" in (r.stderr + r.stdout), (r.stderr + r.stdout).strip())

        # MS03
        env = safety_env(protected_share="/tmp/prod", allowed_share=str(share.resolve()), protected_state="relative/path", allowed_state=str(state.resolve()))
        r = c("prepare", share, state, env)
        emit("MS03", r.returncode != 0 and "invalid_protected_state_root_not_absolute" in (r.stderr + r.stdout), (r.stderr + r.stdout).strip())

        # MS04
        prod = t / "ms04_prod"
        share = prod
        state = t / "ms04_state"
        setup_share(share)
        state.mkdir()
        env = safety_env(
            protected_share=str(prod.resolve()),
            allowed_share=str(prod.resolve()),
            protected_state=str((t / "ms04_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        r = c("request-pause", share, state, env)
        emit("MS04", r.returncode != 0 and "refusing_protected_share_mutation" in (r.stderr + r.stdout), (r.stderr + r.stdout).strip())

        # MS05
        prod_root = t / "ms05_prod"
        share = prod_root / "nested"
        state = t / "ms05_state"
        setup_share(share)
        state.mkdir()
        env = safety_env(
            protected_share=str(prod_root.resolve()),
            allowed_share=str(share.resolve()),
            protected_state=str((t / "ms05_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        r = c("request-pause", share, state, env)
        emit("MS05", r.returncode != 0 and "refusing_protected_share_mutation" in (r.stderr + r.stdout), (r.stderr + r.stdout).strip())

        # MS06
        prod_root = t / "ms06_prod"
        share = prod_root / "a" / ".."
        setup_share(prod_root)
        state = t / "ms06_state"
        state.mkdir()
        env = safety_env(
            protected_share=str(prod_root.resolve()),
            allowed_share=str((prod_root / "a" / "..").resolve()),
            protected_state=str((t / "ms06_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        r = c("request-pause", share, state, env)
        emit("MS06", r.returncode != 0 and "refusing_protected_share_mutation" in (r.stderr + r.stdout), (r.stderr + r.stdout).strip())

        # MS07
        prod_root = t / "ms07_prod"
        prod_root.mkdir()
        alias = t / "ms07_alias"
        if alias.exists():
            alias.unlink()
        alias.symlink_to(prod_root, target_is_directory=True)
        setup_share(alias)
        state = t / "ms07_state"
        state.mkdir()
        env = safety_env(
            protected_share=str(prod_root.resolve()),
            allowed_share=str(alias.resolve()),
            protected_state=str((t / "ms07_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        r = c("request-pause", alias, state, env)
        emit("MS07", r.returncode != 0 and "refusing_protected_share_mutation" in (r.stderr + r.stdout), (r.stderr + r.stdout).strip())

        # MS08
        prod_root = t / "ms08_prod"
        child = prod_root / "child"
        child.mkdir(parents=True)
        alias = t / "ms08_alias"
        if alias.exists():
            alias.unlink()
        alias.symlink_to(child, target_is_directory=True)
        setup_share(alias)
        state = t / "ms08_state"
        state.mkdir()
        env = safety_env(
            protected_share=str(prod_root.resolve()),
            allowed_share=str(alias.resolve()),
            protected_state=str((t / "ms08_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        r = c("request-pause", alias, state, env)
        emit("MS08", r.returncode != 0 and "refusing_protected_share_mutation" in (r.stderr + r.stdout), (r.stderr + r.stdout).strip())

        # MS09
        protected = t / "ms09_prod"
        sibling = t / "ms09_prod_like"
        setup_share(sibling)
        state = t / "ms09_state"
        state.mkdir()
        env = safety_env(
            protected_share=str(protected.resolve()),
            allowed_share=str(sibling.resolve()),
            protected_state=str((t / "ms09_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        r1 = c("prepare", sibling, state, env)
        r2 = c("request-pause", sibling, state, env)
        emit("MS09", r1.returncode == 0 and r2.returncode == 0, "sibling path not confused with protected root")

        # MS10
        share = t / "ms10_share"
        setup_share(share)
        state = t / "ms10_state"
        state.mkdir()
        env = safety_env(
            protected_share=str((t / "ms10_prod").resolve()),
            allowed_share=str((t / "other_share").resolve()),
            protected_state=str((t / "ms10_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        r = c("request-pause", share, state, env)
        emit("MS10", r.returncode != 0 and "share_root_not_authorized" in (r.stderr + r.stdout), (r.stderr + r.stdout).strip())

        # MS11
        share = t / "ms11_share"
        setup_share(share)
        protected_state = t / "ms11_state_protected"
        state = protected_state / "nested"
        state.mkdir(parents=True)
        env = safety_env(
            protected_share=str((t / "ms11_prod").resolve()),
            allowed_share=str(share.resolve()),
            protected_state=str(protected_state.resolve()),
            allowed_state=str(state.resolve()),
        )
        r = c("prepare", share, state, env)
        emit("MS11", r.returncode != 0 and "refusing_protected_state_mutation" in (r.stderr + r.stdout), (r.stderr + r.stdout).strip())

        # MS12
        share = t / "ms12_share"
        setup_share(share)
        state = t / "ms12_state"
        state.mkdir()
        env = safety_env(
            protected_share=str((t / "ms12_prod").resolve()),
            allowed_share=None,
            protected_state=str((t / "ms12_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        r1 = c("prepare", share, state, env)
        r2 = c("verify-running", share, state, env)
        emit("MS12", r1.returncode == 0 and r2.returncode == 0, "read-only verification available with state safety only")

        # MS13
        share = t / "ms13_share"
        setup_share(share)
        state = t / "ms13_state"
        state.mkdir()
        env = safety_env(
            protected_share=str((t / "ms13_prod").resolve()),
            allowed_share=str(share.resolve()),
            protected_state=str((t / "ms13_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        ok = c("prepare", share, state, env).returncode == 0 and c("request-pause", share, state, env).returncode == 0
        sess = json.loads((state / "session.json").read_text(encoding="utf-8"))
        (share / "incoming/.os4tb_maintenance/pause.ack").write_text(
            f"protocol_version=1\nmaintenance_request_id={sess['maintenance_request_id']}\nmaintenance_nonce={sess['maintenance_nonce']}\n"
            "guest_instance_id=inst-safe\nguest_state=PAUSED\nack_epoch=1\nack_sequence=1\n",
            encoding="utf-8",
        )
        ok = ok and c("verify-paused", share, state, env).returncode == 0 and c("request-resume", share, state, env).returncode == 0
        emit("MS13", ok, "authorized lifecycle succeeds")

        # MS14
        share = t / "ms14_share"
        setup_share(share)
        state = t / "ms14_state"
        state.mkdir()
        env = safety_env(
            protected_share=None,
            allowed_share=None,
            protected_state=str((t / "ms14_pstate").resolve()),
            allowed_state=str(state.resolve()),
        )
        r = c("request-pause", share, state, env)
        created = (share / "incoming/.os4tb_maintenance/pause.request").exists()
        emit("MS14", r.returncode != 0 and not created, f"created={created} err={(r.stderr + r.stdout).strip()}")

        # MS15
        share = t / "ms15_share"
        setup_share(share)
        state = t / "ms15_state"
        state.mkdir()
        home = t / "ms15_home"
        home.mkdir()
        env = safety_env(
            protected_share=str((t / "ms15_prod").resolve()),
            allowed_share=str(share.resolve()),
            protected_state=str((t / "ms15_pstate").resolve()),
            allowed_state=str(state.resolve()),
            home=home,
        )
        ok = c("prepare", share, state, env).returncode == 0 and c("request-pause", share, state, env).returncode == 0
        emit("MS15", ok, "relocated HOME does not affect safety behavior")

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write("\t".join(r) + "\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
