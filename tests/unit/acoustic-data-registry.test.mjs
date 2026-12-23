import assert from "node:assert/strict";
import { mkdtemp, readFile, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import {
  RegistryError,
  buildProvenanceReport,
  downloadRegisteredBytes,
  fetchRegisteredAsset,
  gitBlobSha1,
  loadAndValidateRegistry,
  provenanceReportMarkdown,
  sealHoldoutManifest,
  sha256,
  validateRegistryDocument,
  verifyAssetBuffer,
} from "../../scripts/acoustic-data-registry.mjs";

const ROOT = path.resolve(import.meta.dirname, "../..");

async function fixtureDocuments() {
  return Promise.all([
    readJson("data/acoustic/registry.json"),
    readJson("data/acoustic/license-policy.json"),
    readJson("data/acoustic/development-splits.json"),
    readJson("data/acoustic/holdout/protocol.json"),
  ]);
}

async function readJson(relativePath) {
  return JSON.parse(await readFile(path.join(ROOT, relativePath), "utf8"));
}

test("the committed registry and sealed-access protocol validate", async () => {
  const result = await loadAndValidateRegistry();
  assert.equal(result.registry.sources[0].id, "salamander-tonejs-c4");
  assert.equal(result.holdout.repositoryContainsData, false);
  assert.equal(result.holdout.access.reveal, "one-shot-after-candidate-freeze");
});

test("the Salamander development grid uses only recorded pitches and ordinal layers", async () => {
  const [registry, , splits] = await fixtureDocuments();
  const source = registry.sources.find(item => item.id === "salamander-v3-flac");
  const validation = new Set(splits.roles.developmentValidation);
  const names = ["C", "D#", "F#", "A"];
  const hashes = new Set();
  for (let midi = 21; midi <= 108; midi += 3) {
    const pitch = names[(midi % 12) / 3] + (Math.floor(midi / 12) - 1);
    for (const layer of [3, 8, 13]) {
      const key = `n${midi}-v${layer}`;
      const asset = source.assets.find(entry => entry.id === key);
      assert.ok(validation.has(`${source.id}:${key}`));
      assert.equal(asset.fileName, `${pitch}v${layer}.flac`);
      assert.equal(decodeURIComponent(new URL(asset.url).pathname.split("/").at(-1)), asset.fileName);
      assert.equal(asset.commitPolicy, "never-commit");
      hashes.add(asset.integrity.sha256);
    }
  }
  assert.equal(hashes.size, 90);
});

test("Princeton DOI sources bind each recording to its own catalogued deposit", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const source = registry.sources.find(item => item.id === "bitklavier-grand-piano-bar");
  const url = source.assets[0].url;
  for (const invalid of [url.replace("r75s-9j74/36", "5d16-w750/389"), url.replace("/36/", "/36/../"), url + "?revision=latest"]) {
    source.assets[0].url = invalid;
    assert.throws(() => validateRegistryDocument(registry, policy, splits, holdout), /declared Princeton deposit/);
  }
  source.assets[0].url = url;
  source.origin.distributionCommit = "0".repeat(40);
  assert.throws(() => validateRegistryDocument(registry, policy, splits, holdout), /one reviewed Princeton deposit/);
});

test("Teldex master ranges and license records stay bound to the reviewed archive item", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const source = registry.sources.find(item => item.id === "ishizaka-teldex-microphones");
  const asset = source.assets.find(item => item.id === "mic-10");
  const origin = new URL(asset.url);
  const mirror = "https://media.archive.org/0" + origin.pathname.replace("/download/", "/items/");
  const range = `bytes 0-${asset.expectedBytes - 1}/${asset.byteRange.totalBytes}`;
  const seen = [];
  const response = await fetchRegisteredAsset(source.id, asset, async (url, options) => {
    seen.push(url);
    assert.equal(options.headers.Range, `bytes=0-${asset.expectedBytes - 1}`);
    if (url === asset.url) return Response.redirect(mirror);
    assert.equal(options.redirect, "error");
    return new Response("prefix", { status: 206, headers: { "Content-Range": range } });
  });
  assert.deepEqual(seen, [asset.url, mirror]);
  assert.equal(await response.text(), "prefix");
  for (const changed of [mirror.replace("media.archive.org", "other.example"), mirror.replace("Mic%2010", "Mic%2011")]) {
    await assert.rejects(fetchRegisteredAsset(source.id, asset, async () => Response.redirect(changed)),
      /does not identify the registered file/);
  }
  source.origin.distributionItem += "-other";
  assert.throws(() => validateRegistryDocument(registry, policy, splits, holdout), /reviewed publisher and mirror/);
});

