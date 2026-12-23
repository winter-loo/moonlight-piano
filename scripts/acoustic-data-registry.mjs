#!/usr/bin/env node

import { createHash } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import { lstat, mkdir, readFile, realpath, writeFile } from "node:fs/promises";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const DEFAULT_REGISTRY = path.join(ROOT, "data/acoustic/registry.json");
const DEFAULT_POLICY = path.join(ROOT, "data/acoustic/license-policy.json");
const DEFAULT_SPLITS = path.join(ROOT, "data/acoustic/development-splits.json");
const DEFAULT_HOLDOUT = path.join(ROOT, "data/acoustic/holdout/protocol.json");
const DEFAULT_CLEARANCES = path.join(ROOT, "data/acoustic/legal-clearances.json");
const SOURCE_STATUSES = new Set(["product-eligible", "research-only", "blocked"]);
const MODEL_PARAMETER_FITTING_POLICIES = new Set([
  "allowed-with-attribution",
  "legal-clearance-required",
  "research-only",
]);
const SAFE_ID = /^[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?$/;
const ASSET_ROLES = new Set([
  "calibration",
  "development-validation",
  "cross-piano-validation",
  "license-evidence",
]);

export class RegistryError extends Error {
  constructor(message, code = "REGISTRY_INVALID") {
    super(message);
    this.name = "RegistryError";
    this.code = code;
  }
}

export function gitBlobSha1(buffer) {
  return createHash("sha1")
    .update(Buffer.from(`blob ${buffer.length}\0`, "utf8"))
    .update(buffer)
    .digest("hex");
}

export function sha256(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

export function validateRegistryDocument(registry, policy, splits, holdout, clearances = { schemaVersion: 1, clearances: [] }) {
  const errors = [];
  const clearanceById = validateLegalClearances(clearances, errors);
  if (registry?.schemaVersion !== 1) errors.push("registry.schemaVersion must be 1");
  if (!nonEmpty(registry?.registryId)) errors.push("registryId is required");
  if (!isoDate(registry?.updatedAt)) errors.push("updatedAt must be YYYY-MM-DD");
  if (!Array.isArray(registry?.sources) || registry.sources.length === 0) {
    errors.push("at least one source is required");
  }
  if (policy?.schemaVersion !== 1 || !plainObject(policy?.licenses)) {
    errors.push("license policy is missing or unsupported");
  }
  validateLicensePolicy(policy, errors);

  const sourceIds = new Set();
  const assetsByReference = new Map();
  for (const source of registry?.sources ?? []) {
    const prefix = `source ${source?.id ?? "<missing>"}`;
    if (!nonEmpty(source?.id)) errors.push(`${prefix}: id is required`);
    else if (!SAFE_ID.test(source.id)) errors.push(`${prefix}: id must be a safe single path segment`);
    else if (sourceIds.has(source.id)) errors.push(`${prefix}: duplicate source id`);
    else sourceIds.add(source.id);
    if (!nonEmpty(source?.title)) errors.push(`${prefix}: title is required`);
    if (!SOURCE_STATUSES.has(source?.status)) errors.push(`${prefix}: invalid status`);
    if (!isoDate(source?.retrievedAt)) errors.push(`${prefix}: retrievedAt must be YYYY-MM-DD`);
    validateOrigin(source?.origin, prefix, errors);

    const spdx = source?.license?.spdx;
    const rule = policy?.licenses?.[spdx];
    if (!nonEmpty(spdx) || !rule) errors.push(`${prefix}: unknown or ambiguous license ${spdx ?? "<missing>"}`);
    if (rule?.attributionRequired && !nonEmpty(source?.license?.attribution)) {
      errors.push(`${prefix}: attribution is required by ${spdx}`);
    }
    if (!plainObject(source?.permittedUse)) errors.push(`${prefix}: permittedUse is required`);
    for (const key of ["commercial", "modelParameterFitting", "runtimeDistribution", "rawRedistribution", "researchEvaluation"]) {
      if (typeof source?.permittedUse?.[key] !== "boolean") errors.push(`${prefix}: permittedUse.${key} must be boolean`);
    }
    if (rule && source?.permittedUse) {
      if (!rule.commercialUse && source.permittedUse.commercial) {
        errors.push(`${prefix}: non-commercial license cannot be marked commercially usable`);
      }
      if (rule.modelParameterFitting === "research-only" && source.permittedUse.modelParameterFitting) {
        errors.push(`${prefix}: license policy isolates this source from product model fitting`);
      }
      if (rule.shareAlike && source.status === "product-eligible") {
        const clearanceId = source?.license?.clearanceId;
        const clearance = nonEmpty(clearanceId) ? clearanceById.get(clearanceId) : null;
        if (!clearance) {
          errors.push(`${prefix}: share-alike source requires registered legal clearance before product use`);
        } else if (
          clearance.sourceId !== source.id
          || clearance.licenseSpdx !== spdx
          || clearance.status !== "approved-for-product-model-fitting"
        ) {
          errors.push(`${prefix}: legal clearance does not match this source/license/product-fitting use`);
        }
      }
      if (source.status === "product-eligible" && (!source.permittedUse.commercial || !source.permittedUse.modelParameterFitting)) {
        errors.push(`${prefix}: product-eligible status contradicts permittedUse`);
      }
      if (source.status !== "product-eligible" && source.permittedUse.modelParameterFitting) {
        errors.push(`${prefix}: research-only/blocked source cannot enter product model fitting`);
      }
    }
    if (!Array.isArray(source?.processing) || source.processing.length === 0 || source.processing.some((step) => !nonEmpty(step))) {
      errors.push(`${prefix}: processing must contain explicit steps`);
    }
    if (!Array.isArray(source?.assets) || source.assets.length === 0) {
      errors.push(`${prefix}: at least one checksummed asset is required`);
      continue;
    }
    const assetIds = new Set();
    for (const asset of source.assets) {
      const assetPrefix = `${prefix} asset ${asset?.id ?? "<missing>"}`;
      if (!nonEmpty(asset?.id)) errors.push(`${assetPrefix}: id is required`);
      else if (assetIds.has(asset.id)) errors.push(`${assetPrefix}: duplicate asset id`);
      else assetIds.add(asset.id);
      if (!ASSET_ROLES.has(asset?.role)) errors.push(`${assetPrefix}: invalid role`);
      if (!nonEmpty(asset?.kind) || !nonEmpty(asset?.fileName)) errors.push(`${assetPrefix}: kind and fileName are required`);
      else if (asset.fileName !== path.basename(asset.fileName) || asset.fileName === "." || asset.fileName === "..") {
        errors.push(`${assetPrefix}: fileName must be a basename confined to the source raw directory`);
      }
      const pinnedUrlError = validatePinnedAssetUrl(asset?.url, source?.origin);
      if (pinnedUrlError) errors.push(`${assetPrefix}: ${pinnedUrlError}`);
      if (!pinnedUrlError && ZENODO_DEPOSITS.has(source.origin.distributionDoi)) {
        const bytes = new URL(asset.url).searchParams.get("bytes");
        const start = asset.byteRange?.start;
        if (bytes !== null && (start === undefined || bytes !== `${start}-${start + asset.expectedBytes - 1}`)) {
          errors.push(`${assetPrefix}: URL does not match the registered source byte range`);
        }
      }
      if (!Number.isSafeInteger(asset?.expectedBytes) || asset.expectedBytes <= 0) errors.push(`${assetPrefix}: expectedBytes must be positive`);
      if (asset?.byteRange !== undefined) {
        const { start, totalBytes } = asset.byteRange ?? {};
        if (!Number.isSafeInteger(start) || start < 0 || !Number.isSafeInteger(totalBytes) ||
            start > totalBytes - asset.expectedBytes) errors.push(`${assetPrefix}: invalid source byte range`);
      }
      if (asset?.integrity?.algorithm !== "git-sha1" || !/^[0-9a-f]{40}$/.test(asset?.integrity?.value ?? "")) {
        errors.push(`${assetPrefix}: a valid git-sha1 checksum is required`);
      }
      if (!/^[0-9a-f]{64}$/.test(asset?.integrity?.sha256 ?? "")) {
        errors.push(`${assetPrefix}: a registered sha256 checksum is required`);
      }
      if (asset?.commitPolicy !== "never-commit") errors.push(`${assetPrefix}: raw assets must use never-commit policy`);
      const reference = `${source.id}:${asset.id}`;
      assetsByReference.set(reference, { source, asset });
    }
    const evidenceAsset = source.assets.find((asset) => asset.id === source?.license?.evidenceAssetId);
    if (!evidenceAsset) {
      errors.push(`${prefix}: license evidenceAssetId must reference a checksummed asset`);
    } else if (evidenceAsset.role !== "license-evidence" || evidenceAsset.kind !== "text") {
      errors.push(`${prefix}: license evidence must be a text asset with role license-evidence`);
    }
  }

  validateSplits(splits, assetsByReference, errors);
  validateHoldoutProtocol(holdout, errors);
  if (errors.length > 0) throw new RegistryError(errors.join("\n"));
  return { registry, policy, splits, holdout, assetsByReference };
}

function validateLicensePolicy(policy, errors) {
  if (!plainObject(policy?.licenses)) return;
  const entries = Object.entries(policy.licenses);
  if (entries.length === 0) errors.push("license policy must define at least one license");
  for (const [spdx, rule] of entries) {
    const prefix = `license policy ${spdx}`;
    if (!nonEmpty(spdx) || !plainObject(rule)) {
      errors.push(`${prefix}: rule must be an object`);
      continue;
    }
    for (const key of ["commercialUse", "attributionRequired", "shareAlike"]) {
      if (typeof rule[key] !== "boolean") errors.push(`${prefix}: ${key} must be boolean`);
    }
    if (!MODEL_PARAMETER_FITTING_POLICIES.has(rule.modelParameterFitting)) {
      errors.push(`${prefix}: modelParameterFitting must be a supported policy value`);
    }
  }
}

function validateLegalClearances(document, errors) {
  const byId = new Map();
  if (document?.schemaVersion !== 1 || !Array.isArray(document?.clearances)) {
    errors.push("legal-clearances registry is missing or unsupported");
    return byId;
  }
  for (const clearance of document.clearances) {
    const prefix = `legal clearance ${clearance?.id ?? "<missing>"}`;
    if (!nonEmpty(clearance?.id) || !SAFE_ID.test(clearance.id)) {
      errors.push(`${prefix}: id must be a safe identifier`);
      continue;
    }
    if (byId.has(clearance.id)) errors.push(`${prefix}: duplicate clearance id`);
    if (!nonEmpty(clearance?.sourceId) || !SAFE_ID.test(clearance.sourceId)) errors.push(`${prefix}: sourceId is required`);
    if (!nonEmpty(clearance?.licenseSpdx)) errors.push(`${prefix}: licenseSpdx is required`);
    if (clearance?.status !== "approved-for-product-model-fitting") errors.push(`${prefix}: status must explicitly approve product model fitting`);
    if (!nonEmpty(clearance?.reviewer)) errors.push(`${prefix}: reviewer is required`);
    if (!isoDate(clearance?.decidedAt)) errors.push(`${prefix}: decidedAt must be YYYY-MM-DD`);
    if (!/^[0-9a-f]{64}$/.test(clearance?.evidenceSha256 ?? "")) errors.push(`${prefix}: evidenceSha256 must identify the reviewed legal evidence`);
    byId.set(clearance.id, clearance);
  }
  return byId;
}

function validateOrigin(origin, prefix, errors) {
  for (const key of ["creator", "instrument", "canonicalUrl", "distributionRepository"]) {
    if (!nonEmpty(origin?.[key])) errors.push(`${prefix}: origin.${key} is required`);
  }
  if (origin?.canonicalUrl && !origin.canonicalUrl.startsWith("https://")) errors.push(`${prefix}: canonicalUrl must use HTTPS`);
  if (origin?.distributionItem !== undefined) {
    if (origin.distributionItem !== TELDEX_ITEM || origin.distributionRepository !== "Internet Archive" ||
        origin.canonicalUrl !== TELDEX_PUBLISHER || origin.distributionDoi !== undefined || origin.distributionCommit !== undefined) {
      errors.push(`${prefix}: archive item must match the reviewed publisher and mirror`);
    }
  } else if (origin?.distributionDoi !== undefined) {
    const zenodo = ZENODO_DEPOSITS.has(origin.distributionDoi);
    const known = zenodo ? origin.distributionRepository === "Zenodo" :
      origin.distributionRepository === "Princeton Data Commons" && PRINCETON_DEPOSITS.has(origin.distributionDoi);
    if (!known ||
        origin.canonicalUrl !== `https://doi.org/${origin.distributionDoi}` || origin.distributionCommit !== undefined) {
      errors.push(`${prefix}: DOI must identify one reviewed ${zenodo ? "Zenodo" : "Princeton"} deposit`);
    }
  } else if (!/^[0-9a-f]{40}$/.test(origin?.distributionCommit ?? "")) {
    errors.push(`${prefix}: distributionCommit must be immutable`);
  }
}

function validateSplits(splits, assetsByReference, errors) {
  if (splits?.schemaVersion !== 1 || !plainObject(splits?.roles)) {
    errors.push("development-splits is missing or unsupported");
    return;
  }
  const assigned = new Map();
  for (const [roleName, expectedAssetRole] of [
    ["calibration", "calibration"],
    ["developmentValidation", "development-validation"],
    ["crossPianoValidation", "cross-piano-validation"],
  ]) {
    const references = splits.roles[roleName];
    if (!Array.isArray(references)) {
      errors.push(`development-splits.roles.${roleName} must be an array`);
      continue;
    }
    for (const reference of references) {
      const entry = assetsByReference.get(reference);
      if (!entry) errors.push(`development split references unknown asset ${reference}`);
      else {
        if (entry.asset.role !== expectedAssetRole) errors.push(`${reference} is assigned to ${roleName} but declares ${entry.asset.role}`);
        if (
          roleName === "calibration"
          && (
            entry.source.status !== "product-eligible"
            || entry.source.permittedUse?.commercial !== true
            || entry.source.permittedUse?.modelParameterFitting !== true
          )
        ) {
          errors.push(`${reference} cannot enter calibration without product-eligible commercial fitting permission`);
        }
      }
      if (assigned.has(reference)) errors.push(`${reference} is assigned to more than one inspectable split`);
      assigned.set(reference, roleName);
    }
  }
  const outer = splits.roles.immutableOuterTest;
  if (outer?.assetReferencesCommitted !== false) errors.push("outer-test asset references must not be committed");
  if (outer?.protocolRef !== "data/acoustic/holdout/protocol.json") errors.push("outer-test protocolRef is invalid");
}

function validateHoldoutProtocol(holdout, errors) {
  if (holdout?.schemaVersion !== 1 || holdout?.role !== "immutable-outer-test") errors.push("holdout protocol is missing or unsupported");
  if (holdout?.status !== "protocol-ready" || holdout?.storage !== "external-custodian") errors.push("holdout must be protocol-ready and externally custodied");
  if (holdout?.repositoryContainsData !== false || holdout?.repositoryContainsLocators !== false) errors.push("holdout data and locators must remain outside the repository");
  if (holdout?.candidateFreezeRequired !== true) errors.push("holdout requires a frozen candidate");
  const permittedActors = holdout?.access?.permittedActors;
  const deniedActors = holdout?.access?.deniedActors;
  if (!Array.isArray(permittedActors) || permittedActors.length !== 1 || permittedActors[0] !== "release-gate-custodian") {
    errors.push("holdout permittedActors must contain only release-gate-custodian");
  }
  for (const actor of ["developers", "tuning-agents", "automation-agents"]) {
    if (!deniedActors?.includes(actor)) errors.push(`holdout must deny ${actor}`);
  }
  if (Array.isArray(permittedActors) && Array.isArray(deniedActors) && permittedActors.some((actor) => deniedActors.includes(actor))) {
    errors.push("holdout permittedActors and deniedActors must be disjoint");
  }
  if (holdout?.access?.reveal !== "one-shot-after-candidate-freeze") errors.push("holdout reveal must be one-shot after candidate freeze");
  if (holdout?.access?.preDecisionOutput !== "aggregate-pass-fail-only") errors.push("holdout may reveal only aggregate pass/fail before the release decision");
  if (holdout?.commitment?.requiredBeforeFormalEvaluation !== true || holdout?.commitment?.algorithm !== "sha256") errors.push("holdout commitment must be required and use sha256");
  if (holdout?.commitment?.candidateArtifactRequired !== true || holdout?.commitment?.candidateArtifactAlgorithm !== "sha256") errors.push("holdout commitment must bind the frozen candidate artifact with sha256");
  if (holdout?.commitment?.manifestNonceRequired !== true || !Number.isSafeInteger(holdout?.commitment?.manifestNonceMinimumBytes) || holdout.commitment.manifestNonceMinimumBytes < 32) errors.push("holdout commitment must require a private high-entropy manifest nonce of at least 32 bytes");
  if (holdout?.commitment?.metricPlanValidationRequired !== true) errors.push("holdout commitment must require a validated metric plan");
  if (holdout?.failurePolicy?.inspectedDataPermanentlyLeavesOuterTest !== true) errors.push("inspected data must permanently leave the outer test");
  if (holdout?.failurePolicy?.repartitionDoesNotRestoreIndependence !== true) errors.push("holdout policy must forbid independence by repartitioning");
  if (!nonEmpty(holdout?.failurePolicy?.nextCandidateRequires)) errors.push("holdout must define evidence requirements for the next candidate after failure");
}

export async function loadAndValidateRegistry(options = {}) {
  const [registry, policy, splits, holdout, clearances] = await Promise.all([
    readJson(options.registryPath ?? DEFAULT_REGISTRY),
    readJson(options.policyPath ?? DEFAULT_POLICY),
    readJson(options.splitsPath ?? DEFAULT_SPLITS),
    readJson(options.holdoutPath ?? DEFAULT_HOLDOUT),
    readJson(options.clearancesPath ?? DEFAULT_CLEARANCES),
  ]);
  return validateRegistryDocument(registry, policy, splits, holdout, clearances);
}

export async function ingestSource({ sourceId, outputRoot, fetchImpl = fetch, registryOptions = {}, localOnly = false }) {
  const validated = await loadAndValidateRegistry(registryOptions);
  const source = validated.registry.sources.find((candidate) => candidate.id === sourceId);
  if (!source) throw new RegistryError(`unknown source: ${sourceId}`, "SOURCE_NOT_FOUND");
  if (source.status === "blocked") throw new RegistryError(`blocked source cannot be ingested: ${sourceId}`, "SOURCE_BLOCKED");
  return ingestValidatedSource({ source, outputRoot, fetchImpl, localOnly });
}

export async function ingestAllSources({ outputRoot, fetchImpl = fetch, registryOptions = {} }) {
  const validated = await loadAndValidateRegistry(registryOptions);
  const results = [];
  for (const source of validated.registry.sources) {
    if (source.status === "blocked") continue;
    results.push(await ingestValidatedSource({ source, outputRoot, fetchImpl }));
  }
  return results;
}

const TELDEX_ID = "ishizaka-teldex-microphones";
const RECORD_HASH = "2670137df33d75c55b80886c54d6011e831bb2fee10fe61e68adcf8c99c93186";

export async function teldexRecord(source) {
  const bytes = await readFile(path.join(ROOT, "data/acoustic/teldex-license-record.json"));
  const record = JSON.parse(bytes);
  const asset = source.assets.find(item => item.id === "license");
  if (sha256(bytes) !== RECORD_HASH || source.id !== TELDEX_ID ||
      record.sourceId !== source.id || record.publisher !== source.origin.canonicalUrl ||
      !isDeepStrictEqual(record.license, source.license) || !isDeepStrictEqual(record.asset, asset)) {
    throw new RegistryError("Teldex license evidence changed; review the original", "INTEGRITY_MISMATCH");
  }
  return { ...record.verification, localPath: null, evidenceRecordSha256: RECORD_HASH };
}

async function ingestValidatedSource({ source, outputRoot, fetchImpl, localOnly = false }) {
  await mkdir(outputRoot, { recursive: true });
  const outputDirectory = await realpath(outputRoot);
  const rawDirectory = path.join(outputDirectory, "raw", source.id);
  const receiptDirectory = path.join(outputDirectory, "receipts");
  for (const directory of [rawDirectory, receiptDirectory]) {
    await mkdir(directory, { recursive: true });
    if (await realpath(directory) !== directory) {
      throw new RegistryError("ingestion directories must not traverse symlinks", "UNSAFE_ASSET_PATH");
    }
  }

  const prior = await receiptHistory(receiptDirectory, source, true);
  const reusable = new Set(prior?.binding ? prior.receipt.assets.map(asset => asset.assetId) : []);
  const receipts = [];
  const archived = !localOnly && source.id === TELDEX_ID && process.env.MOONLIGHT_TELDEX_RECORD === "1"
    ? await teldexRecord(source) : null;
  for (const asset of source.assets) {
    if (archived && asset.id === archived.assetId) {
      receipts.push(archived);
      continue;
    }
    if (asset.expectedBytes > 256 * 1024 * 1024) {
      throw new RegistryError("asset exceeds the 256 MiB ingestion budget", "ASSET_TOO_LARGE");
    }
    const localPath = confinedPath(rawDirectory, asset.fileName);
    let buffer = localOnly || reusable.has(asset.id) ? await verifiedLocalAsset(source.id, asset, localPath) : null;
    if (buffer === null && localOnly) throw new RegistryError("missing local asset: " + asset.id, "ENOENT");
    if (buffer === null) {
      buffer = await downloadRegisteredBytes(source.id, asset, fetchImpl);
      verifyAssetBuffer(source.id, asset, buffer);
      await writeOrVerifyFile(localPath, buffer);
    }
    receipts.push({
      assetId: asset.id,
      role: asset.role,
      expectedBytes: asset.expectedBytes,
      actualBytes: buffer.length,
      gitSha1: gitBlobSha1(buffer),
      sha256: sha256(buffer),
      localPath: path.relative(ROOT, localPath),
    });
  }

  const receipt = {
    schemaVersion: 1,
    sourceId: source.id,
    sourceStatus: source.status,
    ...distributionIdentity(source.origin),
    license: source.license.spdx,
    attribution: source.license.attribution,
    rawCommitPolicy: "never-commit",
    assets: receipts,
  };
  const receiptPath = await storeReceipt(receiptDirectory, source, receipt);
  if (localOnly) return { receipt, receiptPath };
  // Old checkouts compare receipt bytes exactly. Keep the location binding separate.
  const bindingPath = receiptPath + ".verified.json";
  const binding = {
    schemaVersion: 1, assetManifestSha256: assetManifestSha256(source),
    receiptSha256: sha256(receiptBytes(receipt)),
  };
  await writeOrVerifyFile(bindingPath, receiptBytes(binding));
  return { receipt, receiptPath, bindingPath };
}

function receiptBytes(receipt) {
  return Buffer.from(`${JSON.stringify(receipt, null, 2)}\n`);
}

function assetManifestSha256(source) {
  const sorted = JSON.stringify(source.assets, (_, value) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]]))
      : value);
  return sha256(Buffer.from(sorted));
}

