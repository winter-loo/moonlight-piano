# Dry-scale loss fitting for the 88-key development pack

This experiment separates a passive change in string loss from the hammer and pickup changes in #58. The instrument stays on `development-88-v2` by default. It compares a second parameter pack against the existing Moonlight model, using measurements from [Beici Liang’s Disklavier calibration recordings](https://doi.org/10.5281/zenodo.3242149), 2019, CC BY 4.0.

## Check an isolated tuning edit

From the repository root, use a new output filename. The first command raises C4 by three cents. The second reads the two files back without writing.

```sh
cargo run -p moonlight-model --example verify_key_edit -- fixtures/physical-keyboard/full-keyboard.mlpiano c4-plus-three.mlpiano 60 3
cargo run -p moonlight-model --example verify_key_edit -- fixtures/physical-keyboard/full-keyboard.mlpiano c4-plus-three.mlpiano 60
cargo test -p moonlight-model --example verify_key_edit
```

The edit shifts both the string target and its entry in `unloaded_tuning_cents` by the same interval. It preserves their existing difference and refuses to overwrite files. Before writing, the tool compiles both packs at 44.1 and 48 kHz, compares the other 87 keys and shared settings, and checks the actual fundamental shift against the target shift. The comparison also accepts isolated action, course or decay edits with unchanged tuning. Use the original calibration workflow for deliberate unloaded-only bridge compensation.

For C4 the JSON reports 16 changed modes, unchanged courses and action, and a three-cent fundamental shift at both rates. This checks compiled parameters. The sounding pitch through the coupled board and the decay trial below still require separate measurements.

## Reproduce the trial

Use the analysis environment in [the objective reports](objective-acoustic-reports.md), including `tools/acoustics/requirements.txt`. From the project root run the following commands. On Windows the executable ends in `.exe`.

```sh
node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-pedalling
cargo build --release -p moonlight-offline
python -m tools.acoustics.compile_keyboard_decay --renderer target/release/moonlight-render
```

The tool checks eligibility, commercial fitting permission and calibration membership before measuring the registered dry MIDI and AIFF. It verifies the license, event and audio bytes and the earlier registered clips. No external holdout is requested or opened. Each render starts a fresh keyboard at 44.1 kHz with no sustain, a 300 ms lead-in, a two-second hold and release velocity 85. The 128-frame offline blocks yield 2.4 s of stereo float audio per strike. Wave files are temporary. Complete strikes are checkpointed in grid order. Rerun in the same directory with the same inputs to continue. If the renderer, estimator or pack changes, choose a fresh `--output-dir`.

The default output directory is `work/acoustic-analysis/keyboard-decay`. Only the two `.mlpiano` files are loadable instruments. Open them in the 88-key lab or pass either to `moonlight-render --model`.

| File | Contents |
| --- | --- |
| `bundled.mlpiano` | Canonical LF copy of the bundled V1 keyboard text |
| `development-88-decay-v1.mlpiano` | Versioned trial with a distinct instrument ID and per-key string decay multipliers |
| `scale.json` | Source provenance, three acoustic attack estimates, levels and spectral centroids at five offsets |
| `control.json`, `candidate.json` | The same observations for the two model arms, including event, PCM file, estimator, renderer and pack digests |
| `fit.json` | Inputs and compiler hashes, eight measured anchors, 88 coefficients and timing sensitivity ranges |
| `comparison.md`, `comparison.json` | Group results, failed checks, signed extremes, reversed intervals and model identities |

The command exits unsuccessfully after writing both comparisons if a guard fails. Keep these results with the instrument. An internal pass would still leave independent development validation, transfer across pianos, the sealed evaluation, perception and deadline checks open.

## Identify an equivalent loss