const clock = Date.UTC(2026, 11, 13, 9);
const fixtureBytes = Buffer.from("license evidence");
const testAsset = {
  id: "license",
  url: "https://example.invalid/private-url",
  expectedBytes: fixtureBytes.length,
  integrity: { value: gitBlobSha1(fixtureBytes), sha256: sha256(fixtureBytes) },
};

function limited(retryAfter, date) {
  const headers = new Headers();
  if (retryAfter !== undefined) headers.set("Retry-After", retryAfter);
  if (date !== undefined) headers.set("Date", date);
  return new Response("private-body", { status: 429, headers });
}

function downloadSequence(responses, asset = testAsset) {
  const waits = [];
  const requests = [];
  const fetchImpl = async (url, options) => {
    const response = responses[requests.length];
    requests.push({ url, options });
    assert.ok(response, "unexpected request");
    if (response instanceof Error) throw response;
    return response;
  };
  const download = async () => {
    const bytes = await downloadRegisteredBytes("fixture", asset, fetchImpl, async ms => waits.push(ms));
    verifyAssetBuffer("fixture", asset, bytes);
    return bytes;
  };
  return { download, waits, requests };
}

test("HTTP 429 retries once after the requested delay or a conservative minute, then verifies the asset", async t => {
  t.mock.method(Date, "now", () => clock);
  const warnings = [];
  t.mock.method(console, "warn", message => warnings.push(message));
  for (const [header, date, expectedWait] of [
    [undefined, undefined, 60_000],
    ["0", undefined, 1000],
    ["007", undefined, 7000],
    ["120", undefined, 120_000],
    [new Date(clock + 35_000).toUTCString(), undefined, 35_000],
    [new Date(clock - 1000).toUTCString(), undefined, 1000],
    [new Date(clock + 35_000).toUTCString(), new Date(clock - 2000).toUTCString(), 37_000],
  ]) {
    const first = limited(header, date);
    const { download, waits, requests } = downloadSequence([first, new Response(fixtureBytes)]);
    assert.deepEqual(await download(), fixtureBytes);
    assert.ok(first.bodyUsed);
    assert.deepEqual(waits, [expectedWait]);
    assert.deepEqual(requests.map(r => r.url), [testAsset.url, testAsset.url]);
    assert.notEqual(requests[0].options.signal, requests[1].options.signal);
    assert.match(warnings.at(-1), new RegExp(`fixture:license HTTP 429 .* ${expectedWait} ms`));
  }
  assert.doesNotMatch(warnings.join("\n"), /private-|https:/);
});

test("a malformed or over-budget Retry-After stops before another request", async t => {
  t.mock.method(Date, "now", () => clock);
  for (const header of ["", "private-header", "-5", "1.5", "5, 20", "2026-12-13", "121", "9".repeat(500),
    new Date(clock + 121_000).toUTCString()]) {
    const { download, waits, requests } = downloadSequence([limited(header)]);
    await assert.rejects(download, error => {
      assert.equal(error.code, "DOWNLOAD_FAILED");
      assert.match(error.message, /HTTP 429 Retry-After (?:is invalid|exceeds 120 seconds)/);
      assert.doesNotMatch(error.message, /private-|https:/);
      return true;
    });
    assert.equal(requests.length, 1);
    assert.deepEqual(waits, []);
  }
});

test("a repeat 429 is terminal and rate limits share the three-attempt ceiling with temporary failures", async t => {
  t.mock.method(console, "warn", () => {});
  const unavailable = () => new Response(null, { status: 503 });
  const timeout = () => new DOMException("private-timeout", "TimeoutError");
  for (const [responses, expectedWaits, error] of [
    [[limited("9"), limited("1")], [9000], /after 2 attempts \(HTTP 429\)/],
    [[timeout(), limited("9"), unavailable()], [1000, 9000], /after 3 attempts \(HTTP 503\)/],
    [[unavailable(), timeout(), limited("9")], [1000, 2000], /after 3 attempts \(HTTP 429\)/],
    [[limited("7"), new Response(null, { status: 403 })], [7000], /HTTP 403/],
  ]) {
    const { download, waits, requests } = downloadSequence(responses);
    await assert.rejects(download, error);
    assert.deepEqual(waits, expectedWaits);
    assert.equal(requests.length, responses.length);
  }
});