async function verifiedLocalAsset(sourceId, asset, file) {
  let info;
  try {
    info = await lstat(file);
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
  if (!info.isFile() || info.isSymbolicLink() || info.size !== asset.expectedBytes || await realpath(file) !== file) {
    throw new RegistryError("existing ingestion file is unsafe or changed", "INTEGRITY_MISMATCH");
  }
  const bytes = await readFile(file);
  try {
    verifyAssetBuffer(sourceId, asset, bytes);
  } catch (error) {
    throw new RegistryError(`existing ingestion bytes changed: ${error.message}`, "INTEGRITY_MISMATCH");
  }
  return bytes;
}

async function receiptHistory(directory, source, allowOriginalSubset = false) {
  const expanded = expandedReceiptPath(directory, source);
  const original = confinedPath(directory, `${source.id}.json`);
  for (const file of [expanded, original]) {
    const prior = await optionalReceipt(file);
    const binding = (await optionalReceipt(file + ".verified.json"))?.value;
    if (!prior && !binding) continue;
    const receipt = prior?.value;
    if (!Array.isArray(receipt?.assets) || !receipt.assets.length || receipt.assets.some(asset => !asset?.assetId)) {
      throw new RegistryError("existing ingestion receipt is missing or invalid", "RECEIPT_INVALID");
    }
    const ids = new Set(receipt.assets.map(asset => asset.assetId));
    const assets = allowOriginalSubset && file === original
      ? source.assets.filter(asset => ids.has(asset.id)) : source.assets;
    const covered = { ...source, assets };
    try {
      validateReceipt(covered, receipt);
    } catch (error) {
      throw new RegistryError(`existing ingestion receipt is invalid: ${error.message}`, "RECEIPT_INVALID");
    }
    if (binding && (binding.schemaVersion !== 1 || binding.receiptSha256 !== sha256(prior.bytes)
        || binding.assetManifestSha256 !== assetManifestSha256(covered))) {
      throw new RegistryError(`${source.id}: existing ingestion receipt binding changed`, "RECEIPT_INVALID");
    }
    return { receipt, binding };
  }
  return null;
}

function expandedReceiptPath(directory, source) {
  const revision = sha256(Buffer.from(JSON.stringify(source.assets)));
  return confinedPath(directory, `${source.id}.${revision}.json`);
}

async function storeReceipt(directory, source, receipt) {
  const originalPath = confinedPath(directory, `${source.id}.json`);
  const bytes = receiptBytes(receipt);
  try {
    await writeOrVerifyFile(originalPath, bytes);
    return originalPath;
  } catch (error) {
    if (error.code !== "INTEGRITY_MISMATCH") throw error;
    const stat = await lstat(originalPath);
    if (!stat.isFile() || stat.size >= bytes.length) throw error;
    const original = await readJson(originalPath);
    if (!Array.isArray(original?.assets)) throw error;
    const priorIds = new Set(original.assets.map(asset => asset.assetId));
    if (!priorIds.size || priorIds.size >= receipt.assets.length) throw error;
    const retained = source.assets.filter(asset => priorIds.has(asset.id));
    validateReceipt({ ...source, assets: retained }, original);
  }
  const file = expandedReceiptPath(directory, source);
  await writeOrVerifyFile(file, bytes);
  return file;
}

async function optionalReceipt(file) {
  let info;
  try {
    info = await lstat(file);
  } catch (error) {
    if (error?.code !== "ENOENT") throw error;
    return null;
  }
  if (!info.isFile() || info.isSymbolicLink()) {
    throw new RegistryError("existing ingestion receipt is unsafe", "RECEIPT_INVALID");
  }
  const bytes = await readFile(file);
  try {
    const value = JSON.parse(bytes);
    if (value && typeof value === "object" && !Array.isArray(value)) return { value, bytes };
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
  }
  throw new RegistryError("existing ingestion receipt must be a JSON object", "RECEIPT_INVALID");
}

const MAX_RATE_LIMIT_WAIT_MS = 120_000;

function rateLimitWait(headers) {
  const retryAfter = headers.get("retry-after");
  if (retryAfter === null) return 60_000;
  if (/^\d+$/.test(retryAfter)) return Math.max(1000, Number(retryAfter) * 1000);

  // Date.parse alone also accepts signed numbers, fractions and local dates.
  const until = Date.parse(retryAfter);
  if (!Number.isFinite(until) || new Date(until).toUTCString() !== retryAfter) return null;
  const serverTime = Date.parse(headers.get("date"));
  const now = Date.now();
  return Math.max(1000, until - now, Number.isFinite(serverTime) ? until - serverTime : 0);
}

export async function fetchRegisteredAsset(sourceId, asset, fetchImpl, signal = AbortSignal.timeout(60_000)) {
  const range = asset.byteRange;
  const end = range && range.start + asset.expectedBytes - 1;
  const archiveFile = TELDEX_ASSETS.has(asset.url) && asset.url.startsWith(TELDEX_PREFIX);
  const options = {
    headers: {
      "User-Agent": "moonlight-piano/0.1 (https://github.com/winter-loo/moonlight-piano)",
      ...(range && { Range: `bytes=${range.start}-${end}` }),
    },
    redirect: archiveFile ? "manual" : "error",
    signal,
  };
  let response = await fetchImpl(asset.url, options);
  if (archiveFile && [301, 302, 303, 307, 308].includes(response.status)) {
    const location = response.headers.get("location");
    await response.body?.cancel();
    const mirror = location && URL.canParse(location) ? new URL(location) : null;
    const itemPath = new URL(asset.url).pathname.replace("/download/", "/items/");
    if (!mirror || mirror.protocol !== "https:" || !mirror.hostname.endsWith(".archive.org") ||
        mirror.username || mirror.password || mirror.port || mirror.search || mirror.hash ||
        !/^\/\d+\/items\//.test(mirror.pathname) || mirror.pathname.replace(/^\/\d+/, "") !== itemPath) {
      throw new RegistryError("archive redirect does not identify the registered file", "INTEGRITY_MISMATCH");
    }
    response = await fetchImpl(mirror.href, { ...options, redirect: "error" });
  }
  if (!response.ok) {
    const error = new RegistryError(`${sourceId}:${asset.id} download failed with HTTP ${response.status}`, "DOWNLOAD_FAILED");
    error.status = response.status;
    if (response.status === 429 || response.headers.has("retry-after")) error.retryAfterMs = rateLimitWait(response.headers);
    // A failure cancelling the error body must not turn a rate limit into a short timeout retry.
    await response.body?.cancel().catch(() => {});
    throw error;
  }
  if (!range && (response.status !== 200 || response.headers.has("content-range"))) {
    await response.body?.cancel();
    throw new RegistryError("server did not return a complete registered file", "INTEGRITY_MISMATCH");
  }
  if (range && (response.status !== 206 || response.headers.get("content-range") !==
      `bytes ${range.start}-${end}/${range.totalBytes}`)) {
    await response.body?.cancel();
    throw new RegistryError("server did not return the registered source byte range", "INTEGRITY_MISMATCH");
  }
  if (!response.body) throw new RegistryError("download has no body", "DOWNLOAD_FAILED");
  return response;
}

async function downloadAttempt(sourceId, asset, fetchImpl, idleMs) {
  const idle = new AbortController();
  const signal = AbortSignal.any([idle.signal, AbortSignal.timeout(300_000)]);
  let timer;
  function progress() {
    clearTimeout(timer);
    timer = setTimeout(() => idle.abort(new DOMException("download stalled", "TimeoutError")), idleMs);
  }
  progress();
  try {
    const response = await fetchRegisteredAsset(sourceId, asset, fetchImpl, signal);
    progress();
    const chunks = [];
    let size = 0;
    for await (const chunk of response.body) {
      if (!chunk.length) continue;
      size += chunk.length;
      if (size > asset.expectedBytes) {
        throw new RegistryError("download exceeds registered byte count", "INTEGRITY_MISMATCH");
      }
      progress();
      chunks.push(chunk);
    }
    return Buffer.concat(chunks, size);
  } finally {
    clearTimeout(timer);
  }
}

export async function downloadRegisteredBytes(sourceId, asset, fetchImpl, sleep = delay) {
  let retriedRateLimit = false;
  let idleMs = 60_000;
  for (let attempt = 1; ; attempt++) {
    try {
      return await downloadAttempt(sourceId, asset, fetchImpl, idleMs);
    } catch (error) {
      const limited = error.status === 429;
      const reset = ["ECONNRESET", "UND_ERR_SOCKET"].includes(error.cause?.code);
      if (!limited && !reset && error.name !== "TimeoutError" && ![500, 502, 503, 504].includes(error.status)) throw error;
      const reason = reset ? "connection reset" : error.name === "TimeoutError" ? "request timeout" : `HTTP ${error.status}`;
      if (attempt === 3 || (limited && retriedRateLimit)) {
        throw new RegistryError(`${sourceId}:${asset.id} download failed after ${attempt} attempts (${reason})`, "DOWNLOAD_FAILED");
      }
      let wait = 1000 * attempt;
      if (error.name === "TimeoutError") idleMs = 120_000;
      if (limited || error.retryAfterMs !== undefined) {
        wait = error.retryAfterMs;
        if (!Number.isFinite(wait) || wait > MAX_RATE_LIMIT_WAIT_MS) {
          const problem = wait > MAX_RATE_LIMIT_WAIT_MS ? `exceeds ${MAX_RATE_LIMIT_WAIT_MS / 1000} seconds` : "is invalid";
          throw new RegistryError(`${sourceId}:${asset.id} ${reason} Retry-After ${problem}, stopping download`, "DOWNLOAD_FAILED");
        }
        if (limited) retriedRateLimit = true;
      }
      console.warn(`${sourceId}:${asset.id} ${reason} on attempt ${attempt}, retrying in ${wait} ms`);
      await sleep(wait);
    }
  }
}

export function verifyAssetBuffer(sourceId, asset, buffer) {
  if (buffer.length !== asset.expectedBytes) throw new RegistryError(`${sourceId}:${asset.id} byte length changed: expected ${asset.expectedBytes}, got ${buffer.length}`, "INTEGRITY_MISMATCH");
  const actualGitSha1 = gitBlobSha1(buffer);
  if (actualGitSha1 !== asset.integrity.value) throw new RegistryError(`${sourceId}:${asset.id} git-sha1 changed: expected ${asset.integrity.value}, got ${actualGitSha1}`, "INTEGRITY_MISMATCH");
  const actualSha256 = sha256(buffer);
  if (actualSha256 !== asset.integrity.sha256) throw new RegistryError(`${sourceId}:${asset.id} sha256 changed: expected ${asset.integrity.sha256}, got ${actualSha256}`, "INTEGRITY_MISMATCH");
}

export async function sealHoldoutManifest({
  manifestPath,
  manifestNoncePath,
  candidateId,
  candidateArtifactPath,
  metricPlanPath,
  outputPath,
  custodian,
}) {
  const absoluteManifest = path.resolve(manifestPath);
  const absoluteNonce = path.resolve(manifestNoncePath);
  assertOutsideRepository(absoluteManifest, "private holdout manifest");
  assertOutsideRepository(absoluteNonce, "private holdout manifest nonce");
  if (!nonEmpty(candidateId) || !nonEmpty(custodian)) throw new RegistryError("candidateId and custodian are required", "HOLDOUT_INVALID");

  const [manifest, manifestNonce, candidateArtifact, metricPlanBytes] = await Promise.all([
    readFile(absoluteManifest),
    readFile(absoluteNonce),
    readFile(path.resolve(candidateArtifactPath)),
    readFile(path.resolve(metricPlanPath)),
  ]);
  if (manifestNonce.length < 32) {
    throw new RegistryError("private holdout manifest nonce must contain at least 32 bytes of custodian entropy", "HOLDOUT_INVALID");
  }
  const metricPlan = validateMetricPlan(metricPlanBytes);
  const manifestCommitment = sha256(Buffer.concat([
    Buffer.from("moonlight-holdout-manifest-v1\0", "utf8"),
    manifestNonce,
    Buffer.from("\0", "utf8"),
    manifest,
  ]));
  const receipt = {
    schemaVersion: 1,
    protocolId: "professional-piano-outer-test-v1",
    candidateId,
    custodian,
    candidateArtifactSha256: sha256(candidateArtifact),
    candidateArtifactBytes: candidateArtifact.length,
    manifestCommitmentSha256: manifestCommitment,
    metricPlanSha256: sha256(metricPlanBytes),
    metricPlanSchemaVersion: metricPlan.schemaVersion,
    disclosure: "commitments only; private manifest nonce and holdout locators remain with the custodian",
  };
  await mkdir(path.dirname(path.resolve(outputPath)), { recursive: true });
  await writeFile(path.resolve(outputPath), `${JSON.stringify(receipt, null, 2)}\n`);
  return receipt;
}

export async function buildProvenanceReport({ receiptsDirectory, requireAllReceipts = false, registryOptions = {} }) {
  if (typeof requireAllReceipts !== "boolean") throw new RegistryError("requireAllReceipts must be boolean", "CLI_INVALID");
  const validated = await loadAndValidateRegistry(registryOptions);
  const sources = [];
  for (const source of validated.registry.sources) {
    const history = await receiptHistory(receiptsDirectory, source);
    const receipt = history?.receipt;
    if (receipt && source.id === TELDEX_ID && process.env.MOONLIGHT_TELDEX_RECORD === "1") {
      const license = receipt.assets.find(a => a.assetId === "license");
      if (!isDeepStrictEqual(license, await teldexRecord(source))) {
        throw new RegistryError("Teldex receipt does not match the historical record", "RECEIPT_INVALID");
      }
    }
    if (!receipt && requireAllReceipts && source.status !== "blocked") {
      throw new RegistryError(`${source.id}: required ingestion receipt is missing`, "RECEIPT_MISSING");
    }
    sources.push({
      id: source.id,
      title: source.title,
      status: source.status,
      creator: source.origin.creator,
      instrument: source.origin.instrument,
      license: source.license.spdx,
      attribution: source.license.attribution,
      productModelFitting: source.permittedUse.modelParameterFitting,
      ...distributionIdentity(source.origin),
      registeredAssets: source.assets.map((asset) => ({ id: asset.id, role: asset.role, integrity: asset.integrity })),
      ingested: Boolean(receipt),
      licenseRecordSha256: receipt?.assets.find(a => a.assetId === "license")?.evidenceRecordSha256 ?? null,
      assetManifestSha256: history?.binding?.assetManifestSha256 ?? null,
      receiptAssets: receipt?.assets?.map((asset) => ({ assetId: asset.assetId, sha256: asset.sha256, actualBytes: asset.actualBytes })) ?? [],
    });
  }
  return {
    schemaVersion: 1,
    registryId: validated.registry.registryId,
    outerTest: {
      protocolId: validated.holdout.id,
      status: validated.holdout.status,
      storage: validated.holdout.storage,
      repositoryContainsData: false,
      candidateFreezeRequired: true,
    },
    sources,
  };
}

function validateReceipt(source, receipt) {
  if (receipt?.schemaVersion !== 1) throw new RegistryError(`${source.id}: ingestion receipt schema is unsupported`, "RECEIPT_INVALID");
  for (const [field, expected] of [
    ["sourceId", source.id],
    ["sourceStatus", source.status],
    ...Object.entries(distributionIdentity(source.origin)),
    ["license", source.license.spdx],
    ["attribution", source.license.attribution],
    ["rawCommitPolicy", "never-commit"],
  ]) {
    if (receipt[field] !== expected) throw new RegistryError(`${source.id}: ingestion receipt ${field} does not match the registry`, "RECEIPT_INVALID");
  }
  if (!Array.isArray(receipt.assets) || receipt.assets.length !== source.assets.length) {
    throw new RegistryError(`${source.id}: ingestion receipt asset set is incomplete`, "RECEIPT_INVALID");
  }
  const byId = new Map(receipt.assets.map((asset) => [asset.assetId, asset]));
  for (const registered of source.assets) {
    const received = byId.get(registered.id);
    if (received?.evidenceRecordSha256 !== undefined &&
        (source.id !== TELDEX_ID || registered.id !== "license" || received.localPath !== null ||
         received.evidenceRecordSha256 !== RECORD_HASH || process.env.MOONLIGHT_TELDEX_RECORD !== "1")) {
      throw new RegistryError("unexpected historical license receipt", "RECEIPT_INVALID");
    }
    if (!received
      || received.role !== registered.role
      || received.expectedBytes !== registered.expectedBytes
      || received.actualBytes !== registered.expectedBytes
      || received.gitSha1 !== registered.integrity.value
      || received.sha256 !== registered.integrity.sha256) {
      throw new RegistryError(`${source.id}:${registered.id}: ingestion receipt does not prove the registered bytes`, "RECEIPT_INVALID");
    }
  }
}

export function provenanceReportMarkdown(report) {
  const lines = [
    "# Acoustic evidence provenance report",
    "",
    `Registry: \`${report.registryId}\``,
    "",
    "## Immutable outer test",
    "",
    `- Protocol: \`${report.outerTest.protocolId}\``,
    `- Status: ${report.outerTest.status}`,
    `- Storage: ${report.outerTest.storage}`,
    `- Repository contains data: ${report.outerTest.repositoryContainsData ? "yes" : "no"}`,
    `- Candidate freeze required: ${report.outerTest.candidateFreezeRequired ? "yes" : "no"}`,
    "",
    "## Registered sources",
    "",
  ];
  for (const source of report.sources) {
    lines.push(
      `### ${source.title}`,
      "",
      `- ID: \`${source.id}\``,
      `- Status: ${source.status}`,
      `- Creator / instrument: ${source.creator} / ${source.instrument}`,
      `- License: ${source.license}`,
      `- Attribution: ${source.attribution}`,
      `- Product model fitting: ${source.productModelFitting ? "allowed by registered policy" : "isolated"}`,
      source.distributionItem ? `- Distribution item: ${source.distributionItem}` :
        source.distributionDoi ? `- Distribution DOI: ${source.distributionDoi}` : `- Pinned distribution commit: \`${source.distributionCommit}\``,
      `- Ingestion receipt present: ${source.ingested ? "yes" : "no"}`,
      ...(source.licenseRecordSha256 ? [`- Historical license verification (no HTML fetched): ${source.licenseRecordSha256}`] : []),
      "",
    );
    for (const asset of source.registeredAssets) lines.push(`  - ${asset.id} (${asset.role}): ${asset.integrity.algorithm}:${asset.integrity.value}`);
    if (source.receiptAssets.length > 0) {
      lines.push("");
      for (const asset of source.receiptAssets) lines.push(`  - receipt ${asset.assetId}: sha256:${asset.sha256}, ${asset.actualBytes} bytes`);
    }
    lines.push("");
  }
  return `${lines.join("\n")}\n`;
}

async function readExistingFile(filePath, length) {
  const info = await lstat(filePath);
  if (!info.isFile() || info.isSymbolicLink() || info.size !== length) {
    throw new RegistryError("existing ingestion file is unsafe or changed", "INTEGRITY_MISMATCH");
  }
  return readFile(filePath);
}

async function writeOrVerifyFile(filePath, bytes) {
  try {
    await writeFile(filePath, bytes, { flag: "wx" });
  } catch (error) {
    if (error.code !== "EEXIST") throw error;
    if (!(await readExistingFile(filePath, bytes.length)).equals(bytes)) {
      throw new RegistryError("existing ingestion bytes changed", "INTEGRITY_MISMATCH");
    }
  }
}

function confinedPath(directory, fileName) {
  const base = path.resolve(directory);
  const target = path.resolve(base, fileName);
  const relative = path.relative(base, target);
  if (!relative || relative.startsWith("..") || path.isAbsolute(relative) || path.basename(fileName) !== fileName) {
    throw new RegistryError(`asset fileName escapes raw directory: ${fileName}`, "PATH_INVALID");
  }
  return target;
}

function assertOutsideRepository(absolutePath, label) {
  const relativeToRoot = path.relative(ROOT, absolutePath);
  if (!relativeToRoot.startsWith("..") && !path.isAbsolute(relativeToRoot)) {
    throw new RegistryError(`${label} must live outside the repository`, "HOLDOUT_EXPOSURE_RISK");
  }
}

function validateMetricPlan(bytes) {
  let plan;
  try {
    plan = JSON.parse(Buffer.from(bytes).toString("utf8"));
  } catch {
    throw new RegistryError("metric plan must be valid JSON", "HOLDOUT_INVALID");
  }
  if (
    plan?.schemaVersion !== 1
    || !Array.isArray(plan?.metrics)
    || plan.metrics.length === 0
    || plan.metrics.some((metric) => !nonEmpty(metric?.id) || !Number.isFinite(metric?.threshold))
    || !nonEmpty(plan?.statisticalMethod)
    || !nonEmpty(plan?.failureCriteria)
  ) {
    throw new RegistryError("metric plan must freeze metrics, thresholds, statisticalMethod, and failureCriteria", "HOLDOUT_INVALID");
  }
  return plan;
}

function nonEmpty(value) {
  return typeof value === "string" && value.trim().length > 0;
}

function plainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isoDate(value) {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(`${value}T00:00:00Z`));
}