The [registered fit](https://github.com/winter-loo/moonlight-piano/issues/21#issuecomment-7658779698) uses 16 performances. Take MIDI 24 through 80 in steps of eight and velocities 49 and 96. The other 32 strikes through MIDI 84 check interpolation and the excluded velocity. The 15 higher strikes test transfer above the correction. All 63 performances have previously been inspected. These groups are internal to calibration.

At each anchor subtract the early hold (100–250 ms) from the late hold (540–720 ms) and tail (1,250–1,400 ms) in each instrument. For each window and velocity, divide the modeled change minus the recorded change by the elapsed time between window centers. A positive value means the string model retained more level than the recording. The median of these four estimates gives an additional loss in dB/s. No playback gain enters this calculation.

Smooth neighboring estimates with relative weights 1, 2, 1, repeating the nearest value at each end. Bound each anchor between zero and its original fundamental loss rate. Interpolate linearly in dB/s, holding the first value below MIDI 24 and tapering the last to zero at MIDI 88. Apply the same bound again at each key. If `T` is the original fundamental T60 and `d` is added loss, the new T60 is `T / (1 + d T / 60)`. All partials on the same key share that time ratio. No multiplier falls below half its original value. The compiler preserves the tuning, strike, hammer, unison, bridge, board, damper and pickup fields.

A single performance per condition cannot identify string damping separately from bridge transfer, room, microphone or differences in attack. The sensitivity ranges repeat the entire fit for each detector and offset. They do not estimate between-take uncertainty.

## Read the comparisons

The central detector uses a 12 dB margin above background and a 40 dB margin below peak. The other pairs are 9/46 and 15/34. The [timing correction to the registration](https://github.com/winter-loo/moonlight-piano/issues/21#issuecomment-7658879323) preserves both the original ±5 ms dry comparison and the wider ±25 ms check. Each group uses three detectors and the center plus its own two offsets. The underlying observations share the central readings. The earliest wide attack window starts 5 ms before the acoustic landmark. A missing reading, including a window that reaches key release, stops the fit.

A single gain matches the original model to MIDI 60/80 in early hold. Keep it unchanged for both modeled arms and every key. Level errors use that gain. Decay errors compare the change relative to early hold, and spectral errors use the absolute natural log of the model-to-recording centroid ratio in the 20 Hz–10 kHz band. The step count flags non-increasing modeled RMS. The check group includes both 49→80 and 80→96 at each of the 16 notes, since every interval involves the excluded velocity. The fit group compares its endpoints 49→96.

For the 32 checks, both late-window mean absolute decay errors must fall. Early-hold level error must not rise. Each of the four windows must avoid an increase in mean absolute log centroid error or velocity reversals. Apply the same requirements at the central reading and across each nine-setting group. Individual signed outliers remain visible even when a group improves.

## Playback and renderer controls

The [playback bundle](evidence/full-keyboard/keyboard-decay-playback.zip) contains the original and fitted Moonlight instruments, the 12.50 s FLACs, event lists, conversion and host checks, fit and metering reports. For each pack the [registered five-note excerpt](https://github.com/winter-loo/moonlight-piano/issues/21#issuecomment-7659049807) uses one gain across the whole sequence. Listen at a fixed playback level.

| Instrument | Gain in dB | Decoded LUFS | 4× peak |
| --- | ---: | ---: | ---: |
| Original | +23.77943 | −28.00000 | 0.193629 |
| Loss trial | +23.84847 | −28.00000 | 0.194936 |

The separate 13-note chord matched native samples exactly in all 16 comparisons across both packs, scalar and SIMD128 WebAssembly, 44.1 and 48 kHz, and blocks of 64 and 512. These offline checks give no evidence of deadline compliance. The FLACs contain only Moonlight audio. Their gains are for listening only. The objective comparison always uses the original dry C4/80 gain for both arms.

## Transfer to untrained dry chords

The [predeclared experiment](https://github.com/winter-loo/moonlight-piano/issues/21#issuecomment-7659874796) uses two additional files from [Beici Liang’s 2019 deposit](https://doi.org/10.5281/zenodo.3242149), CC BY 4.0. Both the event list and the stereo master are reserved for development validation. They share the calibration piano and session. They can test a new gesture on that instrument. They cannot establish generalization to another piano or serve as sealed evidence. No adjustment to the fitted parameters uses these measurements.

```sh
node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-chords
python -m tools.acoustics.disklavier_chords --raw work/acoustic-data/raw/qmul-disklavier-chords --output work/acoustic-analysis/reference-dry-triads.json
```

The MIDI commands 84 triads with seven octave roots (24–96), velocities 96, 80 and 49, two-second holds and CC64 at zero. The three release velocities are 85, strike velocity and strike velocity in ascending pitch order. The 63 major, minor and diminished cases contain pitches outside the calibration grid. The 21 augmented triads use only pitches on that grid. Keep the two groups separate. All three notes share one recorded stereo observation.

The [reference audit](evidence/full-keyboard/dry-triad-reference.zip) includes the measured features, the registration and an independent integer PCM24 verifier. Run `python verify_chords.py RAW/chord_no-pedal.mid RAW/chord_no-pedal.aif reference.json` with the registered files. The verifier matched 252 note commands, 249 onset estimates and 4,980 measured RMS windows exactly. It confirmed three missing landmarks and 60 unavailable windows, all at index 83 (root 96 augmented, velocity 49). The master ends at 501.104 s, before the last commanded release at 502 s. No silence was appended.

All 84 central landmarks are flagged. Of the 83 detected, the median offset from the MIDI clock is +488.32 ms, with a range of +248.87 to +508.28 ms. The origin of these offsets is unresolved. Each window is anchored to its measured attack, subject to the original key-off and available recording limits. No timing offset was fitted or subtracted. **The incomplete grid already fails the registered transfer guard.** Keep the remaining diagnostics for error analysis.

### Reproduce the model comparison

Use the same renderer binary and fitting directory for the isolated notes and both chord arms. The playback samples above were made with the pre-optimization #58 renderer from `01d2c45`. If the binary differs, regenerate the isolated controls and fitted pack before proceeding. Even when the isolated guard fails, keep its outputs and continue the transfer test without a refit.

```sh
fit=work/acoustic-analysis/keyboard-decay
chords=work/acoustic-analysis/keyboard-triads
python -m tools.acoustics.keyboard_chords --renderer target/release/moonlight-render --pack "$fit/bundled.mlpiano" --output "$chords/control.json"
python -m tools.acoustics.keyboard_chords --renderer target/release/moonlight-render --pack "$fit/development-88-decay-v1.mlpiano" --output "$chords/candidate.json"
python -m tools.acoustics.validate_keyboard_chords --fit-dir "$fit" --reference work/acoustic-analysis/reference-dry-triads.json --render-dir "$chords"
```

The scorer reconstructs the isolated-note pack, verifies its hashes and applies one gain from the isolated control (+19.128892 dB in this trial). It compares each group at the central landmark and the two registered sensitivity ranges. Late and tail decay MAE must each decrease. Early level MAE, each log centroid MAE and each adjacent velocity reversal count must not rise. The program writes `comparison.json` and `comparison.md` before returning a failure status. The JSON retains signed errors per chord, root and chord-type summaries and the worst regression at each window. If a chord is incomplete on either arm or the recording, omit that paired case from descriptive means, record its index and fail the gate. Measure steps only between adjacent velocities with both cases available.

## Frozen isolated-note result

The [registered loss adjustment](https://github.com/winter-loo/moonlight-piano/issues/21#issuecomment-7658779698) **failed**. Keep the original development pack. The two packs and fitting record are byte-identical to those in the playback archive above. All 63 calibration recordings had already been inspected. The 32 checks below exclude the 16 fitting strikes and 15 upper controls. A single +19.128892 dB gain from the original C4/80 applies to both arms.

| Alignment | Late decay MAE, dB | Tail decay MAE, dB | Early level MAE, dB | Early log centroid MAE |
| --- | ---: | ---: | ---: | ---: |
| Central | 4.3206 → 2.6295 | 6.3025 → 2.8699 | 6.1900 → 6.7692 | 0.8457 → 0.8515 |
| Three detectors with ±5 ms | 4.3111 → 2.6089 | 6.3181 → 2.8697 | 6.2107 → 6.7862 | 0.8460 → 0.8517 |
| Three detectors with ±25 ms | 4.3017 → 2.6018 | 6.2885 → 2.8702 | 6.1897 → 6.7644 | 0.8473 → 0.8531 |

Both later decay errors decreased. The early level error and the absolute log centroid error in **all four windows** increased for every alignment group. These are 15 failed checks on overlapping observations. Both packs' rendered velocity steps remained ordered across the 63 strikes at all 15 detector/shift combinations. Four reference steps reversed in at least one setting. The 15 upper controls have unchanged local loss coefficients. Their waveform hashes still differ on the shared instrument. The largest difference between upper-group decay MAEs is less than 0.000000012 dB.

Extract [all declared features, paired results, timing plans and independent scorer](evidence/full-keyboard/keyboard-decay-measurements.zip) into an empty directory. Run `python DIRECTORY/audit_decay.py DIRECTORY` and compare the JSON with `audit.json`. The standalone scorer uses only the Python standard library and seven frozen JSON files. It reconstructed all 88 multipliers, 144 extreme regressions and the 15 failed checks. The largest absolute differences in the fit and summary calculations were below 6 × 10⁻¹⁵. The earlier narrow replay and the combined control agree on 63 render hashes, 189 landmarks and 2,268 shared windows. The repeated alignments do not increase the number of independent recordings.

The original renderer from 01d2c45 has SHA-256 `c64a754f0e135a8e82349e1f36e458222ec3e5cc291fd463ca3788ded73fb17b`. The archive includes the original Windows baseline preparation scripts for provenance. The independent scorer does not require that binary or its original paths. Use the ingestion and render commands above for a fresh source-to-model run.

### Chord clock cross-check

For a separate, exploratory check of the recording, use the [dry chord clock audit](evidence/full-keyboard/dry-triad-clock.zip). After generating the registered reference, run `python -B DIRECTORY/chord_clock.py` from the project root and compare with `chord_clock.json`. Neither alignment nor chord identity was changed.

The last recording ends 39,530 samples before the last MIDI release. In the available 0.55–1.05 s interval after its MIDI strike, the level fell 1.42 dB relative to the pre-strike window. The other 83 intervals rose by 20.58–58.81 dB. Cross-velocity spectral matching returned the same nominal chord in 164 of 168 directed comparisons. All four mismatches involved the last chord. A separate note-band check disagreed with six nominal intervals. Overlapping harmonic bands limit that test. These observations cannot distinguish a missed strike from an edit or a take mismatch. The original missing case and every timing flag still count.

### Frozen triad transfer result

The [registered development test](https://github.com/winter-loo/moonlight-piano/issues/21#issuecomment-7659874796) **failed 25 checks**. Keep the original pack. Both arms completed all 84 triads without missing readings or timing flags. There are 83 paired observations after the missing recorded attack at index 83. Every recording timing flag remains visible. Use the results below for diagnosis only. The frozen gain from the isolated control applies to both arms.

| Chords at central alignment | Paired | Early level MAE, dB | Late decay MAE, dB | Tail decay MAE, dB | Tail log centroid MAE |
| --- | ---: | ---: | ---: | ---: | ---: |
| Major, minor and diminished | 63/63 | 3.9080 → 3.7834 | 3.6486 → 3.1295 | 3.8246 → 3.5437 | 0.7644 → 0.7919 |
| Augmented | 20/21 | 3.4088 → 3.2185 | 3.6491 → 2.4013 | 4.6041 → 3.1920 | 0.7092 → 0.7271 |

Early level and both decay errors decreased in both groups under all three alignment summaries. Neither model reversed an adjacent velocity step. The absolute log centroid error **increased in every window** under every alignment summary for both groups. Those 24 regressions and the incomplete recording all count. The timing variations overlap. These chords share a session and instrument with the dry scale and remain excluded from fitting.

Extract [the transfer archive](evidence/full-keyboard/dry-triad-transfer.zip) to an empty `chords` directory. Extract [the isolated measurements](evidence/full-keyboard/keyboard-decay-measurements.zip) to a separate `fit` directory. The files named `control.json` are different. Run the independent standard-library audit before any new scoring.

```sh
python -B chords/audit_transfer.py --fit-dir fit --reference chords/reference.json --render-dir chords --comparison chords/comparison.json --out audit-new.json
```

The audit checks the frozen inputs, event identities, 1,992 signed case errors and 204 extreme regressions. Across 5,295 fields compared, the largest absolute numeric difference was below 1.78 × 10⁻¹⁵. It reads the archived features without regenerating PCM. A clean extraction reproduced `transfer-audit.json` byte for byte. To reproduce the primary report on a second copy, run `python -m tools.acoustics.validate_keyboard_chords --fit-dir fit --reference chords/reference.json --render-dir chords` from the repository root. The two comparison files reproduce exactly, with exit code 1. Transfer archive SHA-256 is `4a72cd081c544c8bb291432cbc5190132e4c73c805ed194285a5a234da0b3594`.
