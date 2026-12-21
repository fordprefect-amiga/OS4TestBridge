import * as fsSync from "node:fs";
import * as fs from "node:fs/promises";
import * as path from "node:path";
import {
  buildGuestProjectManifestText,
  isValidProjectRelativePath,
  ProjectBuildProfile,
  ProjectResolvedToolchainProfile,
  ProjectSourceKind
} from "./gccProjectBuildRun";
import { buildGuestAssemblerManifestText, ResolvedProjectAssembler } from "./assemblerProjectBuildRun";

export type ProjectStagingFailureReason =
  | "project_root_missing"
  | "project_root_unreadable"
  | "staging_root_missing"
  | "staging_root_unreadable"
  | "project_directory_staging_failed"
  | "source_path_count_mismatch"
  | "header_path_count_mismatch"
  | "include_path_count_mismatch"
  | "source_staged_path_invalid"
  | "header_staged_path_invalid"
  | "include_staged_path_invalid"
  | "source_outside_project_root"
  | "header_outside_project_root"
  | "include_directory_outside_project_root"
  | "include_directory_not_directory"
  | "destination_path_outside_staging_root"
  | "source_staging_failed"
  | "header_staging_failed"
  | "include_staged_path_not_directory"
  | "include_tree_walk_failed"
  | "include_tree_symlink_rejected"
  | "include_tree_destination_conflict"
  | "include_tree_case_collision"
  | "include_tree_capacity_exceeded"
  | "include_tree_staging_failed"
  | "project_manifest_staging_failed";

export class ProjectStagingError extends Error {
  constructor(
    public readonly reason: ProjectStagingFailureReason,
    public readonly detail?: string
  ) {
    super(detail ? `${reason}: ${detail}` : reason);
    this.name = "ProjectStagingError";
  }
}

export type StagingManifestMode =
  | {
    kind: "gcc";
    sourceKinds: ProjectSourceKind[];
    defineEntries: string[];
    libraryNames: string[];
    executionPolicy?: "build_and_run" | "build_only";
    buildProfile: ProjectBuildProfile;
    toolchain?: ProjectResolvedToolchainProfile;
    assembler?: ResolvedProjectAssembler;
  }
  | {
    kind: "assembler";
    assembler: ResolvedProjectAssembler;
    defineEntries: string[];
  };

export interface StageProjectInputs {
  projectRoot: string;
  stagingRoot: string;
  stagedProjectDirectoryBasename: string;
  sourceFilePaths: string[];
  headerFilePaths: string[];
  includeDirectoryPaths: string[];
  sourceStagedRelativePaths: string[];
  headerStagedRelativePaths: string[];
  includeStagedRelativePaths: string[];
  manifestBasename: string;
  manifestMode: StagingManifestMode;
}

export interface StageProjectResult {
  stagedProjectDirectoryPath: string;
  projectManifestPath: string;
  stagedSourcePaths: string[];
  stagedHeaderPaths: string[];
}

const INCLUDE_TREE_MAX_FILES = 2048;
const INCLUDE_TREE_MAX_TOTAL_BYTES = 16 * 1024 * 1024;

interface IncludeTreeCapacityState {
  fileCount: number;
  totalBytes: number;
}

interface StagedDestinationRegistry {
  byExactPath: Map<string, string>;
  byCaseFoldedPath: Map<string, string>;
}

function isInside(root: string, candidate: string): boolean {
  const relative = path.relative(root, candidate);
  return relative === "" || (!relative.startsWith("..") && !path.isAbsolute(relative));
}

function normalizeAsManifestRelativePath(hostPath: string): string {
  return hostPath.split(path.sep).join("/");
}

