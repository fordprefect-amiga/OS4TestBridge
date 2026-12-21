# Project Build Only CLI

## Command

```bash
os4tb [--config <path>] project-build-only --workspace <absolute-path> [--dry-run|--submit] [--toolchain-cache <absolute-path>]
```

- Default mode is `--dry-run`.
- `--submit` is explicit authorization for one request submission.
- `--workspace` is required and must be absolute.

## Configuration loading

This command does **not** read VS Code user settings APIs.

It loads only workspace-local settings from:

- `<workspace>/.vscode/settings.json`

Used keys:

- `os4TestBridge.configPath` (required unless `--config` override is provided)
- `os4TestBridge.gccProjectBuildRunPayloadName` (default: `os4tb_gcc_project_build_run_adapter`)
- `os4TestBridge.gccBuildRunTimeoutSeconds` (default: `180`)
- `os4TestBridge.generatedRequestDirectory` (required for `--submit`)
- `os4TestBridge.executablePath` (default: `os4tb`)

Top-level `os4tb --config` is passed as explicit `config` override for this command.

## Toolchain cache loading

Toolchain discovery cache is loaded from:

1. `--toolchain-cache <path>` when provided
2. `~/.config/Code/User/globalStorage/cathousestudio.os4-test-bridge/toolchain-discovery-cache.json`
3. `~/.config/Code/User/globalStorage/os4tb-localdev.os4-test-bridge/toolchain-discovery-cache.json`

Missing or invalid cache fails closed.

## Build-only enforcement

- Execution policy is always `build_only`.
- Guest manifest contract must include `RUN_PROGRAM=no`.
- Serialized source/include/define/library order must match parsed project manifest order exactly.

## Dry-run behavior

Dry-run performs full host-side orchestration steps except submission:

- parse/validate `.os4tb-project`
- resolve toolchain profile from discovery cache
- stage sources/headers/includes
- serialize guest project manifest
- verify ordering and hash parity

Dry-run writes staging data only to an isolated temporary directory and prints:

- `OS4TB_PROJECT_SUBMISSION=SKIPPED_DRY_RUN`

No `os4tb run` invocation occurs in dry-run mode.

## Submission authorization and request limits

- Submission requires `--submit`.
- One invocation creates at most one request and performs one `os4tb run` call.
- No automatic retry loop is implemented.

## Exit codes

- `0` success
- `4` submit path executed but run contract failed
- `6` argument/config/manifest/toolchain/staging/contract validation failure

## Output schema

Machine-readable `KEY=value` output includes:

- `OS4TB_PROJECT_BUILD_ONLY_MODE`
- `OS4TB_PROJECT_BUILD_ONLY_WORKSPACE`
- `OS4TB_PROJECT_PREFLIGHT_PAYLOAD`
- `OS4TB_PROJECT_PREFLIGHT_TIMEOUT_SECONDS`
- `OS4TB_PROJECT_PREFLIGHT_REQUEST_DIR`
- `OS4TB_PROJECT_PREFLIGHT_EXECUTION_MODE`
- `OS4TB_PROJECT_PREFLIGHT_RUN_PROGRAM`
- `OS4TB_PROJECT_STAGED_SOURCE_FILES`
- `OS4TB_PROJECT_STAGED_HEADER_FILES`
- `OS4TB_PROJECT_SOURCE_HASH_MISMATCHES`
- `OS4TB_PROJECT_HEADER_HASH_MISMATCHES`
- `OS4TB_PROJECT_GUEST_MANIFEST_*`
- `OS4TB_PROJECT_SUBMISSION*`
- `OS4TB_PROJECT_BUILD_ONLY_FINAL`

On failure:

- `OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL`
- `OS4TB_PROJECT_BUILD_ONLY_REASON=<reason>`

## Result/evidence handling

- Dry-run preserves staged manifest path in output (`OS4TB_PROJECT_GUEST_MANIFEST`) for archival.
- Submit mode reports run contract fields and final submission result tokens.
- Existing request/result/artifact handling remains delegated to stable `os4tb run` semantics.

## Current limitations

- Requires a valid toolchain discovery cache created by prior inspect workflow.
- Requires a workspace-root `.os4tb-project`.
- Submit mode still depends on target guest availability and bridge transport readiness.