const VIENNA_ORIGINALS = new Set([
  "https://repo.mdw.ac.at/projects/IWK/the_vienna_4x22_piano_corpus/data/midi/Chopin_op38_p01.mid",
  "https://repo.mdw.ac.at/projects/IWK/the_vienna_4x22_piano_corpus/data/audio/Chopin_Ballade/Chopin_op38_p01.wav",
  "https://repo.mdw.ac.at/projects/IWK/the_vienna_4x22_piano_corpus/data/audio/Chopin_Ballade/Chopin_op38_FirstOnsets.txt",
]);

const PRINCETON_DEPOSITS = new Map([
  ["10.34770/r75s-9j74", "https://g-ef94ef.f0ad1.36fe.data.globus.org/10.34770/r75s-9j74/36/"],
  ["10.34770/5d16-w750", "https://g-ef94ef.f0ad1.36fe.data.globus.org/10.34770/5d16-w750/389/"],
]);

const ZENODO_DEPOSITS = new Map([
  ["10.5281/zenodo.3237929", {
    root: "https://zenodo.org/records/3237929/",
    file: /^files\/(?:audio-data|pedal-data|pedal-label)\.zip\?bytes=\d+-\d+$/,
  }],
  ["10.5281/zenodo.3242149", {
    root: "https://zenodo.org/records/3242149/",
    archive: "files/88notes_v96_no-pedal.zip",
    file: /^files\/(?:isolated-note_(?:no-pedal|pedal)|repeated-note_(?:no-pedal|anticipatory-pedal))\.(mid|aif)(?:\?bytes=\d+-\d+)?$/,
  }],
  ["10.5281/zenodo.3271370", {
    root: "https://zenodo.org/records/3271370/",
    file: /^files\/Data\.zip\?bytes=\d+-\d+$/,
  }],
]);