test("a 429 retry cannot waive checksums, size or exact range validation", async t => {
  t.mock.method(console, "warn", () => {});
  for (const [asset, response, expected] of [
    [testAsset, new Response(Buffer.alloc(fixtureBytes.length)), /git-sha1 changed/],
    [{ ...testAsset, integrity: { ...testAsset.integrity, sha256: "0".repeat(64) } }, new Response(fixtureBytes), /sha256 changed/],
    [testAsset, new Response(fixtureBytes.subarray(1)), /byte length changed/],
    [testAsset, new Response(Buffer.alloc(fixtureBytes.length + 1)), /exceeds registered byte count/],
    [{ ...testAsset, byteRange: { start: 10, totalBytes: 100 } }, new Response(fixtureBytes), /registered source byte range/],
  ]) {
    const { download, waits, requests } = downloadSequence([limited("5"), response], asset);
    await assert.rejects(download, expected);
    assert.deepEqual(waits, [5000]);
    assert.equal(requests.length, 2);
    assert.deepEqual(requests[0].options.headers, requests[1].options.headers);
  }
});

test("a throttled Teldex mirror retries from the pinned URL even if cancelling its error body times out", async t => {
  t.mock.method(console, "warn", () => {});
  const [registry] = await fixtureDocuments();
  const source = registry.sources.find(item => item.id === "ishizaka-teldex-microphones");
  const mic = source.assets.find(item => item.id === "mic-10");
  const asset = { ...mic, expectedBytes: fixtureBytes.length, integrity: testAsset.integrity };
  const mirror = "https://media.archive.org/0" + new URL(asset.url).pathname.replace("/download/", "/items/");
  const body = new ReadableStream({
    cancel() { throw new DOMException("cancel timed out", "TimeoutError"); },
  });
  const { download, waits, requests } = downloadSequence([
    Response.redirect(mirror),
    new Response(body, { status: 429, headers: { "Retry-After": "20" } }),
    Response.redirect(mirror),
    new Response(fixtureBytes, { status: 206, headers: {
      "Content-Range": `bytes 0-${fixtureBytes.length - 1}/${asset.byteRange.totalBytes}`,
    } }),
  ], asset);
  assert.deepEqual(await download(), fixtureBytes);
  assert.deepEqual(waits, [20_000]);
  assert.deepEqual(requests.map(r => r.url), [asset.url, mirror, asset.url, mirror]);
  assert.ok(requests.every(r => r.options.headers.Range === `bytes=0-${fixtureBytes.length - 1}`));
});

test("the dry key archive is a full, calibration-only file in its own deposit", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const source = registry.sources.find(item => item.id === "qmul-disklavier-88");
  const archive = source.assets.find(item => item.id === "dry-88");
  assert.equal(archive.role, "calibration");
  assert.ok(splits.roles.calibration.includes(source.id + ":" + archive.id));
  assert.equal(archive.byteRange, undefined);
  const url = archive.url;
  for (const invalid of [url + "?bytes=1-99", url.replace("v96", "v80"), url.replace("3242149", "3237929")]) {
    archive.url = invalid;
    assert.throws(() => validateRegistryDocument(registry, policy, splits, holdout), /declared Zenodo deposit/);
  }
});

test("Zenodo ranges stay within the reviewed file for their own deposit", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const source = registry.sources.find(item => item.id === "plath-concert-grand-c4");
  const entry = source.assets.find(asset => asset.kind === "zip-entry");
  const url = entry.url;
  for (const invalid of [url.replace("3271370", "3242149"), url.replace("Data.zip", "IMG_0001.JPG")]) {
    entry.url = invalid;
    assert.throws(() => validateRegistryDocument(registry, policy, splits, holdout), /declared Zenodo deposit/);
  }
  const { start } = entry.byteRange;
  const end = start + entry.expectedBytes - 1;
  for (const range of [`${start + 1}-${end}`, `${start}-${end - 1}`]) {
    entry.url = url.replace(/bytes=.*/, `bytes=${range}`);
    assert.throws(() => validateRegistryDocument(registry, policy, splits, holdout), /registered source byte range/);
  }
  entry.url = url;
  delete entry.byteRange;
  assert.throws(() => validateRegistryDocument(registry, policy, splits, holdout), /registered source byte range/);
});

test("Git blob integrity detects byte changes", async () => {
  const [registry] = await fixtureDocuments();
  const asset = registry.sources[0].assets[0];
  const buffer = Buffer.from("fixture");
  assert.equal(gitBlobSha1(buffer), "001f1993905d81b471eeaa840432cf35aedaea61");
  assert.throws(() => verifyAssetBuffer(registry.sources[0].id, asset, buffer), (error) => error instanceof RegistryError && error.code === "INTEGRITY_MISMATCH");
});

