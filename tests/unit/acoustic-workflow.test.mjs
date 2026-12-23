import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import test from "node:test";

const ROOT = path.resolve(import.meta.dirname, "../..");

test("a later license failure cannot discard or certify the Disklavier measurements", async () => {
  const workflow = await readFile(path.join(ROOT, ".github/workflows/acoustic-analysis.yml"), "utf8");
  const uploads = workflow.split("      - uses: actions/upload-artifact@v4");
  assert.equal(uploads.length, 4);
  const [before, partial, timing, complete] = uploads;
  for (const source of ["qmul-disklavier-pedalling", "qmul-disklavier-repetitions"]) {
    assert.ok(before.includes(`acoustic-data-registry.mjs ingest --source ${source}`));
  }
  assert.match(before, /for repetition in c4-v96 c2-v96 c7-v96 c4-v49 c4-v80; do/);
  assert.match(before, /tools\.acoustics\.disklavier_repetitions .*--isolated-raw/);
  assert.match(before, /git rev-parse HEAD/);
  assert.match(before, /git diff --cached --exit-code/);
  assert.match(before, /git ls-files -- work\/acoustic-data\/raw/);
  const scoped = partial.split("      - name:")[0];
  assert.ok(scoped.includes("disklavier-repetitions-${{ github.sha }}"));
  assert.deepEqual(scoped.split("path: |")[1].split("if-no-files-found:")[0].trim().split(/\s+/), [
    "work/acoustic-analysis/source-revision.txt",
    "work/acoustic-analysis/reference-disklavier-repetitions*.json",
  ]);
  assert.match(scoped, /if-no-files-found: error/);
  assert.match(partial, /python3 -m tools\.acoustics\.disklavier_timing/);
  assert.match(partial, /git diff --exit-code/);
  const timingUpload = timing.split("      - name:")[0];
  assert.ok(timingUpload.includes("disklavier-timing-${{ github.sha }}"));
  assert.deepEqual(timingUpload.split("path: |")[1].split("if-no-files-found:")[0].trim().split(/\s+/), [
    "work/acoustic-analysis/source-revision.txt",
    "work/acoustic-analysis/reference-disklavier-timing.json",
    "work/acoustic-analysis/reference-disklavier-timing.md",
  ]);
  assert.match(timingUpload, /if-no-files-found: error/);
  assert.match(timing, /ingest --source ishizaka-teldex-microphones/);
  assert.match(timing, /python3 -m tools\.acoustics\.teldex/);
  assert.match(timing, /git diff --exit-code/);
  assert.ok(complete.includes("acoustic-analysis-${{ github.sha }}"));
  assert.doesNotMatch(workflow, /continue-on-error:|always\(\)/);
});

test("acoustic workflows never rewrite or push the checked-out source", async () => {
  for (const name of ["acoustic-analysis", "acoustic-data-registry"]) {
    const text = await readFile(path.join(ROOT, `.github/workflows/${name}.yml`), "utf8");
    assert.match(text, /contents: read/);
    assert.match(text, /persist-credentials: false/);
    assert.match(text, /git diff --exit-code/);
    assert.doesNotMatch(text, /contents: write|git push|git commit|git add -A|apply-acoustic-round2|acoustic-round2\.part/);
    assert.ok(text.includes(`${name === "acoustic-analysis" ? "acoustic-analysis" : "acoustic-provenance"}-\${{ github.sha }}`));
    assert.doesNotMatch(text, /github\.event\.pull_request\.head\.sha/);
  }
  const names = await readdir(path.join(ROOT, ".github/scripts")).catch((error) => {
    if (error.code === "ENOENT") return [];
    throw error;
  });
  assert.ok(names.every((name) => !name.startsWith("acoustic-round2.") && name !== "apply-acoustic-round2.py"));
});

test("workflows retain integrity, application and acoustic estimator gates", async () => {
  const registry = await readFile(path.join(ROOT, ".github/workflows/acoustic-data-registry.yml"), "utf8");
  const analysis = await readFile(path.join(ROOT, ".github/workflows/acoustic-analysis.yml"), "utf8");
  for (const [workflow, command] of [[registry, "npm run acoustic:ingest:all"], [registry, "npm run acoustic:report"],
    [analysis, "python3 -m tools.acoustics.teldex"]]) {
    const step = workflow.split(/\n      - /).find(part => part.includes(command));
    assert.ok(step?.includes('MOONLIGHT_TELDEX_RECORD: "1"'), command);
  }
  for (const command of ["npm test", "npm run lint", "npm run build", "npm run acoustic:validate", "npm run acoustic:ingest:all", "npm run acoustic:report"]) {
    assert.ok(registry.includes(command), command);
  }
  for (const command of ["unittest discover -s tests/acoustics", "tools.acoustics.fixtures", "--rendered-rate 96000", "scripts/prepare-acoustic-analysis.mjs --case salamander-c4-reference", "git ls-files -- work/acoustic-data/raw"]) {
    assert.ok(analysis.includes(command), command);
  }
  const { scripts } = JSON.parse(await readFile(path.join(ROOT, "package.json"), "utf8"));
  for (const text of [registry, analysis]) {
    for (const match of text.matchAll(/npm run ([\w:-]+)/g)) {
      assert.equal(typeof scripts[match[1]], "string", `undefined npm script: ${match[1]}`);
    }
  }
});