const TELDEX_ITEM = "master-tracks-the-open-well-tempered-clavier";
const TELDEX_PUBLISHER = `https://kimikoishizaka.bandcamp.com/album/${TELDEX_ITEM}`;
const TELDEX_PREFIX = `https://archive.org/download/${TELDEX_ITEM}/Kimiko%20Ishizaka%20-%20Master%20Tracks-%20The%20Open%20Well-Tempered%20Clavier%20-%20`;
const TELDEX_ASSETS = new Set([
  `https://web.archive.org/web/20210127042047id_/https://music.kimiko-piano.com/album/${TELDEX_ITEM}`,
  TELDEX_PREFIX + "Teldex-Microphone-Placement.jpg",
  TELDEX_PREFIX + "05%201-4%20-%20Mic%2005%20%28Neumann%20M50%29-%20Surround%20Left.flac",
  TELDEX_PREFIX + "06%201-4%20-%20Mic%2006%20%28Neumann%20M50%29-%20Surround%20Right.flac",
  TELDEX_PREFIX + "10%201-4%20-%20Mic%2010%20%28Neumann%20U67%29-%20ORTF%20Left.flac",
  TELDEX_PREFIX + "11%201-4%20-%20Mic%2011%20%28Neumann%20U67%29-%20ORTF%20Right.flac",
]);

