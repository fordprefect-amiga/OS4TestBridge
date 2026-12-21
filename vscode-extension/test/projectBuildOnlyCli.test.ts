import test from "node:test";
import assert from "node:assert/strict";
import * as fs from "node:fs/promises";
import * as fsSync from "node:fs";
import * as path from "node:path";
import * as os from "node:os";
import { executeProjectBuildOnlyCli } from "../src/projectBuildOnlyCli";

interface WorkspaceFixture {
  root: string;
  toolchainCachePath: string;
  configPath: string;
  requestDir: string;
}

function parseFields(lines: string[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of lines) {
    const idx = line.indexOf("=");
    if (idx <= 0) {
      continue;
    }
    const key = line.slice(0, idx);
    const value = line.slice(idx + 1);
    out[key] = value;
  }
  return out;
}

async function makeWorkspaceFixture(): Promise<WorkspaceFixture> {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "os4tb-project-build-only-test-"));
  const projectRoot = root;
  await fs.mkdir(path.join(projectRoot, "src"), { recursive: true });
  await fs.mkdir(path.join(projectRoot, "include", "nested"), { recursive: true });
  await fs.mkdir(path.join(projectRoot, "src", "platform_os4"), { recursive: true });
  await fs.mkdir(path.join(projectRoot, "src", "ui_mui"), { recursive: true });
  await fs.mkdir(path.join(projectRoot, ".vscode"), { recursive: true });

  await fs.writeFile(path.join(projectRoot, "src", "main.c"), '#include "project.h"\nint main(void){return helper();}\n', "utf8");
  await fs.writeFile(path.join(projectRoot, "src", "helper.c"), '#include "nested/inner.h"\nint helper(void){return 0;}\n', "utf8");
  await fs.writeFile(path.join(projectRoot, "include", "project.h"), "int helper(void);\n", "utf8");
  await fs.writeFile(path.join(projectRoot, "include", "nested", "inner.h"), "/* nested header */\n", "utf8");

  const configRoot = path.join(root, "bridge-share");
  const incoming = path.join(configRoot, "incoming");
  const results = path.join(configRoot, "results");
  const logs = path.join(configRoot, "logs");
  const processed = path.join(configRoot, "processed");
  await fs.mkdir(incoming, { recursive: true });
  await fs.mkdir(results, { recursive: true });
  await fs.mkdir(logs, { recursive: true });
  await fs.mkdir(processed, { recursive: true });

  const configPath = path.join(root, "os4tb.conf");
  await fs.writeFile(
    configPath,
    [
      "target_name=test",
      `share_root=${configRoot}`,
      `incoming_dir=${incoming}`,
      `results_dir=${results}`,
      `logs_dir=${logs}`,
      `processed_dir=${processed}`,
      "default_timeout_seconds=45",
      ""
    ].join("\n"),
    "utf8"
  );

  const requestDir = path.join(root, ".os4tb-requests");
  await fs.mkdir(requestDir, { recursive: true });

  await fs.writeFile(
    path.join(projectRoot, ".vscode", "settings.json"),
    JSON.stringify(
      {
        "os4TestBridge.configPath": configPath,
        "os4TestBridge.gccProjectBuildRunPayloadName": "os4tb_gcc_project_build_run_adapter_buildonly_rc3",
        "os4TestBridge.gccBuildRunTimeoutSeconds": 4200,
        "os4TestBridge.generatedRequestDirectory": requestDir,
        "os4TestBridge.executablePath": "os4tb"
      },
      null,
      2
    ),
    "utf8"
  );

  await fs.writeFile(
    path.join(projectRoot, ".os4tb-project"),
    [
      "source=src/main.c",
      "source=src/helper.c",
      "include=include",
      "include=src",
      "include=src/platform_os4",
      "include=src/ui_mui",
      "define=__USE_INLINE__",
      "define=DoMethod=IDoMethod",
      "define=JEEVES_ENABLE_CONTROLLED_COMPILE_SERVICE=1",
      "define=JEEVES_ENABLE_CONTROLLED_COMPILE_UI=1",
      "define=JEEVES_ENABLE_INPUT_DIAGNOSTICS_CAPTURE=1",
      "define=JEEVES_ENABLE_INPUT_DIAGNOSTICS_UI=1",
      "define=JEEVES_ENABLE_INPUT_DIAGNOSTICS_TRANSITIONS=1",
      "define=JEEVES_ENABLE_M30_SLICE1_VIEWPORT_COHERENCE=1",
      "define=JEEVES_ENABLE_M30_SLICE2_MOUSE_EDITING_COHERENCE=1",
      "library=auto",
      "toolchain=gcc-11.5.0",
      "c_standard=c11",
      "warning_level=strict",
      "optimization=none",
      "debug_symbols=no",
      ""
    ].join("\n"),
    "utf8"
  );

  const toolchainCachePath = path.join(root, "toolchain-discovery-cache.json");
  await fs.writeFile(
    toolchainCachePath,
    JSON.stringify(
      {
        schemaVersion: 1,
        sdkStatus: "present",
        sdkRoot: "Work:SDK",
        gccAssign: "GCC:",
        libAssign: "LIBS:",
        gccActiveFrontend: "Work:SDK/gcc/ppc-amigaos/bin/gcc",
        gccActiveVersion: "11.5.0",
        toolchains: [
          {
            index: 0,
            status: "present",
            version: "11.5.0",
            driver: "Work:SDK/gcc/ppc-amigaos/bin/gcc",
            cc1Path: "Work:SDK/gcc/ppc-amigaos/bin/libexec/gcc/ppc-amigaos/11.5.0/cc1",
            asPath: "Work:SDK/gcc/ppc-amigaos/bin/as",
            ldPath: "Work:SDK/gcc/ppc-amigaos/bin/ld",
            includePaths: [],
            includePathKinds: [],
            includeProbeStream: "stdout",
            includeDiscoveryStatus: "found",
            includeProbeStdoutHasBlock: true,
            includeProbeStderrHasBlock: false,
            internalIncludeDirs: [
              "Work:SDK/gcc/ppc-amigaos/bin/lib/gcc/ppc-amigaos/11.5.0/include",
              "Work:SDK/gcc/ppc-amigaos/bin/lib/gcc/ppc-amigaos/11.5.0/include-fixed"
            ],
            internalStddefDir: "Work:SDK/gcc/ppc-amigaos/bin/lib/gcc/ppc-amigaos/11.5.0/include",
            internalStdargDir: "Work:SDK/gcc/ppc-amigaos/bin/lib/gcc/ppc-amigaos/11.5.0/include",
            internalStdintDir: "Work:SDK/gcc/ppc-amigaos/bin/lib/gcc/ppc-amigaos/11.5.0/include",
            libraryDirs: [
              "Work:SDK/newlib/lib",
              "Work:SDK/local/newlib/lib",
              "Work:SDK/gcc/ppc-amigaos/bin/lib/gcc/ppc-amigaos/11.5.0"
            ],
            libraryInventory: [],
            libraryInventoryTruncated: false,
            runtimeLibgcc: "GCC:ppc-amigaos/bin/lib/gcc/ppc-amigaos/11.5.0/libgcc.a",
            runtimeLibgccStatus: "present",
            runtimeLibgccEh: "GCC:ppc-amigaos/bin/lib/gcc/ppc-amigaos/11.5.0/libgcc_eh.a",
            runtimeLibgccEhStatus: "present",
            crtbeginPath: "Work:SDK/newlib/lib/crtbegin.o",
            crtbeginStatus: "present",
            crtendPath: "Work:SDK/newlib/lib/crtend.o",
            crtendStatus: "present"
          }
        ],
        vbccStatus: "unknown",
        vbccVersion: "unknown",
        vbccDriverCommand: "unknown",
        vbccDriverPath: "unknown",
        vbccLinkerStatus: "unknown",
        vbccLinkerPath: "unknown",
        vbccAssemblerStatus: "unknown",
        vbccAssemblerPath: "unknown",
        asStatus: "present",
        asPath: "Work:SDK/gcc/ppc-amigaos/bin/as",
        asVersion: "2.41",
        ldStatus: "present",
        ldPath: "Work:SDK/gcc/ppc-amigaos/bin/ld",
        ldVersion: "2.41"
      },
      null,
      2
    ),
    "utf8"
  );

  return { root: projectRoot, toolchainCachePath, configPath, requestDir };
}

