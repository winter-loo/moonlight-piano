# Acoustic data registry and immutable holdout protocol

The physical-piano project can use external recordings as **offline evidence**,
but runtime instruments may contain only physical parameters, reduced models,
and other permitted coefficients. Raw note, release, pedal, and resonance audio
must never be committed or embedded in a model pack.

## Registry

`data/acoustic/registry.json` records, for every source:

- origin and distribution identity (Git commit or reviewed deposit DOI);
- retrieval date;
- SPDX license and checksummed license evidence;
- explicit commercial, fitting, runtime, redistribution, and research use;
- processing steps;
- byte length and Git blob checksum for every asset;
- whether the source is product-eligible, research-only, or blocked.

`data/acoustic/license-policy.json` is deliberately fail-closed. Unknown licenses
fail validation. Non-commercial sources cannot enter product model fitting.
Share-alike sources require a matching entry in `data/acoustic/legal-clearances.json` before they can be marked product-eligible. Each clearance record binds the source, SPDX license, explicit approval status, reviewer/date, and a SHA-256 digest of the independently reviewed legal evidence.

## Reproducible ingestion

The first registered acoustic probe is the Salamander Grand Piano C4 file and
its source/license README, pinned to commit
`efd8296360f9526e379bfbe5c1698ff54d6a1d34` of `Tonejs/audio`. The source README
identifies Alexander Holm, a Yamaha C5, and CC BY 3.0. The full upstream library
contains 16 velocity layers sampled in minor thirds; this ticket downloads only
the registered C4 probe needed to prove the evidence pipeline.

```bash
npm run acoustic:validate
npm run acoustic:ingest:all
npm run acoustic:report
```

The bitKlavier Piano Bar and House ORTF releases have distinct Princeton Data Commons DOIs. Each registry entry binds its DOI to the corresponding published Globus directory and pins the bytes of three recordings and the bundled license notice. The SHA-1 field is computed in Git blob format and the SHA-256 field covers the raw bytes.

For Vienna 4x22, the match edition and attribution README are pinned to a CPJKU commit. The original DAT transfer and first-onset table are served separately by mdw. The importer accepts their two exact HTTPS URLs for that corpus DOI and verifies the registered length, blob digest and SHA-256 before use.

Downloads go under ignored `work/acoustic-data/raw/`. On every ingestion the
tool validates current policy, length, Git blob SHA-1 and SHA-256. Whole files
require HTTP 200 without a Content-Range header. An excerpt requires HTTP 206
with the exact registered start, end and parent length. A Zenodo `?bytes=` query
must agree with that range.

After a successful source ingestion, `<receipt>.verified.json` pairs the SHA-256
of the unchanged receipt bytes with the SHA-256 of the registered asset list.
The latter uses UTF-8 compact JSON with recursively sorted object keys and
preserves array order. This includes URLs, ranges, parent lengths, names and
hashes. The separate file keeps older checkouts compatible. The hashes detect
changes in a trusted local workspace. They are not publisher signatures.

On repeat runs the importer verifies the receipt, binding and raw files before
reuse. Missing raw files require their original download. Changed bytes, unsafe
paths and inconsistent bindings fail without overwriting the local evidence.
An old receipt without a binding still describes the prior measurements. It
cannot establish the earlier URL or range. The first new ingestion must fetch
all unbound assets before creating a binding. The JSON provenance report uses
`assetManifestSha256: null` for an unbound receipt. To check the live source
from scratch, use a separate empty output directory.

```sh
node scripts/acoustic-data-registry.mjs ingest --source salamander-tonejs-c4 --output work/acoustic-fresh
node scripts/acoustic-data-registry.mjs ingest --source qmul-chopin-continuous-pedal --output work/acoustic-fresh
node --experimental-strip-types --test tests/unit/acoustic-registry-io.test.mjs
```

