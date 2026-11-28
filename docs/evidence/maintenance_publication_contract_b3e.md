# Maintenance publication contract (B3E-R1)

## Guest publication

- `pause.ack` publication writes a complete temporary file, flushes, and closes before any publish step.
- Destination replacement compatibility is handled only for `EEXIST` by:
  1. `unlink(pause.ack)`
  2. `rename(tmp, pause.ack)`
- This fallback is **not atomic replacement**. It is a bounded remove-then-publish sequence with an observation gap.
- Any failure in write/flush/close/remove/rename keeps maintenance fail-closed (`MAINT_RECOVERING`) and blocks request claiming.

## Guest recovery and orphan-control behavior

- A missing maintenance directory remains ordinary running startup.
- Empty maintenance directory is ordinary running startup.
- `pause.request` present keeps maintenance blocked until valid publication/release progression.
- Orphan `pause.ack` (without `pause.request`) is treated as ambiguous persistent maintenance state and remains blocked.
- Orphan `resume.request` (without `pause.request`) is treated as ambiguous persistent maintenance state and remains blocked.
- Interrupted cleanup states (for example, `resume.request` retained) remain blocked after process restart until an explicit supported recovery sequence is executed.

## Host running-state certification

`verify-running` now requires all of the following:

- a previously bound paused session (`guest_instance_id` and pause ack sequence recorded);
- an explicit `request-resume` marker in host state;
- absence of `pause.request`;
- absence of `resume.request`;
- absence of `pause.ack`.

`pause.ack` absence by itself is insufficient for pass.
Ambiguous control states (inaccessible entries, symlink/object mismatch) are treated as not-cleared and are rejected.

## Cleanup safety

Legitimate release cleanup now checks unlink outcomes for `pause.ack`, `pause.request`, and `resume.request`.
Unexpected unlink failures are treated as recovery-state failures and do not silently unblock claims.