test("project build-only dry-run validates ordering, build-only contract, and does not submit", async () => {
  const fx = await makeWorkspaceFixture();
  let runCalls = 0;
  const result = await executeProjectBuildOnlyCli(
    ["--workspace", fx.root, "--toolchain-cache", fx.toolchainCachePath],
    {
      runRequest: async () => {
        runCalls += 1;
        return {
          command: "os4tb",
          args: [],
          stdout: "",
          stderr: "",
          exitCode: 0,
          timedOut: false
        };
      }
    }
  );
  assert.equal(result.exitCode, 0);
  assert.equal(runCalls, 0);
  const fields = parseFields(result.stdout);
  assert.equal(fields.OS4TB_PROJECT_BUILD_ONLY_MODE, "dry_run");
  assert.equal(fields.OS4TB_PROJECT_PREFLIGHT_PAYLOAD, "os4tb_gcc_project_build_run_adapter_buildonly_rc3");
  assert.equal(fields.OS4TB_PROJECT_PREFLIGHT_TIMEOUT_SECONDS, "4200");
  assert.equal(fields.OS4TB_PROJECT_GUEST_MANIFEST_SOURCE_COUNT, "2");
  assert.equal(fields.OS4TB_PROJECT_GUEST_MANIFEST_INCLUDE_COUNT, "4");
  assert.equal(fields.OS4TB_PROJECT_GUEST_MANIFEST_DEFINE_COUNT, "9");
  assert.equal(fields.OS4TB_PROJECT_GUEST_MANIFEST_LIBRARY_COUNT, "1");
  assert.equal(fields.OS4TB_PROJECT_GUEST_MANIFEST_RUN_PROGRAM, "no");
  assert.equal(fields.OS4TB_PROJECT_SUBMISSION, "SKIPPED_DRY_RUN");
  assert.equal(fields.OS4TB_PROJECT_SOURCE_HASH_MISMATCHES, "0");
  assert.equal(fields.OS4TB_PROJECT_HEADER_HASH_MISMATCHES, "0");
  assert.equal(fields.OS4TB_PROJECT_BUILD_ONLY_FINAL, "PASS");

  const guestManifestPath = fields.OS4TB_PROJECT_GUEST_MANIFEST;
  const guestManifest = (await fs.readFile(guestManifestPath, "utf8")).split(/\r?\n/);
  assert(guestManifest.includes("SOURCE_0=src/main.c"));
  assert(guestManifest.includes("SOURCE_1=src/helper.c"));
  assert(guestManifest.includes("INCLUDE_0=include"));
  assert(guestManifest.includes("INCLUDE_1=src"));
  assert(guestManifest.includes("INCLUDE_2=src/platform_os4"));
  assert(guestManifest.includes("INCLUDE_3=src/ui_mui"));
  assert(guestManifest.includes("DEFINE_1=DoMethod=IDoMethod"));
});

