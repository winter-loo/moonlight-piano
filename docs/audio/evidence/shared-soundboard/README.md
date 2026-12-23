# Shared octave soundboard

The #11 C4–C5 measurements below used 33 strings and nine shared board modes. The #12 [resonance study](../octave-resonance/README.md) adds a tenth mode. The pack specifies mode frequencies, decay times, masses, 13 bridge input positions and two velocity pickup shapes. Each bridge exchanges equal and opposite impulses between its string group and the board. A previously unstruck key can receive energy. The fixture uses independent synthetic parameters. Model order selection and measured radiation are tracked by #23 and #17.

## Hearing and reproducing the comparison

In the engine lab, choose **Rust 共享音板八度** and start the clock. The two comparison buttons reset the same instrument, apply the selected bridge resistance at rest and play the same C-major gesture at the same gain. The energy meters show each mode's share of the stored board energy and refresh through a message handler between render calls.

Run these commands from the repository root.

~~~sh
python scripts/review-soundboard.py
cargo test --release -p moonlight-dsp --test shared_board -- --nocapture
cargo test --release -p moonlight-physics --test soundboard -- --nocapture
~~~

The first command writes five-second stereo WAV files, timestamped events and the [numerical report](board-review.json). The original 48 kHz score is rescaled by timestamp at 44.1 kHz. The bridge has 50 ms before the first note to reach its target. At both rates the connected/dry waveform difference measured 0.00438 RMS. The connected stereo side signal measured 0.00226 RMS and the disconnected side signal was zero. RMS values are relative to full scale. The two pickup channels represent mechanical velocities before a calibrated radiation model.

## Physical controls and state continuity

Three staggered strikes at 48 kHz were compared with the sum of the same strikes rendered separately. The joint render differed from that sum by 8.80e−6 RMS with coupling and 7.32e−10 RMS with the bridge disconnected. The connected chord reached 2.33e−5 J of board energy. Its maximum energy balance residual at 128-frame boundaries was 5.4e−15 J. A separate passive two-port impulse test measures individual transfers and losses at every step.

Sweeping the bridge resistance to zero takes 20 ms from full coupling. On an already sounding chord the first sample differed from the uninterrupted control by 1.30e−7 full scale. The largest difference in the first 128 frames was 5.33e−4. Stored energy remained positive on both sides of the event. This measures one control gesture and leaves the independent listening gate open.

## Shared Windows performance

The [archive](windows-stereo.zip) contains all eight ordered traces and the accompanying report for each run. Each case had 256 warmup blocks and 2,048 measured blocks. The dense stereo scene exercised all 33 strings and all 537 string/board coordinates.

| Commit | Observed callbacks | Deadline misses | Worst deadline ratio | Engine bytes |
| --- | ---: | ---: | ---: | ---: |
| f023fb4 | 16,384 | 1,348 | 3.823 | 169,816 |
| e8adb1a | 16,384 | 1,880 | 2.438 | 179,904 |

The second build caches the bridge port velocities and impulse projections. Its five-second 48 kHz stereo WAV matched the first build byte for byte. Wall-clock behavior varied across both shared-host runs, and both exceeded the deadline. The reserved-device gate remains open. Reproduce with a release build of the benchmark.

~~~sh
moonlight-bench --mode smoke --scene board-octave-chords-v1 --blocks 2048 --device-id DEVICE --output run.json --trace run.csv
python scripts/check-realtime-report.py run.json
~~~