function registerStagedDestination(params: {
  registry: StagedDestinationRegistry;
  destinationRelativePath: string;
  sourceIdentity: string;
}): "new" | "already_staged" | "conflict" | "case_conflict" {
  const foldedPath = params.destinationRelativePath.toLowerCase();
  const existingExact = params.registry.byExactPath.get(params.destinationRelativePath);
  if (existingExact) {
    return existingExact === params.sourceIdentity ? "already_staged" : "conflict";
  }
  const existingCaseFolded = params.registry.byCaseFoldedPath.get(foldedPath);
  if (existingCaseFolded && existingCaseFolded !== params.destinationRelativePath) {
    return "case_conflict";
  }
  params.registry.byExactPath.set(params.destinationRelativePath, params.sourceIdentity);
  params.registry.byCaseFoldedPath.set(foldedPath, params.destinationRelativePath);
  return "new";
}

async function stageIncludeHeaderTree(params: {
  projectRootReal: string;
  includeRootHostPath: string;
  includeRootRealPath: string;
  includeRootStagedRelativePath: string;
  stagedProjectDirectoryPath: string;
  capacityState: IncludeTreeCapacityState;
  destinationRegistry: StagedDestinationRegistry;
}): Promise<void> {
  const pending: Array<{ realDirectoryPath: string; stagedRelativeDirectoryPath: string }> = [
    {
      realDirectoryPath: params.includeRootRealPath,
      stagedRelativeDirectoryPath: params.includeRootStagedRelativePath
    }
  ];

  while (pending.length > 0) {
    const current = pending.shift()!;
    let entries: fsSync.Dirent[];
    try {
      entries = await fs.readdir(current.realDirectoryPath, { withFileTypes: true });
    } catch (err) {
      throw new ProjectStagingError("include_tree_walk_failed", (err as Error).message);
    }
    entries.sort((a, b) => a.name.localeCompare(b.name));

    for (const entry of entries) {
      const entryHostPath = path.join(current.realDirectoryPath, entry.name);
      const entryStagedRelativePath = `${current.stagedRelativeDirectoryPath}/${entry.name}`;

      if (entry.isSymbolicLink()) {
        throw new ProjectStagingError(
          "include_tree_symlink_rejected",
          `${params.includeRootHostPath}:${entryStagedRelativePath}`
        );
      }

      if (entry.isDirectory()) {
        let childRealPath = "";
        try {
          childRealPath = await fs.realpath(entryHostPath);
        } catch (err) {
          throw new ProjectStagingError("include_tree_walk_failed", (err as Error).message);
        }
        if (!isInside(params.projectRootReal, childRealPath)) {
          throw new ProjectStagingError("include_directory_outside_project_root", childRealPath);
        }
        const stagedDirectoryPath = resolveDestinationPath(
          params.stagedProjectDirectoryPath,
          entryStagedRelativePath,
          "destination_path_outside_staging_root"
        );
        try {
          await fs.mkdir(stagedDirectoryPath, { recursive: true });
        } catch (err) {
          throw new ProjectStagingError("include_tree_staging_failed", (err as Error).message);
        }
        pending.push({
          realDirectoryPath: childRealPath,
          stagedRelativeDirectoryPath: entryStagedRelativePath
        });
        continue;
      }

      if (!entry.isFile()) {
        throw new ProjectStagingError("include_tree_walk_failed", `${entryStagedRelativePath}:unsupported_entry_type`);
      }
      if (path.extname(entry.name).toLowerCase() !== ".h") {
        continue;
      }

      let headerRealPath = "";
      try {
        headerRealPath = await fs.realpath(entryHostPath);
      } catch (err) {
        throw new ProjectStagingError("include_tree_walk_failed", (err as Error).message);
      }
      if (!isInside(params.projectRootReal, headerRealPath)) {
        throw new ProjectStagingError("include_directory_outside_project_root", headerRealPath);
      }

      const destinationAction = registerStagedDestination({
        registry: params.destinationRegistry,
        destinationRelativePath: entryStagedRelativePath,
        sourceIdentity: headerRealPath
      });
      if (destinationAction === "already_staged") {
        continue;
      }
      if (destinationAction === "conflict") {
        throw new ProjectStagingError("include_tree_destination_conflict", entryStagedRelativePath);
      }
      if (destinationAction === "case_conflict") {
        throw new ProjectStagingError("include_tree_case_collision", entryStagedRelativePath);
      }

      let headerStat;
      try {
        headerStat = await fs.stat(headerRealPath);
      } catch (err) {
        throw new ProjectStagingError("include_tree_walk_failed", (err as Error).message);
      }
      const nextFileCount = params.capacityState.fileCount + 1;
      const nextTotalBytes = params.capacityState.totalBytes + headerStat.size;
      if (nextFileCount > INCLUDE_TREE_MAX_FILES || nextTotalBytes > INCLUDE_TREE_MAX_TOTAL_BYTES) {
        throw new ProjectStagingError(
          "include_tree_capacity_exceeded",
          `${nextFileCount}:${nextTotalBytes}`
        );
      }

      const stagedHeaderPath = resolveDestinationPath(
        params.stagedProjectDirectoryPath,
        entryStagedRelativePath,
        "destination_path_outside_staging_root"
      );
      try {
        await fs.mkdir(path.dirname(stagedHeaderPath), { recursive: true });
        await fs.copyFile(headerRealPath, stagedHeaderPath, fsSync.constants.COPYFILE_EXCL);
      } catch (err) {
        throw new ProjectStagingError("include_tree_staging_failed", (err as Error).message);
      }
      params.capacityState.fileCount = nextFileCount;
      params.capacityState.totalBytes = nextTotalBytes;
    }
  }
}

