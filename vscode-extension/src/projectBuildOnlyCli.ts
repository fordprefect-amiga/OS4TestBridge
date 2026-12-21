import * as fs from "node:fs/promises";
import * as fsSync from "node:fs";
import * as path from "node:path";
import * as os from "node:os";
import * as crypto from "node:crypto";
import {
  PROJECT_MANIFEST_FILENAME,
  ProjectManifestLocation,
  buildProjectManifestBasename,
  buildProjectStagedDirectoryBasename,
  parseProjectManifestAtLocation
} from "./gccProjectBuildRun";
import { ProjectStagingError, stageProjectBuildRunInputs } from "./gccProjectStaging";
import { parseBridgeConfig, resolveIncomingDirectoryFromConfig } from "./gccProblems";
import { createGeneratedRequest, validatePayloadBasename, validateRequiredPayloadSetting } from "./requestBuilder";
import { Os4tbClient, Os4tbProcessResult } from "./os4tbClient";
import { resolveProjectToolchain, ToolchainDiscoverySnapshot } from "./toolchainDiscovery";
import { resolveProjectAssembler } from "./assemblerProjectBuildRun";
import { parseKeyValueOutput } from "./parser";

const DEFAULT_GCC_PROJECT_BUILD_RUN_PAYLOAD_NAME = "os4tb_gcc_project_build_run_adapter";
const DEFAULT_TIMEOUT_SECONDS = 180;
const DEFAULT_EXTENSION_IDS = [
  "cathousestudio.os4-test-bridge",
  "os4tb-localdev.os4-test-bridge"
] as const;

type CliMode = "dry_run" | "submit";

export interface ProjectBuildOnlyCliOptions {
  workspace: string;
  mode: CliMode;
  toolchainCachePath?: string;
  configOverridePath?: string;
}

export interface ProjectBuildOnlyCliResult {
  exitCode: number;
  stdout: string[];
  stderr: string[];
}

interface WorkspaceProjectSettings {
  executablePath: string;
  configPath: string;
  payloadName: string;
  timeoutSeconds: number;
  generatedRequestDirectory: string;
}

interface ToolchainCacheLoadResult {
  snapshot: ToolchainDiscoverySnapshot;
  cachePath: string;
}

interface CliDependencies {
  now(): Date;
  mkdtemp(prefix: string): Promise<string>;
  createRequest: typeof createGeneratedRequest;
  runRequest(configPath: string, requestPath: string, timeoutSeconds: number, executablePath: string): Promise<Os4tbProcessResult>;
}

function defaultDependencies(): CliDependencies {
  return {
    now: () => new Date(),
    mkdtemp: (prefix) => fs.mkdtemp(prefix),
    createRequest: createGeneratedRequest,
    runRequest: async (configPath, requestPath, timeoutSeconds, executablePath) => {
      const client = new Os4tbClient(executablePath, timeoutSeconds * 1000 + 5000);
      return client.runRequest(configPath, requestPath, { orchestratorTimeoutSeconds: timeoutSeconds });
    }
  };
}

function formatUtcStamp(d: Date): string {
  const y = d.getUTCFullYear().toString().padStart(4, "0");
  const m = (d.getUTCMonth() + 1).toString().padStart(2, "0");
  const day = d.getUTCDate().toString().padStart(2, "0");
  const hh = d.getUTCHours().toString().padStart(2, "0");
  const mm = d.getUTCMinutes().toString().padStart(2, "0");
  const ss = d.getUTCSeconds().toString().padStart(2, "0");
  const ms = d.getUTCMilliseconds().toString().padStart(3, "0");
  return `${y}${m}${day}T${hh}${mm}${ss}${ms}Z`;
}

function parsePositiveInt(value: unknown): number | undefined {
  if (typeof value === "number" && Number.isInteger(value) && value >= 1) {
    return value;
  }
  return undefined;
}

function parseString(value: unknown): string | undefined {
  return typeof value === "string" ? value.trim() : undefined;
}

function safeRel(fromPath: string, toPath: string): string {
  const rel = path.relative(fromPath, toPath);
  return rel.split(path.sep).join("/");
}

function sha256File(filePath: string): string {
  const hash = crypto.createHash("sha256");
  hash.update(fsSync.readFileSync(filePath));
  return hash.digest("hex");
}