function distributionIdentity(origin) {
  if (origin.distributionItem) return { distributionItem: origin.distributionItem };
  return origin.distributionDoi ? { distributionDoi: origin.distributionDoi } : { distributionCommit: origin.distributionCommit };
}

function validatePinnedAssetUrl(value, origin = {}) {
  const { distributionRepository: repository, distributionCommit: commit, canonicalUrl, distributionDoi } = origin ?? {};
  if (origin?.distributionItem !== undefined) {
    return origin.distributionItem === TELDEX_ITEM && TELDEX_ASSETS.has(value) ? null :
      "URL must identify a reviewed Teldex master, setup photograph or publisher license record";
  }
  if (distributionDoi !== undefined) {
    const deposit = ZENODO_DEPOSITS.get(distributionDoi);
    if (deposit) {
      if (value === deposit.root + "export/datacite-xml") return null;
      if (deposit.archive && value === deposit.root + deposit.archive) return null;
      if (typeof value === "string" && value.startsWith(deposit.root) &&
          deposit.file.test(value.slice(deposit.root.length))) return null;
      return "URL must identify a reviewed file or license record in the declared Zenodo deposit";
    }
    const root = PRINCETON_DEPOSITS.get(distributionDoi);
    if (!root || typeof value !== "string" || !value.startsWith(root) ||
        !/^[a-zA-Z0-9_.-]+(?:\/[a-zA-Z0-9_.-]+)*$/.test(value.slice(root.length)) ||
        new URL(value).href !== value) return "URL must identify a file within the declared Princeton deposit";
    return null;
  }
  if (typeof value !== "string" || !nonEmpty(repository) || !/^[0-9a-f]{40}$/.test(commit ?? "")) {
    return "URL, repository, and immutable commit are required";
  }
  let parsed;
  try {
    parsed = new URL(value);
  } catch {
    return "URL must be valid";
  }
  if (repository === "CPJKU/vienna4x22" && canonicalUrl === "https://doi.org/10.21939/4X22" && VIENNA_ORIGINALS.has(value)) {
    return null;
  }
  if (parsed.protocol !== "https:" || parsed.hostname !== "raw.githubusercontent.com") {
    return "URL must use HTTPS raw.githubusercontent.com distribution";
  }
  const segments = parsed.pathname.split("/").filter(Boolean);
  if (segments.length < 4) return "URL must contain owner, repository, commit, and asset path";
  const urlRepository = `${segments[0]}/${segments[1]}`;
  if (urlRepository !== repository) return `URL repository ${urlRepository} does not match declared ${repository}`;
  if (segments[2] !== commit) return `URL commit ${segments[2]} does not match declared ${commit}`;
  return null;
}

