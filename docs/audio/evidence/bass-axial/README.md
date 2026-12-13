# One string, two transverse orders and one axial mode

This [#14](https://github.com/winter-loo/moonlight-piano/issues/14) experiment tests a mechanism in isolation. It observes axial **velocity** on a single, freely vibrating string. The hammer, terminations, bridge, soundboard, air and microphones are absent. No output is mixed into the playable instrument. No proprietary constants or recordings enter this calculation.

The generated scale supplies speaking length L, tension, dispersion, linear density μ (including winding), and axial rigidity EA (steel core only). These are design inputs. The refactor leaves the instrument packs unchanged. Use the third and fourth transverse partials in two orthogonal directions, initially at rest in displacement, with independently specified velocities. Both polarizations use the same frequency in the registered sweep. The tests also exercise split frequencies.

## Reduction and energy

[Bank & Sujbert, JASA 117, Eqs. 9–14](https://home.mit.bme.hu/~bank/publist/jasa05.pdf#page=3) describe the geometric forcing from the transverse slopes. Their [spatial selection rules, Eqs. 15–17](https://home.mit.bme.hu/~bank/publist/jasa05.pdf#page=4) motivate the following truncation. Take sine coordinates **x**, **y** in metres for adjacent transverse orders n and n+1, and z for axial order one. Project half the squared transverse slope onto the first cosine. The product of adjacent cosine factors contributes half its amplitude at spatial order one. Dividing by π/L gives

```
γ = π n(n+1) / (2L)             m = μ L / 2
e = z + γ (x · y)              K = π² EA / (μ L²)
H = m/2 [Σᵢ (vᵢ² + ωᵢ² qᵢ²) + ż² + K e²]
```

The sum covers the four transverse coordinates. The same spring acts back on both transverse orders. It can exchange energy in either direction. Spatial difference order one can produce **both** temporal sum and difference frequencies. All other strain components, including the mean extension, are omitted. The disabled control sets γ to zero. With isotropic transverse frequencies, orthogonal initial directions should never drive this spring.

At four substeps per output frame, advance the lower order for h/2, the upper for h/2, axial for h, then reverse the two transverse half steps. Each transverse midpoint solve has a diagonal matrix plus a rank-one term proportional to the outer product of the other order's displacement with itself. Solve both axes together. The axial step uses τ = 2 tan(√K h/2) / √K in both position and velocity updates. This matches the free undamped angle and leaves the physical energy unchanged. Damped motion and forced response still incur discretization error.

For every split record drag work 2m d Δt |v_mid|², with Δt = τ for the axial part. During each transverse step the transfer into the spring is m K Δe (e + Δe/2). The two accounts check axial plus spring energy plus axial loss minus transfer against zero, and transverse energy plus transverse loss plus transfer against initial energy. Normalize errors by starting energy. No energy renormalization, clipping or filtering is used to pass the comparison.

## Three retained trials

[First registration](https://github.com/winter-loo/moonlight-piano/issues/14#issuecomment-7662619345), [rotation and exchange](https://github.com/winter-loo/moonlight-piano/issues/14#issuecomment-7662695653), [phase and folding](https://github.com/winter-loo/moonlight-piano/issues/14#issuecomment-7662727019). Each trial contains 496 one-second runs on MIDI 21–51. At each rate and note use 0.1 and 0.2 m/s at R and 4R, disabled and orthogonal controls at 0.2 m/s, and aligned 0.0001 and 0.0002 m/s controls at R. Amplitude decay inputs are 1/s transverse and 8/s axial. Compare all frame ends against every fourth sample of the finer grid, normalized by its RMS.

| Revision | Change | 44.1 kHz above 5% | Worst | 48 kHz above 5% | Worst |
| --- | --- | ---: | ---: | ---: | ---: |
| be9ae88 | Separate axes | 12/62 | 11.1711% | 10/62 | 9.5518% |
| b90a65d | Simultaneous axes | 12/62 | 11.1711% | 10/62 | 9.5518% |
| 5a6c16d | Correct axial phase | 0/62 | 1.5995% | 0/62 | 1.3502% |

The first revision also failed the rotated orthogonal test at 5.3251×10⁻¹³ m/s against a 10⁻¹⁴ limit. The last two pass it. In the final trial, the largest total and transverse errors were each below 2.62×10⁻¹⁰. The axial account stayed below 3.05×10⁻¹⁶. Both aligned combination projections were nonzero. Doubling small velocities multiplied both amplitudes by four within 1%. Both axis-aligned negative controls remained exactly silent. These results only apply at the tested rates, small initial amplitudes and selected modes.

## Separating folds from grid error

At revision 3ac349f, take both the 4R internal taps of the R solver and the 4R output of the 16R integrator. The former reproduce all 124 original outputs bit for bit at indices 3, 7, … . The latter match the fine-grid velocity hashes. Put the final frame at periodic index zero and use the same periodic Hann or squared Hann on each grid. For the normalized 4R transform X, the decimated transform at bin k equals X[k] plus the coherent sum of X[k+jR] for j = 1,2,3. The highest relative L2 identity error was 5.67×10⁻¹⁶ or less. This identity is a check on the analysis, independent of signal quality.

Across both grids, output rates, speeds and windows, the largest folded/direct RMS in 0 < f < 0.49R was 5.18×10⁻¹³ or less. In the ±8 Hz bands around the sum, difference and nominal axial frequency the largest ratios were below 7.25×10⁻¹⁶, 4.76×10⁻¹⁵ and 1.76×10⁻¹⁴ respectively. Peak bins were within 0.50 Hz of the predicted targets. The measured high-band fraction changed markedly with window choice. At this level leakage and roundoff matter. Frequencies folded before the 4R tap are outside this decomposition.

To make folding observable, use synthetic parent frequencies 3k and 4k with k = round(0.075R). The analytic sine product has two components of amplitude 0.5. Low-pass before decimation with a 2049-tap Kaiser FIR (β = 12, cutoff 0.49R). Compare the same interior frames after removing 256 output frames at each edge. The analytic test measured at most 3.31×10⁻⁸ relative pass error and at least 150.12 dB suppression at the selected folded tone. This single-frequency check does not bound the entire stopband.

A second positive control used the generated MIDI 33 geometry with the deliberately high parents and 0.2 m/s at 4R. At 44.1 kHz, the observed 23,151 Hz peak folded to 20,949 Hz. At 48 kHz, 25,194 Hz folded to 22,806 Hz. These are stress signals. The instrument has no such MIDI 33 tuning.

## Replay

[Download the nine-file archive](isolated-pair.zip) (SHA-256 `67e677a79a33a598b4d68f3355eeda02c6fa2dcc72159cf8022faaf6a79a5d9e`). It contains all three protocols, all per-case JSON and Markdown results, the scalar test failure excerpt and the phase-corrected folding report. The JSON records executable and input script hashes. Local measurements used Windows x86-64, Rust 1.82.0, Python 3.12.10 and the pinned analysis dependencies. Different builds or line endings can change file hashes.

From the repository root, use the relevant revision above and the following commands. On Windows add `.exe` to the probe path. The first revision's rotation test and the first two convergence runs intentionally reproduce failures. Folding requires 3ac349f or later.

```sh
python -m pip install -r tools/acoustics/requirements.txt
python -m unittest discover -s fixtures/physical-keyboard -p test_string_scale.py
python -m unittest discover -s tests/acoustics -p 'test_bass_*.py'
cargo test -p moonlight-physics --test longitudinal
cargo test -p moonlight-physics --lib longitudinal
cargo build --release -p moonlight-physics --example bass_axial
python -m tools.acoustics.bass_axial --probe target/release/examples/bass_axial --output work/bass-axial/report.json
python -m tools.acoustics.bass_folding --probe target/release/examples/bass_axial --output work/bass-axial/folding.json
```

## Evidence still needed

The [earlier keyboard observations](../full-keyboard/README.md) leave the source of measured upper peaks unresolved. [Moore, Neldner & Rokni](https://pubmed.ncbi.nlm.nih.gov/30424657/) discuss contributions from both strings and wood. Assigning a recorded peak by frequency coincidence alone would be ambiguous. [Listening work on resynthesized piano tones](https://pubmed.ncbi.nlm.nih.gov/20815427/) motivates an audibility comparison on our own instrument.

Before choosing an audible model, compare competing transverse and axial explanations on licensed strikes, identify which orders carry support, include realistic hammer and bridge loading with energy accounting, and test neighboring winding and unison boundaries. The playable keyboard still needs pedal, repeat, chord and long-decay comparisons, real-time measurements and human listening. None of the isolated checks establishes equivalence to a reference instrument.

## Nominal-pitch replay and a recorded frequency check

The first archive is frozen at d6d18ce. Its isolated calculation used nominal pitch as the flexible-string frequency. The keyboard instead sets the *first stiff partial* to the supplied frequency. Following the [pitch convention correction](https://github.com/winter-loo/moonlight-piano/issues/14#issuecomment-7663076336), the current probe takes fₙ = n f₁ √((1 + B n²)/(1 + B)). Its nominal setting uses the scale's authored stretch. Actual unloaded offsets are a separate control below. Tests derive the partials independently from tension, length, linear density and bending rigidity.

All 496 nominal runs passed with the same limits. Worst grid errors were 1.5993% at 44.1 kHz and 1.3501% at 48 kHz. All 124 folding checks passed, including byte-for-byte frame-end alignment. Both base and fine velocity hashes matched the independent convergence run. The largest complex folding identity error was below 5.52×10⁻¹⁶.

### What can be distinguished on real strikes

The [screen](https://github.com/winter-loo/moonlight-piano/issues/14#issuecomment-7663007499) uses Beici Liang's [QMUL Disklavier recordings](https://doi.org/10.5281/zenodo.3242149) (2019, CC BY 4.0), at MIDI 24 and 28, velocities 49/80/96, pedal up. Verify the license record, dry AIFF and MIDI against the registry and check eleven archived byte ranges against the master. Replay the exact archived [landmarks](../full-keyboard/felt-transition-scan.zip) and [dispersion measurements](../full-keyboard/recorded-dispersion-surface.zip) with their original hashes. The calibration set has six real strikes. Three detectors and three time shifts per strike give 54 windows with 32 distinct start coordinates.

Sum both channels' squared FFT amplitudes. Use a symmetric Hann at 0.10–1.30 s after each landmark, and a 0.60 s background ending 0.05 s before key-on. Pad the background to the signal grid and use the same mean-square normalization with each window's own energy. For measured adjacent orders 3–4 through 11–12, inspect ±2 signal bins around the two parents and each combination. Exclude overlapping lobes within four bins of another adjacent combination or a measured or extrapolated transverse partial. Require local maxima with ≥20 dB background contrast and ≥10 dB target advantage over bands shifted half a fundamental in both directions. Require every perturbation at two or more velocities for follow-up.

Of 972 line checks, 183 passed. Seven sums qualified for follow-up. No difference did. For the original pair 3–4, the sum was 1.691–2.108 Hz from a transverse competitor and the difference was 0.262–0.488 Hz away. Neither cleared the 3.333 Hz separation rule. An independent SciPy periodogram replay agreed on all 972 decisions and failure flags. Of the seven qualifying sums, six have another measured **non-adjacent** parent sum within ±2 bins. For the last one (11 + 12 on MIDI 28), order 13 was outside the measured set. A 10 + 13 alternative cannot be excluded.

### Model comparison

The [nominal test](https://github.com/winter-loo/moonlight-piano/issues/14#issuecomment-7663053912) used the generated geometry and 0.2 m/s on each order. Its 36 note/pair/rate cases passed the numerical controls. The 1 s velocity spectrum must have a local peak within 2 Hz of the predicted sum. Compare the nearest such peak with the measured peak in every passing recorded window at both rates, within ±1.667 Hz. There were 171 such windows in the seven groups. Pitch-normalized comparisons rescale each model frequency by measured f₁ / model f₁. They cannot change the raw verdict.

| MIDI | Orders | Observed model peak (Hz) | Worst absolute error (Hz) | Raw match |
| ---: | --- | ---: | ---: | --- |
| 24 | 5 + 6 | 360 | 0.000 | yes |
| 24 | 9 + 10 | 623 | 8.667 | no |
| 24 | 10 + 11 | 689 | 12.667 | no |
| 28 | 4 + 5 | 371 | 1.000 | yes |
| 28 | 5 + 6 | 453 | 0.333 | yes |
| 28 | 6 + 7 | 536 | 1.500 | yes |
| 28 | 11 + 12 | 951 | 14.000 | no |

Both sample rates yielded the same peak bins. The signals occupy finite-width bins. A zero reported offset means that the peak bins agree.

The [four fixed controls](https://github.com/winter-loo/moonlight-piano/issues/14#issuecomment-7663124018) combine nominal and unloaded pitch with geometric or previously calibrated B. The latter uses the existing interpolation, including an anchor from MIDI 24 at velocity 80. MIDI 28 is interpolated. Transverse stiffness is treated as equivalent. The other physical coefficients and the 0.2 m/s velocity stay fixed.

| First partial | B | Raw peak matches | Normalized peak matches | Worst raw offset |
| --- | --- | ---: | ---: | ---: |
| Nominal | Geometry | 4/7 | 1/7 | 14.000 Hz |
| Unloaded | Geometry | 0/7 | 0/7 | 23.000 Hz |
| Nominal | Interpolated | 0/7 | 4/7 | 7.833 Hz |
| Unloaded | Interpolated | 0/7 | 4/7 | 6.667 Hz |

All 144 numerical cases passed. The nominal cell reproduced the first 36 cases exactly. The 24 failed raw comparisons remain failures. Smaller worst offsets alone do not justify switching parameters. The unloaded cases lack their usual bridge load. Even a successful frequency check could not confirm the source of the peak or its level at the microphones.

### Replay on a licensed workspace

[Eight protocol and result files](keyboard-and-recordings.zip) (SHA-256 `5a4df2003dd8150848e780ebad1e27d565b713171850fe24df8e5b97138dab05`). The initial nominal run is at aea5a9c. The matrix JSON includes it again with three controls. The baseline pack hash is `0cd33ef751af44e8f0954131af1089b8a98c2608f001ae266ebe2c6d0b0484e9`. The interpolated pack hash is `7b3f60521d1cf45234ba240f1d2784e7315b1b592877284d61199808c8233451`.

The initial Windows checkout had 525 extra carriage returns (52,017 bytes, SHA-256 `5cb9d3523d7ecf9b9949befc93443e2853e47080e2914ebb3860f825b1697d39`). The byte check stopped the run before measurement. The Git blob and regenerated file both contain 51,492 bytes. The fixture now has explicit LF checkout and a byte-level regression test. No model coefficients changed.

Use the probe build and analysis dependencies above. The raw inputs stay in ignored storage. Skip ingestion if the locally verified source is already present. The final command writes all results and returns 1 for the recorded mismatches. A nonzero result must remain visible.

```sh
node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-pedalling
python -m tools.acoustics.bass_combinations --output work/bass-axial/recorded.json
python -m tools.acoustics.bass_pair_check --probe target/release/examples/bass_axial --output work/bass-axial/matrix.json
```
