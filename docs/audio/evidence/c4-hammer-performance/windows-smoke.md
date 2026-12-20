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

## Paired contact decisions on x86-64

In the [registered comparison](https://github.com/winter-loo/moonlight-piano/pull/47#issuecomment-7660366292), the first callback of each 32-block gesture includes the strike. With 64 frames, contact also occupies much of the second callback. The original 32 bisections each waited for the previous force comparison. When both endpoints keep the felt compressed, the experiment evaluates the midpoint of each possible next interval as well. It selects the same two comparisons as the serial solve, including their rounding. Every crossing still uses the general law.

The [first experiment](measured-contact.zip) compares db03e01 with the included patch. It contains the original reports, 262,144 callback measurements, build identities, both velocity sweeps as hashes, Web checks and the scorer. All 280 native files matched exactly, including the hammer force and energy diagnostics. Each of the twelve Web comparisons matched its native PCM and diagnostics. The first portable build reduced the code section by nine bytes (70,545 to 70,536). Extracting the serial loop from its original site changed the generated Web code.

Four pairs ran in AB BA BA AB order on the shared i7-10510U while background piano measurement jobs continued. Each cell below is the median of four paired candidate/control thread-cycle ratios. Each pair uses the median cycles at the stated phase within each run. The following blocks use phases 2–31. The ratios measure CPU work and omit time spent off the processor.

| Hz | Frames | Strike | Second | Following |
| ---: | ---: | ---: | ---: | ---: |
| 44,100 | 64 | 0.6543 | 0.6556 | 1.0000 |
| 44,100 | 128 | 0.6625 | 1.0016 | 0.9990 |
| 44,100 | 256 | 0.6865 | 1.0065 | 1.0031 |
| 44,100 | 512 | 0.7369 | 1.0053 | 1.0099 |
| 48,000 | 64 | 0.6823 | 0.6856 | 1.0395 |
| 48,000 | 128 | 0.6735 | 1.0219 | 1.0361 |
| 48,000 | 256 | 0.6840 | 0.9852 | 0.9965 |
| 48,000 | 512 | 0.7259 | 1.0054 | 1.0086 |

The paired CPU criterion passed. **Three of four sweeps per arm failed the absolute policy.** The original missed two deadlines at the strike. The experiment missed five, one in the second block and four later. Its largest elapsed ratio was 3.204 at 44.1 kHz / 64 frames. These runs cannot establish improved deadline reliability. Keep the reserved-device and listening gates open.

To rescore the archive, extract it into a fresh directory and run `python score_c4.py . REPO/scripts/check-realtime-report.py rescored.json` there. To measure again use a new directory with the plan, patch and scripts only. Build db03e01 and its patched version separately at the same source path with the pinned toolchain. In each Windows build use `cargo build --release -p moonlight-bench`, `cargo build --release -p moonlight-dsp --example hammer_sweep` and `cargo build --release -p moonlight-wasm --target wasm32-unknown-unknown`. Copy the three resulting files to `control` then `candidate`. In each arm run `hammer_sweep.exe RATE RATE` and `hammer_sweep.exe --parity RATE/parity-BLOCK.f32le RATE BLOCK` for rates 44100 and 48000 and parity blocks 64, 128 and 512. From the new directory run `node check_c4.mjs .` followed by `python run_c4.py .` and the rescore command. Retain the original failed traces.

### Final build identity

The final source keeps one serial loop definition. It expands at the original step on Web and in the fallback on x86-64. With the pinned Rust 1.82 toolchain, all 234,464 scalar WASM bytes and 233,928 SIMD128 bytes matched the original db03e01 builds. The optimized Windows x86-64 code sections matched the measured candidate for both the benchmark (276,480 bytes) and sweep (210,432 bytes). The timing observations above belong to the first build. No new deadline pass is inferred from equal code sections.

`binary-equivalence.json` preserves both whole-file and compared-code digests. To check again build the final source under `FINAL`, including the two native release programs under its normal target directory. Save its scalar release module as `FINAL/scalar-final.wasm`. Repeat both original and final WASM builds with `RUSTFLAGS="-C target-feature=+simd128"` and save the modules as `FINAL/simd-baseline.wasm` and `FINAL/simd-final.wasm`. Use the same source path, compiler and profile in each pair. Run `python verify_portable.py TRIAL FINAL new-equivalence.json` with the first comparison’s two build folders under `TRIAL`. The x86-64 unit test independently compares the selected force bits to serial bisection in 38,550 cases across five sample rates and three felt settings.

## Free-motion pickups after hammer contact

The [registered follow-up](https://github.com/winter-loo/moonlight-piano/issues/7#issuecomment-7661424768) kept e0f2ad2 as the control. The trial accumulated the string position and output as each mode finished its fourth substep. It retained the original reduction orders and energy accounting. All 10,400 projection cases, 280 native files, eight timing checksums and twelve Web comparisons matched. The Web module itself changed.

| Hz | Frames | Strike | Second | Following |
| ---: | ---: | ---: | ---: | ---: |
| 44,100 | 64 | 0.9739 | 0.9712 | 1.0227 |
| 44,100 | 128 | 0.9897 | 0.9936 | 1.0028 |
| 44,100 | 256 | 1.0092 | 1.0376 | 1.0419 |
| 44,100 | 512 | 0.9995 | 1.0400 | 1.0269 |
| 48,000 | 64 | 0.8986 | 0.9058 | 0.8298 |
| 48,000 | 128 | 0.9641 | 1.0003 | 1.0209 |
| 48,000 | 256 | 0.9843 | 0.9969 | 1.0106 |
| 48,000 | 512 | 1.0148 | 1.0351 | 1.0356 |

**Keep the existing kernel.** Only 48 kHz at 64 frames met the required ratio below 0.95 on phases 2–31. The other seven cases used more median paired cycles. Both arms missed one later deadline at 48 kHz / 64 frames on the shared machine, reaching 3.2581 for the control and 1.6201 for the trial. Each arm failed the absolute budget in one of four sweeps. These results provide no reserved-device or Web timing clearance.

[Download the trial](free-pickup.zip) and use the same four-pair procedure and rescore command above with e0f2ad2. The revision digest in the reports uses `pickup.patch` from the Windows CRLF checkout. For an LF checkout apply `pickup-lf.patch` instead. Both reproduce the same candidate bytes. Keep the original patch alongside the scorer. The archive includes the 262,144 callback observations, scripts and identities. Its SHA-256 is `59f3f1bb6cdf7e4750b12f4abdc32988a1b8dbce15487543bf464f2fc5c04886`.

## Interleave neighboring free modes on x86-64

The [registered comparison](https://github.com/winter-loo/moonlight-piano/issues/7#issuecomment-7661719907) tested two independent recurrences in each substep while preserving the energy and loss reduction order. At e0c050c the pair iterator initially left a bounds panic reference in the optimized standalone Windows object. Replacing it with an explicitly bounded index removed that reference before timing. The [archive](modal-pair.zip) retains both source forms and the object audit. Only the bounded form was timed.

| Hz | Frames | Strike | Second | Following |
| ---: | ---: | ---: | ---: | ---: |
| 44,100 | 64 | 1.0000 | 1.0076 | 0.7597 |
| 44,100 | 128 | 1.0773 | 0.8217 | 0.8199 |
| 44,100 | 256 | 1.0492 | 0.8088 | 0.8075 |
| 44,100 | 512 | 0.9490 | 0.7625 | 0.7615 |
| 48,000 | 64 | 1.0741 | 1.0750 | 0.8100 |
| 48,000 | 128 | 1.0757 | 0.8148 | 0.8012 |
| 48,000 | 256 | 0.9417 | 0.7227 | 0.7195 |
| 48,000 | 512 | 0.9296 | 0.7420 | 0.7397 |

**Keep e0c050c's kernel.** Following blocks improved on 26 of 32 pairs and met the 0.95 limit in all eight median comparisons. Three strike medians and one second-block median exceeded 1.05. Both arms failed the absolute policy on three sweeps. Control missed three deadlines with a peak elapsed ratio of 2.259. The trial missed eight with a peak of 2.965. Shared-machine results cannot attribute elapsed misses to a particular instruction.

All 280 native files, eight timing checksums and twelve Web PCM and diagnostic comparisons matched. The two scalar Web modules were identical. The optimized test suite checked force identity and free motion for 1–16 modes at five rates. Use the reproduction procedure above with e0c050c and the archive's LF `pickup.patch`. To reproduce the Windows object audit on Rust 1.82.0 x86-64 MSVC, run `python check_symbols.py REPO FRESH --dumpbin PATH_TO_DUMPBIN`. Rescoring the 262,144 callback measurements reproduces `scores.json` byte for byte. Archive SHA-256 is `2e499fa3c8caa3395de118ba9996e191abb94d3e19db9e39d5ce913dbb38967d`.

## Keep the paired free step outside the strike loop on x86-64

In the [follow-up](https://github.com/winter-loo/moonlight-piano/issues/7#issuecomment-7661941030), e2749f8 remained the control. The candidate performs the same paired updates as the previous bounded experiment but keeps `free_frame` out of line on x86-64. It advances odd tails individually. The measured Windows executable now contains a separate call. The order of the 105 instruction mnemonics and associated constants in the compressed-contact loop matched, although register assignment and layout elsewhere changed. These observations cannot identify the cause of the previous regression.

| Hz | Frames | Strike | Second | Following |
| ---: | ---: | ---: | ---: | ---: |
| 44,100 | 64 | 0.9991 | 0.9990 | 0.7626 |
| 44,100 | 128 | 0.9959 | 0.7676 | 0.7625 |
| 44,100 | 256 | 0.9575 | 0.7526 | 0.7555 |
| 44,100 | 512 | 0.9435 | 0.7627 | 0.7645 |
| 48,000 | 64 | 1.0162 | 1.0136 | 0.7734 |
| 48,000 | 128 | 0.9971 | 0.7689 | 0.7566 |
| 48,000 | 256 | 0.9860 | 0.7623 | 0.7635 |
| 48,000 | 512 | 0.9213 | 0.7434 | 0.7434 |

All 24 paired CPU comparisons passed. Later blocks improved in all 32 pairs. The 10,400 modal states and diagnostics, 38,550 force cases, 280 output files, 8 timing checksums, 12 native/Web PCM and diagnostics checks and scalar WASM bytes agreed. The x86-64 development implementation uses this version.

**Absolute timing failed.** Control missed five deadlines (two strikes, one second block, two later blocks) and failed three of four sweeps. The candidate missed nine (two strikes, two second blocks, five later blocks) and failed all four sweeps. Peak elapsed ratios were 3.4531 and 2.7135 respectively on the shared machine. Lower CPU work does not establish lower deadline risk. A reserved-device run is still required.

Use the [28-file archive](isolated-pair.zip) with the reproduction procedure above at e2749f8. The LF source patch is the measured implementation and the scorer reproduces the result from 262,144 observations. For the optional Windows static inspection, generate the object audit in `symbol-checks` with `check_symbols.py`. The executable-specific `check_layout.py TRIAL FRESH.json` uses Capstone 5.0.7 and pefile 2024.8.26, the original timed executables and matching object files. Executables are excluded from the archive. Rebuilt code can have different addresses. Use the recorded hashes and layout observations for that comparison. Archive SHA-256 is `953c694e1d7552386af396e7659f0e0649c23e2f0a19988dbe8a5e418f23e2fb`.

## Windows restrike phases, 2026-12-20

[Shared-host report](windows-phases.json) at 6066916, Rust 1.82.0 release,
Windows x86-64. The absolute budget **failed** in four of eight cases.
The maximum ratio was 1.932406875 at 44.1 kHz / 64 frames.
All cases had 100,000 observations following 256 warmup blocks.

| Position | Blocks | Deadline misses | Misses per 100,000 blocks |
| --- | ---: | ---: | ---: |
| Reset and strike | 25,000 | 2 | 8 |
| Second block | 25,000 | 2 | 8 |
| Remaining blocks | 750,000 | 7 | 0.93 |

The counts pool different block durations. They describe one run with thread
cycle instrumentation. These sparse events cannot identify a cause or establish
a device baseline. The first two positions deserve separate inspection despite
their small share of all blocks.

Run from a clean checkout of the measured commit in PowerShell with a fresh
output directory. The final command should reject the committed report.

```powershell
$env:MOONLIGHT_SOURCE_REVISION = git rev-parse HEAD
New-Item -ItemType Directory work/restrike-check
cargo run --release -p moonlight-bench -- --mode smoke --device-id shared-win-development --blocks 100000 --windows-cycle-trace work/restrike-check/cycle.csv --output work/restrike-check/shared.json
python scripts/check-realtime-report.py docs/audio/evidence/c4-hammer-performance/windows-phases.json --enforce-budget
```

The original local CSV (SHA-256
`414177e3854938b53a517ad59430a5e7e93812a5a601e0926c1fd7bd73cd76ea`)
was checked independently. Group each case by min(block modulo 32, 2).
All 24 counts, miss totals, maxima within 1e-12 and first peak indices matched.
The CSV stays local. The JSON SHA-256 is
`7e0e2d1919830d405447e89d65b45d66b033caf15eb43b76ace7cfe97d71c73d`.
