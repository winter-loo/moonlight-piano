# Windows C4 realtime observations

On 2026-12-02, a local Windows laptop with an Intel Core i7-10510U and Rust
1.82.0 ran the existing eight-case smoke benchmark at 44.1/48 kHz and
64/128/256/512 frames. Both pinned invocations inherited the same logical
processor affinity from PowerShell (CPU 6) and ran sequentially. The laptop
was shared with desktop and development activity.

| Raw report | Build | Calls per case | Deadline misses | Maximum case p99.99 ratio | Absolute checker |
| --- | --- | ---: | ---: | ---: | --- |
| [win-short-original.json](win-short-original.json) | Original nonlinear solver | 2,048 | 0 | 0.4228 | Pass |
| [win-extended-original.json](win-extended-original.json) | Original nonlinear solver | 100,000 | 1,006 | 7.0224 | Fail |
| [win-short-experiment.json](win-short-experiment.json) | Inactive-hammer optimization experiment | 2,048 | 5 | 2.1118 | Fail |
| [win-paired-original.json](win-paired-original.json) | Pinned comparison, original nonlinear solver | 20,000 | 31 | 6.5957 | Fail |
| [win-paired-experiment.json](win-paired-experiment.json) | Pinned comparison, inactive-hammer experiment | 20,000 | 65 | 5.7517 | Fail |

The pinned pair produced identical benchmark PCM checksums in all eight cases.
Both builds exceeded the absolute budget. The experiment did not improve the
deadline result and was rolled back. The original nonlinear contact solver
remains the candidate for #7. The short passing run is part of the record
along with the longer failures. These are development smoke observations.
The realtime gate still requires the reserved-device evidence described in
[the realtime budget](../../realtime-budget.md).

## Reproduce

Run on a clean checkout of the source revision in the selected JSON. For the
pinned comparison, use the same available logical CPU for both already-built
executables. Record the actual affinity and competing activity.

```powershell
cargo build --release -p moonlight-bench
$env:MOONLIGHT_SOURCE_REVISION = (git rev-parse HEAD)
target/release/moonlight-bench.exe --mode smoke --blocks 20000 --device-id local-windows --output work/realtime/windows-observation.json
python scripts/check-realtime-report.py work/realtime/windows-observation.json --enforce-budget
```

## Report SHA-256 values

| File | SHA-256 |
| --- | --- |
| `win-short-original.json` | `efec4b76c6eb72b8a5edf7b4480f70565025ce0a1b9d2b8d7bcccf0e03531247` |
| `win-extended-original.json` | `b4a3c560ab719d514305c61e4223cd388c365fa33e83503a6cbcd568f036f45b` |
| `win-short-experiment.json` | `7ff44bee20cb8dc96426ae8c7b4017b0239825f414a41f1e9d1503221280d26e` |
| `win-paired-original.json` | `946039c9e64bd46005b7814e247be49d208ae80c7c839e5d410f68cef0de3024` |
| `win-paired-experiment.json` | `af6dc9da165427d2178b7718c6d2c950254fdba26c030a6875aef7558322e7e8` |

## Per-callback thread cycle observations

On the same shared laptop, revision 9a23d6b added an optional host-side trace of the current Windows thread's CPU cycles around each render. The wall-clock timer stays immediately around the DSP call. A separate array stores one cycle delta per measured block, and the CSV is written after each case. The ordinary benchmark still runs without instrumentation. The diagnostic used the host's available eight logical processors; a full-keyboard offline scan was active. [Windows counter semantics](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-querythreadcycletime)

| Run order | Blocks per case | Misses across eight cases | Largest wall-time / period |
| --- | ---: | ---: | ---: |
| Ordinary | 4,096 | 0 | 0.695 |
| With thread counter | 4,096 | 0 | 0.573 |
| With thread counter | 4,096 | 0 | 0.363 |
| Ordinary | 4,096 | 0 | 0.355 |
| With thread counter | 100,000 | 9 | 1.965 |

All four short runs passed the absolute checker and produced identical per-case DSP checksums. The 800,000-callback run failed. Eight of its nine misses occurred on tail blocks, one on the attack/reset block. Compared with on-time callbacks in the same rate, block size and 32-block scene phase, two misses had cycle counts at or below the on-time 99th percentile. The largest wall miss (44.1 kHz, 64 frames) took 83.62 times its phase median in wall time but counted 1.51 times the phase median in CPU cycles. Cycle counts cannot establish the duration or cause of an interruption. The earlier 1,006-miss observation also remains part of the device history.

