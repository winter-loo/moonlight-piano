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

Reducing all masses to one tenth and setting resistance to 1.5 N·s/m raised the peak difference from 1 to 19 PCM16 steps. It also raised the pre-release RMS from 0.0143 to 0.0351. This sweep identifies sensitivity to bridge mobility; it does not establish physical calibration or a perceptual threshold. The #11 prototype parameters at fa6ee49 are the baseline for these reports.

## Stereo release measurements at 7dccaaa

The revised synthetic pack adds one 523 Hz board coordinate shared by all 13 string groups, with mass 0.05 kg, amplitude T60 of 0.9 s and pickup weights 0.0225 and 0.036. Its attachment shape uses the existing 489 Hz row. The original nine coordinates continue to participate. The string parameters and both gains are fixed across the comparison. Selecting this prototype on the C4/C5 probe makes these development gestures unsuitable as independent validation data.

At both sample rates, silently holding C5 versus leaving its damper closed produced a peak stereo difference of eight PCM16 steps. The 0.75–1.45 s differential RMS reached 1.76e−5 of full scale, up from zero. At 48 kHz the mean C5 mechanical energy in the separate diagnostic tail rose from 1.06e−9 to 7.75e−8 J. The closed receiver retained 4.08e−11 J and the silently held B4 control retained 1.80e−12 J. Disconnecting the bridge gave zero C5 excitation. The receiver had zero hammer input throughout. The six gesture WAVs and their hashes can be regenerated with the command above. Audibility at matched playback level and Pianoteq equivalence still require independent trials. [Two-rate gesture measurements](revised-resonance-review.json)

The 13-key stereo comparison uses the same 0.78 strike on each key and a fixed 0.10–0.70 s analysis window. Relative to the previous pack, directly struck C4 moved −0.07 dB and C5 moved +1.65 dB. On B-flat 4 the strongest fundamental peak switched between the existing 464.58 Hz and 467.92 Hz components. At 48 kHz the upper component went from 0.27 dB below the lower one to 0.02 dB above it. The strongest peak consequently moved 12.17 cents. The power-weighted center within ±24 cents moved 0.22 cents. The scan reports both observations for every key. The 0.60 s window limits spectral resolution to about 1.67 Hz. Pitch perception and register continuity remain open. [Paired register scan](register-comparison.json)

~~~sh
python -c "import pathlib,subprocess; pathlib.Path('work').mkdir(exist_ok=True); pathlib.Path('work/baseline-board.mlpiano').write_bytes(subprocess.check_output(['git','show','fa6ee49:fixtures/physical-octave/board-octave.mlpiano']))"
python scripts/compare-board-register.py --baseline work/baseline-board.mlpiano
~~~

Three 48 kHz sweeps explored alternatives. Seven spring settings from 0 to 100,000 N/m used the [passive elastic-port experiment](https://github.com/winter-loo/moonlight-piano/commit/106bad8). At 30,000 N/m the difference reached 78 PCM16 steps but the dominant C4 peak rose from 261.11 to 275.39 Hz. The elastic test measured equal and opposite port work, nonnegative loss and retained spring energy during disconnect/reconnect. Nine settings moved the existing 489 Hz mode. Replacing it with a 523 Hz, 0.05 kg mode yielded 30 steps, but boosted directly struck C5 by 12.60 dB. Seven further settings added a separate 523 Hz coordinate, scaling its two pickup weights while keeping the original 489 Hz mode. The selected settings give a smaller register disturbance. The sweeps are engineering observations using independently authored parameters. [All sweep rows and rejected C5 result](bridge-design-sweeps.json)

The continuous-pedal test holds a C-major chord while stepping through six pedal positions. It compares the first sample at each change with a render of the identical event history through that sample without the new pedal event. At 44.1 and 48 kHz the maximum differences were 4.66e−10 and 1.16e−10 of full scale. C5 received energy without a hammer strike, its damper approached the new position, the struck keys stayed open and the board retained stored energy. Maximum recorded whole-system balance error was 2.16e−14 J. These checks cover discontinuities at the tested edges. A listener still needs to assess pedal artifacts over the full passages.

On the shared Windows i7-10510U, the revised dense-pedal scene missed 1,939 of 16,384 callbacks, with a worst deadline ratio of 2.562. Peak configured and active coordinates were 538, with 33 active strings and 180,208 bytes of engine state. The strict realtime gate remains open. All four GitHub checks passed at 7dccaaa. Local Chromium exercised all ten mode meters. Native PCM16 and both WASM builds agreed within half a quantization step at 44.1 and 48 kHz in 64- and 512-frame blocks. The scalar and SIMD float outputs were identical. [Shared-machine timing report and ordered trace](windows-ten-modes.zip)

## Callback costs by score position

In the ten-mode 48 kHz, 64-frame trace above, each of the 32 first chord attacks missed its deadline. Median deadline ratios at the first attack, second attack and sustained block 11 were 1.45, 1.24 and 0.73. At 128 frames the first attack missed all 32 deadlines and the second missed 20. Several damper-moving blocks also had median ratios close to one. Event positions repeat every 64 blocks in the benchmark.

Two implementations changed the storage and evaluation order without changing the physical equations. [a37fcd1](https://github.com/winter-loo/moonlight-piano/commit/a37fcd1) grouped coefficients across string coordinates. [591c2b8](https://github.com/winter-loo/moonlight-piano/commit/591c2b8) additionally kept positions and velocities local to the four free substeps. All eight scene checksums matched the baseline in every 256-block run. The measurements did not establish a repeatable deadline improvement. The release path continues to use the prior layout.

| Build in run order | Process cycles, billions | Misses / 2,048 |
| --- | ---: | ---: |
| baseline | 35.78 | 151 |
| columns | 34.63 | 258 |
| steps | 37.16 | 324 |
| steps | 33.75 | 119 |
| columns | 35.51 | 188 |
| baseline | 35.30 | 323 |

Each process ran 256 measured callbacks and 256 warm-up callbacks in each of eight cases. Windows process-cycle totals include initialization and warm-up. The 512-block crossover with the baseline and coefficient-only builds also had misses in all four runs. The archive includes JSON reports, ordered traces and the measurement wrapper. The shared-host data cannot certify a dedicated deadline. [Experiment records](callback-layout-probes.zip)