Run both ingestion commands a second time to exercise local reuse. The workflows
never upload or share raw files. Only the Teldex publisher HTML uses historical
verification in CI. The [pinned record](../../data/acoustic/teldex-license-record.json)
matches the local original and the license entry in [the earlier CI receipt](https://github.com/winter-loo/moonlight-piano/actions/runs/46984348979/artifacts/15661164369).
It records the original URL, length, Git blob SHA-1 and SHA-256. The CI steps set
`MOONLIGHT_TELDEX_RECORD=1` and fail on record, attribution or source mismatch.
They still verify the photograph and four audio ranges. A null license path and
the record hash distinguish historical evidence from a new fetch. This cannot
detect a change to the live publisher page or provide a new legal review.

Run `node scripts/acoustic-data-registry.mjs verify-teldex-record` offline to
check the binding. For an independent origin check, leave the variable unset
and ingest into a fresh directory with `--output work/teldex-origin-check`.
Keep local and CI receipts in separate directories.

Registry ingestion and analysis preparation share a three-attempt limit per asset.
HTTP 429 permits one retry within that limit. The downloader honors `Retry-After`
in whole seconds or as a GMT HTTP date, waits at least one second, and waits
one minute if the header is absent. An invalid value or a wait longer than two
minutes stops the download. Wait for the publisher to lift the limit before
running the command again. Each retry starts at the registered URL and repeats
the same range and redirect checks. A second 429 fails the command. Timeouts
and HTTP 500, 502, 503 and 504 retain the one- and two-second retry delays.
The initial limit is 60 seconds for headers and for each gap between nonempty
body chunks. After a timeout, later attempts for that asset allow 120 seconds
of inactivity. Each attempt still ends after five minutes at most. A socket
closure or timeout discards partial bytes and uses the same three-attempt budget.

For an expanded source, ingestion verifies every registered file before writing the current receipt. If the immutable original receipt covers a verified subset, its bytes stay at the original path and the expanded receipt uses the asset-manifest digest in its filename. The provenance report selects the receipt for the registered asset set. This lets prior checkouts and later calibration runs use the same raw-data directory.

For a complete local copy, run `node scripts/acoustic-data-registry.mjs verify-local --source qmul-disklavier-pedalling` to verify the 43 files and issue the matching receipt. This command checks the registered size, Git blob digest and SHA-256 for every file, including the license. Missing files, links and altered bytes fail without a network fallback. Local verification does not issue a new origin binding. Network ingestion requires one before reusing cached assets.

The provenance report is written as Markdown and JSON under
`work/acoustic-data/`; those reports and receipts can be attached to a model-pack
or release review. Raw audio remains excluded.

## Development evidence roles

`data/acoustic/development-splits.json` separates:

1. calibration;
2. inspectable development validation;
3. cross-piano validation;
4. the immutable outer test.

An inspectable asset cannot appear in more than one role. The outer test commits
no asset reference at all.

The register decay study uses [Salamander Grand Piano v3 by Alexander Holm](https://github.com/sfzinstruments/SalamanderGrandPiano/tree/3382bf9496bba2486f5ab0de55a264d1dfc38404),
licensed under [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
The 90 development-validation assets cover the 30 sampled positions from A0
through C8 in minor thirds at layers 3, 8 and 13. These are layer numbers.
The strike velocities, release times and pedal trajectories are unknown.
They share an instrument and recording setup with the original six calibration
assets. Keep the two sets separate and disclose any subsequent tuning using
these observations. The register study contains no new independent piano or
held-out player test.

~~~sh
node scripts/acoustic-data-registry.mjs ingest --source salamander-v3-flac --output work/acoustic-data
node --test tests/unit/acoustic-data-registry.test.mjs
~~~

The expanded manifest produces a versioned receipt alongside any original
six-note receipt. Keep both for earlier experiments. Never commit the FLACs
or embed them in an instrument or a listening page.

## Immutable outer test

`data/acoustic/holdout/protocol.json` defines an external-custodian protocol:

- neither data nor locators enter the repository;
- developers, tuning agents, and automation agents cannot inspect it;
- the candidate, metric plan, thresholds, and failure policy are frozen first;
- the custodian runs a one-shot gate and returns aggregate pass/fail before the
  release decision;
- inspected data permanently loses outer-test status;
- repartitioning the same inspected corpus cannot restore independence.

A custodian can publish a commitment without disclosing the manifest:

```bash
node scripts/acoustic-data-registry.mjs seal-holdout \
  --manifest /outside-the-repository/private-manifest.json \
  --manifest-nonce /outside-the-repository/private-manifest.nonce \
  --candidate candidate-001 \
  --candidate-artifact /outside-the-repository/candidate-001.mlpiano \
  --metric-plan /outside-the-repository/frozen-metrics.json \
  --custodian independent-reviewer \
  --output work/acoustic-data/holdout-commitment.json
```

The command refuses a private manifest or manifest nonce located inside the repository. The custodian supplies at least 32 bytes of private nonce entropy and the published manifest commitment hashes the nonce together with the private manifest, so a predictable manifest cannot be recovered by offline dictionary matching. The metric plan must be valid JSON that freezes metrics, numeric thresholds, a statistical method, and failure criteria before sealing. The public receipt contains only commitments for the salted manifest, frozen candidate artifact, and validated metric plan plus release identifiers—never sample names, URLs, labels, the nonce, or per-sample results. Rebuilding the candidate or changing the decision plan requires a new sealed evaluation.

The QMUL Disklavier deposit uses the version-specific Zenodo DOI 10.5281/zenodo.3242149. Its DataCite XML supplies the license and attribution. For registered fragments the importer checks HTTP 206, the exact source byte range and parent size, then verifies the fragment's Git blob checksum and SHA-256 before recording it. The two source MIDI files and all selected notes from this piano are assigned to calibration. The physical pedal measurements and limits are described in the [acoustic report](objective-acoustic-reports.md#matched-pedal-depths-on-a-yamaha-disklavier).