[Ordered traces, reports, checker results, device conditions and analysis](windows-thread-cycle-traces.zip). To reproduce the long run, use `moonlight-bench --mode smoke --blocks 100000 --device-id DEVICE --output report.json --windows-cycle-trace trace.csv` with the benchmark revision in `MOONLIGHT_SOURCE_REVISION`. The checker keeps instrumented and ordinary dedicated comparisons separate. Run `python summarize.py DIRECTORY` on the extracted files to check all percentiles against ordered wall times and compare missed blocks with on-time peers at the same scene phase.

## Free vibration after the hammer is caught

On 2026-12-13 the same shared Windows laptop ran two experiments against 740461f while full-keyboard renders were active. Both kept the four midpoint substeps and the existing contact solver. Both produced byte-identical native files for the two 127-velocity sweeps, diagnostics, listening sequences and six offset/restrike/reset checks (280 files, including 7,460,100 physical C4 float samples). The production WASM and native parity sequences matched at 44.1 and 48 kHz with 64, 128 and 512 frames. The WASM heap stayed fixed.

Each experiment used four pairs in AB, BA, BA, AB order. A is the original binary. Each run covered eight cases with 256 warmup and 4,096 measured callbacks per case. The benchmark resets and strikes on block 0 of each 32-block cycle. The following 31 blocks can include the end of an impact. Only frames that start with the hammer caught take the free path.

The [first trial](https://github.com/winter-loo/moonlight-piano/pull/47#issuecomment-7655756441) split out the passive integration loop while still visiting all modes once per substep. Following-block median cycles increased in 32 of 32 pairs. Case ratios ranged from 1.169 to 1.233. The control had 15 misses and the trial had 39 across 131,072 callbacks each. Three control runs and all four trial runs failed the absolute checker. This version was discarded.

The [second trial](https://github.com/winter-loo/moonlight-piano/pull/47#issuecomment-7655870220) advanced each free mode for four steps before visiting the next. A fixed 4 × 16 array of losses and four energy totals use 544 bytes of local storage. Loss additions still follow the original substep and mode order. The engine state remains 1,648 bytes. Each cell below gives the median of four per-run medians for the following blocks.

| Rate | Block | Control cycles | Four steps per mode | Ratio |
| ---: | ---: | ---: | ---: | ---: |
| 44,100 | 64 | 89,165 | 57,600 | 0.646 |
| 44,100 | 128 | 174,758.5 | 115,833.5 | 0.663 |
| 44,100 | 256 | 351,936.25 | 233,510.5 | 0.664 |
| 44,100 | 512 | 684,403 | 460,972.75 | 0.674 |
| 48,000 | 64 | 90,317 | 59,213.5 | 0.656 |
| 48,000 | 128 | 170,956.5 | 117,158.5 | 0.685 |
| 48,000 | 256 | 343,871.5 | 231,955 | 0.675 |
| 48,000 | 512 | 681,062.5 | 461,318.25 | 0.677 |

Following-block cycles decreased in all 32 pairs. The median paired reset/strike cycle ratio was 0.971 against the 1.05 engineering limit. The control missed 17 deadlines and the retained version missed four. All four control runs and three of four candidate runs failed the absolute checker. The largest wall-time ratio rose from 2.053 to 2.208. A separate uninstrumented smoke run of the retained version missed 55 of 800,000 deadlines, including 43 at 48 kHz and 64 frames. The absolute realtime gate remains open.

Extract the [paired traces, patches, file hashes, WASM checks, long report and scripts](ordered-c4-frames.zip). For each of `c4-tail` and `c4-ordered`, run `python DIRECTORY/score_c4.py DIRECTORY scripts/check-realtime-report.py result.json` at the repository root. Compare with the corresponding `rescored.json`. Run `python scripts/check-realtime-report.py DIRECTORY/extended.json --enforce-budget` for the second trial only. The latter is expected to fail.

For fresh observations, build the release `moonlight-bench`, `hammer_sweep` example and `moonlight-wasm` for wasm32-unknown-unknown from 740461f, then again with the corresponding `free-frame.patch`. Put the Windows executables and WASM into `control` and `candidate` in a new trial directory alongside the patch. For each arm and rate, use `hammer_sweep.exe ARM/RATE RATE` and `hammer_sweep.exe --parity ARM/RATE/parity-BLOCK.f32le RATE BLOCK` for the three block sizes. Run `node check_c4.mjs TRIAL` and `python run_c4.py TRIAL` using the supplied scripts. The runner records this laptop's device identifier. On other machines set the appropriate identifier before collecting new timings.
