# Free C4 frames with a moving damper

After processing events on each frame, the engine moves the damper and updates the modal damping coefficients. It then checks whether the hammer is active. A caught hammer lets each mode advance independently through the four midpoint steps. The order of loss additions and energy observations is unchanged.

Against bb3c32e the two 127-velocity sweeps, diagnostics, listening gestures and parity fixtures matched byte for byte across 280 files. The 12-event parity gesture includes release, partial sustain, recapture, restrikes and reset. At 44.1 and 48 kHz with 64, 128 and 512 frames, both builds' production WASM matched their native PCM. All 17 diagnostics agreed within the existing limits. Memory stayed fixed.

On 2026-12-13 the shared i7-10510U laptop was also running full-keyboard offline renders. The `c4-damper-gestures-v1` benchmark ran in control, candidate, candidate, control order, with 2,048 measured callbacks in each of eight cases per run. Median thread cycles outside the two note-on blocks decreased in all 16 pairs. The eight ratios of the two-run medians ranged from 0.645 to 0.717. The median paired note-on ratio was 0.973.

| Run | Deadline misses | Worst wall time / period | Absolute checker |
| --- | ---: | ---: | --- |
| Control | 0 | 0.906 | Failed |
| Candidate | 2 | 1.608 | Failed |
| Candidate | 0 | 0.791 | Failed |
| Control | 29 | 3.152 | Failed |

The two zero-miss runs exceeded the 0.70 limit at p99.99. No device certification follows from these smoke runs. The [earlier observation](windows-smoke.json) is retained separately.

Extract the [four traces, reports, checksums and reproduction scripts](free-frame-gestures.zip). From the repository root run `python DIRECTORY/score_damper.py DIRECTORY scripts/check-realtime-report.py result.json` and compare with `rescored.json`. For fresh Windows observations follow the [C4 build and sweep steps](../c4-hammer-performance/windows-smoke.md#free-vibration-after-the-hammer-is-caught) using bb3c32e and this archive's patch. Run `node check_damper.mjs TRIAL` and `python run_damper.py TRIAL` in place of the single-hammer drivers. Set the actual test machine identifier in the runner if it differs.