async function readJson(filePath) {
  return JSON.parse(await readFile(filePath, "utf8"));
}

function parseCli(argumentsList) {
  const [command, ...rest] = argumentsList;
  const options = {};
  for (let index = 0; index < rest.length; index += 2) {
    const key = rest[index];
    const value = rest[index + 1];
    if (!key?.startsWith("--") || value === undefined) throw new RegistryError(`invalid CLI argument near ${key ?? "<end>"}`, "CLI_INVALID");
    options[key.slice(2)] = value;
  }
  return { command, options };
}

async function cli() {
  const { command, options } = parseCli(process.argv.slice(2));
  if (command === "verify-teldex-record") {
    const { registry } = await loadAndValidateRegistry();
    console.log(JSON.stringify(await teldexRecord(registry.sources.find(s => s.id === TELDEX_ID))));
    return;
  }
  if (command === "validate") {
    const result = await loadAndValidateRegistry();
    console.log(`validated ${result.registry.sources.length} acoustic source(s)`);
    return;
  }
  if (command === "ingest" || command === "verify-local") {
    if (!options.source) throw new RegistryError("--source is required", "CLI_INVALID");
    const outputRoot = path.resolve(options.output ?? path.join(ROOT, "work/acoustic-data"));
    const localOnly = command === "verify-local";
    const { receiptPath } = await ingestSource({ sourceId: options.source, outputRoot, localOnly });
    console.log(`${localOnly ? "verified" : "ingested"} ${options.source} receipt=${receiptPath}`);
    return;
  }
  if (command === "ingest-all") {
    const outputRoot = path.resolve(options.output ?? path.join(ROOT, "work/acoustic-data"));
    const results = await ingestAllSources({ outputRoot });
    console.log(`ingested ${results.length} registered acoustic source(s)`);
    return;
  }
  if (command === "report") {
    const outputBase = path.resolve(options.output ?? path.join(ROOT, "work/acoustic-data/provenance-report"));
    const receiptsDirectory = path.resolve(options.receipts ?? path.join(ROOT, "work/acoustic-data/receipts"));
    const requireAll = options["require-all"] === undefined ? false : options["require-all"] === "true";
    if (options["require-all"] !== undefined && !["true", "false"].includes(options["require-all"])) throw new RegistryError("--require-all must be true or false", "CLI_INVALID");
    const report = await buildProvenanceReport({ receiptsDirectory, requireAllReceipts: requireAll });
    await mkdir(path.dirname(outputBase), { recursive: true });
    await writeFile(`${outputBase}.json`, `${JSON.stringify(report, null, 2)}\n`);
    await writeFile(`${outputBase}.md`, provenanceReportMarkdown(report));
    console.log(`wrote ${outputBase}.json and ${outputBase}.md`);
    return;
  }
  if (command === "seal-holdout") {
    for (const required of ["manifest", "manifest-nonce", "candidate", "candidate-artifact", "metric-plan", "output", "custodian"]) if (!options[required]) throw new RegistryError(`--${required} is required`, "CLI_INVALID");
    const receipt = await sealHoldoutManifest({
      manifestPath: options.manifest,
      manifestNoncePath: options["manifest-nonce"],
      candidateId: options.candidate,
      candidateArtifactPath: options["candidate-artifact"],
      metricPlanPath: options["metric-plan"],
      outputPath: options.output,
      custodian: options.custodian,
    });
    console.log(`sealed holdout commitment ${receipt.manifestCommitmentSha256}`);
    return;
  }
  throw new RegistryError("usage: acoustic-data-registry.mjs <validate|ingest|ingest-all|verify-local|report|seal-holdout> [options]", "CLI_INVALID");
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  cli().catch((error) => {
    console.error(`${error.name ?? "Error"}: ${error.message}`);
    process.exitCode = 1;
  });
}