function parseGuestManifestText(text: string): Record<string, string> {
  const values: Record<string, string> = {};
  for (const raw of text.split(/\r?\n/)) {
    if (!raw) {
      continue;
    }
    const idx = raw.indexOf("=");
    if (idx <= 0) {
      continue;
    }
    const key = raw.slice(0, idx);
    const value = raw.slice(idx + 1);
    values[key] = value;
  }
  return values;
}

function parseArgs(argv: string[]): { ok: true; options: ProjectBuildOnlyCliOptions } | { ok: false; error: string } {
  let workspace = "";
  let mode: CliMode = "dry_run";
  let toolchainCachePath: string | undefined;
  let configOverridePath: string | undefined;
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token === "--workspace") {
      i += 1;
      if (i >= argv.length) {
        return { ok: false, error: "missing_workspace_value" };
      }
      workspace = argv[i];
      continue;
    }
    if (token === "--toolchain-cache") {
      i += 1;
      if (i >= argv.length) {
        return { ok: false, error: "missing_toolchain_cache_value" };
      }
      toolchainCachePath = argv[i];
      continue;
    }
    if (token === "--config-override") {
      i += 1;
      if (i >= argv.length) {
        return { ok: false, error: "missing_config_override_value" };
      }
      configOverridePath = argv[i];
      continue;
    }
    if (token === "--dry-run") {
      if (mode === "submit") {
        return { ok: false, error: "conflicting_mode_flags" };
      }
      mode = "dry_run";
      continue;
    }
    if (token === "--submit") {
      if (mode === "submit") {
        return { ok: false, error: "duplicate_submit_flag" };
      }
      if (mode === "dry_run" && argv.includes("--dry-run")) {
        return { ok: false, error: "conflicting_mode_flags" };
      }
      mode = "submit";
      continue;
    }
    return { ok: false, error: "invalid_arguments" };
  }
  if (!workspace) {
    return { ok: false, error: "workspace_missing" };
  }
  if (!path.isAbsolute(workspace)) {
    return { ok: false, error: "workspace_not_absolute" };
  }
  return {
    ok: true,
    options: { workspace, mode, toolchainCachePath, configOverridePath }
  };
}

async function findNestedProjectManifests(workspaceRoot: string): Promise<string[]> {
  const found: string[] = [];
  const stack: Array<{ dir: string; depth: number }> = [{ dir: workspaceRoot, depth: 0 }];
  while (stack.length > 0) {
    const current = stack.pop()!;
    const entries = await fs.readdir(current.dir, { withFileTypes: true });
    for (const entry of entries) {
      const full = path.join(current.dir, entry.name);
      if (entry.isFile() && entry.name === PROJECT_MANIFEST_FILENAME && full !== path.join(workspaceRoot, PROJECT_MANIFEST_FILENAME)) {
        found.push(full);
        if (found.length > 1) {
          return found;
        }
        continue;
      }
      if (entry.isDirectory() && current.depth < 3) {
        stack.push({ dir: full, depth: current.depth + 1 });
      }
    }
  }
  return found;
}

async function resolveManifestAtWorkspaceRoot(workspacePath: string): Promise<ProjectManifestLocation> {
  const root = path.resolve(workspacePath);
  let rootStat;
  try {
    rootStat = await fs.stat(root);
  } catch {
    throw new Error("workspace_not_found");
  }
  if (!rootStat.isDirectory()) {
    throw new Error("workspace_not_directory");
  }
  const manifestPath = path.join(root, PROJECT_MANIFEST_FILENAME);
  try {
    const stat = await fs.stat(manifestPath);
    if (!stat.isFile()) {
      throw new Error("project_manifest_missing");
    }
  } catch {
    throw new Error("project_manifest_missing");
  }
  const nested = await findNestedProjectManifests(root);
  if (nested.length > 0) {
    throw new Error("project_manifest_ambiguous");
  }
  return { projectDirectory: root, manifestPath };
}