test("rejects missing and ambiguous project manifests", async () => {
  const missingRoot = await fs.mkdtemp(path.join(os.tmpdir(), "os4tb-project-build-only-missing-"));
  const missing = await executeProjectBuildOnlyCli(["--workspace", missingRoot]);
  assert.equal(missing.exitCode, 6);
  assert.equal(parseFields(missing.stdout).OS4TB_PROJECT_BUILD_ONLY_REASON, "project_manifest_missing");

  const fx = await makeWorkspaceFixture();
  await fs.mkdir(path.join(fx.root, "nested"), { recursive: true });
  await fs.writeFile(path.join(fx.root, "nested", ".os4tb-project"), "source=src/main.c\nsource=src/helper.c\n", "utf8");
  const ambiguous = await executeProjectBuildOnlyCli(["--workspace", fx.root, "--toolchain-cache", fx.toolchainCachePath]);
  assert.equal(ambiguous.exitCode, 6);
  assert.equal(parseFields(ambiguous.stdout).OS4TB_PROJECT_BUILD_ONLY_REASON, "project_manifest_ambiguous");
});

test("submission requires explicit flag and submit path performs exactly one attempt with no retries", async () => {
  const fx = await makeWorkspaceFixture();
  let createCalls = 0;
  let runCalls = 0;
  const submitResult = await executeProjectBuildOnlyCli(
    ["--workspace", fx.root, "--submit", "--toolchain-cache", fx.toolchainCachePath],
    {
      createRequest: async () => {
        createCalls += 1;
        const requestId = "gccproj_20261122T000000000Z_0001";
        const requestPath = path.join(fx.requestDir, `request_${requestId}.req`);
        await fs.writeFile(
          requestPath,
          [
            "protocol_version=1",
            `request_id=${requestId}`,
            "operation=RUN_BINARY",
            "payload_name=os4tb_gcc_project_build_run_adapter_buildonly_rc3",
            `expected_artifact_name=${requestId}.artifact`,
            ""
          ].join("\n"),
          "utf8"
        );
        return {
          requestId,
          operation: "RUN_BINARY",
          payloadName: "os4tb_gcc_project_build_run_adapter_buildonly_rc3",
          artifactName: `${requestId}.artifact`,
          requestPath,
          requestText: ""
        };
      },
      runRequest: async () => {
        runCalls += 1;
        return {
          command: "os4tb",
          args: [],
          stdout: "OS4TB_RUN_FINAL=PASS\n",
          stderr: "",
          exitCode: 0,
          timedOut: false
        };
      }
    }
  );
  assert.equal(submitResult.exitCode, 0);
  assert.equal(createCalls, 1);
  assert.equal(runCalls, 1);
  assert.equal(parseFields(submitResult.stdout).OS4TB_PROJECT_SUBMISSION, "PASS");

  createCalls = 0;
  runCalls = 0;
  const failedSubmit = await executeProjectBuildOnlyCli(
    ["--workspace", fx.root, "--submit", "--toolchain-cache", fx.toolchainCachePath],
    {
      createRequest: async () => {
        createCalls += 1;
        const requestId = "gccproj_20261122T000000000Z_0002";
        const requestPath = path.join(fx.requestDir, `request_${requestId}.req`);
        await fs.writeFile(
          requestPath,
          [
            "protocol_version=1",
            `request_id=${requestId}`,
            "operation=RUN_BINARY",
            "payload_name=os4tb_gcc_project_build_run_adapter_buildonly_rc3",
            `expected_artifact_name=${requestId}.artifact`,
            ""
          ].join("\n"),
          "utf8"
        );
        return {
          requestId,
          operation: "RUN_BINARY",
          payloadName: "os4tb_gcc_project_build_run_adapter_buildonly_rc3",
          artifactName: `${requestId}.artifact`,
          requestPath,
          requestText: ""
        };
      },
      runRequest: async () => {
        runCalls += 1;
        return {
          command: "os4tb",
          args: [],
          stdout: "OS4TB_RUN_FINAL=FAIL\n",
          stderr: "submit failed",
          exitCode: 2,
          timedOut: false
        };
      }
    }
  );
  assert.equal(failedSubmit.exitCode, 4);
  assert.equal(createCalls, 1);
  assert.equal(runCalls, 1);
  const failedFields = parseFields(failedSubmit.stdout);
  assert.equal(failedFields.OS4TB_PROJECT_BUILD_ONLY_REASON, "request_submission_failed");
  assert.equal(failedFields.OS4TB_PROJECT_BUILD_ONLY_FINAL, "FAIL");
});

test("clear diagnostics on invalid arguments and VS Code build-only command contract remains present", async () => {
  const relative = await executeProjectBuildOnlyCli(["--workspace", "relative/path"]);
  assert.equal(relative.exitCode, 6);
  assert.equal(parseFields(relative.stdout).OS4TB_PROJECT_BUILD_ONLY_REASON, "workspace_not_absolute");

  const source = await fs.readFile(path.resolve(__dirname, "../../src/extension.ts"), "utf8");
  assert.match(source, /runBuildOnlyProjectCommand[\s\S]*runProjectCommand\(context, output, status, gccProblems, "build_only"\);/);
});
