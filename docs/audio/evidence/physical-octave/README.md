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