async function loadWorkspaceProjectSettings(workspaceRoot: string, configOverridePath?: string): Promise<WorkspaceProjectSettings> {
  const settingsPath = path.join(workspaceRoot, ".vscode", "settings.json");
  let settingsRaw = "{}";
  try {
    settingsRaw = await fs.readFile(settingsPath, "utf8");
  } catch (err) {
    const errno = err as NodeJS.ErrnoException;
    if (errno.code !== "ENOENT") {
      throw new Error(`settings_read_failed:${errno.message}`);
    }
  }

  let parsed: unknown = {};
  try {
    parsed = JSON.parse(settingsRaw);
  } catch {
    throw new Error("settings_invalid_json");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("settings_invalid_json");
  }
  const asRecord = parsed as Record<string, unknown>;
  const executablePath = parseString(asRecord["os4TestBridge.executablePath"]) || "os4tb";
  const payloadName =
    parseString(asRecord["os4TestBridge.gccProjectBuildRunPayloadName"]) || DEFAULT_GCC_PROJECT_BUILD_RUN_PAYLOAD_NAME;
  const timeoutSeconds = parsePositiveInt(asRecord["os4TestBridge.gccBuildRunTimeoutSeconds"]) ?? DEFAULT_TIMEOUT_SECONDS;
  const generatedRequestDirectory = parseString(asRecord["os4TestBridge.generatedRequestDirectory"]) || "";
  const configPath = configOverridePath ?? parseString(asRecord["os4TestBridge.configPath"]) ?? "";
  if (!configPath) {
    throw new Error("workspace_config_path_missing");
  }
  if (!path.isAbsolute(configPath)) {
    throw new Error("workspace_config_path_not_absolute");
  }
  validateRequiredPayloadSetting("gccProjectBuildRun", payloadName);
  validatePayloadBasename(payloadName);
  return { executablePath, configPath, payloadName, timeoutSeconds, generatedRequestDirectory };
}

async function loadBridgeIncomingDirectory(configPath: string): Promise<string> {
  let configText = "";
  try {
    configText = await fs.readFile(configPath, "utf8");
  } catch (err) {
    throw new Error(`build_run_config_read_failed:${(err as Error).message}`);
  }
  const bridgeConfig = parseBridgeConfig(configText);
  const incoming = resolveIncomingDirectoryFromConfig(bridgeConfig);
  if (!incoming) {
    throw new Error("build_run_incoming_dir_missing");
  }
  return incoming;
}

function parseToolchainSnapshotCacheText(text: string): ToolchainDiscoverySnapshot | undefined {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return undefined;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return undefined;
  }
  const asRecord = parsed as Record<string, unknown>;
  const toolchains = Array.isArray(asRecord.toolchains) ? asRecord.toolchains : undefined;
  if (!toolchains) {
    return undefined;
  }
  const snapshot: ToolchainDiscoverySnapshot = {
    schemaVersion: typeof asRecord.schemaVersion === "number" ? asRecord.schemaVersion : 0,
    sdkStatus: (asRecord.sdkStatus as ToolchainDiscoverySnapshot["sdkStatus"]) ?? "unknown",
    sdkRoot: typeof asRecord.sdkRoot === "string" ? asRecord.sdkRoot : "unknown",
    gccAssign: typeof asRecord.gccAssign === "string" ? asRecord.gccAssign : "unknown",
    libAssign: typeof asRecord.libAssign === "string" ? asRecord.libAssign : "unknown",
    gccActiveFrontend: typeof asRecord.gccActiveFrontend === "string" ? asRecord.gccActiveFrontend : "unknown",
    gccActiveVersion: typeof asRecord.gccActiveVersion === "string" ? asRecord.gccActiveVersion : "unknown",
    gccToolchains: toolchains as ToolchainDiscoverySnapshot["gccToolchains"],
    vbccStatus: (asRecord.vbccStatus as ToolchainDiscoverySnapshot["vbccStatus"]) ?? "unknown",
    vbccVersion: typeof asRecord.vbccVersion === "string" ? asRecord.vbccVersion : "unknown",
    vbccDriverCommand: typeof asRecord.vbccDriverCommand === "string" ? asRecord.vbccDriverCommand : "unknown",
    vbccDriverPath: typeof asRecord.vbccDriverPath === "string" ? asRecord.vbccDriverPath : "unknown",
    vbccLinkerStatus: (asRecord.vbccLinkerStatus as ToolchainDiscoverySnapshot["vbccLinkerStatus"]) ?? "unknown",
    vbccLinkerPath: typeof asRecord.vbccLinkerPath === "string" ? asRecord.vbccLinkerPath : "unknown",
    vbccAssemblerStatus:
      (asRecord.vbccAssemblerStatus as ToolchainDiscoverySnapshot["vbccAssemblerStatus"]) ?? "unknown",
    vbccAssemblerPath: typeof asRecord.vbccAssemblerPath === "string" ? asRecord.vbccAssemblerPath : "unknown",
    asStatus: (asRecord.asStatus as ToolchainDiscoverySnapshot["asStatus"]) ?? "unknown",
    asPath: typeof asRecord.asPath === "string" ? asRecord.asPath : "unknown",
    asVersion: typeof asRecord.asVersion === "string" ? asRecord.asVersion : "unknown",
    ldStatus: (asRecord.ldStatus as ToolchainDiscoverySnapshot["ldStatus"]) ?? "unknown",
    ldPath: typeof asRecord.ldPath === "string" ? asRecord.ldPath : "unknown",
    ldVersion: typeof asRecord.ldVersion === "string" ? asRecord.ldVersion : "unknown"
  };
  if (snapshot.schemaVersion !== 1) {
    return undefined;
  }
  return snapshot;
}