async function resolveExistingDirectoryRoot(
  rootPath: string,
  missingReason: ProjectStagingFailureReason,
  unreadableReason: ProjectStagingFailureReason
): Promise<string> {
  try {
    const stat = await fs.stat(rootPath);
    if (!stat.isDirectory()) {
      throw new ProjectStagingError(unreadableReason, `${rootPath} is not a directory`);
    }
  } catch (err) {
    const errno = err as NodeJS.ErrnoException;
    if (errno.code === "ENOENT") {
      throw new ProjectStagingError(missingReason, rootPath);
    }
    if (err instanceof ProjectStagingError) {
      throw err;
    }
    throw new ProjectStagingError(unreadableReason, (err as Error).message);
  }

  try {
    return await fs.realpath(rootPath);
  } catch (err) {
    throw new ProjectStagingError(unreadableReason, (err as Error).message);
  }
}

function resolveDestinationPath(
  stagedProjectDirectoryPath: string,
  relativePath: string,
  reason: ProjectStagingFailureReason
): string {
  const destinationPath = path.resolve(stagedProjectDirectoryPath, ...relativePath.split("/"));
  if (!isInside(stagedProjectDirectoryPath, destinationPath)) {
    throw new ProjectStagingError(reason, relativePath);
  }
  return destinationPath;
}

async function ensurePathInsideProjectRoot(
  projectRootReal: string,
  hostPath: string,
  reason: ProjectStagingFailureReason
): Promise<string> {
  let sourceRealPath = "";
  try {
    sourceRealPath = await fs.realpath(hostPath);
  } catch (err) {
    throw new ProjectStagingError(reason, (err as Error).message);
  }
  if (!isInside(projectRootReal, sourceRealPath)) {
    throw new ProjectStagingError(reason, hostPath);
  }
  return sourceRealPath;
}

