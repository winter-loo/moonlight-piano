# A0–C8 physical keyboard development pack

PR #58 extends the octave's independent modal strings, two transverse coordinates per string, nonlinear hammers and shared reciprocal board. The initial full pack at 377748e has 88 key groups and 221 strings. MIDI 21–32 have one string each, 33–51 have two and 52–108 have three. Fourteen board modes have left and right pickups and 88 separate attachment weights. A key's physical coordinates persist across strikes, releases and pedal changes.

## Scale and playing conditions

The [generator](../../../../fixtures/physical-keyboard/generate.py) produces the complete pack deterministically. It interpolates speaking length and steel core diameter across the keyboard. The low bass includes a winding contribution to linear mass which tapers continuously to zero at MIDI 50. For a speaking length L, linear density μ and nominal frequency f, the scale uses T = (2fL)²μ − π²EI/L² and B = π²EI/(TL²), with circular-core flexural rigidity EI. The generator uses half the speaking mass for each transverse modal coordinate. This is an independently authored effective model of winding. Hammer mass, contact stiffness, contact damping, strike position and decay vary with register. Damper strength decreases over MIDI 86–90. From MIDI 90 onward, release leaves the string physically undamped. These engineering parameters have no real-piano calibration.

In the engine lab select **Rust 物理全键盘**. The key selector covers A0–C8. The scale, chord, pedal and long-note controls use the coupled instrument. The offline fixture uses the same pack. From the repository root:

~~~sh
cargo run --release -p moonlight-offline --bin moonlight-render -- --model fixtures/physical-keyboard/full-keyboard.mlpiano --events fixtures/physical-keyboard/gestures.events.csv --sample-rate 48000 --block-size 128 --duration 0.56 --output-dir work/full-native
cargo test --release -p moonlight-dsp --test realtime_contract eighty_eight -- --nocapture
~~~

At 377748e the 88-key burst strikes all notes over eight frames with full sustain. At 44.1/48 kHz, 6,168/6,252 physical coordinates are configured including the board. All 221 strings became active. Engine state used 1,221,136 bytes. The native heap observer saw zero allocations and zero frees during strike, release, batch rejection, reset and diagnostic reads. System energy balance errors sampled after release were 1.33e−12 and 1.11e−12 J. Local Chromium exercised A0 and C8 through the selector. In the 0.56 s cross-register score, scalar and SIMD128 WASM outputs were identical at both sample rates with 64- and 512-frame blocks. Each matched the native two-channel PCM16 data within half a quantization step.

## Callback timing

At 377748e all 1,024 timed callbacks missed on the shared Windows i7-10510U. Case medians spanned 6.73–9.76 callback periods and the maximum was 23.134. Each of the eight cases had 256 warm-up callbacks and 128 measured callbacks. The dense scene includes 88-note attacks, releases, half and full sustain. The current implementation needs substantial speed improvements for live playback. [Report and ordered trace](windows-full-pedal.zip)

~~~sh
moonlight-bench --mode smoke --scene full-keyboard-pedals-v1 --blocks 128 --device-id DEVICE --trace work/full.csv --output work/full.json
python scripts/check-realtime-report.py work/full.json --enforce-budget
~~~

On the revised scale at ca7c16f, all 1,024 timed callbacks also exceeded their deadlines. Across the eight rate and block-size combinations the median took 6.46 to 9.96 callback periods. The longest took 25.62 periods at 44.1 kHz with 64 frames. The ordered trace agrees with each case's observation and miss counts and maxima. The evidence validator accepted the report structure and rejected the absolute timing budget. This shared-device run used 128 observations per case. [Revised report and trace](windows-revised-pedal.zip)

## Acoustic scan

The scan captures stereo float32 at seed 17, holds one key for 0.75 s and records the release through 1 s. It logs hammer input, stored string energy and the maximum observed system balance error at 256-frame boundaries. The primary spectral peak uses the 0.10–0.70 s held window. This 0.60 s window has approximately 1.67 Hz nominal resolution. Interpolation helps estimate an isolated peak, while beating or weak late signals can change which peak dominates. A deviation in this probe requires investigation before a tuning decision. Levels are RMS relative to full scale. Held change compares 0.10–0.25 s with 0.55–0.70 s. It measures early decay. Long-note T60 requires a longer capture.

With --reference the loudest requested velocity also has a 0.20 s render at 4× device rate. The scan measures energy above device Nyquist in that reference and compares a low-pass decimation to device output. The common-band residual includes differences in the time integration and modal cutoff. It cannot isolate foldback distortion. Sparse velocity probes cannot establish the adjacent-MIDI-velocity limit.

~~~sh
python scripts/review-full-keyboard.py --notes 21 32 33 51 52 60 89 90 108 --rates 48000 --velocities 24 80 120 --reference --output work/full-scan
~~~