test("missing attribution and unknown licenses fail closed", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const missingAttribution = structuredClone(registry);
  missingAttribution.sources[0].license.attribution = "";
  assert.throws(() => validateRegistryDocument(missingAttribution, policy, splits, holdout), /attribution is required/);
  const unknownLicense = structuredClone(registry);
  unknownLicense.sources[0].license.spdx = "Custom-Maybe";
  assert.throws(() => validateRegistryDocument(unknownLicense, policy, splits, holdout), /unknown or ambiguous license/);
});

test("license policy rules validate field types and fitting-policy enums before use", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const malformed = structuredClone(policy);
  malformed.licenses["CC-BY-NC-4.0"].commercialUse = "false";
  delete malformed.licenses["CC-BY-NC-4.0"].modelParameterFitting;
  assert.throws(
    () => validateRegistryDocument(registry, malformed, splits, holdout),
    /commercialUse must be boolean|modelParameterFitting must be a supported policy value/,
  );
});

test("asset URLs must match the declared distribution repository and commit", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const wrongCommit = structuredClone(registry);
  wrongCommit.sources[0].origin.distributionCommit = "0".repeat(40);
  assert.throws(
    () => validateRegistryDocument(wrongCommit, policy, splits, holdout),
    /URL commit .* does not match declared/,
  );
  const wrongRepository = structuredClone(registry);
  wrongRepository.sources[0].origin.distributionRepository = "other/project";
  assert.throws(
    () => validateRegistryDocument(wrongRepository, policy, splits, holdout),
    /URL repository .* does not match declared/,
  );
});

test("non-commercial and uncleared share-alike sources cannot enter product fitting", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const nonCommercial = structuredClone(registry);
  nonCommercial.sources[0].license.spdx = "CC-BY-NC-SA-4.0";
  assert.throws(() => validateRegistryDocument(nonCommercial, policy, splits, holdout), /non-commercial license|isolates this source/);
  const shareAlike = structuredClone(registry);
  shareAlike.sources[0].license.spdx = "CC-BY-SA-4.0";
  assert.throws(() => validateRegistryDocument(shareAlike, policy, splits, holdout), /requires registered legal clearance/);
});

test("inspectable splits cannot contain unknown, mismatched, or duplicate assets", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const duplicate = structuredClone(splits);
  duplicate.roles.developmentValidation.push("salamander-tonejs-c4:c4-mp3");
  assert.throws(() => validateRegistryDocument(registry, policy, duplicate, holdout), /assigned to developmentValidation|more than one inspectable split/);
});

test("license evidence must be an independently checksummed text asset", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const wrongEvidence = structuredClone(registry);
  wrongEvidence.sources[0].license.evidenceAssetId = "c4-mp3";
  assert.throws(() => validateRegistryDocument(wrongEvidence, policy, splits, holdout), /license evidence must be a text asset/);
});

test("holdout protocol rejects committed locators or developer access", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const exposed = structuredClone(holdout);
  exposed.repositoryContainsLocators = true;
  exposed.access.deniedActors = ["automation-agents"];
  assert.throws(() => validateRegistryDocument(registry, policy, splits, exposed), /locators must remain outside|deny developers/);
});

