# Silent-key and continuous pedal controls

The lab and offline renderer share [six scored gestures](../../../../lib/audio/resonance-gestures.json). Each starts with a fresh board and the same C4 hammer strike. The silent hold lifts C5's damper with no hammer input. Every gesture uses the same output gain. The on-demand lab observation samples C5 string energy, damper lift, hammer input and board energy at the same audio frame.

Run the following from the repository root.

~~~sh
cargo test --release -p moonlight-dsp --test sympathetic -- --nocapture
python scripts/review-soundboard.py
~~~

## Receiver mechanics

The six mechanical controls at 48 kHz in 5b15d00 used C4 note-on at frame 2,400 and release at frame 12,000. Receiver energy below is the mean of the block-end observations from frame 16,384 through frame 32,768. All six receivers had zero hammer contacts and zero hammer input. The largest measured whole-system balance error across the six experiments was 5.39e−15 J.

| Receiver and condition | Mean tail energy, J |
| --- | ---: |
| C5, damper closed | 1.93e−14 |
| C5, silently held | 1.06e−9 |
| C5, silently held with bridge disconnected | 0 |
| B4, silently held with bridge connected | 1.13e−11 |
| C5 under half sustain | 1.66e−11 |
| C5 under full sustain | 1.37e−9 |

## Stereo output

The separate lab-score acoustic comparison uses C4 note-on at 0.10 s and release at 0.35 s. All six gestures produced distinct stereo PCM16 checksums at 44.1 and 48 kHz. At 48 kHz the 0.75–1.45 s RMS levels relative to full scale were 3.49e−6 for half pedal, 5.28e−5 for capture, 3.17e−5 for repedal and 3.07e−6 for flutter. Both the closed and silently held C5 rendered zero PCM16 in that late window. Across the entire two seconds, the maximum difference between those two arms was one PCM16 step. This is an unresolved acoustic limitation despite the measurable internal transfer. The [initial measurements](initial-resonance-review.json) retain both rates, hashes and full-scale levels. Perceptual equivalence remains pending.

## Dense pedal scene

The stereo benchmark at 180b756 strikes 12 keys, silently depresses the 13th, and repeats capture, half-pedal, release and flutter while voices and board modes continue to ring. On the shared Windows i7-10510U it measured 3,006 deadline misses in 16,384 callbacks across eight rate/block-size pairs, with a worst deadline ratio of 11.920. Peaks reached 33 active strings and 537 string/board coordinates. The engine state occupied 179,928 bytes. [Original report and ordered trace](windows-stereo.zip)

~~~sh
moonlight-bench --mode smoke --scene octave-resonance-pedals-v1 --blocks 2048 --device-id DEVICE --output run.json --trace run.csv
python scripts/check-realtime-report.py run.json
~~~

## Port sensitivity

At 48 kHz we repeated the closed and silently held C5 pair seven times. For each pair we multiplied all board modal masses by the same factor and set all 13 port resistances to one value in N·s/m. Frequency, damping time, spatial shapes, output gain and the two event files stayed fixed. The [rows](port-sensitivity.json) record the pack variations, direct level while C4 was held, early and late differential RMS, and peak PCM16 difference. Early tail is 0.35–0.60 s. Late tail is 0.75–1.45 s.

Reducing all masses to one tenth and setting resistance to 1.5 N·s/m raised the peak difference from 1 to 19 PCM16 steps. It also raised the pre-release RMS from 0.0143 to 0.0351. This sweep identifies sensitivity to bridge mobility; it does not establish physical calibration or a perceptual threshold. The shipped prototype parameters from #11 remain the baseline for these reports.