function defaultToolchainCacheCandidates(): string[] {
  const home = process.env.HOME;
  if (!home) {
    return [];
  }
  return DEFAULT_EXTENSION_IDS.map((id) =>
    path.join(home, ".config", "Code", "User", "globalStorage", id, "toolchain-discovery-cache.json")
  );
}

async function loadToolchainSnapshot(params: {
  explicitPath?: string;
}): Promise<ToolchainCacheLoadResult> {
  const candidates = params.explicitPath ? [params.explicitPath] : defaultToolchainCacheCandidates();
  for (const candidate of candidates) {
    try {
      const text = await fs.readFile(candidate, "utf8");
      const snapshot = parseToolchainSnapshotCacheText(text);
      if (snapshot) {
        return { snapshot, cachePath: candidate };
      }
    } catch {
      // continue
    }
  }
  throw new Error("toolchain_discovery_cache_missing");
}

function collectManifestList(
  guestManifestValues: Record<string, string>,
  prefix: string,
  countKey: string
): string[] {
  const count = Number.parseInt(guestManifestValues[countKey] ?? "-1", 10);
  if (!Number.isInteger(count) || count < 0) {
    return [];
  }
  const values: string[] = [];
  for (let i = 0; i < count; i += 1) {
    const value = guestManifestValues[`${prefix}${i}`];
    if (typeof value !== "string") {
      return [];
    }
    values.push(value);
  }
  return values;
}

async function collectStageParity(stagedProjectDirectoryPath: string, projectRoot: string): Promise<{
  sourceCount: number;
  headerCount: number;
  sourceHashMismatches: number;
  headerHashMismatches: number;
}> {
  const stack = [stagedProjectDirectoryPath];
  let sourceCount = 0;
  let headerCount = 0;
  let sourceHashMismatches = 0;
  let headerHashMismatches = 0;
  while (stack.length > 0) {
    const next = stack.pop()!;
    const entries = await fs.readdir(next, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(next, entry.name);
      if (entry.isDirectory()) {
        stack.push(fullPath);
        continue;
      }
      if (!entry.isFile()) {
        continue;
      }
      const ext = path.extname(entry.name).toLowerCase();
      if (ext !== ".c" && ext !== ".s" && ext !== ".h") {
        continue;
      }
      const rel = safeRel(stagedProjectDirectoryPath, fullPath);
      const sourcePath = path.join(projectRoot, ...rel.split("/"));
      const sourceExists = fsSync.existsSync(sourcePath);
      const mismatched = !sourceExists || sha256File(fullPath) !== sha256File(sourcePath);
      if (ext === ".h") {
        headerCount += 1;
        if (mismatched) {
          headerHashMismatches += 1;
        }
      } else {
        sourceCount += 1;
        if (mismatched) {
          sourceHashMismatches += 1;
        }
      }
    }
  }
  return { sourceCount, headerCount, sourceHashMismatches, headerHashMismatches };
}