test("sealing binds candidate bytes and publishes commitments only", async () => {
  const temp = await mkdtemp(path.join(os.tmpdir(), "moonlight-holdout-"));
  const manifestPath = path.join(temp, "private-manifest.json");
  const manifestNoncePath = path.join(temp, "manifest-nonce.bin");
  const candidateArtifactPath = path.join(temp, "candidate-001.mlpiano");
  const metricPlanPath = path.join(temp, "metric-plan.json");
  const outputPath = path.join(temp, "commitment.json");
  await writeFile(manifestPath, '{"secretAsset":"never-publish.wav","label":"fail"}\n');
  await writeFile(manifestNoncePath, Buffer.alloc(32, 0x5a));
  await writeFile(candidateArtifactPath, "frozen-candidate-bytes-v1\n");
  await writeFile(metricPlanPath, JSON.stringify({
    schemaVersion: 1,
    metrics: [{ id: "spectral-distance", threshold: 0.1 }],
    statisticalMethod: "predeclared aggregate comparison",
    failureCriteria: "fail if any metric exceeds its threshold",
  }));
  const receipt = await sealHoldoutManifest({
    manifestPath,
    manifestNoncePath,
    candidateId: "candidate-001",
    candidateArtifactPath,
    metricPlanPath,
    outputPath,
    custodian: "independent-reviewer",
  });
  const published = await readFile(outputPath, "utf8");
  assert.equal(receipt.candidateId, "candidate-001");
  assert.match(published, /candidateArtifactSha256/);
  assert.match(published, /manifestCommitmentSha256/);
  assert.doesNotMatch(published, /never-publish|spectral-distance|frozen-candidate-bytes|"label"|manifest-nonce/);

  await writeFile(candidateArtifactPath, "rebuilt-candidate-bytes-v2\n");
  const rebuiltOutput = path.join(temp, "rebuilt-commitment.json");
  const rebuilt = await sealHoldoutManifest({
    manifestPath,
    manifestNoncePath,
    candidateId: "candidate-001",
    candidateArtifactPath,
    metricPlanPath,
    outputPath: rebuiltOutput,
    custodian: "independent-reviewer",
  });
  assert.notEqual(rebuilt.candidateArtifactSha256, receipt.candidateArtifactSha256);

  const inRepoManifest = path.join(ROOT, "work-would-be-private.json");
  await assert.rejects(
    () => sealHoldoutManifest({
      manifestPath: inRepoManifest,
      manifestNoncePath,
      candidateId: "candidate-002",
      candidateArtifactPath,
      metricPlanPath,
      outputPath,
      custodian: "reviewer",
    }),
    /must live outside the repository/,
  );
});

test("a tampered ingestion receipt cannot enter a provenance report", async () => {
  const temp = await mkdtemp(path.join(os.tmpdir(), "moonlight-receipt-"));
  const [registry] = await fixtureDocuments();
  const source = registry.sources[0];
  await writeFile(path.join(temp, `${source.id}.json`), `${JSON.stringify({
    schemaVersion: 1,
    sourceId: source.id,
    sourceStatus: source.status,
    distributionCommit: source.origin.distributionCommit,
    license: source.license.spdx,
    attribution: source.license.attribution,
    rawCommitPolicy: "never-commit",
    assets: source.assets.map((asset) => ({
      assetId: asset.id,
      role: asset.role,
      expectedBytes: asset.expectedBytes,
      actualBytes: asset.expectedBytes,
      gitSha1: asset.integrity.value,
      sha256: "0".repeat(64),
    })),
  }, null, 2)}
`);
  await assert.rejects(() => buildProvenanceReport({ receiptsDirectory: temp }), /does not prove the registered bytes/);
});

test("CI guards every indexed raw asset and validates pushes to main", async () => {
  const workflow = await readFile(path.join(ROOT, ".github/workflows/acoustic-data-registry.yml"), "utf8");
  assert.match(workflow, /- main/);
  assert.match(workflow, /git ls-files -- work\/acoustic-data\/raw/);
});

test("calibration rejects research-only or non-fitting evidence", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const restricted = structuredClone(registry);
  restricted.sources[0].status = "research-only";
  restricted.sources[0].license.spdx = "CC-BY-NC-4.0";
  restricted.sources[0].permittedUse.commercial = false;
  restricted.sources[0].permittedUse.modelParameterFitting = false;
  assert.throws(
    () => validateRegistryDocument(restricted, policy, splits, holdout),
    /cannot enter calibration without product-eligible commercial fitting permission/,
  );
});

test("holdout permitted actors are custodian-only and disjoint from denied actors", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const contradictory = structuredClone(holdout);
  contradictory.access.permittedActors.push("developers");
  assert.throws(
    () => validateRegistryDocument(registry, policy, splits, contradictory),
    /permittedActors must contain only release-gate-custodian|must be disjoint/,
  );
});

test("source IDs and asset filenames cannot escape the acoustic work directory", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const badId = structuredClone(registry);
  badId.sources[0].id = "../../../escape";
  badId.sources[0].assets[0].id = "c4-mp3";
  const badSplits = structuredClone(splits);
  badSplits.roles.calibration = ["../../../escape:c4-mp3"];
  assert.throws(
    () => validateRegistryDocument(badId, policy, badSplits, holdout),
    /id must be a safe single path segment/,
  );

  const badFile = structuredClone(registry);
  badFile.sources[0].assets[0].fileName = "../../../../package.json";
  assert.throws(
    () => validateRegistryDocument(badFile, policy, splits, holdout),
    /fileName must be a basename confined to the source raw directory/,
  );
});

