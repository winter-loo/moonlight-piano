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

## Paired bisection with the damper in motion

The contact update from [the single-note test](../c4-hammer-performance/windows-smoke.md) was tested separately against 28a0bc5. The serial oracle agreed bit for bit in 115,650 comparisons across five rates, three felt profiles and three damper lifts. Both sweeps and gestures matched all 280 files. For both arms at 44.1 and 48 kHz and 64, 128 and 512 frames, the native and Web streams matched, with zero observed error in the 17 diagnostics. Both portable Web binaries have the same SHA-256.

The [prespecified trial](https://github.com/winter-loo/moonlight-piano/pull/52#issuecomment-7660817504) used the same scene and order as above. All eight callback checksums matched. Across 16 paired comparisons the median ratio of note-on thread cycles was 0.691, with individual ratios from 0.662 to 0.771. Outside the note-on blocks the eight ratios of two-run medians rose to 1.013–1.064. The earlier free-frame benefit condition therefore **failed**. These blocks can still contain contact after a strike. This shared-machine result does not locate the cause of the increase.

| Run | Deadline misses | Of which on note-on blocks | Worst wall time / period | Absolute checker |
| --- | ---: | ---: | ---: | --- |
| Control | 0 | 0 | 0.763 | Failed |
| Candidate | 0 | 0 | 0.477 | Passed |
| Candidate | 2 | 1 | 1.201 | Failed |
| Control | 2 | 1 | 2.744 | Failed |

The repeated candidate missed the deadline twice. Keep the absolute gate open. To reproduce the 65,536 observations' scores, extract [the plan, patch, reports, traces and drivers](paired-contact.zip) and run `python DIRECTORY/score_damper.py DIRECTORY scripts/check-realtime-report.py result.json`. Compare with `scores.json`. To rerender, follow the build and sweep instructions above with control 28a0bc5 and `damper-contact.patch`. Use a fresh directory for each series. The raw native sweep files can be checked against `runs/manifest.json`.
