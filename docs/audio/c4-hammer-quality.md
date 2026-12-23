# C4 nonlinear hammer: measurements and listening

This is the next physical-engine milestone after the accepted basic piano in
[PR #46](https://github.com/winter-loo/moonlight-piano/pull/46), implementing the
continuous C4 hammer work in [issue #7](https://github.com/winter-loo/moonlight-piano/issues/7).
The accepted `BasicPianoEngine` remains the production default. The experimental
`physical-c4` engine in `/lab/engine` now drives persistent string modes with a
moving hammer and nonlinear felt contact instead of an instantaneous scaled
impulse. It is an **uncalibrated single-C4 candidate**, with listening acceptance
pending. It is not a complete or professionally certified piano.

## What the evidence establishes

The contact tests exercise nonnegative force, separation, mechanical energy,
extreme inputs, repeated strikes, event timing, deterministic state and velocity
response. The offline measurement path calls the same `PianoEngine` that the
WASM host uses. It does not implement a second renderer or read any recordings.

The measurement sweep starts each of the 127 MIDI velocities from silence and
holds C4 for 0.5 seconds. It runs at both 44.1 and 48 kHz. The first velocity
curve revealed a 25.31 dB change between MIDI velocities 1 and 2, even though it
was mathematically continuous. That was a useful failure: continuous equations
alone did not provide a usable soft dynamic range. The revised, continuously
differentiable input curve interpolates geometrically from 0.12 m/s at MIDI
velocity 1 to 5 m/s at velocity 127, with a smooth extension to zero. It changes the
hammer's initial motion; it does not compensate the output with a velocity EQ
or a per-note gain.

Current candidate measurements are:

| Measurement | 44.1 kHz | 48 kHz |
| --- | ---: | ---: |
| RMS increases at every MIDI velocity | Yes | Yes |
| RMS span, MIDI 1–127 | 37.4005 dB | 37.4005 dB |
| Largest adjacent MIDI RMS change | 0.441621 dB | 0.441621 dB |
| Largest adjacent centroid change | 0.630284% | 0.630385% |
| Spectral centroid at MIDI 1 | 270.99 Hz | 270.99 Hz |
| Spectral centroid at MIDI 127 | 487.94 Hz | 487.95 Hz |
| Best scalar-fit residual, MIDI 24 versus 104 | 0.949022 | 0.949022 |
| Maximum absolute single-note PCM sample | 0.076790 | 0.076767 |

The scalar-fit residual is `RMS(strong − g × weak) / RMS(strong)`, where `g`
minimizes squared error over the same 0.5-second window, even allowing a polarity
change. Its nonzero result,
together with different partial-energy distributions, demonstrates that strong
and weak notes are not one fixed waveform multiplied by different gains. It is
not a distortion metric and it is not a measure of piano realism.

The report rejects silence, nonfinite PCM, non-increasing level, single-C4
clipping, missing contact force, an unchanged weak/strong waveform, and a loud
spectrum that is no brighter than the soft spectrum. It also enforces the
specification's 0.5 dB adjacent-velocity level and 3% adjacent-centroid bounds
against this synthetic sweep. Passing those numeric bounds does not establish
real-piano calibration or perceptual uniformity on every controller.

### Exact feature definitions

- **RMS / dBFS:** signal RMS over the entire 0.5-second note. This is signal level,
  not LUFS or psychoacoustic loudness.
- **Spectral centroid:** magnitude-weighted FFT-bin frequency using a Hann window
  over 20–400 ms, with a 65,536-point FFT.
- **Partial energy:** squared spectrum integrated within ±8 Hz of each configured
  modal frequency below Nyquist, normalized by the sum of those bands.
- **Attack:** the first 10–90% rise of a 1 ms causal RMS envelope relative to its
  maximum in the first 50 ms. This acoustic measure is distinct from physical
  hammer contact time, which is reported independently.
- **Decay excitation:** late (300–500 ms) versus early (30–130 ms) RMS and the
  partial-energy distribution. A half-second sweep cannot certify multi-stage
  T60 decay or a measured real-piano envelope.

These windows and definitions stay fixed across velocities. Full per-velocity
features, contact duration, force, compression and energy diagnostics are in the
generated JSON and CSV, along with tool versions, source/renderer/model hashes
and exact PCM hashes.

## Numerical reference and WASM conformance

Two different checks are deliberately kept separate:

1. `tests/browser/physical-hammer-parity.test.mjs` runs the actual production
   `.wasm` in Node's WebAssembly runtime. Native and WASM render identical events
   at 44.1/48 kHz with 64/128/512-frame blocks, including sample offsets, a
   restrike during contact, releases and exact-frame resets. It compares PCM and
   all 15 contact diagnostics. PCM tolerances are maximum absolute error
   `2e-6` and relative RMS error `1e-5`; observed PCM error is zero on the current
   validation machine. It also checks that native output is independent of
   block partitioning and that WASM memory does not grow while rendering. This
   validates the shared executable path, independently of browser UI routing.
2. A strong isolated C4 strike is rendered at 176.4 and 192 kHz. A Kaiser-window
   lowpass (`scipy.signal.resample_poly`, beta 8.6) precedes downsampling to
   44.1/48 kHz. End-of-sample timestamps are aligned by including the exact rest
   state at time zero. The direct render is compared over 0–400 ms, avoiding the
   final resampling boundary. Relative RMS waveform differences are about
   `1.23e-4` and `1.03e-4`; the first 20 ms differ by about `1.49e-4` and
   `1.26e-4`. Contact-time differences are approximately 0.0014 ms and zero.

The higher-rate comparison measures combined integration and output-sampling
convergence for one strong C4 strike. It does **not** prove alias-free output,
inaudibility of every difference, or accuracy over every parameter setting. The
current output samples the internal modal state; no general nonlinear
anti-aliasing certification is claimed. The source model itself is synthetic.
Native/WASM agreement cannot establish that its physics matches a real piano.

## Performance status: absolute gate not passed

The existing scalar C4 benchmark ran the eight 44.1/48 kHz ×
64/128/256/512-frame cases on 2026-10-21 in a shared AMD EPYC 9V74 Linux
container, using Rust 1.82.0. Each case contains 256 warmup blocks and 2,048
measured render calls. The first candidate run recorded **five deadline misses**.
A single follow-up diagnostic pinned both binaries to CPU 0 and ran the baseline
then candidate sequentially while local build work was paused. The paired
baseline passed the absolute smoke budget, but the candidate recorded **three
deadline misses**. Both candidate runs failed `check-realtime-report.py
--enforce-budget`. These failures are retained in the
[immutable local evidence bundle](evidence/c4-hammer-performance/README.md).

The table reports render time divided by block duration, `R`, not CPU percent.
With only 2,048 observations, p99.99 equals the observed maximum; it is an
under-resolved tail, not a confidence guarantee.

| Rate / frames | Initial candidate p50 | Initial p99 | Initial p99.99 | Initial misses | Paired candidate p50 | Paired p99 | Paired p99.99 | Paired misses |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 44100 / 64 | 0.006563 | 0.114192 | 2.198315 | 1 | 0.007702 | 0.110203 | 0.302570 | 0 |
| 44100 / 128 | 0.006553 | 0.112819 | 2.932719 | 4 | 0.007743 | 0.101480 | 0.151516 | 0 |
| 44100 / 256 | 0.008659 | 0.058188 | 0.260598 | 0 | 0.007658 | 0.059808 | 0.250291 | 0 |
| 44100 / 512 | 0.007709 | 0.032248 | 0.220824 | 0 | 0.007740 | 0.035905 | 0.359729 | 0 |
| 48000 / 64 | 0.007136 | 0.133846 | 0.411137 | 0 | 0.008458 | 0.149762 | 3.049022 | 3 |
| 48000 / 128 | 0.008428 | 0.114792 | 0.155204 | 0 | 0.008375 | 0.103001 | 0.132838 | 0 |
| 48000 / 256 | 0.008430 | 0.062969 | 0.102238 | 0 | 0.008424 | 0.060455 | 0.300438 | 0 |
| 48000 / 512 | 0.008099 | 0.036899 | 0.148316 | 0 | 0.008431 | 0.052989 | 0.401550 | 0 |

Candidate medians in the paired run occupy about 0.766%–0.846% of the deadline;
p99 occupies about 3.59%–14.98%. Relative to that run's impulse-tracer baseline,
median cost increased approximately **15.6–20.3 times**. The added cost buys the
coupled hammer/string solve, four internal substeps and mechanical diagnostics;
the measured acoustic benefit is the continuous contact/velocity response
described above. That benefit does not waive the absolute deadline contract.

| Size measurement | Impulse baseline | Hammer candidate | Change |
| --- | ---: | ---: | ---: |
| Fixed engine state | 680 B | 1,648 B | +968 B (+142.35%) |
| Native benchmark executable | 611,512 B | 615,784 B | +4,272 B (+0.70%) |
| Model pack | 380 B | 380 B | Unchanged |

The executable figure is for the native benchmark, not the Web WASM download.
Output and timing-observation buffer sizes are unchanged. These smoke reports
are informational local comparisons; the benchmark policy does not treat them
as equivalent dedicated-device baselines.

The outlier cases moved between runs. Scheduling interference is possible, but
there is no per-callback CPU-time or scheduler trace proving that explanation.
The paired candidate recorded 18 involuntary process context switches and no
increase in cgroup throttled time. It remains incorrect to attribute every miss
to the host or to claim a passed performance gate. Hosted CI's schema/finite-data
checks are separate from `--enforce-budget`. Dedicated-device callback timing,
Web/device performance and thermal certification remain outstanding.

## Reproduce

```sh
cargo test -p moonlight-dsp --test hammer_contact
cargo test -p moonlight-dsp --test realtime_contract
python3 -m pip install -r tools/acoustics/requirements.txt
python3 scripts/render-hammer-review.py
npm run audio:wasm
node --test tests/browser/physical-hammer-parity.test.mjs
```

The report is written under `work/c4-hammer-review/`. `--rate 48000` selects one
rate, and `--output PATH` writes to another directory. The `--skip-render`
option re-analyzes existing raw files after checking their render manifest
against the current Rust/model/example sources and executable. A full run also
rejects source or binary changes during measurement. Reports record whether the working tree is dirty,
so a commit identifier alone is never presented as the identity of an uncommitted
candidate.

The `hammer_sweep` example additionally supports:

```sh
cargo run --release -p moonlight-dsp --example hammer_sweep -- \
  --parity work/c4-parity/native.f32le 48000 128
cargo run --release -p moonlight-dsp --example hammer_sweep -- \
  --reference work/c4-reference/strong.f32le 192000
```

## Listen

Each sample-rate folder contains:

| File | Contents |
| --- | --- |
| `c4-hammer-rms-matched-ab.wav` | Basic at 0–16 s, silence at 16–17 s, hammer candidate at 17–33 s; one RMS-matching gain for each entire segment |
| `c4-hammer-raw-comparison.wav` | The same order, with one common gain for both engines |
| `c4-hammer-candidate.wav` | Candidate alone, using the same constant comparison gain |
| `basic-raw-float.wav`, `hammer-raw-float.wav` | Unnormalized float output for inspection |
| `listen.events.csv` | The exact sample-frame event sequence |

Both engines play C4 at MIDI velocities 8, 24, 40, 56, 72, 88, 104 and 127. Each
single note is held until the next reset, so the different release implementations
do not obscure that part of the comparison. Three release/repeat probes follow
at 13, 13⅓ and 13⅔ seconds within each segment. Their differences include the
current release limitations. Basic stereo output is averaged to mono to compare
with the C4 path. There is no EQ, denoising, limiter, resampling or per-note
normalization in the listening export.

The separation between single-note probes is an exact DSP reset. It can cut a
still-sounding tail abruptly; this is an intentional test separator, not the
finished key-release behavior. Judge the contact/attack and held tone separately
from that boundary. Continuous, click-free damper release remains issue #8.

The two engines also differ in string/voice topology. This is an A/B against the
existing MVP, not an isolated causal measurement of the hammer alone. Listening
acceptance should evaluate dynamics and attack, while recognizing that continuous
damper trajectories, calibrated full-keyboard models, shared bridge/soundboard
coupling and professional instrument calibration are later issues.

## Matched Yamaha Disklavier dynamics

The [registered real C4 sequences](https://github.com/winter-loo/moonlight-piano/pull/68) use MIDI velocities 49 and 96. The first note has identical duration and release velocity across the four pedal conditions. The dry strike is the primary comparison for the single-C4 hammer. The other three recordings describe the variation with pedal setting. This is one take per velocity and condition. Each comparison uses its own observed onset and a common gain within the recording. We measured stereo mean square, power centroid in 100 Hz–10 kHz, and the fraction of first-six-partial energy in partials 3–6. The model and recording keep their native pickup geometries.

| MIDI 49 to 96 | Recorded dry | Current single-C4 model | Fixed development control |
| --- | ---: | ---: | ---: |
| Level increase, 20–100 ms | 10.95 dB | 12.72 dB | 11.02 dB |
| Level increase, 100–250 ms | 10.36 dB | 12.72 dB | 10.98 dB |
| Centroid ratio, 20–100 ms | 1.270 | 1.161 | 1.226 |
| Centroid ratio, 100–250 ms | 1.158 | 1.151 | 1.212 |
| Upper partial share increase, 20–100 ms | 0.090 | 0.035 | 0.077 |

The selected control keeps the existing felt stiffness and damping. It sets minimum and maximum hammer velocities to 0.18 and 4 m/s, and multiplies each existing mode's radiation weight by the square root of its partial number. This changes the observation weight without adding a gain stage to the callback. The control improves both level comparisons and the attack centroid ratio. The later centroid ratio moves farther from the measured value. The modeled soft attack centroid remains about 324 Hz compared with about 670 Hz recorded. Four pickup slopes and 18 hammer settings per slope were evaluated at velocities 49 and 96. The original production-path sweep was regenerated at a75afd8. All 127 float exports matched the retained originals byte for byte.

### Intermediate-velocity development check

Before measuring the additional velocity-80 recording, the selected control and existing default are fixed as above. On the dry take, compare 49→80 and 80→96 for both windows. Compute the mean absolute error of the four level increases in dB and the mean absolute error of the four log centroid ratios. Report every value, the ±5 ms offsets and the wet conditions separately. Advancing the control requires both mean errors to improve on the dry recording and the existing full-sweep, stability, conformance and performance thresholds to pass. The entire Disklavier source remains calibration data. This additional velocity is excluded from parameter selection for this check.

[Raw-window results, hashes, control packs and reproducible sources](evidence/c4-hammer-performance/matched-velocity-controls.zip). To build the offline control, unpack the archive four directories below the repository root, next to the archive's original location. Run `cargo run --release -- MODEL_PATH OUTPUT` from that directory. Use `python velocity_pair.py SOURCE_REPORTS RAW_AUDIO SWEEP_DIRECTORY levels.json` for the original sweep, then `python evaluate.py OUTPUT` for each control grid. The engine receives no recorded samples.

### Result at the registered intermediate velocity

The frozen control missed the dry recording's level criterion. The four-interval mean absolute level error increased from 1.0329 to 1.0821 dB. The mean absolute log-centroid error decreased from 0.04898 to 0.04766. The default hammer and pickup remain in use. The dry level conclusion changed when the window moved 5 ms later. A single take per condition gives limited evidence about repeatability.

| Velocity | Window after onset | Recorded gain (dB) | Default gain (dB) | Control gain (dB) | Recorded centroid ratio | Default ratio | Control ratio |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 49→80 | 20–100 ms | 8.541 | 8.635 | 7.452 | 1.2634 | 1.1129 | 1.1542 |
| 49→80 | 100–250 ms | 8.180 | 8.653 | 7.447 | 1.1275 | 1.1061 | 1.1457 |
| 80→96 | 20–100 ms | 2.413 | 4.087 | 3.564 | 1.0050 | 1.0434 | 1.0619 |
| 80→96 | 100–250 ms | 2.175 | 4.065 | 3.530 | 1.0273 | 1.0402 | 1.0577 |

Across the three window offsets (−5, 0, +5 ms), the four-interval mean errors were:

| CC64 | Default level (dB) | Control level (dB) | Default log centroid | Control log centroid |
| ---: | --- | --- | --- | --- |
| 0 | 1.039 / 1.033 / 1.070 | 1.060 / 1.082 / 1.057 | .05095 / .04898 / .04647 | .04867 / .04766 / .04622 |
| 64 | .985 / .999 / 1.029 | .817 / .811 / .798 | .06438 / .06360 / .06214 | .03805 / .03748 / .03630 |
| 96 | .941 / .940 / .973 | .922 / .946 / .922 | .06027 / .05941 / .05844 | .03559 / .03571 / .03581 |
| 127 | .840 / .848 / .882 | .853 / .849 / .821 | .06841 / .06604 / .06326 | .04352 / .04204 / .04018 |

For each of the 12 recordings, SHA-256 and manual signed 24-bit decoding matched the registered input and libsndfile output. A separate power calculation and SciPy periodogram reproduced all 108 recorded and modeled RMS/centroid windows within 1e−10 dB and 1e−9 Hz. The control's two selection-velocity exports matched the original frozen exports byte for byte.

[Intermediate-velocity measurements, model inputs and analysis](evidence/c4-hammer-performance/middle-velocity-check.zip). Extract into a directory exactly four levels below the repository root (for example, work/studies/c4/middle). Run `cargo run --release --bin middle-check -- pickup-0.5.mlpiano output` there. Regenerate the three registered reports and the default 44.1 kHz sweep, then run `python middle_check.py REPORT_DIR RAW_DIR DEFAULT_SWEEP output/s0.18-l4-k1 result.json` with NumPy, SciPy and SoundFile installed. Source MIDI velocity is the commanded value. The model launch velocity in m/s has no matching hammer-speed sensor in these takes.

### Strike-position and observable partials

The provisional point hammer sits at one seventh of the modeled string length. Its seventh-mode strike projection, sin(7π/7), is zero to floating-point precision. Before inspecting the recorded seventh band, compare this baseline with positions of one eighth and one ninth. Keep the eight modes, radiation weights, launch curve, stiffness and damping fixed. Inspect the three dry repeated-note first strikes and a separately recorded dry isolated C4 at velocity 96. Compare the registered 20–100 and 100–250 ms windows at the central onset and ±5 ms. Report the first eight partial powers relative to their sum, power above the midpoint between partials eight and nine up to 10 kHz, and the seventh-to-sixth band ratio. Use a common ±40 Hz band around each model frequency. A −60 dB floor for partial fractions bounds the numerical profile error. This floor is a reporting choice, with no perceptual interpretation.

To advance a strike-position control, require a lower mean absolute eight-band profile error on the dry repetitions and the separate isolated take, and improvements in both dry four-interval velocity errors from the previous check. Report each window and velocity separately. Reusing these calibration assets supplies a mechanical sensitivity check. The isolated take has different key duration and release. All comparisons occur before the recorded release.

At the central onset, the separate isolated recording confirmed the result seen in the repeated-note recording. At velocity 96, the recorded seventh band exceeded the sixth by 6.22 dB in the first repeated strike and 7.77 dB in the isolated attack. The current point hammer produced −95.95 dB. Positions at one eighth and one ninth yielded −11.95 and −8.73 dB. For the real dry recordings, 0.25–3.87% of attack power in 100 Hz–10 kHz lay above 2,239 Hz. Across the first eight bands at velocity 80, the recorded second and fourth contained 40.9% and 21.7% of their summed power. The default model yielded 17.9% and 0.26%. Missing excitation or radiation *within* the current passband contributes to the error.

| Strike position | Repeated-note profile error (dB) | Isolated profile error (dB) | Four-interval level error (dB) | Four-interval log-centroid error |
| --- | ---: | ---: | ---: | ---: |
| 1/7, current | 20.425 | 16.964 | 1.033 | .04898 |
| 1/8 | 19.603 | 15.566 | 1.126 | .04710 |
| 1/9 | 19.068 | 14.666 | 1.205 | .04561 |

Both controls missed the registered level criterion. The active position remains 1/7. The audio/MIDI clocks differ by about half a second. Windows start at the measured acoustic rise and end before the first release on the onset-aligned command timeline. The dataset supplies no timestamp for physical damper contact. Independent Hann-window periodograms checked all 78 sets of band fractions and centroids. The three baseline renders matched the original full sweep byte for byte. [Results at all offsets, diagnostics and reproducer](evidence/c4-hammer-performance/strike-position-check.zip). Extract four levels below the root and run `cargo run --release --bin position-check -- MODEL RENDERS`, then `python position_check.py RAW_ROOT REPORT_DIR MODEL RENDERS result.json`.

### Fixed modal pickup fitted at velocity 80

Using the preregistered 1/9 strike position, the fit matched the eight partial-band energy fractions of the first dry velocity-80 strike with a single observation weight per mode. Multipliers were capped at ±24 dB. The same weights and output gain were used at every velocity. On the other recordings the eight-band profile error fell from 25.13 to 15.02 dB at velocity 49, from 16.94 to 3.31 dB at 96, and from 16.96 to 3.27 dB on a separate isolated take at 96. Across the four registered velocity intervals, however, the average level error rose from 1.033 to 3.509 dB and the log-centroid error rose from 0.04898 to 0.23369. The candidate failed the dynamics check and the playable pack retains its original pickup.

[Fit script, candidate pack, coefficients, per-window measurements and output levels](evidence/c4-hammer-performance/fitted-radiation-check.zip). Run the preceding strike-position study first, then run `python fit_pickup.py result.json MODEL fitted-pickup.mlpiano fitted-recipe.json`. Render the fitted pack with the same position-check binary and repeat its analysis at position 1/9. [Registered comparison](https://github.com/winter-loo/moonlight-piano/pull/47#issuecomment-7343226947).

### Independent isolated-strike check of the hammer launch curve

A smooth monotone curve fitted to the first dry repeated strikes mapped MIDI commands 1, 49, 80, 96 and 127 to effective inputs 1, 49, 80, 89 and 127 in the existing hammer solver. The pickup, felt and output gain stayed fixed. The fit improved the average level error from 1.033 to 0.199 dB and the average absolute log centroid-ratio error from 0.04898 to 0.04241 on those training strikes.

The [frozen test](https://github.com/winter-loo/moonlight-piano/pull/47#issuecomment-7346694968) used three separate isolated strikes with two-second holds and no pedal. The two new takes at velocities 49 and 80 had supplied no acoustic features during fitting. Velocity 96 had also appeared in the preceding spectral study. At central alignment, average level error fell from 0.818 to 0.375 dB, while average absolute log centroid-ratio error rose from 0.03138 to 0.03845. The same directions held at both ±5 ms offsets. The candidate missed the registered joint criterion. A native replay of its complete 127-command range had finite mechanics and strictly increasing half-second RMS, with a minimum step of 0.125 dB. This branch retains the existing launch curve.

[Training recipe, independent measurements, full-range diagnostics and replay source](evidence/c4-hammer-performance/isolated-launch-curve.zip). For reproduction, unpack the archive three directories below the repository root. Run `fit-launch.py BASELINE_SWEEP REPETITION_MIDDLE_RESULTS frozen-launch.json` and `score-launch.py ISOLATED_REPORT frozen-launch.json ISOLATED_RAW_DIR launch-validation.json`. Generate the recorded effective inputs with `commands.py frozen-launch.json commands.txt`, then run its release Cargo binary with the minimal C4 pack and commands.txt. The two Python inputs come from the middle-velocity comparison above and [the isolated dynamics report](https://github.com/winter-loo/moonlight-piano/pull/73).