export async function stageProjectBuildRunInputs(params: StageProjectInputs): Promise<StageProjectResult> {
  const projectRootReal = await resolveExistingDirectoryRoot(
    params.projectRoot,
    "project_root_missing",
    "project_root_unreadable"
  );
  const stagingRootReal = await resolveExistingDirectoryRoot(
    params.stagingRoot,
    "staging_root_missing",
    "staging_root_unreadable"
  );

  if (params.sourceFilePaths.length !== params.sourceStagedRelativePaths.length) {
    throw new ProjectStagingError("source_path_count_mismatch");
  }
  if (params.headerFilePaths.length !== params.headerStagedRelativePaths.length) {
    throw new ProjectStagingError("header_path_count_mismatch");
  }
  if (params.includeDirectoryPaths.length !== params.includeStagedRelativePaths.length) {
    throw new ProjectStagingError("include_path_count_mismatch");
  }
  if (params.manifestMode.kind === "gcc" && params.manifestMode.sourceKinds.length !== params.sourceFilePaths.length) {
    throw new ProjectStagingError("source_path_count_mismatch");
  }

  const stagedProjectDirectoryPath = path.resolve(stagingRootReal, params.stagedProjectDirectoryBasename);
  if (!isInside(stagingRootReal, stagedProjectDirectoryPath)) {
    throw new ProjectStagingError("destination_path_outside_staging_root", params.stagedProjectDirectoryBasename);
  }
  try {
    await fs.mkdir(stagedProjectDirectoryPath, { recursive: false });
  } catch (err) {
    throw new ProjectStagingError("project_directory_staging_failed", (err as Error).message);
  }

  const stagedSourcePaths: string[] = [];
  const stagedHeaderPaths: string[] = [];
  const includeTreeCapacityState: IncludeTreeCapacityState = { fileCount: 0, totalBytes: 0 };
  const stagedDestinationRegistry: StagedDestinationRegistry = {
    byExactPath: new Map<string, string>(),
    byCaseFoldedPath: new Map<string, string>()
  };

  for (let i = 0; i < params.sourceFilePaths.length; i += 1) {
    const stagedRelativePath = params.sourceStagedRelativePaths[i];
    const sourceKind = params.manifestMode.kind === "gcc" ? params.manifestMode.sourceKinds[i] : "asm";
    const expectedExtension = sourceKind === "asm" ? ".s" : ".c";
    if (!isValidProjectRelativePath(stagedRelativePath, expectedExtension)) {
      throw new ProjectStagingError("source_staged_path_invalid", stagedRelativePath);
    }
    const sourceRealPath = await ensurePathInsideProjectRoot(
      projectRootReal,
      params.sourceFilePaths[i],
      "source_outside_project_root"
    );
    const stagedPath = resolveDestinationPath(
      stagedProjectDirectoryPath,
      stagedRelativePath,
      "destination_path_outside_staging_root"
    );
    await fs.mkdir(path.dirname(stagedPath), { recursive: true });
    try {
      await fs.copyFile(params.sourceFilePaths[i], stagedPath, fsSync.constants.COPYFILE_EXCL);
    } catch (err) {
      throw new ProjectStagingError("source_staging_failed", (err as Error).message);
    }
    registerStagedDestination({
      registry: stagedDestinationRegistry,
      destinationRelativePath: stagedRelativePath,
      sourceIdentity: sourceRealPath
    });
    stagedSourcePaths.push(stagedRelativePath);
  }

  for (let i = 0; i < params.headerFilePaths.length; i += 1) {
    const stagedRelativePath = params.headerStagedRelativePaths[i];
    if (!isValidProjectRelativePath(stagedRelativePath, ".h")) {
      throw new ProjectStagingError("header_staged_path_invalid", stagedRelativePath);
    }
    const headerRealPath = await ensurePathInsideProjectRoot(
      projectRootReal,
      params.headerFilePaths[i],
      "header_outside_project_root"
    );
    const stagedPath = resolveDestinationPath(
      stagedProjectDirectoryPath,
      stagedRelativePath,
      "destination_path_outside_staging_root"
    );
    await fs.mkdir(path.dirname(stagedPath), { recursive: true });
    try {
      await fs.copyFile(params.headerFilePaths[i], stagedPath, fsSync.constants.COPYFILE_EXCL);
    } catch (err) {
      throw new ProjectStagingError("header_staging_failed", (err as Error).message);
    }
    registerStagedDestination({
      registry: stagedDestinationRegistry,
      destinationRelativePath: stagedRelativePath,
      sourceIdentity: headerRealPath
    });
    stagedHeaderPaths.push(stagedRelativePath);
  }

  for (let i = 0; i < params.includeStagedRelativePaths.length; i += 1) {
    const includeDirectoryHostPath = params.includeDirectoryPaths[i];
    const stagedRelativePath = params.includeStagedRelativePaths[i];
    if (!isValidProjectRelativePath(stagedRelativePath)) {
      throw new ProjectStagingError("include_staged_path_invalid", stagedRelativePath);
    }
    const includeDirectoryRealPath = await ensurePathInsideProjectRoot(
      projectRootReal,
      includeDirectoryHostPath,
      "include_directory_outside_project_root"
    );
    let includeDirectoryStats: fsSync.Stats | undefined;
    try {
      const includeDirectoryLStat = await fs.lstat(includeDirectoryHostPath);
      if (includeDirectoryLStat.isSymbolicLink()) {
        throw new ProjectStagingError(
          "include_tree_symlink_rejected",
          normalizeAsManifestRelativePath(includeDirectoryHostPath)
        );
      }
      includeDirectoryStats = await fs.stat(includeDirectoryRealPath);
    } catch (err) {
      if (err instanceof ProjectStagingError) {
        throw err;
      }
      throw new ProjectStagingError("include_directory_not_directory", (err as Error).message);
    }
    if (!includeDirectoryStats?.isDirectory()) {
      throw new ProjectStagingError("include_directory_not_directory", includeDirectoryHostPath);
    }
    const stagedDirectoryPath = resolveDestinationPath(
      stagedProjectDirectoryPath,
      stagedRelativePath,
      "destination_path_outside_staging_root"
    );
    try {
      const includeStat = await fs.stat(stagedDirectoryPath);
      if (!includeStat.isDirectory()) {
        throw new ProjectStagingError("include_staged_path_not_directory", stagedRelativePath);
      }
    } catch (err) {
      if (err instanceof ProjectStagingError) {
        throw err;
      }
      await fs.mkdir(stagedDirectoryPath, { recursive: true });
    }
    await stageIncludeHeaderTree({
      projectRootReal,
      includeRootHostPath: includeDirectoryHostPath,
      includeRootRealPath: includeDirectoryRealPath,
      includeRootStagedRelativePath: stagedRelativePath,
      stagedProjectDirectoryPath,
      capacityState: includeTreeCapacityState,
      destinationRegistry: stagedDestinationRegistry
    });
  }

  const projectManifestPath = resolveDestinationPath(
    stagedProjectDirectoryPath,
    params.manifestBasename,
    "destination_path_outside_staging_root"
  );
  const projectManifestText = params.manifestMode.kind === "assembler"
    ? buildGuestAssemblerManifestText({
      assembler: params.manifestMode.assembler,
      sources: stagedSourcePaths,
      includes: params.includeStagedRelativePaths,
      defines: params.manifestMode.defineEntries,
      runProgram: "yes"
    })
    : buildGuestProjectManifestText(
      stagedSourcePaths,
      params.manifestMode.sourceKinds,
      stagedHeaderPaths,
      params.includeStagedRelativePaths,
      params.manifestMode.defineEntries,
      params.manifestMode.libraryNames,
      params.manifestMode.buildProfile,
      params.manifestMode.toolchain,
      params.manifestMode.assembler,
      params.manifestMode.executionPolicy ?? "build_and_run"
    );
  try {
    await fs.writeFile(projectManifestPath, projectManifestText, { encoding: "utf8", flag: "wx" });
  } catch (err) {
    throw new ProjectStagingError("project_manifest_staging_failed", (err as Error).message);
  }

  return {
    stagedProjectDirectoryPath,
    projectManifestPath,
    stagedSourcePaths,
    stagedHeaderPaths
  };
}