The initial nine-note, three-velocity scan found poor sustain and pitch tracking. At MIDI velocity 80, held RMS fell 48.55 dB between the early and late windows on A0, 39.89 dB at MIDI 32 and 44.12 dB at MIDI 33. The spectral peak error was +52.69 cents at MIDI 32 and −18.72 cents at MIDI 33. The C8 loud-strike 4× common-band relative RMS difference was 0.157. [Initial 27 acoustic probes and nine high-rate references](initial-register-probes.json)

## Register-dependent bridge loading

The fixed resistance of the initial scale applied a large load relative to modal mass in parts of the keyboard. The revised pack uses positive resistance values at each key. With modal mass m, first-partial amplitude T60 and n strings, its coefficients are 0.35 n c for the within-key bridge and 0.25 n c for the soundboard port, where c = 2 ln(1000) m / T60. These are authored engineering values. All gesture events, velocity values and output gains stayed fixed.

In the same 27 probes the number of dominant fundamental peaks outside one cent or unresolved fell from 21 to 6. At velocity 80, A0 lost 5.17 dB across the two held windows and MIDI 32 lost 5.16 dB. Their dominant peak errors were −0.02 and +0.08 cents. MIDI 89 and 90 still exceeded two cents at this velocity. On C8 the 192 kHz reference power fraction above 24 kHz fell from 1.33e−4 to 6.76e−6, while the common-band relative RMS error increased from 0.157 to 0.532. Register-dependent loading improved specific sustain and tuning probes but leaves a significant treble convergence problem. [Revised probe rows and outliers](mass-scaled-register-probes.json)

The six-script octave lab and the full pack have different boards and port loads. At 48 kHz we repeated the octave lab’s same C4 strike with C5 silently held and damped through the full keyboard. Both full-size variants produced a maximum difference of one PCM16 step and zero differential PCM16 in the 0.75–1.45 s window. The full pack has yet to carry the octave prototype’s measured sympathetic tail into the stereo output. [Damped versus silent full-keyboard control](c5-receiver.json)

## String-count transitions

With equal velocity 80 and the same 48 kHz stereo pickup and output gains, moving from MIDI 32 to 33 lowered held RMS by 5.03 dB. Moving from 51 to 52 lowered it by 2.94 dB. The earlier geometry applied the same continuously varying core diameter to each individual course, so the total core area jumped at both string-count transitions. An independent design revision apportions a continuously varying total steel core area among the strings of the key. It recomputes mass, tension and stiffness consistently from that geometry. Across the two boundaries the observed changes became +0.18 dB and −0.14 dB respectively. The comparison includes the two neighboring notes on either side of each boundary, at one velocity. Other velocities and perception remain to be evaluated. [Eight paired strikes](string-count-transitions.json)

## Treble reference bandwidth control at ca7c16f

At velocity 120, C8 retains four nominal partials at 44.1 kHz and five at 48 kHz. The device-rate model’s guard now includes each polarization and the full unison-width range. The 4× diagnostic can compile the entire physical pack at the device bandwidth while advancing it at the higher integration rate. It rejects the comparison if any extra coordinates survive. Both rates passed this topology check. The 88-key burst with the revised geometry had 6,174/6,252 coordinates, zero callback allocations, peak stereo sample magnitudes of 0.314/0.309 in the first 256 frames and sampled energy balance error below 1.2e−12 J.

| Device rate | Full-band 4× common-band relative RMS difference | Same-coordinate 4× difference | Full-band reference power above device Nyquist |
| --- | ---: | ---: | ---: |
| 44.1 kHz | 0.9245 | 0.1762 | 3.41e−5 |
| 48 kHz | 0.5323 | 0.1523 | 6.76e−6 |

The additional reference partials materially change the loud-strike output even within the common band. The remaining same-coordinate errors also warrant investigation. A small amount of high-frequency energy alone does not explain the time-domain residual. These figures are engineering diagnostics. [Measured full and matched-band controls](c8-band-control.json)

~~~sh
python scripts/review-full-keyboard.py --notes 108 --rates 44100 48000 --velocities 120 --reference --matched-band --output work/full-band-control
~~~

## Silent receiver in the full-keyboard float output

Using the ca7c16f Web engine, the fixed resonance gesture strikes C4, releases it at 0.35 s and compares a silently held C5 with the damped C5. The unstruck receiver reports zero hammer input in all eight runs. At 44.1 and 48 kHz the connected C5's sampled string energy in the 0.75–1.45 s tail reaches 1.33e−13 J when held, versus 3.84–3.88e−17 J when damped. The stereo float difference over this interval is 3.51e−8 RMS relative to full scale at both rates. Repeating both gestures with the board disconnected before the first strike yields zero receiver energy and bit-identical stereo output in the pair at both rates. This establishes measurable transfer through the full board. Its contribution at this gain is very weak and its perceptual equivalence remains open. [Paired float and mechanical measurements](c5-float-control.json)

After building the Web audio WASM, run:

~~~sh
node scripts/review-keyboard-receiver.mjs
~~~
