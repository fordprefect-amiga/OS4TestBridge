# Evidence Contract (proposed)

Versioned evidence contract tools and schemas for deterministic inventory, protected-hash verification,
strict test-result accounting, and manifest-based evidence sealing.

Initial rollout recommendation: opt-in tooling in CI/local workflows, preserving legacy outputs while
adding canonical outputs for validation parity.

## Strict accounting adapter safety contract

`tools/evidence/strict_test_result_adapter_source.py` is intended for fail-closed accounting gates.

- Use `--suite-inventory-json` to provide suite-scoped expected case IDs.
- Use `--required-suite-ids-tsv` to force required-suite presence checks.
- Default `--identity-policy required` enforces expected case identity matching.
- `accounting_status=OK` means structurally valid accounting only; unsupported-case policy and gate policy
  still determine acceptance for a workflow.

## Maintenance controller safety contract

`tools/os4tb_guest_maintenance_controller.py` now uses explicit, portable safety roots.

Required environment for mutating operations:

- `OS4TB_PROTECTED_SHARE_ROOTS` (comma-separated absolute roots)
- `OS4TB_ALLOWED_MUTABLE_SHARE_ROOTS` (comma-separated absolute roots)
- `OS4TB_PROTECTED_STATE_ROOTS` (comma-separated absolute roots)
- `OS4TB_ALLOWED_MUTABLE_STATE_ROOTS` (comma-separated absolute roots)

Behavior:

- Missing or invalid safety configuration fails closed.
- Share/state targets under protected roots are rejected.
- Overlapping allowed/protected share roots are rejected for mutating share operations.
- Existing symbolic-link path components in share/state mutation paths are rejected.
- Symbolic-link control-file destinations are rejected (including dangling links).
- Symbolic-link state file destinations (`session.json`, `audit.log`) are rejected.
- Existing hard-link control-file destinations are rejected.
- Temporary publish files are created inside validated authorized directories before atomic replace.
- Prefix-only path similarities do not grant access.
