import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import {
  buildProvenanceReport, downloadRegisteredBytes, gitBlobSha1, ingestAllSources, ingestSource,
  loadAndValidateRegistry, sha256, verifyAssetBuffer,
} from "../../scripts/acoustic-data-registry.mjs";

async function setup(t, sourceCount = 1) {
  const root = await mkdtemp(path.join(os.tmpdir(), "acoustic-io-test-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const documents = await loadAndValidateRegistry();
  const registry = structuredClone(documents.registry);
  const splits = structuredClone(documents.splits);
  const bytes = Buffer.from("controlled fixture bytes");
  const template = registry.sources[0];
  registry.sources = Array.from({ length: sourceCount }, (_, index) => {
    const source = structuredClone(template);
    source.id = `fixture-${index}`;
    for (const asset of source.assets) {
      asset.expectedBytes = bytes.length;
      asset.integrity = { algorithm: "git-sha1", value: gitBlobSha1(bytes), sha256: sha256(bytes) };
    }
    return source;
  });
  splits.roles.developmentValidation = [];
  splits.roles.crossPianoValidation = [];
  splits.roles.calibration = registry.sources.map((source) => `${source.id}:c4-mp3`);
  const registryOptions = {};
  for (const [key, document] of [
    ["registry", registry], ["policy", documents.policy], ["splits", splits], ["holdout", documents.holdout],
  ]) {
    registryOptions[`${key}Path`] = path.join(root, `${key}.json`);
    await writeFile(registryOptions[`${key}Path`], JSON.stringify(document));
  }
  return { root, bytes, registry, splits, registryOptions, outputRoot: path.join(root, "output") };
}

test("ingestion is repeatable but does not silently repair tampered cached bytes", async (t) => {
  const setupData = await setup(t);
  const options = { ...setupData, fetchImpl: async () => new Response(setupData.bytes) };
  const first = await ingestAllSources(options);
  const second = await ingestAllSources(options);
  assert.deepEqual(first, second);
  const raw = path.join(setupData.outputRoot, "raw/fixture-0/C4.mp3");
  const changed = Buffer.from(setupData.bytes);
  changed[0] ^= 1;
  await writeFile(raw, changed);
  await assert.rejects(() => ingestAllSources(options), /existing ingestion bytes changed/);
  assert.deepEqual(await readFile(raw), changed);
});

test("local verification checks every registered byte without downloading or repairing files", async t => {
  const f = await setup(t);
  const options = { ...f, sourceId: "fixture-0" };
  const original = await ingestSource({ ...options, fetchImpl: async () => new Response(f.bytes) });
  await rm(original.receiptPath);
  const local = { ...options, localOnly: true, fetchImpl: async () => assert.fail("unexpected download") };
  const raw = path.join(f.outputRoot, "raw/fixture-0/C4.mp3");
  for (const wrong of [f.bytes.subarray(1), Buffer.alloc(f.bytes.length)]) {
    await writeFile(raw, wrong);
    await assert.rejects(ingestSource(local), { code: "INTEGRITY_MISMATCH" });
    await assert.rejects(readFile(original.receiptPath), { code: "ENOENT" });
    assert.deepEqual(await readFile(raw), wrong);
  }
  await rm(raw);
  await assert.rejects(ingestSource(local), { code: "ENOENT" });
  await writeFile(raw, f.bytes);
  assert.deepEqual(await ingestSource(local), original);
});

test("an expanded source preserves its prior receipt and reports the complete new asset set", async t => {
  const f = await setup(t);
  const options = { ...f, fetchImpl: async () => new Response(f.bytes) };
  const [initial] = await ingestAllSources(options);
  const original = await readFile(initial.receiptPath);
  const source = f.registry.sources[0];
  const newAsset = { ...source.assets[0], id: "additional-note", fileName: "E4.mp3",
    url: source.assets[0].url.replace("C4.mp3", "E4.mp3") };
  source.assets.unshift(newAsset);
  f.splits.roles.calibration.push(`${source.id}:${newAsset.id}`);
  await writeFile(f.registryOptions.registryPath, JSON.stringify(f.registry));
  await writeFile(f.registryOptions.splitsPath, JSON.stringify(f.splits));
  const receiptsDirectory = path.dirname(initial.receiptPath);
  await assert.rejects(buildProvenanceReport({ ...f, receiptsDirectory }), /incomplete/);
  const [expanded] = await ingestAllSources(options);
  assert.notEqual(expanded.receiptPath, initial.receiptPath);
  assert.deepEqual(await readFile(initial.receiptPath), original);
  assert.deepEqual(await ingestAllSources(options), [expanded]);
  const report = await buildProvenanceReport({ ...f, receiptsDirectory, requireAllReceipts: true });
  assert.equal(report.sources[0].receiptAssets.length, 3);
  const corrupted = structuredClone(expanded.receipt);
  corrupted.assets[0].sha256 = "0".repeat(64);
  await writeFile(expanded.receiptPath, JSON.stringify(corrupted));
  await assert.rejects(buildProvenanceReport({ ...f, receiptsDirectory }), /does not prove/);
  await assert.rejects(ingestAllSources(options), /existing ingestion/);
});

test("a registered excerpt requires the exact byte range and parent size", async t => {
  const fixture = await setup(t);
  const asset = fixture.registry.sources[0].assets[0];
  asset.byteRange = { start: 5, totalBytes: 100 };
  await writeFile(fixture.registryOptions.registryPath, JSON.stringify(fixture.registry));
  const end = 5 + fixture.bytes.length - 1;
  for (const range of [null, `bytes 4-${end-1}/100`, `bytes 5-${end}/101`, `bytes 5-${end}/100`]) {
    const fetchImpl = async (url, options) => {
      if (url !== asset.url) return new Response(fixture.bytes);
      assert.equal(options.headers.Range, `bytes=5-${end}`);
      return new Response(fixture.bytes, range ? { status: 206, headers: { "Content-Range": range } } : {});
    };
    const run = ingestAllSources({ ...fixture, fetchImpl });
    if (range === `bytes 5-${end}/100`) await run;
    else await assert.rejects(run, /registered source byte range/);
  }
});

test("failed or oversized downloads cannot yield a source receipt", async (t) => {
  const setupData = await setup(t);
  for (const response of [
    () => new Response("missing", { status: 404 }),
    () => new Response(Buffer.alloc(setupData.bytes.length + 1)),
    () => new Response(setupData.bytes.subarray(1)),
  ]) {
    await assert.rejects(() => ingestAllSources({ ...setupData, fetchImpl: async () => response() }),
      /download failed|registered byte count|byte length changed/);
    await assert.rejects(() => readFile(path.join(setupData.outputRoot, "receipts/fixture-0.json")),
      (error) => error.code === "ENOENT");
  }
});

test("a timed out body and temporary HTTP failure restart the same registered download", async t => {
  const fixture = await setup(t);
  const asset = fixture.registry.sources[0].assets[0];
  let attempts = 0;
  const fetchImpl = async url => {
    if (url === asset.url) {
      attempts++;
      if (attempts === 1) {
        return new Response(new ReadableStream({
          start(controller) { controller.enqueue(new Uint8Array([9])); },
          pull(controller) { controller.error(new DOMException("test timeout", "TimeoutError")); },
        }));
      }
      if (attempts === 2) return new Response(null, { status: 500 });
    }
    return new Response(fixture.bytes);
  };
  const result = await ingestAllSources({ ...fixture, fetchImpl });
  assert.equal(attempts, 3);
  assert.equal(result[0].receipt.assets[0].sha256, sha256(fixture.bytes));
});

test("a temporary rate limit defers the exact registered download and still checks its bytes", async t => {
  const { bytes, registry } = await setup(t);
  const source = registry.sources[0];
  const asset = source.assets[0];
  const waits = [];
  const calls = [];
  const capture = async url => {
    calls.push(url);
    if (calls.length === 1) return new Response("busy", { status: 429, headers: { "Retry-After": "19" } });
    return new Response(bytes);
  };
  const data = await downloadRegisteredBytes(source.id, asset, capture, ms => waits.push(ms));
  assert.deepEqual(waits, [19000]);
  assert.deepEqual(calls, [asset.url, asset.url]);
  verifyAssetBuffer(source.id, asset, data);
  data[0] ^= 1;
  assert.throws(() => verifyAssetBuffer(source.id, asset, data), /git-sha1 changed/);
});

test("rate limits stop at the retry budget and never retry before a long server deadline", async t => {
  const { registry } = await setup(t);
  const asset = registry.sources[0].assets[0];
  const waits = [];
  const limited = async () => new Response(null, { status: 429 });
  await assert.rejects(downloadRegisteredBytes("fixture-0", asset, limited, ms => waits.push(ms)),
    /after 3 attempts .*HTTP 429/);
  assert.deepEqual(waits, [15000, 30000]);
  for (const header of ["3600", new Date(Date.now() + 3600_000).toUTCString()]) {
    const defer = async () => new Response(null, { status: 429, headers: { "Retry-After": header } });
    await assert.rejects(downloadRegisteredBytes("fixture-0", asset, defer, assert.fail), /HTTP 429/);
  }
});

test("a reset and a dated server retry restart the same download within the attempt cap", async t => {
  const { bytes, registry } = await setup(t);
  t.mock.method(Date, "now", () => Date.UTC(2026, 11, 12));
  const waits = [];
  let calls = 0;
  const fetchImpl = async () => {
    calls++;
    if (calls === 1) throw new TypeError("fetch failed", { cause: { code: "ECONNRESET" } });
    if (calls === 2) return new Response(null, {
      status: 503, headers: { "Retry-After": new Date(Date.now() + 45_000).toUTCString() },
    });
    return new Response(bytes);
  };
  const data = await downloadRegisteredBytes("fixture-0", registry.sources[0].assets[0], fetchImpl, ms => waits.push(ms));
  assert.equal(calls, 3);
  assert.deepEqual(waits, [1000, 45_000]);
  assert.deepEqual(data, bytes);
});

test("blocked sources are not fetched and cannot be explicitly ingested", async (t) => {
  const setupData = await setup(t);
  const source = setupData.registry.sources[0];
  source.status = "blocked";
  source.permittedUse.commercial = false;
  source.permittedUse.modelParameterFitting = false;
  setupData.splits.roles.calibration = [];
  await writeFile(setupData.registryOptions.registryPath, JSON.stringify(setupData.registry));
  await writeFile(setupData.registryOptions.splitsPath, JSON.stringify(setupData.splits));
  let fetches = 0;
  const options = { ...setupData, fetchImpl: async () => { fetches += 1; return new Response(setupData.bytes); } };
  assert.deepEqual(await ingestAllSources(options), []);
  await assert.rejects(() => ingestSource({ ...options, sourceId: source.id }), /blocked source/);
  assert.equal(fetches, 0);
});

test("required provenance covers every applicable source, not just the first", async (t) => {
  const setupData = await setup(t, 2);
  const options = { ...setupData, fetchImpl: async () => new Response(setupData.bytes) };
  await ingestSource({ ...options, sourceId: "fixture-0" });
  const reportOptions = {
    receiptsDirectory: path.join(setupData.outputRoot, "receipts"),
    requireAllReceipts: true, registryOptions: setupData.registryOptions,
  };
  await assert.rejects(() => buildProvenanceReport(reportOptions), /fixture-1.*missing/);
  await ingestSource({ ...options, sourceId: "fixture-1" });
  const report = await buildProvenanceReport(reportOptions);
  assert.equal(report.sources.length, 2);
  assert.ok(report.sources.every((source) => source.ingested));
});
