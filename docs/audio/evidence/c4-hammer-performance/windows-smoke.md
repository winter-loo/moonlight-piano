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
