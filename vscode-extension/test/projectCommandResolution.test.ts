import test from "node:test";
import assert from "node:assert/strict";
import {
  resolveProjectCommandSettings,
  selectProjectManifestCandidate,
  type ProjectManifestCandidate
} from "../src/projectCommandResolution";

function candidate(root: string): ProjectManifestCandidate {
  return {
    projectDirectory: root,
    manifestPath: `${root}/.os4tb-project`
  };
}

test("workspace project payload overrides unrelated single-file payload key", () => {
  const resolved = resolveProjectCommandSettings(
    {
      gccProjectBuildRunPayloadName: "os4tb_gcc_project_build_run_adapter_buildonly_rc3",
      gccBuildRunPayloadName: "legacy_single_file_payload"
    },
    {
      defaultPayloadName: "os4tb_gcc_project_build_run_adapter",
      defaultTimeoutSeconds: 180
    }
  );
  assert.equal(resolved.payloadName, "os4tb_gcc_project_build_run_adapter_buildonly_rc3");
});

test("project command payload does not inherit gccBuildRunPayloadName", () => {
  const resolved = resolveProjectCommandSettings(
    {
      gccBuildRunPayloadName: "legacy_single_file_payload"
    },
    {
      defaultPayloadName: "os4tb_gcc_project_build_run_adapter",
      defaultTimeoutSeconds: 180
    }
  );
  assert.equal(resolved.payloadName, "os4tb_gcc_project_build_run_adapter");
});

test("single matching root is selected deterministically", () => {
  const result = selectProjectManifestCandidate(
    [candidate("/work/canonical"), candidate("/work/other")],
    "/work/canonical/src/main.c"
  );
  assert.equal(result.reason, "ok");
  assert.equal(result.selected?.projectDirectory, "/work/canonical");
});

test("single workspace candidate is selected regardless of unrelated active editor", () => {
  const result = selectProjectManifestCandidate(
    [candidate("/work/canonical")],
    "/tmp/notes/scratch.txt"
  );
  assert.equal(result.reason, "ok");
  assert.equal(result.selected?.projectDirectory, "/work/canonical");
});

test("ambiguous multi-root selection fails closed without active file", () => {
  const result = selectProjectManifestCandidate([
    candidate("/work/canonical"),
    candidate("/work/other")
  ]);
  assert.equal(result.reason, "ambiguous_project_manifest");
});

test("ambiguous multi-root selection fails closed with unrelated active file", () => {
  const result = selectProjectManifestCandidate(
    [candidate("/work/canonical"), candidate("/work/other")],
    "/tmp/scratch/main.c"
  );
  assert.equal(result.reason, "ambiguous_project_manifest");
});

test("project request directory is honored", () => {
  const resolved = resolveProjectCommandSettings(
    {
      generatedRequestDirectory: "/tmp/canonical/.os4tb-requests"
    },
    {
      defaultPayloadName: "os4tb_gcc_project_build_run_adapter",
      defaultTimeoutSeconds: 180
    }
  );
  assert.equal(resolved.generatedRequestDirectory, "/tmp/canonical/.os4tb-requests");
});

test("project timeout override is honored", () => {
  const resolved = resolveProjectCommandSettings(
    {
      gccBuildRunTimeoutSeconds: 4200
    },
    {
      defaultPayloadName: "os4tb_gcc_project_build_run_adapter",
      defaultTimeoutSeconds: 180
    }
  );
  assert.equal(resolved.timeoutSeconds, 4200);
});

test("build-only and build-and-run modes share the same resolved project settings", () => {
  const scoped = {
    gccProjectBuildRunPayloadName: "os4tb_gcc_project_build_run_adapter_buildonly_rc3",
    generatedRequestDirectory: "/tmp/canonical/.os4tb-requests",
    gccBuildRunTimeoutSeconds: 4200
  };
  const defaults = {
    defaultPayloadName: "os4tb_gcc_project_build_run_adapter",
    defaultTimeoutSeconds: 180
  };
  const buildOnly = resolveProjectCommandSettings(scoped, defaults);
  const buildAndRun = resolveProjectCommandSettings(scoped, defaults);
  assert.deepEqual(buildOnly, buildAndRun);
});

test("defaults remain valid fallback when project settings are absent", () => {
  const resolved = resolveProjectCommandSettings(
    {},
    {
      defaultPayloadName: "os4tb_gcc_project_build_run_adapter",
      defaultTimeoutSeconds: 180
    }
  );
  assert.equal(resolved.payloadName, "os4tb_gcc_project_build_run_adapter");
  assert.equal(resolved.generatedRequestDirectory, "");
  assert.equal(resolved.timeoutSeconds, 180);
});
