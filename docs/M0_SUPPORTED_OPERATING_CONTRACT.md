# M0 Supported Operating Contract

## Scope and demonstrated capability

This contract documents the M0 operating behavior demonstrated in the accepted isolated SAM460ex laboratory evidence for OS4TestBridge B5 and 7AQ-R1 integration housekeeping.

- Host maintenance publication, verification, and strict fail-closed checks are demonstrated.
- Maintenance pause / resume lifecycle is demonstrated.
- Trusted recovery with retained controls and explicit authorization is demonstrated.
- Restart recovery scenarios validated in M0 are covered by retained evidence.
- Evidence preservation and sealing workflows are demonstrated.

## Startup procedure (supported)

1. Verify operator safety configuration and authorized mutable roots.
2. Confirm maintenance control path is present, accessible, and a real directory before operation.
3. Prepare maintenance session (`prepare`) and publish pause request (`request-pause`) when maintenance is required.
4. Verify paused binding via `verify-paused` before authorizing resume.

## Shutdown / maintenance completion (supported)

1. Publish legitimate session-bound resume (`request-resume`).
2. Verify running (`verify-running`) only after controls are cleared by protocol.
3. Preserve and seal host and native evidence artifacts.

## Maintenance lifecycle contract

- `verify-paused` requires a valid bound ACK with matching request id/nonce.
- `verify-running` is fail-closed and requires:
  - a bound paused session,
  - a legitimate session-bound resume request,
  - missing `pause.request`, `resume.request`, and `pause.ack`.
- Unbound or stale verification attempts are rejected with explicit reason lines.

## Trusted recovery and rollback contract

- Stale-session resume authorization is rejected.
- Legitimate fresh session binding and resume are required for release.
- Queue preservation and blocked polling are required before authorization in recovery paths.
- Cleanup-interruption paths require explicit recovery and then exactly-once execution evidence for queued work.

## Evidence preservation contract

- Preserve source evidence artifacts unchanged.
- Record command stdout, stderr, and exits for mandatory suites.
- Use canonical inventory and strict seal verification for evidence packages.

## Operational boundaries (M0)

- Single-agent operation is an operator precondition.
- Concurrent-agent safety is not established.
- B5 maintenance-directory-loss protection is in-process.
- Do not restart with missing or inaccessible maintenance controls.
- Tested restart recovery uses an empty execution queue and retained controls.
- Abrupt active-runner crash recovery is outside M0 acceptance.
- Native filesystem replacement is not guaranteed atomic.
- Native observations are sampled external behavioral evidence.
- Host session persistence is not proof of power-loss durability.
- Exactly-once fixture execution is not a universal crash-proof exactly-once guarantee.
- Native acceptance was conducted in the isolated SAM460ex laboratory.

## Final release notes (7AQ-R1 housekeeping)

- Restored accepted B5 integration components in isolated integration worktree.
- Reinstated strict negative verification checks (R12–R15 and both R29 negative paths) with exact reason-line matching.
- Corrected R20/R21 sequencing to preserve controls/requests through explicit trusted recovery and prove post-authorization execution.
- Preserved production repository content and retained native evidence lineage.

## JEd M37 handoff

- Integration housekeeping is complete in isolated worktree and final evidence package.
- No new native executions were performed during housekeeping.
- Operator approval is based on retained native evidence plus final host regression and sealing evidence from 7AQ-R1.