async function runInternal(
  argv: string[],
  deps: CliDependencies
): Promise<ProjectBuildOnlyCliResult> {
  const stdout: string[] = [];
  const stderr: string[] = [];
  const emit = (line: string): void => {
    stdout.push(line);
  };
  const emitErr = (line: string): void => {
    stderr.push(line);
  };
  const parsed = parseArgs(argv);
  if (!parsed.ok) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${parsed.error}`);
    return { exitCode: 6, stdout, stderr };
  }
  const options = parsed.options;
  emit(`OS4TB_PROJECT_BUILD_ONLY_MODE=${options.mode}`);
  emit(`OS4TB_PROJECT_BUILD_ONLY_WORKSPACE=${options.workspace}`);

  let selectedManifest: ProjectManifestLocation;
  try {
    selectedManifest = await resolveManifestAtWorkspaceRoot(options.workspace);
  } catch (err) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${(err as Error).message}`);
    return { exitCode: 6, stdout, stderr };
  }

  const manifestResult = await parseProjectManifestAtLocation(selectedManifest);
  if (manifestResult.reason !== "ok" || !manifestResult.manifest) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${manifestResult.reason}`);
    return { exitCode: 6, stdout, stderr };
  }
  const manifest = manifestResult.manifest;
  emit(`OS4TB_PROJECT_ROOT=${manifest.projectDirectory}`);
  emit(`OS4TB_PROJECT_SOURCE_COUNT=${manifest.sources.length}`);
  emit(`OS4TB_PROJECT_INCLUDE_COUNT=${manifest.includes.length}`);
  emit(`OS4TB_PROJECT_DEFINE_COUNT=${manifest.defineEntries.length}`);
  emit(`OS4TB_PROJECT_LIBRARY_COUNT=${manifest.libraries.length}`);

  let workspaceSettings: WorkspaceProjectSettings;
  try {
    workspaceSettings = await loadWorkspaceProjectSettings(options.workspace, options.configOverridePath);
  } catch (err) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${(err as Error).message}`);
    return { exitCode: 6, stdout, stderr };
  }
  emit(`OS4TB_PROJECT_PREFLIGHT_PAYLOAD=${workspaceSettings.payloadName}`);
  emit(`OS4TB_PROJECT_PREFLIGHT_TIMEOUT_SECONDS=${workspaceSettings.timeoutSeconds}`);
  emit(`OS4TB_PROJECT_PREFLIGHT_REQUEST_DIR=${workspaceSettings.generatedRequestDirectory}`);
  emit("OS4TB_PROJECT_PREFLIGHT_EXECUTION_MODE=build_only");
  emit("OS4TB_PROJECT_PREFLIGHT_RUN_PROGRAM=no");

  let toolchainSnapshot: ToolchainDiscoverySnapshot;
  let toolchainCachePath = "";
  try {
    const loaded = await loadToolchainSnapshot({ explicitPath: options.toolchainCachePath });
    toolchainSnapshot = loaded.snapshot;
    toolchainCachePath = loaded.cachePath;
  } catch (err) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${(err as Error).message}`);
    return { exitCode: 6, stdout, stderr };
  }
  emit(`OS4TB_PROJECT_TOOLCHAIN_CACHE=${toolchainCachePath}`);

  const resolvedToolchain = resolveProjectToolchain({
    snapshot: toolchainSnapshot,
    toolchainId: manifest.toolchainId
  });
  if (!resolvedToolchain.ok) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${resolvedToolchain.reason}`);
    return { exitCode: 6, stdout, stderr };
  }
  if (resolvedToolchain.toolchain.family !== "gcc") {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit("OS4TB_PROJECT_BUILD_ONLY_REASON=vbcc_not_supported_by_project_build_only_cli");
    return { exitCode: 6, stdout, stderr };
  }

  let resolvedAssembler:
    | Exclude<ReturnType<typeof resolveProjectAssembler>, { ok: false }>["assembler"]
    | undefined;
  if (manifest.sourceKinds.includes("asm")) {
    if (!manifest.assemblerId) {
      emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
      emit("OS4TB_PROJECT_BUILD_ONLY_REASON=manifest_assembler_required_for_asm_sources");
      return { exitCode: 6, stdout, stderr };
    }
    const assemblerResult = resolveProjectAssembler({
      snapshot: toolchainSnapshot,
      assemblerId: manifest.assemblerId
    });
    if (!assemblerResult.ok) {
      emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
      emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${assemblerResult.reason}`);
      return { exitCode: 6, stdout, stderr };
    }
    resolvedAssembler = assemblerResult.assembler;
  }

  let stagingRoot = "";
  let requestDirectory = workspaceSettings.generatedRequestDirectory;
  let requestId = `gccproj_${formatUtcStamp(deps.now())}_dryrun`;
  let requestPath = "";
  const incomingDir =
    options.mode === "submit" ? await loadBridgeIncomingDirectory(workspaceSettings.configPath) : undefined;
  try {
    if (options.mode === "dry_run") {
      const scratch = await deps.mkdtemp(path.join(os.tmpdir(), "os4tb-project-build-only-"));
      stagingRoot = path.join(scratch, "incoming");
      requestDirectory = path.join(scratch, "requests");
      await fs.mkdir(stagingRoot, { recursive: true });
      await fs.mkdir(requestDirectory, { recursive: true });
    } else {
      if (!requestDirectory || !path.isAbsolute(requestDirectory)) {
        throw new Error("request_directory_missing_or_not_absolute");
      }
      await fs.mkdir(requestDirectory, { recursive: true });
      const generated = await deps.createRequest({
        kind: "gccProjectBuildRun",
        payloadName: workspaceSettings.payloadName,
        directory: requestDirectory
      });
      requestId = generated.requestId;
      requestPath = generated.requestPath;
      stagingRoot = incomingDir ?? "";
    }
  } catch (err) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${(err as Error).message}`);
    return { exitCode: 6, stdout, stderr };
  }

  const stagedProjectDirectoryBasename = buildProjectStagedDirectoryBasename(requestId);
  emit(`OS4TB_PROJECT_STAGING_ROOT=${stagingRoot}`);
  emit(`OS4TB_PROJECT_STAGED_DIRECTORY=${stagedProjectDirectoryBasename}`);
  emit(`OS4TB_PROJECT_REQUEST_DIRECTORY=${requestDirectory}`);
  emit(`OS4TB_PROJECT_REQUEST_ID=${requestId}`);

  let stageResult;
  try {
    stageResult = await stageProjectBuildRunInputs({
      projectRoot: manifest.projectDirectory,
      stagingRoot,
      stagedProjectDirectoryBasename,
      sourceFilePaths: manifest.sources,
      headerFilePaths: manifest.headers,
      includeDirectoryPaths: manifest.includes,
      sourceStagedRelativePaths: manifest.sourceRelativePaths,
      headerStagedRelativePaths: manifest.headerRelativePaths,
      includeStagedRelativePaths: manifest.includeRelativePaths,
      manifestBasename: buildProjectManifestBasename(),
      manifestMode: {
        kind: "gcc",
        sourceKinds: manifest.sourceKinds,
        defineEntries: manifest.defineEntries,
        libraryNames: manifest.libraries,
        executionPolicy: "build_only",
        buildProfile: {
          cStandard: manifest.cStandard,
          warningLevel: manifest.warningLevel,
          optimization: manifest.optimization,
          debugSymbols: manifest.debugSymbols
        },
        toolchain: resolvedToolchain.toolchain,
        assembler: resolvedAssembler
      }
    });
  } catch (err) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    if (err instanceof ProjectStagingError) {
      emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${err.reason}`);
      if (err.detail) {
        emitErr(`staging_detail=${err.detail}`);
      }
    } else {
      emit(`OS4TB_PROJECT_BUILD_ONLY_REASON=${(err as Error).message}`);
    }
    return { exitCode: 6, stdout, stderr };
  }

  const guestManifestText = await fs.readFile(stageResult.projectManifestPath, "utf8");
  const guestManifestValues = parseGuestManifestText(guestManifestText);
  const sourceList = collectManifestList(guestManifestValues, "SOURCE_", "SOURCE_COUNT");
  const includeList = collectManifestList(guestManifestValues, "INCLUDE_", "INCLUDE_COUNT");
  const defineList = collectManifestList(guestManifestValues, "DEFINE_", "DEFINE_COUNT");
  const libraryList = collectManifestList(guestManifestValues, "LIBRARY_", "LIBRARY_COUNT");
  const runProgram = guestManifestValues.RUN_PROGRAM ?? "yes";
  if (
    runProgram !== "no" ||
    sourceList.join("\n") !== manifest.sourceRelativePaths.join("\n") ||
    includeList.join("\n") !== manifest.includeRelativePaths.join("\n") ||
    defineList.join("\n") !== manifest.defineEntries.join("\n") ||
    libraryList.join("\n") !== manifest.libraries.join("\n")
  ) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit("OS4TB_PROJECT_BUILD_ONLY_REASON=serialized_manifest_contract_mismatch");
    return { exitCode: 6, stdout, stderr };
  }

  const parity = await collectStageParity(stageResult.stagedProjectDirectoryPath, manifest.projectDirectory);
  emit(`OS4TB_PROJECT_STAGED_SOURCE_FILES=${parity.sourceCount}`);
  emit(`OS4TB_PROJECT_STAGED_HEADER_FILES=${parity.headerCount}`);
  emit(`OS4TB_PROJECT_SOURCE_HASH_MISMATCHES=${parity.sourceHashMismatches}`);
  emit(`OS4TB_PROJECT_HEADER_HASH_MISMATCHES=${parity.headerHashMismatches}`);
  emit(`OS4TB_PROJECT_GUEST_MANIFEST=${stageResult.projectManifestPath}`);
  emit(`OS4TB_PROJECT_GUEST_MANIFEST_SOURCE_COUNT=${sourceList.length}`);
  emit(`OS4TB_PROJECT_GUEST_MANIFEST_HEADER_COUNT=${guestManifestValues.HEADER_COUNT ?? "0"}`);
  emit(`OS4TB_PROJECT_GUEST_MANIFEST_INCLUDE_COUNT=${includeList.length}`);
  emit(`OS4TB_PROJECT_GUEST_MANIFEST_DEFINE_COUNT=${defineList.length}`);
  emit(`OS4TB_PROJECT_GUEST_MANIFEST_LIBRARY_COUNT=${libraryList.length}`);
  emit(`OS4TB_PROJECT_GUEST_MANIFEST_RUN_PROGRAM=${runProgram}`);

  if (parity.sourceHashMismatches !== 0 || parity.headerHashMismatches !== 0) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit("OS4TB_PROJECT_BUILD_ONLY_REASON=staged_hash_parity_failed");
    return { exitCode: 6, stdout, stderr };
  }

  if (options.mode === "dry_run") {
    emit("OS4TB_PROJECT_SUBMISSION=SKIPPED_DRY_RUN");
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=PASS");
    return { exitCode: 0, stdout, stderr };
  }

  if (!requestPath) {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit("OS4TB_PROJECT_BUILD_ONLY_REASON=request_path_missing");
    return { exitCode: 6, stdout, stderr };
  }

  const runResult = await deps.runRequest(
    workspaceSettings.configPath,
    requestPath,
    workspaceSettings.timeoutSeconds,
    workspaceSettings.executablePath
  );
  emit(`OS4TB_PROJECT_SUBMISSION_EXIT_CODE=${runResult.exitCode === null ? "null" : String(runResult.exitCode)}`);
  emit(`OS4TB_PROJECT_SUBMISSION_TIMED_OUT=${runResult.timedOut ? "yes" : "no"}`);
  const parsedOutput = parseKeyValueOutput(runResult.stdout);
  emit(`OS4TB_PROJECT_SUBMISSION_FINAL=${parsedOutput.fields.OS4TB_RUN_FINAL ?? "missing"}`);
  if (runResult.exitCode !== 0 || parsedOutput.fields.OS4TB_RUN_FINAL !== "PASS") {
    emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL");
    emit("OS4TB_PROJECT_BUILD_ONLY_REASON=request_submission_failed");
    return { exitCode: 4, stdout, stderr };
  }

  emit("OS4TB_PROJECT_SUBMISSION=PASS");
  emit("OS4TB_PROJECT_BUILD_ONLY_FINAL=PASS");
  return { exitCode: 0, stdout, stderr };
}

export async function executeProjectBuildOnlyCli(
  argv: string[],
  overrides?: Partial<CliDependencies>
): Promise<ProjectBuildOnlyCliResult> {
  const deps = { ...defaultDependencies(), ...overrides };
  return runInternal(argv, deps);
}

export async function main(argv: string[]): Promise<number> {
  const result = await executeProjectBuildOnlyCli(argv);
  for (const line of result.stdout) {
    process.stdout.write(`${line}\n`);
  }
  for (const line of result.stderr) {
    process.stderr.write(`${line}\n`);
  }
  return result.exitCode;
}

if (require.main === module) {
  main(process.argv.slice(2))
    .then((code) => {
      process.exitCode = code;
    })
    .catch((err) => {
      process.stderr.write(`OS4TB_PROJECT_BUILD_ONLY_FINAL=FAIL\n`);
      process.stderr.write(`OS4TB_PROJECT_BUILD_ONLY_REASON=${(err as Error).message}\n`);
      process.exitCode = 6;
    });
}
