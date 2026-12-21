import test from "node:test";
import assert from "node:assert/strict";
import * as fs from "node:fs/promises";
import * as path from "node:path";

test("host os4tb exposes project-build-only subcommand and node entrypoint", async () => {
  const source = await fs.readFile(path.resolve(__dirname, "../../../host/os4tb"), "utf8");
  assert.match(source, /project-build-only/);
  assert.match(source, /projectBuildOnlyCli\.js/);
  assert.match(source, /cmd_project_build_only/);
});