test("share-alike product fitting requires a matching checksummed clearance record", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const shareAlike = structuredClone(registry);
  shareAlike.sources[0].license.spdx = "CC-BY-SA-4.0";
  shareAlike.sources[0].license.clearanceId = "clearance-salamander";
  assert.throws(
    () => validateRegistryDocument(shareAlike, policy, splits, holdout),
    /requires registered legal clearance/,
  );

  const clearances = {
    schemaVersion: 1,
    clearances: [{
      id: "clearance-salamander",
      sourceId: "salamander-tonejs-c4",
      licenseSpdx: "CC-BY-SA-4.0",
      status: "approved-for-product-model-fitting",
      reviewer: "independent-legal-review",
      decidedAt: "2026-09-07",
      evidenceSha256: "a".repeat(64),
    }],
  };
  assert.doesNotThrow(
    () => validateRegistryDocument(shareAlike, policy, splits, holdout, clearances),
  );
});

test("holdout sealing rejects weak nonce and incomplete metric plans", async () => {
  const temp = await mkdtemp(path.join(os.tmpdir(), "moonlight-holdout-invalid-"));
  const manifestPath = path.join(temp, "private-manifest.json");
  const manifestNoncePath = path.join(temp, "manifest-nonce.bin");
  const candidateArtifactPath = path.join(temp, "candidate.mlpiano");
  const metricPlanPath = path.join(temp, "metric-plan.json");
  const outputPath = path.join(temp, "commitment.json");
  await writeFile(manifestPath, '{"private":true}');
  await writeFile(manifestNoncePath, "too-short");
  await writeFile(candidateArtifactPath, "candidate");
  await writeFile(metricPlanPath, '{"schemaVersion":1,"metrics":[]}');

  await assert.rejects(
    () => sealHoldoutManifest({
      manifestPath,
      manifestNoncePath,
      candidateId: "candidate-weak",
      candidateArtifactPath,
      metricPlanPath,
      outputPath,
      custodian: "release-gate-custodian",
    }),
    /nonce must contain at least 32 bytes/,
  );

  await writeFile(manifestNoncePath, Buffer.alloc(32, 0x42));
  await assert.rejects(
    () => sealHoldoutManifest({
      manifestPath,
      manifestNoncePath,
      candidateId: "candidate-bad-plan",
      candidateArtifactPath,
      metricPlanPath,
      outputPath,
      custodian: "release-gate-custodian",
    }),
    /metric plan must freeze metrics, thresholds, statisticalMethod, and failureCriteria/,
  );
});

test("CI is validation-only and ingests every applicable registered source", async () => {
  const workflow = await readFile(path.join(ROOT, ".github/workflows/acoustic-data-registry.yml"), "utf8");
  const packageJson = JSON.parse(await readFile(path.join(ROOT, "package.json"), "utf8"));
  assert.equal(packageJson.scripts["acoustic:ingest:all"], "node scripts/acoustic-data-registry.mjs ingest-all --output work/acoustic-data");
  assert.match(workflow, /npm run acoustic:ingest:all/);
  assert.match(workflow, /permissions:\s*\n\s*contents: read/);
  assert.doesNotMatch(workflow, /git push|apply-acoustic-round2|contents: write/);
});

test("the provenance report is attachable without exposing raw data", async () => {
  const temp = await mkdtemp(path.join(os.tmpdir(), "moonlight-report-"));
  const report = await buildProvenanceReport({ receiptsDirectory: temp });
  const markdown = provenanceReportMarkdown(report);
  assert.match(markdown, /Salamander Grand Piano C4 reference probe/);
  assert.match(markdown, /CC-BY-3.0/);
  assert.match(markdown, /external-custodian/);
  assert.doesNotMatch(markdown, /private-manifest|outer.*\.wav/i);
});

test("university originals are confined to the registered Vienna dataset and exact asset URLs", async () => {
  const [registry, policy, splits, holdout] = await fixtureDocuments();
  const source = registry.sources.find((entry) => entry.id === "vienna-4x22-chopin-op38-p01");
  const recording = source.assets.find((asset) => asset.id === "recording");
  const original = recording.url;
  recording.url += "?edition=other";
  assert.throws(() => validateRegistryDocument(registry, policy, splits, holdout), /URL must use HTTPS/);
  recording.url = original;
  source.origin.canonicalUrl = "https://doi.org/10.0000/other";
  assert.throws(() => validateRegistryDocument(registry, policy, splits, holdout), /URL must use HTTPS/);
});
