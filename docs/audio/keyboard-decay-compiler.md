# Dry-scale loss fitting for the 88-key development pack

This experiment separates a passive change in string loss from the hammer and pickup changes in #58. The instrument stays on `development-88-v2` by default. It compares a second parameter pack against the existing Moonlight model, using measurements from [Beici Liang’s Disklavier calibration recordings](https://doi.org/10.5281/zenodo.3242149), 2019, CC BY 4.0.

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
