import * as path from "node:path";

export interface ProjectManifestCandidate {
  projectDirectory: string;
  manifestPath: string;
}

export type SelectProjectManifestReason =
  | "ok"
  | "no_project_manifest"
  | "ambiguous_project_manifest";

export interface SelectProjectManifestResult {
  reason: SelectProjectManifestReason;
  selected?: ProjectManifestCandidate;
}

function isInside(root: string, candidate: string): boolean {
  const relative = path.relative(root, candidate);
  return relative === "" || (!relative.startsWith("..") && !path.isAbsolute(relative));
}

export function selectProjectManifestCandidate(
  candidates: ProjectManifestCandidate[],
  activeFilePath?: string
): SelectProjectManifestResult {
  if (candidates.length === 0) {
    return { reason: "no_project_manifest" };
  }
  if (candidates.length === 1) {
    return { reason: "ok", selected: candidates[0] };
  }
  if (!activeFilePath) {
    return { reason: "ambiguous_project_manifest" };
  }

  const matches = candidates.filter((candidate) => isInside(candidate.projectDirectory, activeFilePath));
  if (matches.length === 1) {
    return { reason: "ok", selected: matches[0] };
  }
  return { reason: "ambiguous_project_manifest" };
}

export interface ProjectCommandScopedSettings {
  gccProjectBuildRunPayloadName?: string;
  gccBuildRunPayloadName?: string;
  generatedRequestDirectory?: string;
  gccBuildRunTimeoutSeconds?: number;
}

export interface ProjectCommandSettingsDefaults {
  defaultPayloadName: string;
  defaultTimeoutSeconds: number;
}

export interface ResolvedProjectCommandSettings {
  payloadName: string;
  generatedRequestDirectory: string;
  timeoutSeconds: number;
}

export function resolveProjectCommandSettings(
  scoped: ProjectCommandScopedSettings,
  defaults: ProjectCommandSettingsDefaults
): ResolvedProjectCommandSettings {
  return {
    payloadName: (scoped.gccProjectBuildRunPayloadName ?? "").trim() || defaults.defaultPayloadName,
    generatedRequestDirectory: (scoped.generatedRequestDirectory ?? "").trim(),
    timeoutSeconds: scoped.gccBuildRunTimeoutSeconds ?? defaults.defaultTimeoutSeconds
  };
}
