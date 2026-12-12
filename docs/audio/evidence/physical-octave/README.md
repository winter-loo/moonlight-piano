# Physical octave measurements

The sample-free prototype covers all twelve chromatic pitch classes from C4, plus the C5 endpoint. Each key has one string, a moving damper, a nonlinear hammer and eight authored partials at the two device rates. Frequencies are computed from the first partial and the rigid-string dispersion coefficient. Lower sample rates omit partials above the guarded bandwidth.

## Per-key tuning and touch

Run `python scripts/render-octave-review.py` with the dependencies pinned in `tools/acoustics/requirements.txt`. The command uses the native production engine. It writes the analysis JSON and regenerable float PCM in `work/octave-review` by default. Pass `--output PATH` to use another volume.

The first sweep found excessive level steps at the soft end for E-flat 4 through C5. Its largest jump was 1.1554 dB at 48 kHz. [Initial measurements](initial-velocity-sweep.json)

The revised pack grades the felt across the register. At a fixed hammer speed, similar motions with characteristic frequency f have displacement proportional to 1/f and acceleration proportional to f. In the cubic contact law this gives stiffness proportional to mass times f^4 and viscous coefficient proportional to mass times f^3. The pack lists both coefficients for each key. These are provisional prototype values.

| Device rate | Max absolute fundamental error (cents) | Max adjacent velocity level step (dB) | Max adjacent centroid step | Max device vs filtered 4x relative RMS difference |
| --- | ---: | ---: | ---: | ---: |
| 44.1 kHz | 0.000131 | 0.442141 | 0.621% | 0.000578 |
| 48 kHz | 0.000177 | 0.442140 | 0.621% | 0.000494 |

Both rates exercise every key and all 127 nonzero MIDI velocities with isolated attacks. §17.1 limits are 1 cent, 0.5 dB and 3%. The JSON includes raw per-velocity levels and centroids, adjacent-key differences, partials, early/late decay fits, reference energy above target Nyquist and the fixed-gain downsampled comparison. At both rates the seventh C4 partial was below the measurement floor, consistent with the specified strike position near one seventh of the string. The octaves above the device Nyquist limit are observed only in the 4x reference. The common-band residual includes integration and sampling differences. These synthetic measurements do not establish perceptual equivalence or identify a real piano's parameters.

## Polyphonic callback

Run `moonlight-bench --mode smoke --scene rigid-octave-chords-v1 --blocks 2048 --device-id DEVICE --output REPORT.json`. The scene repeatedly strikes all 13 strings and changes damper state. Reports cover 64/128/256/512 frames at 44.1/48 kHz and carry their exact source revisions.

| Shared Windows run | Observed callbacks | Deadline misses | Worst deadline ratio |
| --- | ---: | ---: | ---: |
| [Initial contact solve](windows-initial-smoke.json) | 16,384 | 450 | 8.3353 |
| [Bounded contact enclosure](windows-enclosure-smoke.json) | 16,384 | 65 | 2.8004 |
| [Graded per-key felt](windows-retuned-smoke.json) | 16,384 | 152 | 5.2919 |

The first two runs precede the felt revision. The third used the revised pack and shared the machine with background filesystem compression. All three exceed the absolute deadline. Differences between runs cannot isolate the effect of the code from host load. The CI bundle also includes its own hosted smoke observations.

### Callback phase and paired solver runs

Pass `--trace TRACE.csv` to the same command for ordered post-warmup timings. The first chord lands at block modulo 64 = 0 and the restrike at 30. The [ten unedited CSV traces and matching JSON reports](windows-callback-traces.zip) contain 16,384 callbacks per run. Each CSV can be joined to its JSON by sample rate and block size. A ratio above 1 exceeds the deadline.

| Series in execution order | Revision(s) | Misses by run | Misses on strike blocks by run |
| --- | --- | --- | --- |
| Unpinned baseline, then aligned modal arrays | dbd8481, 4ff267a | 71, 69 | 40, 7 |
| Aligned arrays / secant predictor / predictor / aligned arrays | 4ff267a, eb7220c, eb7220c, 4ff267a | 1,824, 1,393, 972, 546 | 131, 120, 57, 28 |
| Mode-first free tails / previous tails / previous tails / mode-first free tails | d279642, 4ff267a, 4ff267a, d279642 | 4,404, 5,258, 1,336, 152 | 361, 347, 136, 15 |

The two four-run series used the same shared Windows laptop, release build and logical processor 6. Run order strongly affected timing, including repeated builds of the same revision. The first experiment gave no repeatable advantage for the contact predictor, and d279642 restored the bounded endpoint solve. The second retained identical output checksums across all eight rate/buffer cases. Its regression compares the uncoupled tail to the scalar four-substep reference through damping, restrike and reset. Absolute deadline qualification remains open.

## Scope of the C4 contact measurements

The [isolated hammer](../c4-hammer-performance/windows-smoke.md) and [damper](../c4-damper/README.md) comparisons cover the serial 32-decision solver and its paired implementation in the C4 branches only. The octave still uses the endpoint enclosures and resolution check from c71fa9c. Its source, tests and compiled-object audit inputs were preserved when integrating those measurements. No timing or bit-identity result from the paired solver transfers to the octave.

## Octave free-motion regression

Run `cargo test --release -p moonlight-dsp --lib octave_free_identity` to compare the octave's mode-first implementation to a scalar loop that advances the whole bank at each substep. The two existing loss orders have separate expectations. The single-key tracer adds individual losses in order. The octave adds each substep's subtotal. The test checks complete modal position and velocity arrays, updated coefficients, output, hammer position, damper travel and energy diagnostics. The reference shares the damper update and the hammer-contact solver with the engine.

The two tests cover 46,320 free frames across all 13 keys at 8, 44.1, 48, 96 and 384 kHz. The extended test pack exercises every mode count through 16 where Nyquist permits. The three initial lifts include silence, signed zeros, nonzero states and damper travel. A second run applies half pedal before any note and strikes the whole octave at frame 32. The summed output and 13,312 per-key states agreed over 1,024 frames at 44.1 and 48 kHz combined. In separate test-only controls, reversing the reference's loss-order choice or omitting its damper update made both tests fail. Neither fault is present in the checked-in reference. These are arithmetic and routing checks. They provide no evidence about callback timing or audible equivalence.
