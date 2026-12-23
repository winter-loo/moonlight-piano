import assert from "node:assert/strict";
import { lstat, mkdir, mkdtemp, readFile, rm, rmdir, symlink, unlink, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import {
  buildProvenanceReport, downloadRegisteredBytes, gitBlobSha1, ingestAllSources, ingestSource,
  loadAndValidateRegistry, sha256, teldexRecord, verifyAssetBuffer,
} from "../../scripts/acoustic-data-registry.mjs";

test("Teldex archived license is bound to the reviewed source and never fetched in CI", async t => {
  const { registry } = await loadAndValidateRegistry();
  const source = registry.sources.find(s => s.id === "ishizaka-teldex-microphones");
  const license = source.assets.find(a => a.id === "license");
  const record = await teldexRecord(source);
  assert.equal(record.localPath, null);
  assert.equal(record.sha256, license.integrity.sha256);
  assert.equal(record.gitSha1, license.integrity.value);
  assert.equal(record.actualBytes, license.expectedBytes);
  await assert.rejects(teldexRecord({ ...source, license: { ...source.license, attribution: "other" } }), /changed/);
  const altered = structuredClone(source);
  altered.assets.find(a => a.id === "license").url += "?changed";
  await assert.rejects(teldexRecord(altered), /changed/);
  const outputRoot = await mkdtemp(path.join(os.tmpdir(), "teldex-check-"));
  const old = process.env.MOONLIGHT_TELDEX_RECORD;
  t.after(async () => {
    if (old === undefined) delete process.env.MOONLIGHT_TELDEX_RECORD;
    else process.env.MOONLIGHT_TELDEX_RECORD = old;
    await rm(outputRoot, { recursive: true, force: true });
  });
  for (const [mode, first] of [["1", "placement"], ["0", "license"]]) {
    process.env.MOONLIGHT_TELDEX_RECORD = mode;
    const calls = [];
    const fetchImpl = async url => { calls.push(String(url)); throw new Error("stop at first request"); };
    await assert.rejects(ingestSource({ sourceId: source.id, outputRoot, fetchImpl }), /stop at first request/);
    assert.deepEqual(calls, [source.assets.find(a => a.id === first).url]);
  }
});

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

async function ingestedFixture(t, { excerpt = false } = {}) {
  const f = await setup(t);
  const source = f.registry.sources[0];
  const audio = source.assets[0];
  if (excerpt) {
    audio.byteRange = { start: 5, totalBytes: 100 };
    await writeFile(f.registryOptions.registryPath, JSON.stringify(f.registry));
  }
  const requests = [];
  const fetchImpl = async (url, init) => {
    requests.push(url);
    if (excerpt && url === audio.url) {
      const end = 5 + audio.expectedBytes - 1;
      assert.equal(init.headers.Range, `bytes=5-${end}`);
      return new Response(f.bytes, { status: 206, headers: { "Content-Range": `bytes 5-${end}/100` } });
    }
    return new Response(f.bytes);
  };
  const options = { ...f, sourceId: source.id, fetchImpl };
  const [first] = await ingestAllSources(options);
  assert.deepEqual(requests, source.assets.map(asset => asset.url));
  requests.length = 0;
  const raw = asset => path.join(f.outputRoot, "raw", source.id, asset.fileName);
  return { first, options, source, requests, raw };
}

test("a complete verified receipt permits offline reuse and downloads only missing assets", async t => {
  const { first, options, source, requests, raw } = await ingestedFixture(t, { excerpt: true });
  const receipt = await readFile(first.receiptPath);
  assert.equal(first.bindingPath, first.receiptPath + ".verified.json");
  assert.equal(Object.hasOwn(first.receipt, "assetManifestSha256"), false);
  assert.equal(Object.hasOwn(first.receipt, "receiptSha256"), false);
  const binding = JSON.parse(await readFile(first.bindingPath, "utf8"));
  // A JSON property list orders all fixture objects without reordering arrays.
  const fields = new Set(source.assets.flatMap(asset => [
    ...Object.keys(asset), ...Object.keys(asset.integrity), ...Object.keys(asset.byteRange ?? {}),
  ]));
  const canonical = JSON.stringify(source.assets, [...fields].sort());
  assert.equal(binding.assetManifestSha256, sha256(Buffer.from(canonical)));
  assert.equal(binding.receiptSha256, sha256(receipt));
  assert.deepEqual(await ingestSource(options), first);
  const audio = source.assets[0];
  audio.byteRange = { totalBytes: audio.byteRange.totalBytes, start: audio.byteRange.start };
  source.assets[0] = Object.fromEntries(Object.entries(audio).reverse());
  await writeFile(options.registryOptions.registryPath, JSON.stringify(options.registry));
  assert.deepEqual(await ingestAllSources(options), [first]);
  assert.deepEqual(requests, []);

  const license = source.assets.find(asset => asset.id === source.license.evidenceAssetId);
  await unlink(raw(license));
  assert.deepEqual(await ingestSource(options), first);
  assert.deepEqual(requests, [license.url]);
  assert.deepEqual(await readFile(raw(license)), options.bytes);
  assert.deepEqual(await readFile(first.receiptPath), receipt);
});

test("a prior receipt cannot authenticate a changed URL, range offset or parent size", async t => {
  const { first, options, source, requests } = await ingestedFixture(t, { excerpt: true });
  const receipt = await readFile(first.receiptPath);
  const audio = source.assets[0];
  for (const asset of [
    { ...audio, url: audio.url.replace("C4.mp3", "E4.mp3") },
    { ...audio, byteRange: { ...audio.byteRange, start: 6 } },
    { ...audio, byteRange: { ...audio.byteRange, totalBytes: 101 } },
  ]) {
    source.assets[0] = asset;
    await writeFile(options.registryOptions.registryPath, JSON.stringify(options.registry));
    await assert.rejects(ingestSource(options), { code: "RECEIPT_INVALID" });
    assert.deepEqual(requests, []);
    assert.deepEqual(await readFile(first.receiptPath), receipt);
  }
});

async function legacyFixture(t) {
  const f = await ingestedFixture(t, { excerpt: true });
  const receipt = await readFile(f.first.receiptPath);
  const binding = await readFile(f.first.bindingPath);
  await unlink(f.first.bindingPath);
  return { ...f, receipt, binding };
}

test("legacy receipts recheck every origin once and gain a separate binding without changing bytes", async t => {
  const { first, options, source, requests, receipt, binding } = await legacyFixture(t);
  const migrated = await ingestSource(options);
  assert.deepEqual(requests, source.assets.map(asset => asset.url));
  assert.deepEqual(migrated, first);
  assert.deepEqual(await readFile(first.receiptPath), receipt);
  assert.deepEqual(await readFile(first.bindingPath), binding);
  requests.length = 0;
  assert.deepEqual(await ingestAllSources(options), [migrated]);
  assert.deepEqual(requests, []);
});

test("removing a legacy range never turns an excerpt response into a verified whole file", async t => {
  const { first, options, source, requests, receipt, raw } = await legacyFixture(t);
  const audio = source.assets[0];
  const range = `bytes 5-${5 + audio.expectedBytes - 1}/100`;
  delete audio.byteRange;
  await writeFile(options.registryOptions.registryPath, JSON.stringify(options.registry));
  for (const response of [
    { status: 206, headers: { "Content-Range": range } },
    { status: 206 },
    { status: 200, headers: { "Content-Range": range } },
    { status: 201 },
  ]) {
    requests.length = 0;
    const fetchImpl = async (url, init) => {
      requests.push(url);
      assert.equal(init.headers.Range, undefined);
      return new Response(options.bytes, response);
    };
    await assert.rejects(ingestSource({ ...options, fetchImpl }), { code: "INTEGRITY_MISMATCH" });
    assert.deepEqual(requests, [audio.url]);
    assert.deepEqual(await readFile(raw(audio)), options.bytes);
    assert.deepEqual(await readFile(first.receiptPath), receipt);
    await assert.rejects(readFile(first.bindingPath), { code: "ENOENT" });
  }
});

test("a binding with a mismatched receipt or asset digest cannot authorize reuse", async t => {
  const { first, options, requests } = await ingestedFixture(t);
  const binding = JSON.parse(await readFile(first.bindingPath, "utf8"));
  for (const field of ["receiptSha256", "assetManifestSha256"]) {
    const forged = JSON.stringify({ ...binding, [field]: "0".repeat(64) });
    await writeFile(first.bindingPath, forged);
    await assert.rejects(ingestSource(options), { code: "RECEIPT_INVALID" });
    assert.deepEqual(requests, []);
    assert.equal(await readFile(first.bindingPath, "utf8"), forged);
  }
});

test("ingestion rejects same-length corruption and truncation without repairing cached bytes", async t => {
  const { first, options, source, requests, raw } = await ingestedFixture(t);
  const file = raw(source.assets[0]);
  const receipt = await readFile(first.receiptPath);
  const changed = Buffer.from(options.bytes);
  changed[0] ^= 1;
  for (const bytes of [changed, changed.subarray(1)]) {
    await writeFile(file, bytes);
    await assert.rejects(ingestAllSources(options), { code: "INTEGRITY_MISMATCH" });
    assert.deepEqual(await readFile(file), bytes);
    assert.deepEqual(await readFile(first.receiptPath), receipt);
    assert.deepEqual(requests, []);
  }
});

for (const entry of ["asset", "receipt"]) {
  test(`cached ${entry} must be a regular file`, async t => {
    const { first, options, source, requests, raw } = await ingestedFixture(t);
    const file = entry === "asset" ? raw(source.assets[0]) : first.receiptPath;
    const code = entry === "asset" ? "INTEGRITY_MISMATCH" : "RECEIPT_INVALID";
    const bytes = await readFile(file);
    await unlink(file);
    await mkdir(file);
    await assert.rejects(ingestSource(options), { code });
    assert.ok((await lstat(file)).isDirectory());
    assert.deepEqual(requests, []);
    await rmdir(file);

    await t.test(`reject a link in place of the ${entry}`, async subtest => {
      const target = path.join(options.root, "link-target");
      if (process.platform === "win32") {
        await mkdir(target);
        try {
          await symlink(target, path.join(options.root, "junction-probe"), "junction");
        } catch (error) {
          if (error.code !== "EISDIR") throw error;
          return subtest.skip("Windows temporary volume does not support junctions");
        }
        await symlink(target, file, "junction");
      } else {
        await writeFile(target, bytes);
        await symlink(target, file);
      }
      await assert.rejects(ingestSource(options), { code });
      assert.ok((await lstat(file)).isSymbolicLink());
      assert.deepEqual(requests, []);
    });
  });
}

test("malformed, stale or forged receipts cannot authorize reuse or be silently replaced", async t => {
  const { first, options, requests, raw, source } = await ingestedFixture(t);
  const forged = structuredClone(first.receipt);
  forged.assets[0].sha256 = "0".repeat(64);
  const stale = { ...first.receipt, attribution: "previous attribution" };
  for (const text of ["{", JSON.stringify(stale), JSON.stringify(forged)]) {
    await writeFile(first.receiptPath, text);
    await assert.rejects(ingestSource(options));
    assert.equal(await readFile(first.receiptPath, "utf8"), text);
    assert.deepEqual(requests, []);
    for (const asset of source.assets) assert.deepEqual(await readFile(raw(asset)), options.bytes);
  }
});

test("local verification checks every registered byte without downloading or repairing files", async t => {
  const f = await setup(t);
  const options = { ...f, sourceId: "fixture-0" };
  const original = await ingestSource({ ...options, fetchImpl: async () => new Response(f.bytes) });
  await rm(original.bindingPath);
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
  assert.deepEqual(await ingestSource(local), { receipt: original.receipt, receiptPath: original.receiptPath });
  await assert.rejects(readFile(original.bindingPath), { code: "ENOENT" });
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

test("without a receipt even matching local bytes require a verified remote range and parent size", async t => {
  const fixture = await setup(t);
  const source = fixture.registry.sources[0];
  const asset = source.assets[0];
  asset.byteRange = { start: 5, totalBytes: 100 };
  await writeFile(fixture.registryOptions.registryPath, JSON.stringify(fixture.registry));
  const directory = path.join(fixture.outputRoot, "raw", source.id);
  await mkdir(directory, { recursive: true });
  for (const item of source.assets) await writeFile(path.join(directory, item.fileName), fixture.bytes);
  const end = 5 + fixture.bytes.length - 1;
  for (const range of [null, `bytes 4-${end-1}/100`, `bytes 5-${end}/101`, `bytes 5-${end}/100`]) {
    const requests = [];
    const fetchImpl = async (url, options) => {
      requests.push(url);
      if (url !== asset.url) return new Response(fixture.bytes);
      assert.equal(options.headers.Range, `bytes=5-${end}`);
      return new Response(fixture.bytes, range ? { status: 206, headers: { "Content-Range": range } } : {});
    };
    const run = ingestAllSources({ ...fixture, fetchImpl });
    if (range === `bytes 5-${end}/100`) {
      await run;
      assert.deepEqual(requests, source.assets.map(item => item.url));
    } else {
      await assert.rejects(run, /registered source byte range/);
      assert.deepEqual(requests, [asset.url]);
      await assert.rejects(readFile(path.join(fixture.outputRoot, "receipts", `${source.id}.json`)), { code: "ENOENT" });
    }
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
    /after 2 attempts .*HTTP 429/);
  assert.deepEqual(waits, [60000]);
  for (const header of ["3600", new Date(Date.now() + 3600_000).toUTCString()]) {
    const defer = async () => new Response(null, { status: 429, headers: { "Retry-After": header } });
    await assert.rejects(downloadRegisteredBytes("fixture-0", asset, defer, assert.fail), /HTTP 429/);
  }
});

test("slow headers do not consume the body's idle budget, but stalls and trickles still stop", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  t.mock.method(AbortSignal, "timeout", ms => {
    const controller = new AbortController();
    setTimeout(() => controller.abort(new DOMException("timeout", "TimeoutError")), ms);
    return controller.signal;
  });
  const asset = { id: "take", url: "https://example.com/take", expectedBytes: 8 };
  const run = (gaps, headersMs = 45_000) => {
    let attempts = 0;
    const fetch = async (_, { signal }) => {
      attempts++;
      t.mock.timers.tick(headersMs);
      signal.throwIfAborted();
      return {
        status: 200, ok: true, headers: new Headers(),
        body: (async function* () {
          for (const gap of gaps) {
            t.mock.timers.tick(Math.abs(gap));
            signal.throwIfAborted();
            yield gap < 0 ? Buffer.alloc(0) : Buffer.from([1]);
          }
        })(),
      };
    };
    const result = downloadRegisteredBytes("fixture", asset, fetch, async () => {});
    return { result, count: () => attempts };
  };
  const active = run(Array(8).fill(10_000));
  assert.deepEqual(await active.result, Buffer.alloc(8, 1));
  assert.equal(active.count(), 1);
  for (const [gaps, headersMs] of [[Array(8).fill(1), 73_000], [[85_000, ...Array(7).fill(1)], 0]]) {
    const slow = run(gaps, headersMs);
    assert.deepEqual(await slow.result, Buffer.alloc(8, 1));
    assert.equal(slow.count(), 2);
  }
  for (const [delays, headersMs] of [
    [[1], 121_000],
    [[121_000]],
    [[20_000, 121_000]],
    [[-55_000, 70_000]], // Empty chunks cannot renew the idle timer.
    [Array(8).fill(40_000)],
  ]) {
    const stalled = run(delays, headersMs);
    await assert.rejects(stalled.result, /after 3 attempts .*timeout/);
    assert.equal(stalled.count(), 3);
  }
});

test("a closed response socket discards partial bytes and retries only within the budget", async t => {
  const { bytes, registry } = await setup(t);
  const asset = registry.sources[0].assets[0];
  const interrupted = () => new Response(new ReadableStream({
    start(controller) { controller.enqueue(new Uint8Array([9])); },
    pull(controller) { controller.error(new TypeError("terminated", { cause: { code: "UND_ERR_SOCKET" } })); },
  }));
  const waits = [];
  const download = fetchImpl => downloadRegisteredBytes("fixture-0", asset, fetchImpl, ms => waits.push(ms));
  const data = await download(async () => waits.length ? new Response(bytes) : interrupted());
  assert.deepEqual(data, bytes);
  assert.deepEqual(waits, [1000]);
  waits.length = 0;
  await assert.rejects(download(interrupted), /after 3 attempts/);
  assert.deepEqual(waits, [1000, 2000]);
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
