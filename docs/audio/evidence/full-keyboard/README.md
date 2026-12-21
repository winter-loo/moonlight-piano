# A0–C8 physical keyboard development pack

PR #58 extends the octave's independent modal strings, two transverse coordinates per string, nonlinear hammers and shared reciprocal board. The initial full pack at 377748e has 88 key groups and 221 strings. MIDI 21–32 have one string each, 33–51 have two and 52–108 have three. Fourteen board modes have left and right pickups and 88 separate attachment weights. A key's physical coordinates persist across strikes, releases and pedal changes.

The current development pack incorporates the [bass and midrange decay adjustment](#passive-bass-and-midrange-decay-in-the-development-pack) and the [register-dependent damper contact](#damper-contact-in-the-playable-development-pack). Earlier sweeps on this page identify their model and sampling conditions.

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

## CPU profile of the full-pedal scene

The 48 kHz, 64-frame WebAssembly run uses the native benchmark’s repeated 88-key events, pedal positions and timing. After 256 warmup callbacks, V8 sampled another 512. On the release scalar build, 8,913 of 11,803 leaf samples occurred inside the inlined per-key frame. A diagnostic build retained function boundaries and produced the same stereo bytes. Its unforced string substep had 6,580 of 11,730 leaf samples (56.1%). Damper coefficient updates had 1,022 (8.7%). The production SIMD128 build also generated identical output over all 49,152 frames.

The earlier coefficient-layout experiment and a new [passive bridge-loss calculation](https://github.com/winter-loo/moonlight-piano/commit/2b729d5) both reproduced the stereo digest. Across six unprofiled runs in baseline/loss/layout/layout/loss/baseline order, render-thread CPU times were 12.22, 11.66, 10.83, 12.55, 10.16 and 13.25 seconds. All ran on a shared machine. The bridge-loss candidate's native 88-key burst used 11,264 additional state bytes and passed the allocation and energy checks. All 1,024 timed callbacks in its revision-pinned native smoke run still missed their deadlines, with case medians of 9.88–15.20 periods and a maximum of 47.44. The two alternatives remain experiments. [Reproduction scripts, sampled profiles, crossover timings and native traces](callback-profile.zip)

## Separating treble hammer contact from radiation

At [0a23f5e](https://github.com/winter-loo/moonlight-piano/commit/0a23f5e), the offline control retains higher string partials for contact with the felt and for exchange within the unison. Only partials in the device passband feed the stereo pickup and shared soundboard. For each of three treble keys at velocity 120 we rendered four arms. Two run at device rate, with truncated or extended contact. Two run at 4× rate, with the same extended contact topology and either full or device-band radiation. The coordinate counts agree in all three extended-contact arms. All arms use the same pack text and seed 17. The table gives common-band RMS differences relative to the full 4× reference. [Per-arm mechanics, stereo hashes and comparisons](contact-band-controls.json)

| Device rate | MIDI note | Device-band contact | Extended contact |
| --- | ---: | ---: | ---: |
| 44.1 kHz | 90 | 0.0298 | 0.0092 |
| 44.1 kHz | 101 | 0.1523 | 0.0787 |
| 44.1 kHz | 108 | 0.9245 | 0.2222 |
| 48 kHz | 90 | 0.0185 | 0.0077 |
| 48 kHz | 101 | 0.1460 | 0.0669 |
| 48 kHz | 108 | 0.5323 | 0.2044 |

For C8 the improvement persists against the 4× solver with device-band radiation (0.9270 to 0.2228 at 44.1 kHz, 0.5330 to 0.2047 at 48 kHz). The remaining error measures convergence across rates and leaves aliasing and perceptual acceptance open. To reproduce the four 48 kHz C8 arms, build the full_keyboard_probe example at the experiment revision and run:

~~~sh
full_keyboard_probe 48000 108 120 work/treble/truncated
full_keyboard_probe 48000 108 120 work/treble/contact 48000 192000
full_keyboard_probe 192000 108 120 work/treble/full
full_keyboard_probe 192000 108 120 work/treble/fixed-pickup 48000 192000
~~~

Use the end-of-step alignment, FIR and FFT routine in scripts/review-full-keyboard.py on the resulting stereo float files.

### Playback model cc2bfda

The normal Web and offline hosts now compile separate radiation and hammer-contact bands from the same scale. The output guard checks all tunable polarizations. Higher partials below the four-substep solver guard can absorb and return hammer work. Their pickups and reciprocal soundboard projections are zero. The model parser validates these partials at the solver rate and the audible subset at the output rate. C8 retains nine additional contact partials at each device rate. An impulse at the soundboard port leaves them at zero energy, while a hammer impulse excites them in the compiled engine test.

The integrated C8 model has common-band RMS errors of 0.2575 at 44.1 kHz and 0.2262 at 48 kHz against its own full 4× render. This high-rate renderer can itself retain mechanical partials above its pickup band. Against the 4× render with identical coordinates and pickup projections, the errors are 0.2228 and 0.2047. The fixed-reference experiment above and this current-version comparison use different full-band controls. The six local probe conditions each have one contact, finite stereo and a sampled system energy residual below 1.8e−13 J. [Integrated measurements](integrated-contact-band.json)

The simultaneous 88-key burst retained all 221 strings and used 7,050/7,068 coordinates at 44.1/48 kHz. Engine state remained 1,221,136 bytes. The callback performed zero allocations and frees. Peak magnitudes in the first 256 frames were 0.3144/0.3096 and sampled energy balance errors were 9.47e−13/9.12e−13 J.

The integrated native smoke run at cc2bfda missed 1,024 of 1,024 deadlines on the shared Windows device. Case medians were 10.15–17.69 periods and the slowest callback took 46.82 periods. Offline renders were running on the machine. The revision-pinned report passed structural validation and failed the absolute budget. [Timing JSON and ordered trace](windows-contact-pedal.zip)

## C6 fundamental and unison width

At 44.1 kHz the 0.10–0.70 s scan window placed the dominant spectral peak of a forte C6 outside the one-cent inspection band. We rendered MIDI 84 at velocities 24 and 120 with width 1 and width 0. Each width settled for 50 ms before the strike. The engine, pickup, pedal and output gain were identical. In the velocity-120, width-1 capture, peaks near the nominal fundamental were displaced by +2.70 and −2.70 cents in the short window. Over 0.10–2.50 s the strongest peaks were +1.12 and −1.11 cents. With width 0 the dominant peak was within 0.01 cents of the target in both windows. This single-key control links the short-window discrepancy to unison width and observation duration. The velocity-24 captures had whole-clip RMS below one PCM16 step and no resolved local peak in the late window. These weak-strike files cannot settle a tuning decision. Neighboring keys and the perceptual gate remain open. [Four event scores, windowed peaks, waveform hashes and reproduction script](c6-unison-window.zip)

## 44.1 kHz baseline across all keys

At ca7c16f, all 88 keys produced successively higher held RMS at velocities 24, 80 and 120. Of 264 fundamental measurements, 59 exceeded the one-cent inspection band or had an unresolved peak, all between MIDI 80 and 99. The C6 control above shows why a short-window peak needs further interpretation. At velocity 24 the largest adjacent-key held-level changes were −13.53 dB from MIDI 97 to 98 and +13.34 dB from 104 to 105. Both coincide with a change in the number of retained partials. Over these four keys the initial waveform peaks varied by only 1.3 dB, while the held signals lay between −116 and −135 dBFS. These are float captures. The weak-strike discrepancy warrants checking the hammer contact and energy left in the string after the attack. This baseline predates the extended contact band in cc2bfda. The archive covers the 264 device-rate renders and 88 high-rate references at this rate. [Measurements and verified capture hashes](baseline-44100-scan.zip)

## Treble hammer excitation at soft strikes

The earlier ca7c16f baseline scan is also complete at 48 kHz. All keys increased held RMS across the two tested velocity steps. As at 44.1 kHz, 59 pitch measurements were outside the one-cent inspection band or unresolved. The largest low-velocity adjacent steps were −13.57 dB from 97 to 98 and +13.49 dB from 104 to 105. The largest full-band 4× relative RMS discrepancy was 1.1763 at MIDI 106. [All 264 device and 88 reference captures at 48 kHz](baseline-48000-scan.zip)

The 44.1 kHz sweep of the extended-contact model before the stiffness change covers 264 device renders and 176 high-rate controls. Every key increased held RMS at each of the two velocity steps. Sixty short-window pitch measurements were outside the one-cent inspection band or unresolved. The maximum common-band RMS discrepancy against the full 4× reference was 0.4691 at MIDI 106, followed by 0.3606 at 107. The largest sampled system energy residual was 3.98e−13 J. The acoustic and high-rate metrics were recomputed from the hashed raw captures. [Pre-change extended-contact sweep](contact-44100-scan.zip)

At 48 kHz the pre-change extended-contact sweep also covered all 88 keys and three velocities. The largest soft adjacent step was −14.06 dB (MIDI 97 to 98). The 4× relative RMS discrepancies peaked at MIDI 106 for both full-band (0.4070) and matched-band (0.4086) references. All 88 keys increased held RMS with velocity. Sixty short-window pitch estimates exceeded one cent or were unresolved. [264 device and 176 high-rate captures](contact-48000-scan.zip)

The playable pack with the C6 stiffness adjustment completed the same full sweep at 44.1 kHz. The largest soft step fell from 14.00 to 6.51 dB in magnitude and now occurs from MIDI 83 to 84. The maximum relative RMS discrepancies against the full- and matched-band 4× references fell from 0.4691 and 0.4447 to 0.1959 and 0.1599, respectively, with the current maxima at C8. All 88 keys increased held RMS with velocity. Of 264 short-window pitch estimates, 59 still exceeded one cent or were unresolved. Maximum sampled system energy residual was 3.98e−13 J. [264 device and 176 high-rate captures on the playable pack](treble-44100-scan.zip)

The playable pack also completed the full 48 kHz sweep. The largest soft step fell from 14.06 to 6.52 dB (MIDI 83 to 84). All 176 within-key velocity steps increased held RMS. The maximum full- and matched-band discrepancies against 4× moved from 0.4070/0.4086 to 0.1725/0.1507, both at C8. As at 44.1 kHz, 59 of the 264 short-window pitch estimates were outside one cent or unresolved. Maximum sampled system energy residual was 4.03e−13 J. [Verified 48 kHz measurements and capture hashes](treble-48000-scan.zip)

With the extended contact band, the two largest weak-strike discrepancies are already visible in the hammer force. At 44.1 kHz and MIDI velocity 24, we sampled the contact force, struck-key energy and stereo output at the end of every device frame for the first 20 ms. We projected the force onto the nominal fundamental and normalized its magnitude by the total impulse. The 176.4 kHz reference repeats the strike with identical mechanical and radiation bandwidths. The levels below use the same pickup and gain for all four notes.

| MIDI note | Held stereo RMS (dBFS, 0.10–0.70 s) | Fundamental / total impulse (dB), 44.1 / 176.4 kHz | String energy after last positive force sample (J), 44.1 kHz |
| --- | ---: | ---: | ---: |
| 97 | −116.83 | −63.17 / −63.29 | 1.17e−10 |
| 98 | −130.83 | −78.36 / −78.97 | 8.39e−12 |
| 104 | −133.65 | −84.24 / −83.24 | 2.21e−12 |
| 105 | −120.75 | −71.36 / −71.16 | 2.34e−11 |

Multiplying only the felt stiffness of these four notes by four changed the adjacent held-level steps from −14.00 and +12.90 dB to −2.48 and −1.27 dB. Across the two stiffnesses and velocities 24 and 120, all 32 one-second device or 200 ms matched-reference renders had one contact. The largest sampled system energy residual was 1.78e−13 J. The first 882 stereo frames of all 14 available prior device captures matched the new frame-by-frame trace byte for byte.

A second control tested a continuous stiffness curve on every semitone from MIDI 83 through 108. For a hammer compressing a cubic spring at fixed incoming speed, contact time scales as the fourth root of mass divided by stiffness. Choosing stiffness proportional to hammer mass times the fourth power of fundamental frequency therefore gives constant duration in fundamental periods in this idealized collision. The experimental pack anchors the curve at C6 and blends into it over six semitones. The actual engine still solves the moving string, felt damping and reciprocal bridge.

Across those 25 adjacent steps, the largest absolute step in the **unnormalized fundamental force impulse** fell from 15.29 to 6.11 dB at velocity 24, from 9.63 to 2.09 dB at 80, and from 6.37 to 1.17 dB at 120. At velocity 24 the remaining 6.11 dB step is B5–C6, where the two packs are identical. The sweep measures the force spectrum at 44.1 kHz. Adoption requires checking the resulting sound level, spectrum and high-rate error, including at C8, across the playing range.

The [scripts and numerical reports](treble-felt-controls.zip) reproduce the comparisons with NumPy and SciPy. Build the release `full_keyboard_probe` example, extract the archive and run `compare.py PROBE PACK report.json`, `force.py PROBE PACK force.json` and `continuous.py PROBE PACK continuous` with Python. Use the generated `continuous/continuous.mlpiano` with `scripts/review-full-keyboard.py --model` to measure the candidate at both device rates. For an individual trace, run `full_keyboard_probe --strike-trace --model PACK 176400 98 24 OUTPUT 44100`. The CSV records the last solver-substep force available at each output frame. The reference repeats the sampling at four times the device rate.

At velocities 24 and 120 the continuous candidate was rendered at both device rates on the two problematic pairs and C8. The held stereo steps from MIDI 97 to 98 at velocity 24 became +1.22 dB at both rates. From 104 to 105 they became +0.96 dB at 44.1 kHz and +0.95 dB at 48 kHz. Both pairs therefore also changed in the audio after separation. The C8 forte common-band waveform error against the candidate's own full-band 4× reference was 0.1959/0.1725 at 44.1/48 kHz, compared with 0.2575/0.2262 for the previous pack. This error includes the effect of changing mechanical bandwidth and time integration. It cannot establish perceptual equivalence or certify alias suppression.

Run `scripts/review-full-keyboard.py --model continuous/continuous.mlpiano --notes 108 97 98 104 105 --velocities 24 120 --rates 44100 48000 --reference --matched-band` with Python. [All 20 device measurements, 20 high-rate controls and verified stereo/mechanics hashes](continuous-treble-acoustic.zip)

## Development pack treble transition

The pack used by the full-keyboard offline renderer and the WebAssembly engine now applies the C6-anchored stiffness curve. The generator changes 24 felt stiffnesses from MIDI 85 to 108. The hammer masses, damping, pickup and gain retain their previous values. With the generator's full-precision inputs the normalized pack text SHA-256 is `e9ebc4d4ef9347f795f17e0892973f91c90538a65cec5f32c3d1368d9a2df458`. Eleven serialized stiffness coefficients differ from the explicit experimental pack by at most 7.64e−12 relative, because that experiment started with the rounded values in a saved pack.

Repeating all 40 device and reference captures through the compiled pack reproduced 32 stereo buffers byte for byte. The maximum absolute sample difference from the experimental pack was 1.87e−9, with a maximum relative RMS difference of 4.63e−10. The two weak-strike steps in the compiled pack remain +1.22 and +0.96 dB at 44.1 kHz and +1.22 and +0.95 dB at 48 kHz. A0–C8 pedal gestures in the scalar WebAssembly host and native PCM16 render matched within half a PCM16 step at 64- and 512-frame blocks on both device rates. [Compiled-pack captures, hashes and per-buffer differences](playback-treble-acoustic.zip)

The complete before/after comparison spans all 26 keys from B5 through C8. It uses the extended-contact pre-change pack and the explicit C6 candidate. All 312 stereo captures and mechanics records were hash-verified. The twelve unaffected B5 and C6 captures matched across builds. Both packs produced monotonically increasing held RMS at velocities 24, 80 and 120 on every tested key. The table gives the largest absolute adjacent-key held-level step at each velocity over this register.

| Device rate | MIDI velocity | Previous (dB) | C6 candidate (dB) |
| --- | ---: | ---: | ---: |
| 44.1 kHz | 24 / 80 / 120 | 14.00 / 9.46 / 5.46 | 6.51 / 1.26 / 0.46 |
| 48 kHz | 24 / 80 / 120 | 14.06 / 9.33 / 5.44 | 6.52 / 1.32 / 0.48 |

MIDI 106 and 107 had the largest pre-change 44.1 kHz full-band discrepancies. On the compiled C6 pack at velocity 120, their common-band relative RMS errors against full 4× were 0.1412 and 0.1662 at 44.1 kHz, and 0.1227 and 0.1456 at 48 kHz. [Register measurements, high-rate controls and verified hashes](treble-register-comparison.zip)

The choice also reflects the behavior of an earlier transition starting at C5. At velocity 24 it improved the B5–C6 crossing but moved a −8.86 dB step in the 10–20 ms stereo RMS to MIDI 94→95. In a separate control with a 32-fold C8 stiffness multiplier, the 94→95 step was −11.70 dB. Scaling the felt damping as stiffness to the three-quarter power instead produced a +8.52 dB step at 95→96. For a cubic elastic force and damping proportional to squared compression times velocity, this scaling holds the dimensionless loss constant at fixed hammer mass and incoming speed. None of the C5 variants improved the worst weak-strike transition relative to the C6 study. The C6 choice still has a −6.51 dB held-level step into C6. It remains an uncalibrated development instrument.

To reproduce the earlier controls, use the [pack before the new curve](https://github.com/winter-loo/moonlight-piano/blob/ebb51b6/fixtures/physical-keyboard/full-keyboard.mlpiano) as `BASE`. With Python, run `continuous.py PROBE BASE continuous` from the [felt study](treble-felt-controls.zip), then `compare_transition.py PROBE BASE continuous/continuous.mlpiano transition` and `loss_transition.py PROBE BASE loss-transition`. [Scripts and 555 short-strike measurements](treble-transition-controls.zip)

### Replay of a measured pedal lift

At d7c2553 the full engine replayed the last A4 from the Vienna Chopin Op. 38 take at its logged MIDI velocity 25 and key hold of 1.414 s. It received 100 ms of pedal preroll, the logged CC64 values during the hold, and the 65 subsequent CC64 messages inside the 3.4 s render. The control held the pedal at its key-off value of 107. Both used a release velocity of 0.5 because this event stream supplies no release speed. The single isolated strike omits the preceding performance. [Recording, clock mapping and event provenance](https://github.com/winter-loo/moonlight-piano/blob/e6bf7f7/docs/audio/objective-acoustic-reports.md#pedal-lift-after-all-keys-are-up)

At 44.1 kHz, both arms had the same peak and the same 100 ms RMS observations before the lift. In the 2.2–2.3 s window the recorded lift reduced RMS by about 1.5 dB relative to the held control. The difference reached 22.46 dB at 2.8–2.9 s and about 85 dB at 3.3–3.4 s. The model's absolute levels already differed strongly from the full piano and room recording before the pedal moved. This run demonstrates a response to the continuous control and leaves calibration of the decay open.

The [scores, renderer reports, 100 ms levels and reproduction script](vienna-pedal-replay.zip) include the source attribution and file hashes. With the Vienna JSON from #61 and the registered source files, run `python replay.py REPORT p01.match p01.wav RENDERER PACK OUTPUT`. The script checks both input hashes and evaluates the original recording at all three clock shifts.

The two native PCM16 WAVs were **byte-identical** at the original gain despite the relative decay difference. The offline renderer can also export full-precision audio with `moonlight-render --float-reference` plus the normal render arguments. It writes `<prefix>-float.wav` using the engine's interleaved IEEE float32 samples and records the choice in the report. In that export the two arms first differed at frame 88,338. They differed over 61,602 stereo frames, with a peak difference of −106.39 dBFS and whole-render RMS difference of −116.85 dBFS. Quantizing either float file reproduced its entire PCM16 counterpart. The absolute level limits what this gesture can demonstrate about audible pedal behavior. [Independent WAV decode, sample verification and checksums](vienna-float-reference.zip)

### Isolated-note decay and A4 controls

The compiled 88-key pack also rendered held keys with no pedal at MIDI velocities 24 and 96. The twelve licensed calibration recordings cover two published layers on each of A0/C4/C7 from Alexander Holm’s Salamander Yamaha C5 and A0/A4/A7 from Simon Dalzell’s Knight upright. The library layers have no measured MIDI velocities. Release timing and pedal trajectories are unknown. In each stereo WAV we located the first 5 ms block within 40 dB of its peak block RMS. The figures below compare the 1.80–2.00 s window after that onset to the 0.10–0.30 s window, pooling mean-square energy over both channels at the source rate.

| Key | Full model, velocity 24 / 96 (dB) | Yamaha C5, layers 1 / 16 (dB) | Knight upright, layers 1 / 2 (dB) |
| --- | --- | --- | --- |
| A0 | −18.6 / −18.8 | −6.3 / −7.9 | −6.7 / −7.9 |
| C4 | −34.8 / −35.1 | −13.5 / −25.4 | — |
| A4 | −44.2 / −44.0 | — | −22.3 / −20.1 |
| C7 | −32.0 / −32.0 | −10.6 / −34.3 | — |
| A7 | −37.7 / −38.0 | — | −22.3 / window exceeds recording |

The late-window deficit is also present in isolated bass and midrange strikes. At A4, velocity 24, disconnecting the soundboard changed the late-window drop from 44.2 to 38.7 dB. Doubling only A4’s intrinsic partial decay times with the board connected reduced the drop to 33.8 dB. At the original decay times the same envelope dropped 34.3 dB with zero unison width and 27.1 dB with twice the default width. The late RMS is sensitive to both damping and the interference between detuned strings. Calibrating damping from a single tail window would confound the two. These diagnostic packs did not change the playable model.

[Checksummed source and render measurements, window definitions and control scripts](isolated-decay-controls.zip). From the repository root, prepare the registered Salamander and Knight sources at registry revision 81a5488. Run `python compare.py RENDERER PACK work/acoustic-data/raw OUTPUT`, followed by `python a4_controls.py RENDERER PACK OUTPUT`. All 32 source and output hashes and all available window values were checked against the WAVs. These are development measurements of specific recordings with their native gains and pickup conditions.

At A0 the intrinsic decay and the two bridge resistances can also be varied independently. At velocity 24 the late-window drop changed from 18.58 to 12.92 dB when intrinsic decay times doubled, and to 15.35 dB when only the A0 unison and soundboard port resistances were halved. Together these changes gave 9.72 dB. A threefold intrinsic decay time and one-third port resistances gave 6.70 and 6.85 dB at velocities 24 and 96, inside the observed late-window range of the two calibration pianos. At 0.90–1.10 s the corresponding drops were only 2.99 and 3.05 dB. Agreement at one time and one key does not determine a bass-scale voicing. The same archive contains all ten float output hashes and the control script. Run `python a0_controls.py RENDERER PACK OUTPUT` after the isolated-note comparison.

### Matched Disklavier pedal inputs on the full pack

Twelve float renders replayed the C2, C4 and C7 isolated strikes and release velocities from the [QMUL recordings](https://github.com/winter-loo/moonlight-piano/blob/8883d57/docs/audio/objective-acoustic-reports.md#matched-pedal-depths-on-a-yamaha-disklavier). The model received the original CC64 values and event intervals. Within each strike the 1.65–1.90 s stereo RMS was measured relative to 0.10–0.35 s after its observed attack. Subtracting the full-pedal result yielded the following single-strike contrasts in dB.

| Note | Recorded half minus full | Model half minus full | Recorded three-quarter minus full | Model three-quarter minus full |
| --- | ---: | ---: | ---: | ---: |
| C2 | −3.76 | −38.44 | +0.05 | −9.71 |
| C4 | −14.14 | −38.69 | −0.62 | −9.69 |
| C7 | +6.97 | approximately 0 | +1.01 | approximately 0 |

The prototype removes substantially more energy after partial lift in the two damped registers. C7 is above the pack's damper range; the modeled difference is below 0.000001 dB. Room pickup, other strings and between-strike differences contribute to each recording. The C7 observation cannot identify a direct C7 damper force.

A separate [repeated-C4 recording](https://github.com/winter-loo/moonlight-piano/blob/3eff10f/docs/audio/objective-acoustic-reports.md#repeated-c4-with-a-matched-dry-release) has equal first-strike and release commands for all four CC64 settings. Twelve further renders tested the first release, ending before the next strike. They varied only the C4 damper strength in the pack. The first-gap level at 0.54–0.72 s is relative to the earlier held level at 0.10–0.25 s. All levels are dB.

| C4 damper strength | Dry | Half | Three-quarter | Full |
| --- | ---: | ---: | ---: | ---: |
| Recorded | −28.04 | −15.23 | −2.13 | −2.27 |
| Current 1.00 | −43.62 | −19.65 | −12.26 | −9.68 |
| Control 0.50 | −28.19 | −14.84 | −10.98 | −9.68 |
| Control 0.25 | −19.50 | −12.31 | −10.34 | −9.68 |

Half strength brought the dry and half-pedal measurements to within 0.39 dB of these two observations. It leaves discrepancies of 8.85 and 7.41 dB in the three-quarter and full-pedal recordings. Changing damper strength cannot correct the full-pedal decay when the damper is entirely lifted. These control packs remain experimental. This is calibration against one real piano and capture, with no Pianoteq or listener result.

Sixteen further renders retained half C4 damper strength and changed passive parameters. Each row gives the first-gap minus held level in dB. Each control can be regenerated with `python passive_packs.py REPEATED_REPORT RENDERER PACK OUTPUT`.

| Control | Dry | Half | Three-quarter | Full |
| --- | ---: | ---: | ---: | ---: |
| Double the intrinsic C4 string decay time | −26.01 | −12.50 | −8.58 | −7.26 |
| Halve the two C4 bridge resistance entries | −26.74 | −13.25 | −9.35 | −8.03 |
| Change both decay and bridge resistance | −24.57 | −10.91 | −6.94 | −5.61 |
| Set the pack's unison width to zero | −26.91 | −13.33 | −9.38 | −8.04 |

The combined change narrowed the full-pedal discrepancy from 7.41 to 3.34 dB, while the half-pedal discrepancy grew from 0.39 to 4.32 dB. These four controls therefore do not establish a single calibration across the four pedal positions. All 16 regenerated float WAVs matched the original hashes, and the 96 shifted held and released window levels were recalculated from the samples.

[Reproduction scripts, float hashes, shifted windows and paired results](disklavier-pedal-controls.zip). With the source reports from commits 8883d57 and 3eff10f respectively, run `python replay.py MEASUREMENT_SCRIPT ISOLATED_REPORT RENDERER PACK OUTPUT` using `tools/acoustics/disklavier.py` from 8883d57, then `python repeated_controls.py REPEATED_REPORT RENDERER PACK OUTPUT`. Reproduce the native float renderer from 9da064a at 44.1 kHz. The reports bind the source and engine results by hash.

### C4 restrikes with progressively shorter gaps

Four renders replayed all 14 matched key-down and release events on the playable pack. The score retains the recorded MIDI velocity, release velocity and pedal condition. After aligning the first acoustic attack separately for each recording and render, each subsequent strike uses its MIDI offset. The table shows the mean-square level from 5 to 30 ms after the predicted second strike relative to the level from 30 to 5 ms before it. That strike arrives 804 ms after the first.

| CC64 | Recorded rise, dB | Model rise, dB |
| ---: | ---: | ---: |
| 0 | 26.15 | 73.55 |
| 64 | 21.72 | 35.96 |
| 96 | 10.47 | 20.95 |
| 127 | 10.47 | 15.90 |

The model's dry second-strike contrast exceeds the recorded one by 47.41 dB using unrounded levels. The dry recording gave 22.63–32.17 dB across ±5 ms window shifts, versus 73.15–73.84 dB for the model. This observation includes the preceding sound floor, release decay, capture space and mechanical timing. At the shortest analyzed inter-onset interval (92 ticks, 95.8 ms), the dry contrasts were 2.43 dB recorded and 7.94 dB modeled. One take per pedal condition and first-attack alignment limit inference about individual hammer reset times.

All 312 shifted contrasts across the 13 restrikes and four pedal settings were verified independently against the recorded PCM24 and rendered float32. [Replay, capture hashes and per-strike results](disklavier-restrikes.zip). Run `python restrikes.py REPEATED_REPORT RAW_SOURCE_DIRECTORY RENDERER PACK OUTPUT` with the #65 registered recordings and the same renderer and pack as above.

### C4 bridge acceleration and stereo decay

The [three measured concert-grand takes](https://github.com/winter-loo/moonlight-piano/blob/b6de1b7/docs/audio/objective-acoustic-reports.md#simultaneous-c4-key-impact-bridge-motion-and-radiated-sound) provide an independent physical observable at the bridge. The probe projects the board's modal velocity onto the struck key's coupling port and takes a first difference at the device rate. Its other two channels are the current digital stereo output. Each modeled C4 stays held for two seconds. Each channel uses its own 0.10–0.25 s level as a reference for the 1.80–2.00 s window.

| Configuration | Bridge acceleration change (dB) | Left change (dB) | Right change (dB) |
| --- | ---: | ---: | ---: |
| Three real C4 takes | −21.92 to −21.06 | −24.43 to −24.29 | −26.83 to −26.77 |
| Current pack | −49.65 | −35.42 | −35.41 |
| Double all soundboard modal decay times | −39.22 | −35.43 | −35.42 |
| Double only C4 intrinsic string decay time | −36.82 | −26.11 | −26.11 |
| Double both | −29.02 | −26.12 | −26.11 |

The modeled rows show MIDI velocity 80 at 44.1 kHz. All four configurations were also run at velocities 24 and 120 and at 48 kHz. Changing the board alone moved the bridge response by 10.43 dB while changing each stereo result by less than 0.01 dB at velocity 80. Lengthening C4 string decay affected both. The three real keyboard impacts have known key-bottom force, with no matching hammer speed, release timing or digital pressure calibration. These are comparisons of windowed decay, and the control settings remain experiments.

[All 24 capture hashes, measured windows and reproduction scripts](bridge-decay-controls.zip). Build `cargo build --release -p moonlight-dsp --example bridge_decay`. Use the native release example as `PROBE` in `python bridge_decay.py RECORDED_REPORT PROBE PACK OUTPUT` and `python bridge_controls.py RECORDED_REPORT PROBE PACK OUTPUT`. The probe writes little-endian float64 triples in board-velocity (m/s), digital-left, digital-right order. All 144 channel RMS levels were recomputed from the source buffers.

Before the release event, the three C4 velocity traces at each device rate reproduced 207,225 stereo frames from the earlier pinned sweep byte for byte after casting the captured digital output back to float32.

### Continuous measured foot motion on a released key

In the real Yamaha baby-grand passage the first marked full-pedal release occurs at 22.28 s and the next depression at 22.40 s. The [source report](https://github.com/winter-loo/moonlight-piano/blob/07351e7/docs/audio/objective-acoustic-reports.md#continuous-physical-pedal-gesture-synchronized-with-piano-audio) supplies synchronized continuous sensor readings between those labels. For this engineering replay, the median sensor values for the publisher's up and full labels map linearly to 0 and 1, with clipping at the endpoints. The host receives the measured 20 ms window means at their midpoints.

A C2 or C4 strike at MIDI velocity 96 is released at velocity 85 before the foot lifts. Each key has three renders: the measured gesture, a foot that stays up after the lift, and a foot held down at its pre-lift value. During the 0.99–1.09 s window of the controlled score, repedalling preserves 8.28 dB more level at C2 and 13.74 dB at C4 than staying up. At 1.25–1.45 s those differences reach 21.57 and 30.25 dB. Absolute measured-gesture levels in the latter window are −91.88 and −97.19 dBFS. The two arms match sample for sample before frame 40,131. All 24 window levels were independently recomputed from the six float exports. This replay measures the model's response to a real foot gesture over a controlled note. The original performance contains a changing passage, and the endpoint mapping does not establish damper travel.

[Source hashes, levels, score construction and replay](continuous-foot-gesture.zip). Run `python gesture_replay.py SOURCE_REPORT RENDERER PACK OUTPUT` with the continuous-pedal source report and float renderer above.

### Passive bass and midrange decay in the development pack

The generator lengthens the strings' intrinsic decay times by factors of 3 at A0 and 2 at C4, smoothly returning to 1 at C7. The two passive port resistance multipliers increase from one third at A0 to 1 at C4. Interpolation uses a cubic smoothstep in log ratio, with zero endpoint slopes. These controls came from the isolated A0 and instrumented C4 measurements above. The independent Princeton Steinway D views were evaluated after fixing the control curve. No physical strike velocity is known for the library layers.

| Held-note comparison | Earlier pack, velocities 24 / 96 (dB) | Current pack, velocities 24 / 96 (dB) | Recorded observations (dB) |
| --- | ---: | ---: | --- |
| A0 | −18.58 / −18.82 | −6.70 / −6.85 | Princeton near −8.74, house −8.28. Yamaha C5 and Knight layers −6.3 to −7.9. |
| C4 | −34.81 / −35.06 | −25.66 / −25.85 | Princeton near −14.58, house −13.34. Yamaha C5 layers −13.5 and −25.4. |
| A4 | −44.24 / −44.03 | −34.99 / −34.24 | Knight layers −22.3 and −20.1. |

These are stereo levels at 1.80–2.00 s relative to 0.10–0.30 s. The matched Disklavier report uses its original windows and MIDI events. With dry C2 held for two seconds, the late level moved from −20.42 to −8.81 dB against −12.03 dB recorded. C4 moved from −35.45 to −26.98 dB against −18.41 dB recorded. Absolute levels across the four C2 and C4 pedal conditions moved closer to these observations, but the half-minus-full contrast worsened by 0.84 dB at C2 and 0.43 dB at C4. Pedal depth remains a separate calibration problem.

The explicit candidate's two 88-key soft sweeps had maximum adjacent steps of 6.57/6.57 dB at 44.1/48 kHz, compared with 6.51/6.52 dB before this adjustment. The compiled pack's normalized SHA-256 is `b8d940e6eaa30741dd668fb8115d3805a7d47e5769167bdfd50b4fcdb5715f0f`. Regeneration from the full-precision scale instead of editing its serialized text changes 54 numeric entries by at most 6.12e−12 relative. All 14 held renders and 12 Disklavier renders were repeated with the compiled pack. The largest differences between the two packs were below 2e−13 dB for held level changes and 8e−11 dB for Disklavier window levels.

The compiled pack's 88-key burst retained all 221 strings, with no callback allocations or frees, and sampled energy errors below 1e−12 J. The actual WebAssembly full-keyboard entry point produced identical scalar and SIMD128 samples at both sample rates and 64- and 512-frame blocks, matching the native PCM16 reference within half a quantization step.

[Preselected comparisons, independent pickup results, candidate and compiled reports, hashes, and WASM comparison](bass-midrange-decay.zip). Reconstruct the explicit control with `python decay_surface.py BASE_PACK CONTROL_PACK` using d3be09d. The isolated decay and Disklavier archives above contain `compare.py` and `replay.py`. Use the former on the calibration sources and alongside `princeton.py RAW_DIRECTORY OUTPUT_JSON` for the independent views. Use the latter on the registered #64 MIDI and audio report. Run `soft_register.py PROBE CONTROL_PACK OUTPUT` from the repository root to reconstruct the two soft sweeps.

### Matched first release across registers and velocities

The 16 registered Yamaha Disklavier sequences in [#68](https://github.com/winter-loo/moonlight-piano/pull/68) have the same first 14 note-on and release events within each note/velocity group. This comparison uses only the first release, before the next strike. It measures stereo level 0.54–0.72 s after attack relative to 0.10–0.25 s. Each cell lists CC64 values 0 / 64 / 96 / 127 in that order, in dB.

| Note and velocity | Recorded | Development pack | Half damper strength, linear pedal command |
| --- | --- | --- | --- |
| C2, 96 | −16.48 / −7.66 / −6.19 / −6.41 | −41.68 / −14.82 / −5.97 / −2.76 | −24.82 / −9.09 / −4.39 / −2.76 |
| C4, 49 | −27.76 / −17.25 / −2.05 / −1.93 | −41.40 / −17.12 / −9.64 / −7.03 | −25.74 / −12.25 / −8.35 / −7.03 |
| C4, 96 | −28.04 / −15.23 / −2.13 / −2.27 | −41.53 / −17.37 / −9.88 / −7.26 | −26.01 / −12.50 / −8.58 / −7.26 |
| C7, 96 | −24.07 / −14.33 / −14.14 / −20.05 | −1.00 / −1.00 / −1.00 / −1.00 | — |

Lower strength improved the dry release on all three damped comparisons. At CC64=64 it improved C2 and worsened both C4 comparisons. Two further controls kept the reduced strength and applied 1−(1−u)² and 1−(1−u)³ to the incoming normalized pedal command. At C4 velocity 96 the squared and cubed inputs produced −8.60 and −7.59 dB at CC64=64, further from the recorded −15.23 dB. At full pedal both controls still produced −7.26 dB. A command curve alone cannot close that endpoint difference. The C7 design has no local damper. The recorded C7 levels span almost 10 dB across four separate takes. There is one take per condition and no isolated measurement of remote strings' contribution.

[Reproduction script, source hashes, score and WAV hashes, and all 52 renders' measured levels](register-pedal-transfer.zip). Run `python transfer.py SOURCE_REPORT_DIRECTORY RENDERER FULL_KEYBOARD_PACK OUTPUT` with the four #68 source reports. All 312 shifted window levels were independently recomputed from float WAV samples. The nonlinear transfer functions are experimental controls.

### Dry restrikes and their onset clocks

A passive damper control sets the C2 resting strength to 0.30 and C4 to 0.55. All four commands were replayed across all 14 strikes of each C2/96, C4/49 and C4/96 take. These strengths were selected from the first release. The later strikes use the same performances and serve as a within-take check.

| Note/velocity | Recorded first dry drop (dB) | Pack → control first dry drop (dB) | Median absolute error over the next 13 dry restrike rises, pack → control (dB) |
| --- | ---: | ---: | ---: |
| C2/96 | −16.48 | −41.68 → −16.83 | 5.00 → 4.25 |
| C4/49 | −27.76 | −41.40 → −27.40 | 14.48 → 9.08 |
| C4/96 | −28.04 | −41.53 → −27.67 | 7.85 → 4.46 |

The original clock anchors to the first steepest 5 ms RMS rise. For modeled C2 this is 14.85 ms after the MIDI note-on. The nominal 30–5 ms pre-strike window can therefore already contain attack audio. For comparison, a second clock selects the first three consecutive 1 ms blocks exceeding both ten times the preroll RMS and 1% of local peak block RMS. It moves the dry C2 first attack 16.1 ms earlier in the recording and 15.1 ms earlier in the model. Under this clock the dry second strike rises 30.7 dB recorded, 57.5 dB in the current pack and 27.2 dB in the control. The median dry C2 errors on this clock are 18.7 and 2.1 dB. The source-clock result above remains part of the evidence. Neither clock directly senses the physical instant of impact.

At C4/96 the alternate-clock median errors for half pedal rise from 1.5 to 4.7 dB even while dry errors fall from 10.8 to 2.4 dB. At full pedal the control reproduces the baseline score response. The register-dependent strengths improve dry releases while still leaving an error in partial contact.

[All 24 renders, both clock estimates, per-strike contrasts, hashes and scripts](register-restrikes.zip). Run `python later_strikes.py REPORT_DIRECTORY RAW_DIRECTORY RENDERER BASE_PACK OUTPUT`, then `python alternate_clock.py RAW_DIRECTORY OUTPUT REPORT_DIRECTORY`. The second script recomputes all 1,872 original-clock source and model contrasts across the 24 renders from the pinned audio. The 12 recording takes appear in both model arms.

### Whole-keyboard regression after the decay change

For the pack at 347bb2a, each device rate has 264 measured strikes and 176 high-rate references, with the mechanics and audio hashes verified and the spectra and comparison metrics recomputed from the retained buffers. All 176 adjacent velocity increments per rate are positive. The largest adjacent-key held-level step at velocity 24 still occurs from MIDI 83 to 84.

| Device rate | Largest soft step | Maximum relative RMS error, full / matched-band 4× (C8) | Maximum sampled energy residual | Short-window pitch estimates beyond one cent or unresolved |
| --- | ---: | --- | ---: | ---: |
| [44.1 kHz report and hashes](compiled-decay-44100.zip) | −6.566 dB | 0.19595 / 0.15992 | 5.24e−13 J | 60 of 264 |
| [48 kHz report and hashes](compiled-decay-48000.zip) | −6.574 dB | 0.17246 / 0.15066 | 7.59e−13 J | 60 of 264 |

At both rates MIDI 80, velocity 24, went from approximately −0.79 cents to −1.23 cents over 0.10–0.70 s, bringing the count up from 59. An independent continuous-frequency Fourier estimate gives −1.28 cents for the same capture and −0.002 cents over 0.10–0.40 s. In a width-zero control the estimate is within 0.001 cents of target on MIDI 79–81 at both rates. Unison interference and analysis-window choice affect the observed peak. The original one-cent results above are retained. [Twelve captures, both estimators, window details and reproduction script](gsharp5-width-control.zip).

### Damper contact in the playable development pack

The full-size pack specifies a normalized clearance lift of 0.75. Its viscous contact loss decreases linearly with the remaining overlap and reaches zero at clearance. Continuous lift, including key and pedal travel during transitions, is still advanced each frame. Resting strength is 0.30 through C2 and 0.55 at C4. It interpolates smoothly in log ratio to 1.0 at MIDI 86 before the existing transition to undamped strings. The C2 and C4 anchors use the matched Disklavier releases. Values between anchors and the normalized clearance are engineering approximations. The recording does not supply damper displacement in millimetres.

| First-release drop, dB | Recorded, CC64 0 / 64 / 96 / 127 | Current development pack, same events |
| --- | --- | --- |
| C2/96 | −16.48 / −7.66 / −6.19 / −6.41 | −16.87 / −7.86 / −2.76 / −2.76 |
| C4/49 | −27.76 / −17.25 / −2.05 / −1.93 | −27.48 / −14.53 / −7.03 / −7.03 |
| C4/96 | −28.04 / −15.23 / −2.13 / −2.27 | −27.74 / −14.79 / −7.26 / −7.26 |

All three first dry drops are within 0.40 dB of these calibration observations. At CC64=64 the C4/49 difference grows from 0.13 to 2.72 dB. The model still retains too much energy at full pedal on C2 and too little on C4. The undamped C7 first release remains near −1 dB. Using the alternate onset clock above, median errors on the next 13 dry strikes fall from 18.7 to 2.1 dB at C2/96, from 15.6 to 9.5 dB at C4/49 and from 10.8 to 2.3 dB at C4/96. On half pedal C4/96 worsens from 1.5 to 3.7 dB. Each group is one real take per pedal condition.

In the separate continuous foot-gesture replay the 1.25–1.45 s repedal levels are −60.13 dBFS at C2 and −76.36 dBFS at C4, respectively 23.78 and 38.54 dB above leaving the pedal up. Sixteen legacy-pack renders with the optional clearance field omitted reproduce the earlier float WAV bytes exactly. All 68 release-workspace tests passed. The 88-key burst retained 221 strings, zero callback allocations/frees and maximum sampled energy residuals below 1e−12 J. Scalar WebAssembly and SIMD128 outputs were identical at 44.1 and 48 kHz, 64 and 512 frames, and agreed with native PCM16 to within half a quantization step.

[Original commands, measured levels, independent onset checks, legacy hashes and WebAssembly comparisons](damper-clearance.zip). For the normalized pack SHA-256 `e8fc238509627f4ffc42dab2c7ed7794c548170df0fe3c4aef8fee6467577fb8`, run `python physical.py SOURCE_REPORTS SOURCE_AUDIO RENDERER PACK OUTPUT` followed by `python check_physical_restrikes.py SOURCE_AUDIO OUTPUT SOURCE_REPORTS --arms physical`. The 24 exploratory clearance simulations used equivalent constant commands on the earlier quadratic loss law. The 16 first strikes and 12 accelerating sequences for this pack used the original recorded commands, with the new law acting inside the physical engine.

At 6c43552 the full 88-key scan retained the same 60 short-window pitch flags at each rate. All 352 increments across adjacent tested velocities were positive. Relative to the previous decay pack the largest absolute held-level change was 0.284 dB. The largest weak-strike adjacent-key step grew from 6.566 to 6.620 dB at 44.1 kHz and from 6.574 to 6.629 dB at 48 kHz. Both steps remain MIDI 83→84. The maximum full/matched 4× relative RMS discrepancies were 0.19595/0.15992 and 0.17246/0.15066 respectively. All maxima occurred at C8. The maximum sampled energy residual across both rates was 8.04e−13 J or less. [44.1 kHz report and hashes](compiled-clearance-44100.zip) · [48 kHz report and hashes](compiled-clearance-48000.zip)

### Player-ear response and the board pickup

The [three real C4 takes](https://github.com/winter-loo/moonlight-piano/blob/231c16b/docs/audio/objective-acoustic-reports.md#simultaneous-bridge-and-ear-observations) have early right/left levels of +1.96 to +2.02 dB, falling to −0.53 to −0.32 dB late. Their aligned correlations fall from 0.803–0.825 to 0.575–0.616. The development pack's stereo output and the dummy-head pressure pair use different pickup geometries. The real takes have no measured hammer speed matching a model velocity.

At velocity 80 and 44.1 kHz the current pack yielded early/late right-over-left levels of −0.008/+0.002 dB and aligned correlations of 0.99998/1.00000. A zero board pickup multiplier yields identical left and right. Raising the multiplier from 1.2 to 100 produced −2.13/−0.26 dB, with correlations 0.947/0.974. The early inter-ear level difference moves in the opposite direction from the measured pair. The normalized pressure phase difference near C4 changes by about 1.3 rad from early to late in the real pair, compared with about 0.02 rad at multiplier 100. A gain increase alone is insufficient to reproduce this spatial behavior.

All 18 C4 captures cover velocities 24, 80 and 120 at 44.1/48 kHz and three pickup multipliers. For each rate/velocity group the bridge-velocity bytes matched across pickup settings. All 36 stereo window levels, lags, correlations and fundamental-bin phases were independently recomputed. The production pickup multiplier stays at 1.2. [Reproduction script, settings, hashes and measured features](board-ear-pickups.zip). Run `python pickup.py ANALYSIS_TOOLS PLATH_REPORT BRIDGE_DECAY_EXE FULL_PACK OUTPUT` using the acoustics tools and real-take report from 231c16b.

### Damper clearance and callback cost

At 8019822 a control bypassed coefficient updates while a moving damper remained entirely above its clearance. Eight 48 kHz WebAssembly runs used the same full-pedal gesture, 64 frames per callback, 256 warmup callbacks and 512 measured callbacks. Each rendered the same 49,152 stereo frames byte for byte. The median render-thread CPU time on shared Windows was 8.656 s across four original runs and 8.743 s across four control runs. Both exceed the 0.683 s audio duration of the timed blocks. This check supplied no measured speedup. The candidate keeps its existing implementation. [All eight timings, render hashes, replay and experimental patch](clearance-callback-check.zip)

### Full playback of the paired listening inputs

The b4e448e development keyboard rendered every registered input from [the paired MIDI pack](https://github.com/winter-loo/moonlight-piano/pull/72) at 48 kHz, seed 17, in 512-frame blocks. The nine stereo outputs contained 17,494,848 frames and consumed 4,059 input events. Every declared section that contained a hammer strike produced nonzero PCM, and all peaks were below 2,428 PCM16 counts. The receiver-only sequence produced exactly zero even in the float output. The largest single-file peak occurred in the touch task.

In the window from 0.1 to 1.1 s after releasing the exciter, the RMS difference between holding the receiver and striking alone was −152.91 dBFS for C3/C4, −139.37 dBFS for C4/C5 and −180.61 dBFS for G3/D5. These differences were respectively 90.89, 72.03 and 114.82 dB below the dry comparison in the same windows. This gives a measurable weak-transfer failure mode for the shared board. These are engineering replays of the development pack. The professional listening decisions remain open.

[Per-file input, float and PCM hashes, event tables, measured differences and reproduction scripts](paired-midi-replay.zip). Unpack the manifest and CSVs into work/listening-v1. Use a release build of the b4e448e offline renderer and run `python replay-nine.py PATH_TO_RENDERER`, then `python verify-nine.py work/listening-v1` from the repository root, with NumPy and SoundFile installed.

### Elastic bridge coupling and loaded tuning

The optional pack field `board_port_stiffness_n_per_m` adds a spring at each string-group connection to the shared board. The spring stores energy from displacement across the connection. Diagnostics track that energy separately from the board's modal energy. The following experiment used the same stiffness at every connection and varied no pickup gains. The values are engineering controls. The control pack at 9f87b35 used its original resistive connections.

| Stiffness (N/m) | C3/C4 | C4/C5 | G3/D5 |
| ---: | ---: | ---: | ---: |
| 0 | −90.89 | −72.03 | −114.82 |
| 50 | −51.74 | −42.09 | −84.29 |
| 500 | −17.80 | −10.67 | −44.56 |
| 5,000 | −13.69 | −17.22 | −29.57 |
| 50 with unloaded strings retuned | −52.82 | −43.00 | −85.22 |

Entries are the RMS difference in dB relative to the dry tail at 48 kHz, 0.1–1.1 s after exciter release. Each column gives the struck key followed by the silently held key. The receiver hammer supplied zero joules throughout. Raising stiffness also shifted pitch. At 50 N/m the uncompensated velocity-96 scan had 85 of 88 keys unresolved or outside one cent at 48 kHz, with a maximum resolved error of 24.24 cents. Adjusting each unloaded string against the original fixed acoustic target reduced the count to one in the next fit iteration. These are calibration observations. Empirical sympathetic-reference levels and professional playing judgments remain outstanding.

Across the 24 scalar/SIMD WebAssembly comparisons at 500 N/m, the largest difference from native float output was 9.10e−13 or less. For the pack with no stiffness field, 12 captures spanning 552,600 stereo frames matched the previously archived float bytes and mechanics reports exactly.

[Probe sources, pack settings, PCM hashes and measurements](elastic-bridge-study.zip). Extract to `work/bridge-elastic-study`. From the repository root, build its Cargo manifest and the workspace's `full_keyboard_probe` release example. Run `python STUDY/study.py fixtures/physical-keyboard/full-keyboard.mlpiano JOINT_REVIEW STUDY/48000 48000` and repeat at 44100. Run `python STUDY/strikes.py STUDY FULL_KEYBOARD_PROBE` and `python STUDY/loaded_tuning.py STUDY FULL_KEYBOARD_PROBE`. To reproduce the retuned transfer row, pass the generated `loaded-tuning/iteration-2.mlpiano` to `study.py` as the pack and append the final argument `50`. For the web comparison set an absolute `CARGO_TARGET_DIR`, build the native workspace once to create its lockfile, install the wasm32-unknown-unknown Rust target, then run `python STUDY/build_wasm.py STUDY` and `node STUDY/web.mjs STUDY`.

### Keep the assembled pitch target during calibration

The `string` row gives the requested tuning in cents from 12-tone equal temperament. The optional `unloaded_tuning_cents` row specifies the unloaded string tuning in the same units, ordered from MIDI 21 to 108. Compilation uses these values for the modal frequencies. The full-keyboard probe reports the original assembled target when comparing measured audio. A pack without the new row uses its requested tuning for both.

For the 50 N/m candidate, two iterations adjusted the unloaded tuning at 48 kHz, velocity 96, using the fixed 88-key target. The following independent cross-rate and cross-velocity sweep measured the post-fit pack. Each cell gives the largest absolute short-window fundamental error in cents across all 88 keys. The largest error was on A1 in every column. All 704 fundamental estimates resolved.

| Sample rate | Velocity 24 | Velocity 80 | Velocity 96 | Velocity 120 |
| --- | ---: | ---: | ---: | ---: |
| 44.1 kHz | 0.3900 | 0.3452 | 0.3393 | 0.3331 |
| 48 kHz | 0.3900 | 0.3452 | 0.3393 | 0.3331 |

The 48 kHz velocity-96 column rechecks the fitted conditions. The other seven columns use another rate, velocity or both. At the registered dry first-release window this candidate changed the modeled C2/96 drop from −16.87 to −16.45 dB (recorded −16.48). At C4/49 and C4/96 the modeled drops changed from −27.48 and −27.74 to −26.98 and −27.07 dB (recorded −27.76 and −28.04). The complete release report also retains the discrepancies in the three nonzero pedal settings. These transfer, tuning and release tests use the development instrument.

[All 704 estimates and float hashes, model pack, release measurements and replay scripts](loaded-tuning.zip). Extract alongside the elastic bridge study and run its fit and sweeps first. Run `encode_tuning.py ORIGINAL_PACK STUDY/loaded-tuning/iteration-2.mlpiano STUDY/loaded-tuning/compensated.mlpiano` and `check_encoding.py STUDY FULL_KEYBOARD_PROBE` to check the equivalent pack representation against the original fixed targets and rendered bytes.

### Playable elastic bridge and C4 damper calibration

The development pack now uses 50 N/m per attachment, the fixed acoustic tuning targets above, and a C4 damper strength of 0.580998. The adjustment tapers smoothly to the preceding values at C2 and MIDI 86. Only the first dry C4/96 release set this new strength. The C4/49 and C4/80 comparisons used separate recorded performances at those velocities. The source supplies no measured damper travel or stiffness. This pack is a development instrument.

| First dry release | Recorded drop | Earlier resistive pack | Elastic, retuned and damper adjusted |
| --- | ---: | ---: | ---: |
| C2/96 | −16.48 dB | −16.87 dB | −16.45 dB |
| C4/49 | −27.76 dB | −27.48 dB | −27.99 dB |
| C4/80 | −29.31 dB | −27.64 dB | −28.02 dB |
| C4/96 | −28.04 dB | −27.74 dB | −28.05 dB |

At C4/80 and CC64=64 the error increased from 0.56 to 0.64 dB. At CC64=127 the measured drop was −1.99 dB, compared with −7.18 dB before and −6.66 dB after the adjustment. At C2/96 and full pedal the new model gives −2.55 dB versus a recorded −6.41 dB. The C7 recording has a much larger drop than this pack's undamped C7. The archived reports retain all four pedal positions and alternate-onset checks of the 13 subsequent restrikes.

The compensated representation reproduced all 192 selected float outputs byte for byte across the two rates. The check included every key at velocity 96 and the lowest, highest, A1 and C4 keys at velocities 24 and 120. The mechanics reports agreed except for the explicitly corrected target field. Normalized playable pack SHA-256 is `9429675cc3d8d7a04a559c7528f1aaf04497322899bae8ad7297c2ab8f1aaf8f`.

[Anchor fit, release and restrike results, representation parity and sweep script](elastic-release-calibration.zip). Use the pre-elastic pack from 9f87b35 for the original-pack argument in the preceding experiments. Extract the release-analysis Python files from damper-clearance.zip into STUDY/release-tools. Run `fit_damper.py STUDY RENDERER REPORTS`, then `check_velocity80.py STUDY RENDERER REPORTS ORIGINAL_PACK`. Repeat the physical.py and check_physical_restrikes.py commands above for the fitted pack.

The playable pack at 6e8baf8 passed 24 native/production WebAssembly comparisons across both device rates, three receiver pairs, held/dry arms, scalar 64-frame blocks and SIMD128 512-frame blocks. The scalar and SIMD stereo floats matched bit for bit. Maximum native-to-Web sample difference was 2.92e−11 or less. The receiver hammer supplied zero energy throughout. At 48 kHz the three held-minus-dry tail levels were −52.50, −42.25 and −84.59 dB relative to dry. The matching 44.1 kHz levels were −52.50, −42.25 and −84.60 dB.

The profiled 48 kHz, 64-frame WebAssembly pedal stress captured 512 callbacks covering 0.683 s of audio. Its render thread consumed 17.08 CPU seconds on shared Windows with sampling enabled. The largest self sample count was in the compiled per-key string frame. This profile diagnoses the remaining deadline failure. [Native and Web hashes, samples comparison, transfer, replay script and CPU profile](elastic-web-parity.zip). Build scalar and SIMD WebAssembly from 6e8baf8, place the binaries beside the two rate directories and run web.mjs there using the joint-review captures produced by study.py with final argument 50.

### String-frame coefficient layout

Keeping the midpoint and bridge coefficients contiguous across the two polarizations of each string group changed neither the integrator nor its four substeps. Sixteen interleaved WebAssembly replays of the same full-keyboard pedal stress produced the same stereo hash across both builds and layouts. Each timing run warmed 256 callbacks and measured 512 more at 48 kHz, 64 frames. On shared Windows the median render-thread CPU times for the scalar build were 17.593 s before and 16.320 s after. SIMD128 went from 13.969 s to 13.297 s. Three of four pairs improved for each build. The measured audio interval is only 0.683 s, so the realtime gate remains open. [Timing order, CPU and wall measurements, binary hashes and reproduction scripts](string-frame-timing.zip). Build scalar and SIMD artifacts with the 6e8baf8 pack before and after the layout change, name them scalar.wasm and simd.wasm, place profile.mjs next to the before binaries, and run `python timing.py BEFORE_DIR AFTER_DIR`.

### Six held treble keys on a recorded Disklavier

We compared the playable pack with six levels of free-string damping, using six isolated velocity-96 strikes held for two seconds with the sustain pedal up. A common multiplier on string T60 starts at unity at C5, reaches the trial value at C6 and stays constant above C6. Bridge, hammer, pickups, detuning and dampers were fixed. The score uses the change from 0.10–0.25 s to 0.54–0.72 s after attack. Broadband and fundamental-band absolute errors carry equal weight. The central window selected the multiplier on MIDI 84, 92 and 100. MIDI 88, 96 and 104 were reserved for a separate development check.

| T60 multiplier | Training mean absolute error, dB |
| --- | ---: |
| 1.00 (playable pack) | 11.019 |
| 0.60 | 6.486 |
| 0.40 | 8.098 |
| 0.30 | 9.836 |
| 0.22 | 15.446 |
| 0.16 | 27.818 |

On the three check keys, the 0.60 trial reduced central-window mean broadband error from 13.46 to 10.84 dB and fundamental-band error from 15.36 to 12.68 dB. Both mean errors also fell at −25 and +25 ms. At E6, broadband error grew from 1.48 to 6.20 dB. At C7, the model lost 7.35 dB against a recorded loss of 26.02 dB. Longer tails also disagree. In the 1.25–1.40 s window the check-key mean errors grew from 7.89 to 11.74 dB broadband and from 10.09 to 13.76 dB in the fundamental band. These results leave the playable pack at its existing calibration.

[All 36 trials, shifts, file hashes, scores and reproduction scripts](held-treble-decay-fit.zip). Reproduce the reference JSON using the #75 measurement command. From that analysis checkout, run the archived `treble_fit.py PACK RENDERER SOURCE_JSON OUTPUT_DIR` with the 6e8baf8 development pack and its release-mode offline renderer. Then run `score_treble.py OUTPUT_DIR/review.json SOURCE_JSON scores.json`. These recordings are calibration material by Beici Liang, *Dataset for Analysing Effects of Piano Pedalling Techniques*, Zenodo, 2019, CC BY 4.0. [Dataset](https://doi.org/10.5281/zenodo.3242149) · [Registered comparison](https://github.com/winter-loo/moonlight-piano/pull/58#issuecomment-7350991107)

To reconstruct the playable pack, run `python fixtures/physical-keyboard/generate.py` from the repository root. The generator reads the [calibrated 50 N/m attachments, C4 damper anchor and 88 unloaded tuning values in MIDI order](../../../../fixtures/physical-keyboard/elastic-calibration.json). The release-fit and loaded-tuning archives above document those inputs. The normalized SHA-256 of this revision is `9429675cc3d8d7a04a559c7528f1aaf04497322899bae8ad7297c2ab8f1aaf8f`.

### Independent decay on the two string polarizations

The strings already support two transverse polarizations. Four further runs combined a primary loss-time multiplier of 0.45 or 0.60 with secondary/primary decay ratios of 2 or 3, blending from the playable settings between C5 and C6. The hammer and bridge directions stayed fixed. As registered, selection used both 0.54–0.72 s and 1.25–1.40 s relative to 0.10–0.25 s, in both bands on keys 84/92/100. The 0.60/3 candidate had the lowest mean absolute error (4.044 dB, playable baseline 10.840 dB). Its pack hash is `6f41a65a9790c3a7c6ca2267126d816fc022d007dee79faa36dd0e7fa74ca70a`.

| Central-window mean absolute error on separate keys 88/96/104 | Playable | Common 0.60 | Two polarizations 0.60/3 |
| --- | ---: | ---: | ---: |
| 0.54–0.72 s, broadband | 13.46 dB | 10.84 dB | 10.39 dB |
| 0.54–0.72 s, fundamental band | 15.36 dB | 12.68 dB | 12.29 dB |
| 1.25–1.40 s, broadband | 7.89 dB | 11.74 dB | 5.89 dB |
| 1.25–1.40 s, fundamental band | 10.09 dB | 13.76 dB | 8.45 dB |

Eleven of the twelve check-key mean errors across both windows, both bands and all three offsets declined versus the playable pack. The +25 ms fundamental-band tail worsened from 10.047 to 10.077 dB. In the central window the C7 fundamental-band decay missed the earlier measured loss by 23.4 dB, while E6 lost 14.6 dB too much in the later window. The full-keyboard scan of the selected candidate includes extrapolation above MIDI 104.

[All 24 new renders, acoustic measurements, pack and PCM hashes, scoring and reproduction code](held-treble-polarizations.zip). Run `polarization_fit.py` with the same arguments as `treble_fit.py` above. Supply the #75 checkout in `PYTHONPATH` for the recorded-window analysis. Run `score_polarization.py ORIGINAL_REVIEW NEW_REVIEW SOURCE_JSON SCORES_JSON` using the measured single-loss controls from the preceding archive. [Registered comparison](https://github.com/winter-loo/moonlight-piano/pull/58#issuecomment-7351977880)

### Coordinate layout timing trial

A second layout experiment gathered masses, stiffnesses, resistances, hammer weights and bridge impulse scales by coordinate. The 16 interleaved scalar/SIMD128 runs produced the same stereo SHA-256 as the playable build. The four-pair CPU medians on the shared Windows laptop changed from 25.837 to 25.766 seconds for scalar and 20.422 to 20.195 seconds for SIMD128. Two of the four scalar pairs and three of the four SIMD pairs improved. Durations varied with concurrent work. Both layouts remained well above the 0.683 seconds of measured audio. The playable implementation keeps the existing coordinate representation. [Experimental patch, paired run order, raw timing, hashes and harness](axis-layout-timing.zip)

### Zero impulse at a resting bridge

When the midpoint solve returns an impulse of exactly zero, the bridge now skips the writes to string and board velocities. The spring displacement and dissipated-work calculation still run. A regression test exercises a completely resting port and confirms that relative motion as small as 10⁻¹⁵ m/s still transfers an impulse. The silent-key scene moves all 88 keys and the pedal with no hammer strikes. Its 12 WebAssembly renders produced the SHA-256 of literal stereo silence. The 12 near-simultaneous full-pedal chord renders retained the previous stereo hash. The table gives per-thread CPU seconds for the 512 measured 64-frame callbacks at 48 kHz, after 256 warmup callbacks, on shared Windows.

| Scene | WebAssembly build | Previous median, s | Revised median, s | Faster pairs |
| --- | --- | ---: | ---: | ---: |
| silent | scalar | 5.110 | 3.249 | 3/3 |
| silent | simd | 5.265 | 3.453 | 3/3 |
| dense | scalar | 45.781 | 45.938 | 1/3 |
| dense | simd | 39.188 | 39.671 | 2/3 |

All six silent-key timing pairs improved. The dense-scene medians rose slightly during a variable shared-machine run. Both scenes remain over the 0.683-second audio budget. [Measured CPU and wall times, binary and stereo hashes, and paired reproduction harness](zero-bridge-impulse.zip). Place the original scalar and SIMD builds and `profile.mjs` in a baseline directory, the revised builds and `silent-keys.mjs` in a second directory, then run `python compare.py BASELINE REVISED`.

### Nine-gesture replay on the playable elastic-bridge pack

The 6e8baf8 renderer replayed the registered 4,059 events as 17,494,848 stereo frames at 48 kHz. All nine inputs reached the registered end clock. Every expected sounding section produced finite audio within PCM16 headroom. The complete receiver-only gesture remained digital silence in floating point. In the 0.10–1.10 s after exciter release, the receiver-and-strike minus struck-only RMS was 52.50, 42.25 and 84.59 dB below struck-only for C3/C4, C4/C5 and G3/D5. The earlier b4e448e development pack measured 90.89, 72.03 and 114.82 dB below its own dry arms on those same gestures.

A separate end-to-end playback check matched the two development revisions at a common −44 LUFS anchor. The earlier pack required −0.271099 dB throughout its nine files and the revised pack required −0.037869 dB. Both exported anchors were within 4×10⁻⁹ LU of target. Every exported stereo sample in both arms equaled its original sample multiplied by that arm’s fixed gain and stored as float32. The check used Moonlight on both sides. Formal §18.3 evidence still requires the registered licensed comparator and brand-hidden playing trials.

[Inputs, native renderer and pack identities, all output hashes, complete measurements and reproduction scripts](elastic-paired-midi-replay.zip). Extract the archive, copy the 6e8baf8 compiled pack as `model.mlpiano` and run `python replay-nine.py RENDERER EXTRACTED_DIR` followed by `python verify-nine.py EXTRACTED_DIR`. From the analysis checkout with #76 merged, run `python compare_replay_gain.py EARLIER_REPLAY_DIR REVISED_REPLAY_DIR RESULT.json`. Put the result on the same filesystem as both replays for the temporary input hard links. The fixed-gain exports are verified before their temporary directory is removed.

### Treble calibration across strike velocities

The experimental two-polarization decay pack was tuned at velocity 96 and 48 kHz by correcting its unloaded frequencies against the fixed target on MIDI 73–108. The maximum absolute dominant-peak error on these 36 calibration keys fell from 1.46090 to 0.00290 cents. Rendering the six reference strikes again gave check-key central mean errors of 10.387/12.286 dB for the earlier window and 5.896/8.448 dB for the later window (broadband/fundamental). At +25 ms the fundamental-band tail error remained above the playable control, 10.077 versus 10.047 dB.

C8 passed the one-cent pitch check at both rates and all four probe velocities. B7 passed at 80, 96 and 120, but its quiet strike at 24 landed 1.383 cents sharp. A separate fixed adjustment of −0.690549 cents to B7 centered the eight rate/velocity measurements. The following table uses fresh native renders after that correction. The three velocities in the last columns were excluded from the selection. The strongest fundamental peak at velocity 60 is outside the one-cent inspection band on both rates.

| Rate | 24 | 80 | 96 | 120 | 36 | 60 | 108 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 44.1 kHz | +0.692 | −0.693 | −0.691 | −0.691 | +0.693 | −2.150 | −0.691 |
| 48 kHz | +0.693 | −0.692 | −0.691 | −0.690 | +0.693 | −2.153 | −0.690 |

The playable pack keeps its previous tuning. The earlier single-loss and two-polarization scans stopped after 19 and 9 completed rate/key groups respectively. Their measurements and reasons for stopping are retained. [Calibration registration](https://github.com/winter-loo/moonlight-piano/pull/58#issuecomment-7353706195) · [Measured spectra and pitch estimates, 4× references, model packs and reproduction scripts](treble-tuning-cross-velocity.zip)

Run the archived `retune_polarization.py PACK PROBE review-full-keyboard.py polarization-scan/report.json OUTPUT` with the preceding 0.60/3 pack and the release `full_keyboard_probe` from 6e8baf8. The two tuning phases produce `OUTPUT/adjusted.mlpiano`. Run `review_retuned_top_pair.py EXTRACTED_DIR PROBE OUTPUT/adjusted.mlpiano`, then `balance_b7.py OUTPUT/adjusted.mlpiano EXTRACTED_DIR/retuned-top-pair/report.json PROBE review-full-keyboard.py BALANCED_DIR`. To repeat the separate six-key decay comparison, run `check_adjusted_treble.py OUTPUT/adjusted.mlpiano RENDERER REFERENCE_TREBLE_JSON REVIEW_DIR` with the #75 analysis modules in the Python path.

### Recorded stiffness across the keyboard

The #79 Disklavier master gives one dry strike at each of 21 notes and velocities 49, 80 and 96. A held crop ends five milliseconds before MIDI note-off. Each of three onset estimates supplies its own start frame, 80 ms before the detected attack. The existing guarded partial tracker estimates equivalent stiff-string dispersion on the more energetic channel. A reading qualifies for calibration only with a resolved fundamental, at least four partials, positive B and fit R² ≥ 0.95. On the central onset, 13, 14 and 13 of the 21 notes qualified at the three respective velocities. The archive retains the partial indices and the failed fits. Synthetic strings with 4, 10 and 12 partials recovered their known B within 0.001% relative error. A single-partial control remained unavailable. [Source and attribution](https://doi.org/10.5281/zenodo.3242149) · [Measurement registration](https://github.com/winter-loo/moonlight-piano/issues/22#issuecomment-7353848628)

The experimental 88-key pack uses seven velocity-80 anchors on MIDI 24, 32, 56, 64, 72, 80 and 88. Inside each string-count register it interpolates the log ratio between measured and original B. An unmeasured register endpoint retains its original B, and the two-string register has no qualifying training anchors. Of 88 string rows, 66 change in the B field alone. The separate check keys lie halfway between the sampled training notes. Each measured partial is compared to its order times the measured fundamental, with equal weight per key.

| Check velocity | Eligible check keys | Original analytic partial error | Fitted analytic partial error |
| ---: | ---: | ---: | ---: |
| 49 | 7 | 14.71 cents | 4.71 cents |
| 80 | 7 | 19.33 cents | 4.58 cents |
| 96 | 7 | 19.35 cents | 4.50 cents |

These errors apply to the analytic string-frequency formula. The coupled instrument can shift the observed peaks and suppress partials. The playable pack remains subject to native rendering, pitch, dynamic and realtime checks. [Surface registration](https://github.com/winter-loo/moonlight-piano/issues/22#issuecomment-7353879532) · [Recorded partials, synthetic controls, fitted pack, analytic scores and native comparison scripts](recorded-dispersion-surface.zip)

Use the analysis modules from 843f2d1 on the Python path. Run `measure_scale_stretch.py SCALE_JSON DRY_AIFF PLAYABLE_PACK recorded.json`, then `fit_scale_stretch.py PLAYABLE_PACK recorded.json FIT_DIR`. The playback baseline is the 6e8baf8 elastic pack. Run `render_scale_stretch.py SCALE_JSON recorded.json PLAYABLE_PACK FIT_DIR/measured-stretch.mlpiano RENDERER NATIVE_DIR` and `score_native_stretch.py recorded.json NATIVE_DIR/native.json scores.json` for the same-order comparison on real renderer output. Each native/model pair has the same crop length as its real observation. Missing peaks remain in the coverage report.

### B7 unison peaks and a mid-velocity excitation loss

Twelve float renders on the balanced experimental B7 pack vary unison width, velocity and rate. At velocity 60 and normal width the dominant peak measured −2.150/−2.153 cents from 0.10 to 0.70 s at 44.1/48 kHz. Over 0.10–2.50 s it shifted to −2.330/−2.329 cents. With width zero it measured −0.611/−0.610 cents in the short window and −0.676/−0.674 cents in the long one. All captures had the same 2.7 s MIDI hold. The late velocity-60 signal was very weak, −125.5 to −129.8 dBFS depending on width and rate. These float measurements do not establish perceived pitch. The velocity-60 short-window level fell below velocity 24 at both widths and both rates. [Registered window and width control](https://github.com/winter-loo/moonlight-piano/pull/58#issuecomment-7353780021)

On the playable elastic pack, 381 separate force traces cover every velocity on MIDI 106, 107 and 108 at 48 kHz. Each trace covers the first 20 ms with one force observation per output frame. Total impulse rose at every velocity step on all three keys. Its projection at the target fundamental fell over parts of the range. Between velocities 12 and 120, the largest peak-to-subsequent-trough reductions were 22.45 dB on MIDI 106 (41→56), 23.14 dB on MIDI 107 (43→60) and 27.76 dB on MIDI 108 (45→63). This is a strike-force diagnostic; the audible change also depends on the strings and pickup. [Registered mechanical check](https://github.com/winter-loo/moonlight-piano/pull/58#issuecomment-7353918043) · [All 381 mechanics records and 12 spectral observations, hashes and reproduction scripts](treble-velocity-contact.zip)

Use `b7_width.py BALANCED_PACK RENDERER BALANCED_REPORT OUTPUT_DIR` with the pack and tuning report from the preceding treble tuning archive. Run `scan_contact_velocity.py PROBE PLAYABLE_PACK OUTPUT_DIR` with the 6e8baf8 full keyboard probe to reproduce the force traces.

### Full sweep of the playable elastic-bridge pack

The 6e8baf8 playable model with fitted damper strength completed 704 native renders (88 keys × four velocities × two rates) and 352 separate 4× references at velocity 120. Every device-rate fundamental estimate resolved within 0.3900 cents of its assembled target. All 528 comparisons between consecutive tested velocities (24, 80, 96 and 120) increased in held RMS. Intermediate velocities require separate coverage; the B7 force measurements above locate a dip between the tested commands.

| Device rate | Largest adjacent-key held step | Largest full-band 4× residual | Largest matched-band 4× residual | Max sampled energy-balance error |
| --- | --- | ---: | ---: | ---: |
| 44.1 kHz | −6.609 dB, MIDI 83→84, velocity 24 | 0.19430, C8 | 0.15829, C8 | 6.64 × 10⁻¹³ J |
| 48 kHz | −6.618 dB, MIDI 83→84, velocity 24 | 0.17109, C8 | 0.14927, C8 | 5.42 × 10⁻¹³ J |

The residual compares the device waveform with the low-pass decimation of the oversampled waveform. All 176 matched-band comparisons retained the same coordinate count as their device-rate render. C8 remains a convergence outlier even at matched bandwidth. [All 1,056 capture hashes, mechanics, acoustics, high-rate comparisons and sweep audit](elastic-playable-full-scan.zip). From the full-keyboard checkout run `scan_fitted.py STUDY PROBE PLAYABLE_PACK`, then `audit_complete_scan.py STUDY/fitted-scan/report.json PLAYABLE_PACK PROBE AUDIT_JSON`.

### Upper-register felt coefficients across all velocities

Four physical felt variants used a smooth log coefficient transition from MIDI 96 to 106. Each variant produced 127 B7 strike-force traces on the 48 kHz native engine. The registered selection criterion measures the largest fall in absolute force impulse projected at the nominal fundamental from any velocity to a higher one between MIDI 12 and 120.

| Upper-register stiffness multiplier | Damping multiplier | Largest reduction | Velocity interval |
| ---: | ---: | ---: | --- |
| 1 | 1 | 23.14 dB | 43→60 |
| 0.75 | 1 | 28.76 dB | 48→65 |
| 0.75 | 2 | 23.88 dB | 49→65 |
| 1.75 | 1 | 31.70 dB | 33→49 |
| 1.75 | 2 | 28.15 dB | 33→49 |

All four changes deepened the worst dip. The earlier experimental tuning and polarization pack also exhibited reductions of 22.65, 23.29 and 23.46 dB on MIDI 106, 107 and 108. Neither unloaded tuning nor these four felt settings resolved the mid-velocity excitation problem. The playable pack retains its existing values. [Trial registration](https://github.com/winter-loo/moonlight-piano/pull/58#issuecomment-7353981927) · [All four packs and their 508 force records, tuning controls and reproduction code](treble-felt-velocity-sweep.zip). Run `fit_contact.py PLAYABLE_PACK BASELINE_CONTACT_JSON PROBE OUTPUT_DIR` using the 48 kHz baseline contact file in the preceding study.

### Held stereo levels at the mid-velocity treble dip

The playable pack showed the force dip at both rates. The 44.1 kHz control adds 381 force traces with positive, strictly increasing total impulse on each key and measured separation at every velocity. The velocity of the weakest projected impulse moved by one MIDI unit for B7 and C8 between rates. To compare audible output at identical commands, the stereo captures use the 48 kHz force-selected velocity pairs at both rates.

| Key | Fixed velocity pair | Held stereo RMS reduction at 44.1 / 48 kHz | Worst projected-force drop at 44.1 / 48 kHz |
| --- | --- | ---: | ---: |
| B♭7 | 41→56 | 17.14 / 17.16 dB | 32.65 / 22.45 dB |
| B7 | 43→60 | 10.74 / 12.24 dB | 31.77 / 23.14 dB |
| C8 | 45→63 | 9.82 / 10.90 dB | 27.19 / 27.76 dB |

The 40 stereo measurements reuse 18 byte-identified four-velocity sweep captures. All other captures were newly rendered on the same native probe and pack. The held window is 0.10–0.70 s. The reduction with increasing velocity persists in the physical output across all three keys. [Raw mechanics, stereo and force-trace hashes, held levels, capture and reproduction code](treble-velocity-output.zip). Run `probe_contact_grid.py PROBE PACK OUTPUT_DIR --notes 107 106 108 --rate 44100` and `check_contact_output.py PACK PROBE review-full-keyboard.py FULL_SCAN_JSON CONTACT_48000_JSON OUTPUT_DIR`.

### Moving a damper above string clearance

Once a damper is clear of the strings, the overlap is exactly zero throughout further upward travel and until it recrosses clearance. The engine now reuses the current zero-overlap coefficients during that interval. It continues moving the mechanical damper on every frame, recalculates coefficients at crossings, and still retunes during width motion. Packs without a clearance field keep their original continuous quadratic law.

The before/after stereo hashes matched for the dense chord scene and the silent lifted-pedal scene. Two further captures crossed the clearance threshold and automated unison width with a sounding key at 44.1/48 kHz and 128/64 frames. Both WASM builds reproduced the prior stereo bytes. Across six alternating pairs in one Node process, the median thread CPU seconds for 128 callbacks (0.171 s of audio) changed as follows on shared Windows.

| Scene | Scalar before / after | SIMD128 before / after |
| --- | ---: | ---: |
| Pedal moving above clearance, silent strings | 0.578 / 0.094 | 0.696 / 0.101 |
| Dense 88-key pedal stress | 6.102 / 6.032 | 5.266 / 4.821 |

In the separate-process crossover, all eight silent pairs also improved. The four-pair dense medians rose from 4.617 to 5.149 s scalar and from 3.789 to 4.180 s SIMD128. The dense timing is variable and remains far over the callback budget. [Run order, build and stereo hashes, timings and reproduction code](damper-clear-motion.zip). Name the two WASM artifacts in each revision directory `scalar.wasm` and `simd.wasm`. Place the scripts in the changed directory and run `python match.py PREVIOUS CHANGED`. For the single-process checks run `node interleave.mjs BEFORE_WASM AFTER_WASM SCENE` with `silent` and `dense`.

### Development keyboard against the 63 recorded dry strikes

All 63 MIDI note/velocity pairs from #79 were replayed at 44.1 kHz using the playable pack, with sustain up, two-second holds and the recorded release velocity. One constant +13.1083 dB matches the modeled C4/80 early hold to the recording. The same gain is used across the grid. An identity replay and a +6 dB control verified the scoring calculation on all 2,268 alignments. Each onset/offset comparison uses the same estimator and bandwidth in both arms.

| Window after acoustic onset | Mean absolute level error | Median model / recorded centroid | Mean absolute change-from-early-hold error |
| --- | ---: | ---: | ---: |
| 0.020–0.100 s | 6.63 dB | 0.545 | 1.78 dB |
| 0.100–0.250 s | 6.43 dB | 0.564 | Anchor window |
| 0.540–0.720 s | 6.65 dB | 0.581 | 5.88 dB |
| 1.250–1.400 s | 6.47 dB | 0.517 | 6.20 dB |

The table uses the central acoustic landmark and time offset on each of 63 strikes. All three landmarks and all three offsets are retained. Early-hold levels increased on all 42 adjacent tested velocity pairs in each arm, but the mean absolute discrepancy in the size of those steps was 2.70 dB. On MIDI 104 at velocity 49 the model's early hold was 23.1 dB quieter than the recorded take after the single C4 gain match. The models' pickup and recorded microphones differ. Absolute SPL and source repeatability remain unknown. [Recorded source](https://doi.org/10.5281/zenodo.3242149) · [Native scores, hashes, fixed-gain comparison and replay scripts](dry-scale-model-comparison.zip)

Use the #79 analysis modules in the Python path. Run `compare_scale_model.py REFERENCE_SCALE_JSON PLAYABLE_PACK RENDERER OUTPUT_DIR`, then `score_scale_model.py REFERENCE_SCALE_JSON OUTPUT_DIR/model.json scores.json`. The replay can resume completed strikes if its original inputs and measurement script still match.

### Recorded string dispersion on held-out keys

Generate this alternate development instrument with the pinned SciPy in `tools/acoustics/requirements.txt`:

```sh
python fixtures/physical-keyboard/generate.py --dispersion-calibration fixtures/physical-keyboard/disklavier-dispersion.json --output measured.mlpiano
```

The seven velocity-80 anchors represent equivalent string inharmonicity B. The generator interpolates the logarithm of measured-to-design B independently within each string-count register. The generated pack has SHA-256 `b7aceb5f6727389ecbb1c7f7b0780393c1f2808bb3e91aca75e4e723439397d2`.

Sixty native renders covered both packs, ten excluded keys and three velocities. Seven recorded keys at each velocity met the predeclared source-fit criteria. At the central onset, mean absolute error of measurable partial-frequency ratios fell from 11.54 to 6.87 cents at velocity 49, 13.93 to 6.78 at 80, and 14.92 to 7.44 at 96. All three onset rules gave the same direction. Only 26/59, 34/61 and 40/61 recorded upper partials were common to both arms. At velocity 49 the candidate missed one additional recorded partial. A separate bass/middle/treble chord and release produced byte-identical float32 stereo in native, scalar WASM and SIMD128 WASM with the generated external pack at both 44.1 and 48 kHz. [Native renders, per-key errors, omitted partials, playback hashes and replay scripts](native-dispersion-check.zip)

### Parallel linear and cubic felt contact in the top register

Four native solver variants replayed all 127 B7 velocities. Adding a unilateral linear term with a matching quadratic energy, blended from MIDI 96 to 106, removed the mechanical reversal at two tested stiffness settings. The zero-linear-term control reproduced all 127 previous force trace hashes. The weakest tested setting (eta 1.6) deepened the B7 impulse drop to 40.10 dB. Both tied settings (eta 0.6 and 1.0) produced monotonically increasing projected impulse on velocities 12–120 on MIDI 106–108 at both sample rates. Peak tracked system energy error in the 40 matched stereo renders was 4.57e-14 J for eta 1.0.

| MIDI note and velocity pair | Previous held-level step at 44.1 / 48 kHz | Eta 1.0 held-level step at 44.1 / 48 kHz |
| --- | ---: | ---: |
| 106, 41 to 56 | −17.14 / −17.16 dB | +4.19 / +4.15 dB |
| 107, 43 to 60 | −10.74 / −12.24 dB | +4.57 / +4.51 dB |
| 108, 45 to 63 | −9.82 / −10.90 dB | +4.47 / +4.38 dB |

With the existing C4/80 fixed gain and the same MIDI 104/49 Disklavier take, early-hold level error changed from −23.14 to +4.61 dB. The soft tail remained 21.29 dB below the real take, the velocity-96 late hold remained 19.50 dB above it, and velocity-80 attack error worsened from −1.70 to −3.57 dB. The maximum absolute pitch error of the 40 candidate renders was 1.49 cents. These results leave upper-register tuning and decay open. The [solver build, selection, held-out traces, stereo and measured-control reports](parallel-contact-check.zip) include the tied and rejected arms. Baseline inputs for scoring come from the preceding dry-scale and velocity-output archives.

The selected eta 1.0 contact law is available as a development pack. Generate it with `python fixtures/physical-keyboard/generate.py --treble-felt --output treble-felt.mlpiano` and open it in the 88-key browser lab or native renderer. The optional per-key row `felt_linear_n_per_m=note,stiffness` accepts 0 through 10,000,000 N/m. Missing rows use zero. The development pack authors 12 values for MIDI 97–108. Force uses the divided difference of the one-sided potential `k1*x²/2 + k3*x⁴/4` with positive compression; the same potential enters the energy balance.

All twelve device-rate stereo renders for the six reported velocity pairs reproduced the compiled study's held level within 1.5e-10 dB and peak force within 3.4e-13 relative error after pack serialization. A chord on the three affected keys produced identical native, scalar WASM and SIMD128 stereo float samples at both rates. Two zero-linear-stiffness controls reproduced the previous playable audio hashes exactly. [Pack verification, per-render diagnostics and replay scripts](authored-treble-felt.zip)

[Download the original and revised treble auditions](treble-felt-audition.zip). Each stereo FLAC opens with the same C4/80 strike, followed at one-second intervals by the two velocities on MIDI 106, then 107, then 108. Both files use one fixed gain from the identical first second at −23 LUFS. Comparing strikes within each pair reveals the direction of the level change. The archive includes the frame-timed events, level report, checksums, and replay script.

### Bass energy above the sixteenth partial

Twenty-four paired dry strikes use the same native WAV hashes as the full dry-scale comparison. On each key the split frequency is 1.05 times the sixteenth partial of the authored unloaded stiff string. A stereo Hann power estimate counts energy from that split to 10 kHz as a share of the 20 Hz–10 kHz band. The original recording exceeded its pre-key upper-band background by more than 10 dB on 414 of 432 attack/hold alignments. The remaining 18 observations are retained with their ambiguity flag.

| Key and split frequency | Recorded early-hold upper-band share at MIDI velocity 49 / 80 / 96 | Model share at all three velocities |
| --- | ---: | ---: |
| MIDI 24, 547 Hz | 20.91% / 36.28% / 38.46% | below 0.000001% |
| MIDI 28, 691 Hz | 10.57% / 27.62% / 30.57% | below 0.000001% |

Both low keys cleared the recorded upper-band background by at least 51.9 dB at the central early-hold landmark. C4/49 was only 4.16 dB above background at its 4.41 kHz split. These are band-energy observations on one instrument and pickup. They do not separately identify acoustic power from transverse modes, longitudinal modes, action noise or the room. [Per-window band power, background, hashes and replay script](bass-radiation-band.zip)

On MIDI 24 and 28 the excess recorded energy persists in narrow frequency bands. Across six takes and all 54 onset/shift alignments, the eight strongest separated peaks from 0.10–0.70 s accounted for 77.9–93.4% of that window's upper-band power. Measuring the same five-bin bands in the later 0.70–1.30 s window captured 88.8–97.0%. Shifting the bands by half the measured fundamental captured at most 0.25%. At velocity 80 the two strongest early peaks were near 702/663 Hz on MIDI 24 and 913/865 Hz on MIDI 28. The low-order stiff-string fit extrapolates near several peaks; individual partial and source-mechanism assignments remain uncertain. [Per-peak frequencies, controls, relative powers and estimator](bass-upper-peaks.zip)

Holding the existing excitation and pickup weights fixed, 16, 24 and 32 coupled transverse orders gave mean training errors of 14.7950, 14.7944 and 14.7945 percentage points in upper-band power share on MIDI 24/32/40 at velocity 80. The preregistered choice of 24 was replayed on the other 21 strikes. For the 20 resolved central early holds, the mean mismatch was 8.4697 percentage points with 24 orders and 8.4701 with 16. Mean modeled/recorded centroid ratio over all 21 checks was 0.2885 versus 0.2886. At MIDI 48 and 60 the struck strings retained 16 orders, but the extra modes on other keys changed the shared-board response. Six additional 16-order controls verified the original WAV hashes; the largest sample difference with the expanded bass was 8.53e-8. The playable model keeps its previous order budget. [Both trial counts, separate-key results and replay scripts](bass-transverse-orders.zip)

The optional centered tuning for the treble-felt pack shifts the unloaded strings on MIDI 106, 107 and 108 by +0.68951, +0.73144 and +0.74723 cents. Their target pitches stay fixed. Generate the pack with `python fixtures/physical-keyboard/generate.py --treble-felt --unloaded-tuning-correction fixtures/physical-keyboard/treble-felt-tuning.json --output treble-felt-centered.mlpiano`. The correction checks the input pack hash before applying, and the resulting SHA-256 is `3cd81f1e54cc8c908455c7b4da41c601f95772ccd104a3d25b84a5f5ded1df6a`.

Across the three keys, ten velocities and two rates, the unadjusted felt pack exceeded one cent in 24/60 observations (maximum 1.4945 cents). The corrected pack met the criterion in all 60 (maximum 0.7474 cents). Velocities 32, 52, 72 and 104 supplied 24 separate checks after fitting the centers on 24, 64 and 120. Peak system-energy residual remained below 2.02e-13 J. [Both arms, per-strike values, hashes and replay](centered-felt-pitch.zip)
### Hammer return during fast repetition

A native action trial scales hammer launch speed by the available return travel after key release. With release-to-next-strike gap `g` and trial time `T`, the scale is `u(2-u)` for `u = min(g/T, 1)`. Fresh strikes get full travel. The zero-time control reproduced the production C4/96 dry render byte for byte. On that 14-strike Disklavier take, the median absolute attack-contrast error of the last six restrikes was 3.859 dB with immediate return, 3.744 dB at 70 ms and 3.541 dB at 120 ms.

The selected 120 ms improved eight of ten separate performances at the central alignment. Four improved at all three predeclared alignments (−5, 0 and +5 ms). On C4/80 with CC64 at 64 the central error grew from 2.808 to 3.923 dB. Dry C2/96 grew from 1.660 to 2.060 dB. The same partial pedal on C4/96 improved from 4.364 to 3.872 dB. The playable pack retains its original action. The recordings constrain the combined acoustic response, with key-return travel unmeasured.

[Preregistered action trial, build script, waveform hashes and all 24 per-strike results](repetition-return-travel.zip). From the repository root, extract the archive to a study directory and run `python build_return_travel.py TRIAL_DIRECTORY`. Run `python check_return_travel.py REFERENCE_REPORTS RAW_REPETITIONS BASE_PACK ORIGINAL_RENDERER TRIAL_DIRECTORY REGISTER_RESTRIKES_ZIP` with the previous study's recording excerpts, keyboard pack, original renderer built at ee48bfb and [registered timing analysis](register-restrikes.zip).

### Upper-register check on the authored felt profile

For MIDI 96–108, 156 native strikes cover six velocities at 44.1 and 48 kHz on the uncentered treble-felt pack. Four of 130 adjacent held-level steps declined. Between velocities 24 and 48, MIDI 99 fell 1.97/1.86 dB and MIDI 100 fell 1.46/1.39 dB (44.1/48 kHz). The one-cent pitch criterion failed on 13 strikes, all on MIDI 106–108. The worst pitch error was −1.4945 cents. Maximum absolute system-energy residual was 1.90e−13 J or less.

At velocity 120, all 26 device-rate groups have both a four-times-rate full model and a reference with the device modal bandwidth. The largest common-band relative RMS differences were 21.37% and 17.37% respectively, both on MIDI 108 at 44.1 kHz. [All output levels, pitches, four-times-rate comparisons, hashes, analysis and preregistration](authored-treble-register.zip). Extract the archive and run `python scan_authored_treble.py STUDY_DIRECTORY PROBE TREBLE_FELT_PACK` with the external-model probe from the [authored-felt comparison](authored-treble-felt.zip).

### Bass radiation from higher transverse orders

Generate the development pack with `python fixtures/physical-keyboard/generate.py --bass-radiation --output bass-radiation.mlpiano`. Load it in the 88-key engine lab or pass it to `moonlight-render --model`. The pack extends the low register to 24 transverse orders through MIDI 36, tapering back to 16 at MIDI 48. Orders 17–24 use an additional direct radiation weight of `3.9 × (1 − cos(π × (order − 16)/8))/2`. The full-keyboard text field `partial_counts` supplies one integer per MIDI key from 21 to 108. Each count is between one and the number of defined partials, capped at 24. Existing packs retain their original 16-order limit when the field is absent.

On the three velocity-80 training strikes, six candidate weights gave mean upper-band power-share errors from 14.7944 percentage points with the original readout to 13.6317 with the selected weight. Among 21 other strikes, the central early-hold comparison resolved 20 above the measured background. Their mean error dropped from 8.4697 to 7.3935 points. The central attack error dropped from 9.6313 to 8.2901. On all 21 early holds the mean centroid ratio rose from 0.2885 to 0.3048 (recorded centroid = 1), with mean absolute fixed-gain level error 7.204 versus 7.157 dB. Most benefit was on stronger low notes. On MIDI 24/96 the early-hold error fell from 38.45 to 24.71 points, while MIDI 24/49 moved only from 20.908 to 20.899. The development comparison uses one Disklavier and its recorded pickup.

At velocity 80 on MIDI 24/32/40, all six device-rate pairs had identical per-block string energy, hammer force, board energy, spring energy, dissipation, string work and system balance with the readout off/on. Their stereo waveform hashes differed. [Recorded and modeled power by window, trial weights, mechanical controls and replay scripts](bass-modal-radiation.zip). The analysis uses the [24-order control](bass-transverse-orders.zip) and its fixed gain. Source, scalar WASM and SIMD128 use the same pack parameters. The four native/WASM chord comparisons on MIDI 24/32/40 produced identical stereo float samples at 44.1 and 48 kHz. The larger fixed banks increased initial WASM linear memory for the embedded pack from 5,046,272 to 6,750,208 bytes at 48 kHz. Loading the authored bass pack used 6,684,672 bytes.

[Download the paired seven-second bass auditions](bass-radiation-audition.zip). Each 48 kHz stereo FLAC starts with C4/80 and then plays MIDI 24, 28 and 32 at velocities 49 and 96. Both files use the gain measured on the original C4 anchor (+19.603 dB, target −23 LUFS). The archive includes the frame-timed score, measured levels, and native/scalar/SIMD chord comparisons. The files are offline renders of the two playable model packs.

The full-keyboard engine now allocates each coupled string group's configured partials during preparation and borrows its fixed slice during rendering. At 48 kHz the embedded pack used 2,555,904 bytes of WASM linear memory at initialization (previously 6,750,208), and the bass pack used 2,621,440 bytes (previously 6,684,672). Both reproduced their preceding stereo float hashes through two four-note chord strikes and releases. Scalar/SIMD/native agreement also held on the bass chord at both device rates. The shared-host timing run exceeded the 2.67 ms deadline for 128-frame callbacks. [Interleaved callback timings, memory observations, waveform hashes and replay](compact-partials.zip).

The standard native host replayed all 24 registered Disklavier event files using the authored bass pack. Every stereo float WAV matched its corresponding previously measured trial by SHA-256, covering all three training strikes and the 21 separate checks. [Per-strike source event and waveform hashes and replay script](authored-bass-replay.zip).

Four independently generated felt profiles moved the start of the smooth treble stiffness transition to MIDI 92, 94, 96 or 98 while fixing its upper endpoint at 106. On the MIDI 99/48 kHz training velocities 24, 36 and 48, starting at 98 improved the smaller of the two adjacent held-level steps from −3.71 to +7.27 dB. The larger check used MIDI 98–101, ten velocities and both sample rates. For the existing onset at 96, 14 of 72 adjacent steps declined and the worst decline was 3.60 dB. For onset 98, 18 declined and the worst decline was 7.49 dB. One pitch check exceeded one cent with onset 98; all 80 stayed within one cent with onset 96. The authored profile retains onset 96. [Preregistration, all 166 native observations, input hashes and replay](treble-felt-onset.zip).

On MIDI 98–101, the total hammer impulse increased on all 80 adjacent low-velocity pairs across the two felt profiles and sample rates. Nevertheless, 30 held levels decreased. On all 30 the actual contact-force Fourier amplitude at the target fundamental also decreased. Its direction agreed with held output on 76/80 pairs, compared with 70/80 for the string energy just after contact. On the two central keys, all 16 separate step directions were preserved in four-times-rate, device-bandwidth force controls, although the numerical step magnitudes differed by up to 3.78 dB. This narrows the next test to the contact pulse spectrum. [120 force traces summarized with hashes, separated string energy and acoustic step comparisons](treble-force-spectrum.zip).

### Grand shift-pedal mechanism control

Twenty-four native captures isolate lateral hammer engagement on one-, two- and three-string notes at velocity 80. The force and contact displacement use the same normalized course weights. With full shift the hammer misses the first string of each multi-string note. With bridge connections removed, that string had exactly zero energy at 5, 20, 100 and 500 ms. With coupling restored, the missed string on MIDI 36 held 7.75e−9 J at 5 ms and 7.20e−7 J at 20 ms (48 kHz). The single-course MIDI 24 waveform remained identical at all three positions. The zero-shift captures reproduced the unmodified probe on all six note/rate pairs.

Changing string participation alone reduced held RMS on MIDI 36 by 0.81 dB at full shift and changed MIDI 60 by about +0.001 dB. The shift geometry thus changes excitation and passive energy transfer without reproducing a uniformly softer voicing across this register. Felt contact away from the grooves and upright hammer travel remain separate calibration problems. The trial is an offline mechanics control. [Predeclared settings, course energies, acoustic measurements and reproducible build](grand-shift-control.zip). The physical basis is described by [Miranda Valiente and colleagues](https://eprints.soton.ac.uk/499445/) and [Yamaha's grand and upright action guide](https://usa.yamaha.com/musical-instruments/pianos/explore/musical-instrument-guide/piano/selection/index.html).

### Treble felt loss against recorded E7 and held-note controls

The six-dose loss trial kept the strike speed, both elastic felt terms, bridge and pickup fixed. All six doses produced eight falling fundamental-force intervals on the training strikes. The registered tie-break selected the eightfold center damping coefficient. On the two-rate held stereo check (MIDI 98–101), the largest downward level step improved from −3.60 to −2.85 dB. The number of downward steps increased from 14/72 to 15/72, with the additional reversal on MIDI 98. Each arm resolved all 80 pitches within one cent. The largest energy residual across both arms was 1.90e−13 J.

Three dry Disklavier E7 recordings, velocities 49, 80 and 96, supplied independent comparisons. Both packs produced identical C4/80 anchor audio and used its +13.1083 dB matching gain. Central-window mean absolute level errors changed from 2.18 to 2.10 dB at attack, 2.34 to 2.30 dB in early hold, 7.65 to 7.32 dB in late hold and 10.25 to 9.90 dB in the tail. Across all nine landmark/offset combinations the attack error grew from 2.44 to 2.47 dB. At velocity 96 the selected tail was still 14.89 dB above the recording centrally. The additional reversal and residual acoustic errors leave the existing pack in use.

The [trial archive](felt-loss-holdout.zip) contains both comparison packs, 120 force and 160 held observations, the matched real-recording measurements, and scoring scripts. Reproduce the matched comparison with the repository on `PYTHONPATH` and the analysis requirements installed. Run `compare_recording.py REFERENCE_JSON loss-1.mlpiano loss-8.mlpiano RENDERER recorded.json` using the #79 Disklavier-scale report and the release offline renderer at 50c4d27. Run `score.py results.json recorded.json scores.json` to rescore both checks. The force and held trial reads the original onset-96 inputs in [the onset study](treble-felt-onset.zip) and [force study](treble-force-spectrum.zip). [Registered selection and holdout conditions](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7357842108) · [Beici Liang's recorded dataset, CC BY 4.0](https://doi.org/10.5281/zenodo.3242149)

### Dry stereo capture of the bridge region

The offline probe can export the signed normal velocity at all 88 bridge attachments, one little-endian float32 per port per frame in MIDI order. The capture experiment maps these velocities onto a 1.30 m × 0.16 m baffled strip and integrates delayed normal acceleration over its area. The strip assumes uniform velocity across its narrow dimension. The instrument and the two-channel development mix produce identical native stereo and mechanics hashes with tracing on or off on six strikes. The independent capture uses the port traces and outputs pressure in Pa. The formulation follows the [published piano soundboard radiation model, §2.6](https://doi.org/10.1051/aacus/2022024).

Three 0.18 m stereo pairs share the same C2, C4 and C6 strikes at MIDI velocity 80. An impulse on the uniform strip reached both inside microphones at frame 35, the performer pair at 108 and the audience pair at 319 (48 kHz), matching geometric travel after fractional-delay interpolation. The 22×4 and 44×8 grids differed by at most 0.137 dB across the 70 populated octave bands of the eighteen note/rate/placement cases. For C4 at 48 kHz, stereo correlations were −0.709 inside, +0.986 at the performer and +0.995 at the audience. Summing the channels to mono lost up to 15.16 dB on the performer pair across the six strikes. The dry study leaves mono compatibility, whole-board and case radiation, occlusion, microphone automation, realtime performance and comparison against real microphone pairs open.

Build `cargo build --release --locked -p moonlight-dsp --example full_keyboard_probe`. Run `full_keyboard_probe --bridge-line 48000 60 80 STUDY/60-48000` and repeat for MIDI 36, 60 and 84 at 44100 and 48000 Hz. Run `python -m tools.acoustics.bridge_capture STUDY/60-48000/bridge-velocity.f32le inside.wav --rate 48000 --placement inside` for the stereo float pressure file. The CLI accepts a pair center in metres with `--center X Y Z`. To reproduce all comparisons, place the built probe in the study directory as `probe.exe` (the filename used for hashing), put the repository on `PYTHONPATH` and run the archived `check.py STUDY`. The [study archive](bridge-line-capture.zip) includes the registered conditions, waveform hashes, per-band errors and three C4 listening files using one common gain of 7.0214 digital units/Pa. [Preregistration](https://github.com/winter-loo/moonlight-piano/issues/17#issuecomment-7358613867)

### Coincident directional capture

The offline pressure renderer also supports two coincident cardioids, 90° apart. Each capsule weights each cell's arriving pressure by its own angle of incidence. Both use the same geometric path delay. Use `--layout xy-cardioid` with any placement or center. Optionally set the point that the stereo pair faces with `--aim X Y Z` in metres.

On the same six native strikes and three positions, the 18 cm spaced pair had six broadband mono-fold losses exceeding 3 dB (largest 15.16 dB). The coincident pair had two (largest 4.31 dB). Both residual broadband failures were C6 from the performer position. Among populated octaves the largest losses were 19.77 dB spaced and 7.29 dB coincident. Six of 74 populated coincident bands still exceeded 3 dB, including the performer 1 kHz band on C6. Every stereo pair retained a nonzero difference signal. The −3 dB flag is a development comparison set in advance. The [full results and two C6 performer FLACs at a common gain](bridge-xy-comparison.zip) include both the failures and replay script. Reuse the first study's source traces and report in `compare_xy.py STUDY`. [Registered comparison](https://github.com/winter-loo/moonlight-piano/issues/17#issuecomment-7358786877)

### A moving receiver during a held C4

One unbroken C4 strike drives a stereo pair moving from inside the instrument toward the audience, or a coincident XY pair turning in place toward a point directly above it. The receiver eases between sample frames at 0.125 and 0.625 s. For each arriving sample, the reference evaluates each strip cell's distance, directional response and retarded emission time. The two cardioid capsules rotate together along the shortest rotation between their endpoint frames. Both layouts were tested at 44.1 and 48 kHz. Of the six cases, the largest relative RMS discrepancy across stationary, before-motion and after-motion controls was 7.70 × 10⁻¹⁴. A separate single-emitter frequency test covered approach and recession at both rates within 0.2 Hz of the analytical midpoint frequency. These are direct-field controls. Body shielding and a real moving-microphone recording remain open. [Registered motion comparison](https://github.com/winter-loo/moonlight-piano/issues/17#issuecomment-7359384852)

The archive contains five 48 kHz FLACs with one shared gain, per-case unscaled pressure hashes, and the replay script. Run `python -m tools.acoustics.bridge_capture TRACE OUTPUT.wav --rate 48000 --placement inside --layout xy-cardioid --move-to 0 2 1.2 --move-frames 6000 30000` with the 48 kHz C4 bridge trace. To reproduce the turn, use `--move-to 0.18 0.05 0.25 --end-aim 0.18 0.05 1.25` with the same frames. [Receiver trajectories, recordings and controls](moving-receiver.zip)

### Native and WebAssembly pressure from fixed microphones

At commit `442fe4b`, the keyboard host prepared a fixed filter for each board mode. All 36 C2, C4 and C6 pressure renders met the registered Python comparison at 44.1 and 48 kHz. The worst relative RMS error was 6.35 × 10⁻⁷ and the maximum absolute error was 3.55 × 10⁻⁸ Pa (both rounded upward). All initial propagation silences were preserved, and the 12 C4 cases had identical native WAV hashes at block sizes 128 and 512. Each WASM build passed 36 captures and two default-mix controls against native. For each build, 28/36 captured WAVs matched the native hash, and the largest relative RMS difference was 5.20 × 10⁻¹¹. [Registered comparison](https://github.com/winter-loo/moonlight-piano/issues/17#issuecomment-7358922708)

Deadline measurements on the shared Windows host failed. Across the captured cases the 128-frame p95 was 62–562 ms in scalar WASM and 49–478 ms in SIMD, against 2.67–2.90 ms per block. Default-mix controls also exceeded the deadline. The fixed-pose filters used 39,536–85,680 bytes in addition to the instrument. These results identify the fixed-filter implementation and include the failed timings. To replay, build the native renderer and WASM from that commit, extract the two preceding bridge studies for their reports, then run `check_stream.py RENDERER PROBE MODEL report.json xy.json stream.json` and `node check_wasm_capture.mjs WASM RENDERER MODEL stream.json OUTPUT.json` for each WASM build. Set `PYTHONPATH` to the repository root. [Independent source comparisons, native/WASM hashes and callback timings](streaming-microphones.zip)

### Moving microphones in the paired native and Web hosts

At `c9ef12f`, one history per emitting strip column carries its acceleration across receiver moves. A 128-frame control point describes the new center and XY focus. Smaller propagation-delay and sensitivity changes at each sample steer each ray to that point. At both rates the same C4 continued to ring through the half-second move. For inside-to-audience travel (omni and XY) and an XY turn in place, all six native cases matched the independent per-sample focus reference within the registered 0.005 relative RMS margin. The worst relative RMS was 0.000179 overall and 0.000000160 in the after-motion section. Changing the native output block from 128 to 512 left all six output hashes unchanged. All 36 stationary cases also passed. [Registered moving-host controls](https://github.com/winter-loo/moonlight-piano/issues/17#issuecomment-7359689924)

The production worklet processed the same six scores per WASM build. Every left and right float sample matched native at the worklet seed, and the WASM heap stayed fixed at 2,949,120 bytes. The capture arrays used 371,648 bytes at both rates. The shared-device 128-frame p95 ranged from 80.5 to 410.7 ms (scalar) and 54.9 to 76.1 ms (SIMD), over the 2.67–2.90 ms deadline throughout. The real Chromium test exercised the lab's position and aim controls and observed the propagation delay change. The peer checks cover modeled dry waves; comparisons with the actual lid, case and specified Pianoteq reference are open.

Run `check_live.py PROBE RENDERER MODEL report.json OUTPUT_DIR` and `node check_live_worklet.mjs WASM RENDERER MODEL public/audio/physical-c4-worklet.js OUTPUT.json` from the repo root. Use the source-pinned probe and original trace report in the bridge-line study. The stationary controls reuse `check_stream.py`. The raw numerical results record the binary and model hashes. [Moving and fixed conformance, deadline results and replay scripts](moving-microphone-conformance.zip)

### Finite piano lid

The point-pulse control and two-rate C4/C6 study test a rigid lid in the offline field. Grid refinement passed the 0.25 dB criterion in every populated band, but the 30° panel increased level at several heights where published real-piano sequence measurements reported a decrease. The full keyboard retains its direct-field capture while body radiation and occlusion remain open. [Geometry, methods and comparison](../../piano-lid-radiation-sources.md) · [Measurements and fixed-gain listening files](finite-lid-controls.zip)

### One structural sensor and two player-position pressures

Three CC BY 4.0 Plath C4 takes measure signed normal bridge acceleration and binaural pressure together at 50 kHz. The development comparison uses the modeled C4 attachment's centered acceleration and performer-position stereo pressures at both device rates. At each of eight nominal harmonics, four overlapping 100 ms Hann observations estimate a complex transfer from acceleration to each ear. All three offsets of the 0.10–0.35 s observation window are retained, along with coherence, input power and interaural differences. The gain reference is 1 Pa per m/s². The accelerometer location, orientation, head transfer and excitation differ between the recorded and modeled configurations. The measured channel pair therefore constrains their combined response. Identifying a full soundboard field or a bridge driving-point mobility would require more observations. [Licensed recordings and methods](https://zenodo.org/records/3271370) · [Registered eligibility rules](https://github.com/winter-loo/moonlight-piano/issues/23#issuecomment-7360230876)

The first three harmonics met the input-power and coherence criteria in both ears across all three real central windows and both modeled layouts at both rates. Of 64 central comparisons, 24 qualified and all 24 modeled gains fell outside the observed three-take ranges. Distances from the nearest range edge ran from 0.16 to 15.28 dB. The other 40 comparisons remain in the report with their flags. At the fundamental, the measured right-minus-left gain was +2.63 to +2.72 dB, versus +2.65 dB for the omnis and −11.20 dB for XY. At the second harmonic the measured right-ear advantage was +4.55 to +5.24 dB, versus −1.24 and −0.26 dB respectively. A different microphone arrangement changes the errors, and a single output-gain correction cannot resolve their frequency and channel dependence. The three calibration takes describe the observed range for this test and instrument.

Use `node scripts/acoustic-data-registry.mjs ingest --source plath-concert-grand-c4`, install the pinned acoustic-analysis requirements, then run `python -m tools.acoustics.bridge_ear --probe PROBE --pack fixtures/physical-keyboard/full-keyboard.mlpiano --trace-report report.json --output work/bridge-ear.json`. The probe and frozen C4 trace hashes come from the bridge-line study. The unit tests recover signed phase and known unequal gains at all three rates and reject an unexcited input. [Three-take data, complex gains and model comparisons](bridge-ear-controls.zip)

### Bass and treble structural-to-ear controls

The [licensed C2/C6 acquisition in PR #80](https://github.com/winter-loo/moonlight-piano/pull/80) extends the same measurement to three takes on MIDI 36 and three on MIDI 84. Both hosted reports were inspected; all six peak keybed forces, early/late level changes and shifted-window ear gain and lag measurements reproduced locally. The model review retained the C4 estimator, performer microphone coordinates, velocity 80 and level scale. Each note uses its own struck attachment and eight nominal harmonics. The public recordings do not label an equivalent hammer speed. [Registered extension](https://github.com/winter-loo/moonlight-piano/issues/23#issuecomment-7360473168)

For C2, 46 of 64 central ear/rate/layout/harmonic comparisons met the joint bridge-power and coherence thresholds. All 46 gains fell outside the corresponding three-take ranges by 2.75–28.68 dB. For C6, 16 of 64 qualified (the fundamental and second harmonic) and all 16 fell outside by 1.68–19.36 dB. The C2 fundamental itself did not qualify. Together with C4 this gives 86 eligible comparisons across the three notes and no modeled gain inside its respective measured range. The low/high error patterns and all exclusions remain available for source-field and receiver work. These are development measurements from one instrument and one local bridge sensor per strike.

Run the C4 reproduction command above with `--note c2` and `--note c6` after `node scripts/acoustic-data-registry.mjs ingest --source plath-concert-grand-registers`. The complete reports retain each take, both modeled rates, three window offsets, phase and interaural differences. [Register reports and hosted cross-check](register-bridge-ear.zip)

### Coupled soundboard field at C2

The optional native probe flag `--board-field` writes one signed 64-bit little-endian modal velocity per mode per sample in pack order, alongside the 88 original bridge-port velocities. Projecting the modes onto the original attachments reconstructed all six C2/C4/C6 traces at 44.1 and 48 kHz. All port hashes matched the previous probe. The largest relative RMS difference was 2.54 × 10⁻⁸ and the largest sample error was 5.83 × 10⁻¹¹ m/s.

A simply supported orthotropic rectangle supplies the structural modes and spatial shapes for two experimental packs. A C2 strike at velocity 80 drives the same action and string scale in all arms. The new pickups integrate signed surface acceleration across the board with path-dependent delay, area and microphone directivity. The geometry, boundary, damping and bridge position are assumptions. The three licensed C2 takes provide a local bridge sensor and two ear pressures. [Registered experiment](https://github.com/winter-loo/moonlight-piano/issues/23#issuecomment-7360725808) · [Material and measurement sources](../../soundboard-field-sources.md)

For the 46 ear/rate/layout/harmonic observations supported in all four arms, the table gives mean absolute distance in dB beyond the observed three-take range. Zero indicates a gain inside the range. Both experimental orders supported 56 of the 64 observations individually. None of the common 46 fell inside the measured range for any arm.

| Board modes | Original board and bridge strip | New board and bridge strip | New board and 32 × 40 surface | New board and 64 × 80 surface |
| --- | ---: | ---: | ---: | ---: |
| 32 | 15.61 | 13.98 | 12.33 | 12.33 |
| 128 | 15.61 | 17.30 | 13.99 | 14.13 |

All 56 jointly supported mesh comparisons at order 32 stayed within the registered 0.25 dB refinement threshold (maximum 0.100 dB). At order 128, 10 of 56 exceeded it (maximum 0.519 dB). The largest system-energy residual across the native strikes was below 4.69 × 10⁻¹⁴ J. The low-order surface reduces mean gain error for this bass key, but the remaining discrepancy, sensitivity to modal order and high-order integration failures keep the packs experimental.

Build `cargo build --release -p moonlight-dsp --example full_keyboard_probe`. From the repository root, make its Python packages importable with `PYTHONPATH=.`. Extract the drivers from the archive. Run `python check_board_field.py PROBE PACK report.json board-field.json` with the report from the bridge-line archive. Run `python check_supported.py PROBE PACK bridge-ear-c2.json supported.json` with the baseline from the register archive. For the latter use the Git blob of `fixtures/physical-keyboard/full-keyboard.mlpiano` with LF line endings to reproduce the registered input hash. The archive includes both development packs, all window offsets and exclusions. [Candidate packs, replay scripts and measurements](supported-board-c2.zip)

At 128 modes, refining the 64 × 80 grid to 128 × 160 kept all 56 jointly supported gains within 0.129 dB, below the registered 0.25 dB threshold, with no change in eligibility. All 56 still missed the measured ranges by 7.62–33.04 dB. The source modal and port traces matched the original pilot byte for byte. Replay with `python check_refine.py PROBE supported-128.mlpiano supported.json bridge-ear-c2.json refine.json`. [Refinement plan](https://github.com/winter-loo/moonlight-piano/issues/23#issuecomment-7360978203) · [Full comparison and driver](supported-board-c2.zip)

### Full velocity range of the three centered treble keys

Every MIDI velocity from 1 to 127 on keys 106–108 produced a measurable held pitch at both device rates on the frozen parallel-felt development pack. All 762 measurements met the one-cent pitch criterion. The largest absolute deviation was 0.7474 cents. All 756 adjacent held-level steps increased, with a minimum of +0.2255 dB. The largest energy residual was below 2.76 × 10⁻¹³ J. This result covers these three keys and the device-rate renders. Four-times-rate convergence, the remaining keys, reference timbre and listening each have separate evidence requirements.

Extract the archive and run `python felt-centered/score.py felt-centered/velocity-grid.json score.json` to check coverage and recompute the six pitch ranges, every negative or flat step and mechanical extrema. To recreate the captures, pass the centered pack, the original authored-felt probe, the included rendered calibration, the included analyzer and a fresh JSON output path to `full_felt_velocity.py`. It verifies the pinned pack and probe identities before reuse. [Complete sweep, model, per-strike hashes and replay](centered-felt-all-velocities.zip)

The four-times-rate follow-up replayed velocities 24 and 120 for the same keys and device rates. All 12 device PCM hashes matched the full sweep, and all 12 matched-band references retained the same number of coordinates. The largest common-band relative RMS error was 29.40% (MIDI 108, velocity 24, 44.1 kHz) against the full higher-rate model and 25.19% (MIDI 107, velocity 24, 44.1 kHz) with the modal bandwidth fixed. Pitch and held-level coverage therefore coexist with a substantial transient waveform discrepancy. Replay with `python felt-centered/check_band.py PROBE felt-centered/centered.mlpiano review-full-keyboard.py felt-centered/velocity-grid.json band.json`. [Registered comparison](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7360943379) · [Both reference arms and hashes](centered-felt-all-velocities.zip)

### Source of the centered treble timestep discrepancy

At MIDI 106–108, velocities 24 and 120, and both device rates, 12 connected strikes reproduced both original PCM hashes. A second pack disconnected the shared soundboard by removing the spring and zeroing all 88 board resistances. Its string groups, unison resistance, radiation weights, hammer and note velocity stayed fixed. The shared board's removal increased, rather than resolved, the common-band device versus matched-band 4× relative RMS discrepancy in every group. Changes were only 0.10–0.20 percentage points.

For each strike, the force trace contains the final solver force at each output frame. Sampling the 4× trace at the same frame endpoints gives a weak-strike force RMS discrepancy of just 1.00–1.57%. Yet at the target fundamental, where contributions over the contact pulse can cancel, its complex force projection differed by −3.36 to +5.99 dB and +0.21 to +1.27 radians. On the 20–80 ms pressure window after the hammer separated, the left fundamental phase differed by +0.42 to +0.92 radians. The corresponding loud-strike pressure phases differed by +0.071 to +0.086 radians. Sampling the dense reference's weak-strike force only at device endpoints changed its fundamental projection by as much as −5.25 dB, so this force trace alone cannot recover the substep impulse history. All three sampling schedules and both ears' pressure projections are retained. An injected one-sample time shift was recovered by the complex force estimator.

Run `python check_transient.py PROBE centered.mlpiano band.json transient.json` with the probe and inputs from the preceding centered-felt studies. It reproduces the source hashes and the earlier common-band metric before comparing the early and held portions of each sound. [Registered diagnostic](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7361104905) · [Trial output, controls and replay](centered-treble-transients.zip)

### Timestep and held-force compliance on the three highest keys

Changing only the number of string/hammer substeps separated integration error from a change in modal bandwidth. Both the board clock and the pack compiler retained their original rates and coordinates. Twelve device-rate strikes on the centered felt pack covered keys 106–108 at velocities 24 and 120 and at both device rates. For each, the reference has four times the device rate and 16 internal string steps per reference frame. Increasing the reference from eight to 16 internal steps changed its waveform by at most 0.342% relative RMS. All 12 device groups improved at eight and again at 16 internal steps. [Registered refinement](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7361160097)

| Device-rate integration | Minimum common-band RMS error | Maximum common-band RMS error |
| --- | ---: | ---: |
| Four substeps, existing coefficients | 14.02% | 26.87% |
| Eight substeps, existing coefficients | 3.64% | 7.28% |
| Sixteen substeps, existing coefficients | 0.84% | 2.98% |
| Four substeps, corrected contact-only compliance | 5.22% | 12.46% |

The optional full-keyboard pack field `contact_only_discretization=static-compliance-v1` keeps the four substeps. For a contact-only mode of physical mass m, damped angular frequency ω and decay rate σ, its static stiffness under a sustained force is m(ω² + σ²). The original midpoint discretization preserves the free damped poles but warps the stiffness, affecting how far the string moves under the hammer. At normal unison width the new option preserves both the poles and the static stiffness by scaling the equivalent midpoint mass, stiffness and damping together. The same scale is applied to all three width anchors. Primary radiating coordinates retain the original coefficients. Conversion runs once at load time. An omitted field or explicit `fixed-mass-v1` selects the original model.

Against the earlier matched-band reference, all 12 four-substep errors fell from 13.03–25.19% to 4.30–10.80%. All 12 also improved against the denser reference summarized above. Measured pitch stayed within 0.748 cents, held levels changed by −0.77 to +0.11 dB, and energy-balance residuals stayed below 1.45 × 10⁻¹³ J in these strikes. The synthetic held-force check compares sampled displacement to a continuous oscillator, including at 0.4 cycles per step. The Rust check exercises the force solve and its energy balance at the lower bound of authored physical mass. An initial prototype passed the *effective* integration mass through the pack's *physical* mass validation and failed to load. The implementation validates the authored mass first, then computes the solver coefficients. [Registered coefficient trial](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7361408938)

Extract `static-compliance.mlpiano` and load it as a custom full-keyboard instrument in the Web lab or pass it to the native renderer with `--model`. The normal worklet loader played the original and experimental packs at both rates on scalar and SIMD128 WASM. All eight worklet float outputs matched native sample for sample. The candidate changed the test gesture's waveform by 7.70% and 7.98% relative RMS at 44.1 and 48 kHz. Shared-host p95 callbacks across these runs took 95.6–267.8 ms for 128 frames, well over their deadlines. The experimental pack remains available for listening and register checks. [Model pack, experiment drivers, per-strike outputs and worklet comparison](treble-contact-compliance.zip)

A separate performance trial skipped the integration of never-struck contact-only modes until hammer excitation. The baseline and trial gave identical stereo float and energy hashes in all 16 half-second native renders. Four interleaved pairs per scene gave process CPU medians of 5.891 s versus 6.094 s for silent/struck keys and 9.141 s versus 9.492 s for an 88-key full-pedal burst. The trial did not demonstrate a speedup, and the implementation remains in its experiment archive. [Patch, CPU samples, hashes and replay](resting-contact-modes.zip)

A headless Edge session also loaded the corrected pack through the production browser engine and its actual AudioWorklet. A C8 strike at velocity 120 produced nonzero output at both device rates. The archive records the browser version, WASM and pack hashes, readiness and observed output peak.

The 48 kHz listening pair plays MIDI 106, 107 and 108 in that order, each at velocities 24 and 120. Each note is held for 0.60 s; the next attack starts 1 s after the last. Both six-second native renders use the same pickup, seed and one shared playback gain. The 24-bit stereo files preserve the measured differences between the two development packs. [Paired FLAC audio and replay](treble-compliance-audio.zip)

### Treble compliance across the register

The [registered scan](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7361892071) used both packs on every MIDI key from 96 through 108 at velocities 24, 48, 64, 80, 96 and 120, at 44.1 and 48 kHz. All 312 strikes produced a pitch reading and a single contact. The 36 previously measured centered strikes and 12 independent compliance-prototype strikes reproduced their PCM hashes. Held levels use stereo RMS from 0.10 to 0.70 seconds after note-on.

| Measurement | Centered felt | Static compliance |
| --- | ---: | ---: |
| Pitch within one cent | 156/156 | 154/156 |
| Increasing adjacent velocity steps | 126/130 | 125/130 |
| Largest decrease, MIDI 99 at 44.1 kHz, velocity 24 to 48 | −1.970 dB | −1.644 dB |
| Largest adjacent key rise, MIDI 98 to 99 at 44.1 kHz, velocity 24 | +17.197 dB | +17.176 dB |
| MIDI 96 to 97 at 44.1 kHz, velocity 24 | −10.385 dB | −10.135 dB |
| Maximum hammer input work | 0.02040 J | 0.02040 J |
| Maximum contact force | 112.93 N | 112.21 N |
| Maximum absolute system energy residual | 2.02 × 10⁻¹³ J or less | 1.45 × 10⁻¹³ J or less |

At velocity 24, MIDI 105 fell 1.112 and 1.110 cents below target with the correction. In both packs, MIDI 99 and 100 declined from velocity 24 to 48 at both rates. The correction also produced a 0.0093 dB decline at MIDI 100 from 48 to 64 at 48 kHz. The experiment therefore retains the two pitch failures and all five decreases.

The [oversampled follow-up](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7361967947) used each pack's **own** four-times-rate reference for MIDI 106–108 at velocities 24 and 120. Common-band relative RMS error decreased on all 12 pairs with both choices of bandwidth. The maximum fell from 29.40% to 14.60% with the full high-rate model and from 25.19% to 11.80% with the device modal bandwidth. The latter differs from the earlier 10.80% against a shared reference. Full high-rate reference power above device Nyquist reached 1.0812% and 1.0794% respectively. Those fractions describe the reference spectra and do not certify alias rejection at the device rate. The correction remains experimental.

Extract the [two model packs, 312 strikes, high-rate results and scoring scripts](treble-register-compliance.zip) and run `python score_treble.py . rescored.json` in the extracted directory. Compare with `summary.json` for all extrema, missing readings and failures. For independent PCM replay, build `cargo build --release -p moonlight-dsp --example full_keyboard_probe` at 290058f and run `python replay_treble.py PROBE --arm corrected --note 105 --rate 44100 --velocity 24`. Omit the selectors to check every device and high-rate PCM hash. The replay prints the local executable hash and reports differences without replacing the archived evidence.

## Fixed line gain for full-velocity chords

A simultaneous full-velocity chord exposed clipping in the original development pack. The older allocator test plays velocity 0.65 for 256 frames. That case remains covered. A new test plays velocity 1 at both rates, with the 88 key events simultaneous or spread over eight frames under sustain. The original simultaneous 44.1 kHz run failed at 1.423516 in the first block.

The [registered comparison](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7657737041) also includes a same-frame pedal flood, the lab score and three full chords spaced 120 ms apart. The two rates each contribute seven line files. An overload counts each channel sample outside [−1, 1]. The interpolated peak uses 4× polyphase interpolation with a Kaiser window (β = 8.6) and is a diagnostic estimate.

| Rate | Original overloaded samples | Original max sample | Original interpolated peak | v2 interpolated peak | v2 overloads |
| --- | ---: | ---: | ---: | ---: | ---: |
| 44.1 kHz | 348 | 1.89735 | 1.89895 | 0.94947 | 0 |
| 48 kHz | 383 | 1.86052 | 1.86054 | 0.93027 | 0 |

The eight-frame spread set both maxima. `development-88-v2` halves both linear readout gains, from 0.022 to 0.011 for strings and 1.2 to 0.6 for the board. Every measured float in the 14 line renders equals **one half** of the original. The shipped generator replayed all 14 candidate PCM hashes exactly. Five pack variants changed only their identifier and these two readout fields. The treble tuning correction still requires an exact base-pack hash. Its measured input and three offsets are unchanged.

The 0.98 bound reserves 0.02 for the optional mechanical pickup in these scenes. Arbitrary packs and unrestricted repeated input still require independent checks. Virtual microphones have a separate signal path. Four of the 12 original full-chord microphone files exceeded unity. The untrimmed inside spaced pair reached 2.71959 at 48 kHz.

Extract [the two packs, scripts, scores and signal measurements](line-headroom.zip). With NumPy, SciPy and SoundFile installed, run `python headroom.py ORIGINAL_RENDERER generated-control.mlpiano gestures.events.csv repeat` using the release renderer at 16e6a79. Then run `python verify_line.py CURRENT_RENDERER full-keyboard.mlpiano gestures.events.csv headroom.json checked.json` with the updated renderer. Compare the per-file hashes with `verified.json`. The pack and event inputs use LF endings. The four-times interpolated peaks and float hashes precede PCM16 conversion.

## Distributed hammer stiffness and the weak midrange

The [first trial](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7655148288) broadens the earlier parallel spring transition from MIDI 96–106 to 60–84. The [second trial](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7656486681) moves the same two-octave transition down to 36–60. Both use the archived static-compliance pack with the original line gains. The added spring has stiffness `x² (3 − 2x) m (π f)²` for normalized progress `x` clamped to [0, 1], authored hammer mass `m` and target frequency `f`. This is an engineering trial. The shipped hammer law remains unchanged.

Both grids use 44.1 and 48 kHz and MIDI velocities 1, 12, 24, 48, 64, 80, 96, 120 and 127. Each has 882 freshly rendered one-second strikes. The 60–84 trial agrees on all 36 unchanged PCM controls from the earlier study. For the second trial, all 18 repeated MIDI 84 hashes agree. Its combined 36–108 report uses 882 new rows and 432 existing rows from MIDI 85–108, whose hammer coefficients were checked for equality.

| Comparison | Pitch estimates within one cent | Non-increasing velocity steps | Neighboring-key held RMS change |
| --- | ---: | ---: | ---: |
| Original 96–106 transition on the earlier six-velocity treble grid | 154/156 | 5/130 | −10.135 to +17.176 dB |
| 60–84 transition on those same cases | 156/156 | 0/130 | −1.050 to +0.734 dB |
| 60–84 transition on C4–C6 | 450/450 | 0/400 | −3.711 to +2.913 dB |
| 36–60 transition on C4–C6 | 450/450 | 0/400 | −0.676 to +0.108 dB |
| 36–60 transition on C2–C8 | 1,314/1,314 | 0/1,168 | −1.281 to +1.214 dB |

At 48 kHz and velocity 1, MIDI 70 went from 20.826 dB below C4 to 2.310 dB below it. The largest remaining step in the combined grid is the drop from MIDI 49 to 50 at velocity 1. Every strike in the combined grid had one contact. Peak force reached 137.29 N, the largest absolute balance residual was 5.28 × 10⁻¹³ J or less and the largest measured pitch error was 0.748 cents or less. These sparse velocity checks cannot certify adjacent MIDI velocity continuity or alias rejection.

### Matched recordings for the first transition

The [recording comparison](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7655537182) uses 63 dry calibration events from Beici Liang's [QMUL Disklavier dataset](https://doi.org/10.5281/zenodo.3242149), CC BY 4.0. All score hashes and all 30 unchanged waveforms through C4 matched. The same +13.1082923 dB model gain anchored C4/80 early hold throughout. The following central readings use the other 33 strikes. Decay is relative to each strike's own early hold. Step error compares the two velocity increments at each pitch against the recording. Each pair of values gives the original 96–106 transition followed by 60–84.

| Window from attack | Mean absolute level error (dB) | Mean absolute decay error (dB) | Median centroid ratio | Mean absolute velocity-step error (dB) |
| --- | ---: | ---: | ---: | ---: |
| 20–100 ms | 5.589 → 5.094 | 2.954 → 2.866 | 0.989 → 0.992 | 2.692 → 3.438 |
| 100–250 ms | 5.210 → 4.808 | 0 → 0 | 0.993 → 0.995 | 2.717 → 3.306 |
| 540–720 ms | 7.600 → 7.826 | 8.730 → 8.813 | 0.985 → 0.985 | 4.650 → 2.882 |
| 1,250–1,400 ms | 7.978 → 6.961 | 8.557 → 8.457 | 0.996 → 0.996 | 6.483 → 4.299 |

Across three attack detectors and three shifts the same level-error directions remained. For MIDI 104/49, the central attack error improved from −3.87 to −0.60 dB, while the late hold went from +4.06 to +7.57 dB. MIDI 96/96 remained +21.29 dB high in late hold. The level and velocity-step regressions remain open.

Extract [the two grids, packs, original controls, derived measurements and scoring scripts](felt-transition-scan.zip). In the extracted directory run the following commands. Compare the outputs with `broad/summary.json` and `low/summary.json`. The replay command checks seven selected audio hashes using the release `full_keyboard_probe` example built at 290058f. Add `--all` for all 1,764 renders.

```sh
python broad/score_broad.py broad treble broad-check.json --dry reference-disklavier-scale.json dry-scale
python low/score_low.py low broad treble low-check.json
python replay_transitions.py PROBE
```

The 63-strike comparison can be regenerated with `dry-scale/compare_scale_model.py` and `dry-scale/score_scale_model.py` following the earlier dry-scale study. The archive contains derived features and hashes only for the recording. The archived paths in its acquisition command document the original run.

### Recorded scale after moving the transition to C2–C4

The [lower transition check](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7657996316) repeats the 63 dry calibration performances from [Liang’s Disklavier dataset](https://doi.org/10.5281/zenodo.3242149) (CC BY 4.0). The first and second trials move the transition from MIDI 60–84 to MIDI 36–60. All 63 score hashes matched. The 30 strikes outside the affected interval matched in audio too. C4 now changes, so both the original +13.108292 dB common gain and a fresh C4/80 early-hold match (+13.215730 dB for the lower trial) are reported.

Central mean absolute errors for the 33 affected performances follow. The step error compares the recorded and modeled change from 49 to 80 or from 80 to 96 at the same key. The first trial uses the same gain under both conventions.

| Time after attack | First level (dB) | Lower, common gain (dB) | Lower, matched gain (dB) | Relative to early hold (dB) | Step error (dB) | Median centroid ratio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 20–100 ms | 5.198 | 5.148 | 5.067 | 1.275 → 1.275 | 1.343 → 1.324 | 0.453 → 0.453 |
| 100–250 ms | 4.594 | 4.543 | 4.462 | Anchor | 1.485 → 1.463 | 0.526 → 0.525 |
| 540–720 ms | 3.792 | 3.834 | 3.837 | 4.549 → 4.556 | 1.475 → 1.491 | 0.571 → 0.570 |
| 1,250–1,400 ms | 3.756 | 3.785 | 3.821 | 6.055 → 6.062 | 1.876 → 1.707 | 0.502 → 0.502 |

With the common gain, the 63-strike errors changed from 6.022 to 5.996, 5.763 to 5.736, 6.345 to 6.367 and 5.418 to 5.434 dB in the same order. Both gain conventions and the pooled nine landmark/shift choices retain the two early improvements and two late regressions. At velocity 96, the signed tail errors at MIDI 48, 52, 68 and 72 were +0.136, +3.063, +6.755 and +1.986 dB. The largest affected tail excess grew from +19.760 to +19.833 dB at MIDI 80/96. The MIDI 96/96 late-hold excess remained +21.286 dB. No step reversed direction in this three-velocity comparison. The weak-note continuity improvement alone does not justify changing the default pack.

Extract [the lower recordings comparison](lower-recordings.zip) and [the earlier grids](felt-transition-scan.zip) into the same directory. Run `python low/score_lower_dry.py . recheck.json` there. Compare with `low/dry-summary.json`. The earlier replay command also applies to this trial using `low/low-felt.mlpiano` with `dry-scale/compare_scale_model.py`. These outputs contain measurements and digests only for the recorded piano.

## Digital headroom for the microphone pair

The original microphone output reached 2.720 at the inside position on a full-keyboard strike. Changing the two line gains left the microphone path unchanged. The [geometry study](https://github.com/winter-loo/moonlight-piano/issues/17#issuecomment-7657852898) extended that control to the performer and audience positions and three close pairs 5 cm above the strip, at x = −0.4, 0 and +0.4 m. Each position used spaced omnis and XY cardioids. The 88 keys sounded at maximum velocity with sustain down, simultaneously or spread across eight frames. An inside three-strike gesture, the lab score and a move from inside towards the performer completed 30 cases per rate.

The loudest condition was the simultaneous strike with spaced omnis at x = −0.4 m. A common factor of 1/8 left four cases at or above the 0.98 ceiling. A factor of 1/16 reduced the outside-pack XY control (25 N/m) to 0.007319 and 0.007313, below the existing 0.01 signal check. Both failures remain in the archive. The [follow-up](https://github.com/winter-loo/moonlight-piano/issues/17#issuecomment-7657989071) fixed one sensitivity of 3/32 for both channels at every position. The engine multiplies the float32 pressure reading once, after propagation and pickup. The digital output has no dynamic gain or limiter. Earlier pressure-domain comparisons in this file use the original units.

| Rate | Original peak | Samples over full scale, both channels | New peak | 4× interpolated peak | New samples over full scale |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 44.1 kHz | 8.856797 | 195,302 | 0.830325 | 0.830534 | 0 |
| 48 kHz | 8.858724 | 212,518 | 0.830505 | 0.830596 | 0 |

All 60 new stereo files equal the old float32 samples multiplied by 3/32 and rounded to float32. First arrivals matched throughout. Compared with the unscaled controls, rounding changed the mono fold by at most 1.477 × 10⁻⁹ dB and correlation by at most 5.397 × 10⁻¹⁰. The inside XY comparison peaked at 0.010978 and 0.010970. Native, scalar WASM and SIMD128 passed the existing bundled, external and microphone checks at both rates and 64- and 512-frame blocks. Both WASM paths agreed exactly. These are finite stress cases. Coverage of lid diffraction, cabinet radiation, independent spatial measurements and real-time operation is still open.

Extract the [measurements, failures, scores, packs and scripts](microphone-headroom.zip) into a clean directory. Use release builds of `moonlight-render` at 16e6a79 (ORIGINAL, optional action disabled), 9209c5a (LINE) and 01d2c45 (UPDATED). Run with NumPy, SciPy and SoundFile. Use fresh file names so the resumable scripts cannot reuse earlier rows.

```sh
python pressure_compare.py ORIGINAL generated-control.mlpiano gestures.events.csv original-run.json
python pressure_lab.py LINE full-keyboard.mlpiano gestures.events.csv lab-run.json
python verify_pressure.py ORIGINAL generated-control.mlpiano gestures.events.csv original-run.json scales-run.json
python verify_pressure.py UPDATED generated-control.mlpiano gestures.events.csv original-run.json comparison-run.json --scaled-reference scales-run.json
```

The last command checks every sample hash, both arrival times, both stereo statistics and both peak estimates. Executable hashes depend on the build. The previous line pack stays fixed throughout the 60-case comparison to isolate the microphone conversion.

## Two free partials per solver pass

The [registered trial](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7659566216) failed on scalar WebAssembly. It keeps all four substeps. Each of two adjacent partials occupies a separate lane. Polarization sums within a partial and partial sums for energy, loss, hammer position, pickup and bridge velocity stay in the original order. The odd tail follows the ordinary free path. The hammer contact path stays unchanged.

The [reproduction archive](paired-partials.zip) includes the patch against `bb82a42`, registration, native and Web drivers, hashes, raw pairs and summary. On the shared Windows i7-10510U using Rust 1.82 release builds and Node 24.14, all 16 native renders agreed within scene on stereo float WAV and energy CSV bytes. The six Web comparisons each agreed across both arms on their complete stereo stream. The physics test checks exact final states and all four energies and losses at 44.1 and 48 kHz over two, four and six polarizations.

| Scene at 48 kHz | Build | Median paired CPU ratio | Median paired elapsed ratio |
| --- | --- | ---: | ---: |
| Silent receiver and struck keys | Native | 0.8660 | — |
| Full keyboard and sustain | Native | 0.8519 | — |
| Dense strikes | WASM scalar | 1.0758 | 1.0940 |
| Dense strikes | WASM SIMD128 | 0.9557 | 0.8633 |
| Damper and width changes | WASM scalar | 1.0527 | 1.1828 |
| Damper and width changes | WASM SIMD128 | 1.0125 | 1.0497 |
| Silent | WASM scalar | 0.9358 | 1.0168 |
| Silent | WASM SIMD128 | 0.9312 | 0.9927 |

Ratios are candidate divided by control within alternating pairs. Native process CPU and Web elapsed time were the registered decision variables. Each native row had four pairs, each Web row six after warmup. CPU on Web measures the current thread. The scalar dense and control-change elapsed medians missed their limits. Keep the portable solver. On native the candidate still needed at least 6.89 s of process CPU to render 0.50 s of sound. These comparisons do not certify callback deadlines.

To repeat, build `moonlight-offline` and `moonlight-wasm` from the pinned source and then with the archived patch. Use `--release` and the `wasm32-unknown-unknown` target for Web, first with default flags and then with `RUSTFLAGS="-C target-feature=+simd128"`. In the archive directory use the following filenames. The model path must refer to the pinned development keyboard.

```sh
python check_resting.py reference.exe paired.exe /path/to/full-keyboard.mlpiano native.json
for scene in dense crossing silent; do
  for build in scalar simd; do
    node interleave.mjs reference-$build.wasm paired-$build.wasm "$scene" > "$scene-$build.json"
  done
done
python pair_summary.py .
```

### x86-64 specialization

The [second registration](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7659756388) limits paired motion to x86-64. All other targets, including WebAssembly, keep the existing path. The [second archive](x86-paired-partials.zip) contains the complete patch, driver, summaries and 32 native runs. Pairs alternate order. Each native run rendered half a second with the inside XY pair, block size 128 and seed 17. Both rates used the same event frame numbers.

| Rate | Scene | Original median CPU, s | Paired median CPU, s | Median within-pair ratio |
| ---: | --- | ---: | ---: | ---: |
| 44,100 | Silent receiver and struck keys | 7.2109 | 6.5938 | 0.8808 |
| 44,100 | All keys and sustain | 7.6250 | 6.6484 | 0.8716 |
| 48,000 | Silent receiver and struck keys | 8.6406 | 7.2734 | 0.8658 |
| 48,000 | All keys and sustain | 9.0234 | 7.7656 | 0.8414 |

All four ratios passed the 0.95 bound. The stereo float WAV and energy CSV matched byte for byte within each rate and scene. The two WebAssembly checks initially differed by 24 bytes when built from different directories. The binaries embed absolute Rust source paths and those lengths also change memory offsets. After rebuilding in the original source directory with a fresh target directory, both files matched the original bytes, including the code and data sections. The summary retains both sets of hashes. Only the paired CPU comparison passed here. The native CPU times remain far above the realtime target.

To repeat use Rust 1.82 release builds at `bb82a42` before and after `native.patch`, preserving the source directory. Keep a copy of the original model. Run `python compare.py REFERENCE_EXE CANDIDATE_EXE MODEL native-44100.json --rate 44100` and repeat with 48000. Save the original Web builds as `reference-scalar.wasm` and `reference-simd.wasm` and the same-path patched builds as `scalar-matched.wasm` and `simd-matched.wasm`. For the directory diagnostic, rebuild in a second location as `scalar.wasm` and `simd.wasm`. In the directory containing the patch, JSON and all six binaries, run `python native_summary.py . .`.

## Next-port projection during a bridge impulse

The [registered experiment](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7661162479) **failed the timing comparison**. Keep the original board traversal. After updating each board mode for one port, the trial used its new velocity immediately to compute the next port's projection in the original summation order. Only the 88-port path reused the projection.

The differential test passed for 13 and 88 ports at both rates, including a short sweep, reset, detached ports, zero impulse and an unstruck receiver. All 32 native runs reproduced the same stereo float and energy files within each setting. The six Web comparisons matched stereo bytes within each build and scene.

| Host and scene | Control median | Trial median | Median paired ratio | Timing condition |
| --- | ---: | ---: | ---: | --- |
| Native 44.1 kHz, silent and struck | 6.156 s | 6.016 s | 0.9425 | Passed |
| Native 44.1 kHz, all keys | 6.273 s | 6.211 s | 0.9754 | Failed |
| Native 48 kHz, silent and struck | 5.688 s | 6.055 s | 1.0579 | Failed |
| Native 48 kHz, all keys | 7.391 s | 7.203 s | 0.9534 | Failed |
| Web scalar, dense | 5.108 s | 5.163 s | 0.9896 | Failed |
| Web SIMD128, dense | 4.243 s | 4.396 s | 1.0609 | Failed |
| Web scalar, silent | 0.101 s | 0.099 s | 0.9800 | Passed |
| Web SIMD128, silent | 0.094 s | 0.098 s | 1.0121 | Passed |
| Web scalar, crossing | 4.815 s | 4.487 s | 0.9466 | Passed |
| Web SIMD128, crossing | 4.411 s | 4.454 s | 1.0418 | Passed |

Native measurements use process CPU per 0.5 s render, four alternating pairs. Web measurements use elapsed time in Node per 8,192 frames at 48 kHz after warmup, six alternating pairs. The paired ratio is computed within each pair before taking the median. Native and dense Web ratios had to fall below 0.95. Other ratios could not exceed 1.05. Additional offline renders were running on the shared laptop. This comparison cannot establish device performance.

Extract the [patch, plan, drivers, observations and scorer](board-projection.zip) and run `python score_board.py` there. It writes `score.json` and exits unsuccessfully on the failed timing condition. For fresh measurements, use 30fd205 and Rust 1.82. Build `moonlight-render` and the scalar and SIMD128 WebAssembly modules in release mode before and after applying `board.patch` at the same source path. Run `cargo test --release -p moonlight-physics --lib port_sweep_matches_each_sequential_exchange_and_board_step` on the candidate. Put the binaries named in `builds.json` beside the archived scripts, plan and patch in a fresh directory, without previous result files. Run `python run_board.py PATH_TO_ORIGINAL_PACK` on Windows with Rust 1.82 active and Node 24, followed by the scorer.

## Sustain command timing on the original 88-key model

The [registered test](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7657070627) used the following inputs. The [frozen replay and independent audit](pedal-timing-replay.zip) compare 290058f against the [measured timing grid at a1aade4](https://github.com/winter-loo/moonlight-piano/blob/a1aade4a0f5d8f161e202df92e7b2ecfc99b48d7/docs/audio/evidence/disklavier-timing.zip). These are calibration observations from Beici Liang, [Dataset for Analysing Effects of Piano Pedalling Techniques](https://doi.org/10.5281/zenodo.3242149), 2019, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The archive contains derived measurements, scripts and the development pack. The gain revision on this branch is later than the tested build.

Each contrast subtracts a pedal command 500 ms before the key from a command at the strike or 500 ms later. All three commands precede key release at +1 s. The key stays down during the delayed command, so these data cannot measure repedalling after release. Both model and recording use four fixed windows. For the last three columns we subtract the corresponding early contrast to remove the initial difference. Entries are mean absolute model-minus-recording errors at the central clock in dB. Each row includes 63 pairs, with all flags retained.

| CC64 | Delay (ms) | Flagged | Early level | Held | After key off | Before pedal up |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | 0 | 31 | 0.482 | 1.924 | 3.758 | 4.601 |
| 64 | 500 | 31 | 0.608 | 1.495 | 4.648 | 5.951 |
| 96 | 0 | 9 | 0.422 | 0.652 | 0.641 | 1.197 |
| 96 | 500 | 7 | 1.671 | 3.921 | 3.231 | 3.378 |
| 127 | 0 | 7 | 0.510 | 0.633 | 0.717 | 1.019 |
| 127 | 500 | 7 | 1.665 | 3.716 | 3.000 | 3.685 |

At full depth the delayed command had very little effect on the model's early-relative level before pedal lift. Across the 51 keys and velocities with dampers the median measured change was −2.826 dB, versus +0.001 dB in the model. The 12 undamped cases also varied in the recording (median +1.231 dB). Differences between takes, excitation, capture and timing can contribute. The data do not isolate an error in damper travel.

In the registered C2/C4/C7 group at velocity 96, delayed full pedal had 2.319 dB mean absolute error in the same window. C4 alone measured −4.533 dB against +0.004 dB predicted. The largest absolute error for this window and command across the full grid was 12.840 dB at MIDI 100, velocity 49. At CC64=64 the synchronous error reached 33.099 dB at MIDI 100, velocity 80, with an off-clock baseline. All 48 suspect or missing recorded onsets and 92 affected contrasts remain in the source and results. The ±25 ms shifts describe sensitivity within a take. They are not independent repetitions or perceptual tolerances.

The replay checked 567 pedal gestures and 63 dry controls, including the final 15 renders resumed from the verified checkpoint. All 189 delayed cases matched their dry PCM prefix bit for bit. The independent calculation reproduced all 9,072 source contrast values exactly and checked 32,976 comparison fields with a maximum difference of 8.89 × 10⁻¹⁶ dB or less. No tuning or release decision follows from the prefix check.

Extract both archives in a fresh directory. From there run the following commands with Python 3.11 or later. The audit verifies the frozen identities and levels without decoding audio again.

```sh
python score_timing.py reference-disklavier-timing.json model.json generated-control.mlpiano replay_timing.py rescored.json
python audit_timing.py reference-disklavier-timing.json model.json --comparison rescored.json --out independent.json
```

For a new render, build `moonlight-render` in release mode at 290058f. Use the Python analysis tools and dependencies from a1aade4 on `PYTHONPATH`. Run `python replay_timing.py PATH_TO_RENDERER generated-control.mlpiano fresh.json --workers 2` and score the new file instead of `model.json`. The independent frozen-run audit requires the archived Windows executable digest. Keep regenerated identities and reports separate. The replay archive SHA-256 is `bc42c68a96baf620d08c0bc9baea229766b59c6dc3196614dcda3125b8669a27`.

### Pedal depth at a fixed command time

The [secondary analysis](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7661825374) reuses this calibration material. It changes the comparison axis to depth. For each observation subtract the held level at 0.65–0.90 s from that at 1.65–1.90 s, then subtract the full-pedal result from the partial-pedal result. This controls for a level difference already present before the key was released. All 378 comparisons are retained, 49 with at least one recorded timing flag. The overlap with the previous analysis precludes treating them as new evidence from another session.

| CC64 | Command relative to strike (ms) | Flagged damped cases / 51 | Damped recorded median (dB) | Model median (dB) | Damped MAE (dB) | Undamped MAE (dB) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | −500 | 29 | −7.188 | −26.080 | 20.244 | 6.946 |
| 64 | 0 | 1 | −7.688 | −26.080 | 18.003 | 3.393 |
| 64 | 500 | 0 | −11.459 | −26.080 | 15.818 | 4.259 |
| 96 | −500 | 12 | −0.001 | 0.000 | 0.271 | 1.926 |
| 96 | 0 | 1 | +0.035 | 0.000 | 0.312 | 3.558 |
| 96 | 500 | 0 | −0.036 | 0.000 | 0.415 | 1.632 |

For delayed half pedal, held-minus-early MAE on the damped notes was 1.267 dB. After key release the error in the first held-relative window was 4.145 dB and grew to 15.818 dB before pedal lift. This points to excessive partial contact loss after release. On the model, CC64=96 and 127 had identical levels in all measured windows and shifts, even though none of the 189 complete WAV digests matched. Both commands move beyond this pack's clearance of 0.75. The three delayed velocity-96 controls had mean absolute errors of 9.608 dB at 64 and 0.069 dB at 96 before pedal lift. Undamped variation and the absence of measured displacement limit any inference about the action.

Extract [the secondary archive](pedal-depth.zip) beside the timing files. Run `python depth.py reference-disklavier-timing.json model.json generated-control.mlpiano fresh-depth.json` there. The report retains individual results, timing flags, extremes, and shifts. The archived calculation uses frozen inputs and does not authorize a parameter change.

### Quadratic damper contact trial

The [registered calibration check](https://github.com/winter-loo/moonlight-piano/issues/13#issuecomment-7661848894) used the V2 pack at d32e98c for both arms. The [archive](overlap-trial.zip) contains the one-line change, exact pack, trial plan, replay, unrounded results and scoring code. The renderer applied an extra factor of overlap to the loss rate on dampers with explicit clearance. No source change from this trial ships in the engine.

With a delayed pedal command, compare CC64=64 with 127 after subtracting the held level at each depth. The table gives mean absolute error in dB for all seven damped key and velocity pairs. No selected recording had an attack flag. The two undamped pairs remain separate in the results.

| Window | Shift (ms) | Control | Trial | Worse pairs / 7 |
| --- | ---: | ---: | ---: | ---: |
| After key release | −25 | 4.528 | 7.343 | 5 |
| After key release | 0 | 4.444 | 7.545 | 5 |
| After key release | +25 | 4.241 | 7.548 | 5 |
| Before pedal lift | −25 | 13.655 | 6.578 | 2 |
| Before pedal lift | 0 | 14.497 | 6.075 | 2 |
| Before pedal lift | +25 | 15.390 | 5.676 | 1 |

The late window improved at all placements. The early window worsened at all three. Across arms, 21 of 27 pre-pedal prefixes differed, all 27 pre-release prefixes differed, and none of the 18 complete CC64=96 or 127 stereo streams matched. These 66 guard failures overlap. Together with the three early errors they reject this trial. Within each arm all nine pre-pedal prefixes agreed across the three future depths. The loss law runs whenever a damper moves through the contact region, including the initial key opening and movement of other dampers on the coupled board. Equal rates at the endpoints cannot ensure equal sound in transit.

Extract this archive beside `reference-disklavier-timing.json` from [the recorded timing analysis at a1aade4](https://github.com/winter-loo/moonlight-piano/blob/a1aade4/docs/audio/evidence/disklavier-timing.zip). Run `python score_overlap.py reference-disklavier-timing.json trial.json rescored.json` with a fresh output name. Exit 1 after writing 54 contrasts and 69 failed checks is expected. The archive SHA-256 is `914071172c5dc7b65dec109f55c4e8904a8d26a1750e2efa508b26092f254fea`.

For a fresh replay, use a clean copy of d32e98c. Run `cargo build --offline --release -p moonlight-offline --bin moonlight-render`, save the executable as `control`, apply `overlap.patch` with Git, rebuild and save as `candidate` (both with the .exe extension on Windows). Place both beside the scripts in a new directory with the patch and pack, leaving archived JSON files separate. Put the a1aade4 analysis tools on `PYTHONPATH`, install their Python dependencies, and run `python overlap_replay.py` followed by the scorer above. The output pins the new executable hashes. The timing shifts share one recording and cannot establish perceptual equivalence.

## Receiver-band contrast on the 88-key development model

[Results](receiver-contrast.json) and [script](receiver_contrast.py) use the f5e52c1 release renderer and the receiver estimator from main at 32b2b66. Each of 16 fresh processes renders 1.5 s of stereo float audio. The silent hold begins at 20 ms and lasts through the observation. The driver is struck at 100 ms and released at 350 ms, pedal up. Between paired renders only the silent hold changes. The measurement spans 0.75–1.45 s with a periodic Hann window and ±5 Hz around the receiver's equal-tempered fundamental. Separate windows displaced by ±5 ms show timing sensitivity.

| Driver → receiver | Held minus resting level, dB | Level of waveform difference, dBFS |
| --- | ---: | ---: |
| C4 → C5, disconnected | 0 | Identical samples |
| C4 → C5 | −0.118 | −120.06 |
| C3 → C4 | −0.063 | −124.74 |
| G3 → D5 | +41.618 | −161.04 |

Central window at 48 kHz. The 44.1 kHz level changes agree within 0.003 dB. In the last row the resting level is about −203 dBFS. Its large relative increase leaves a very small absolute signal. Subtracting two band levels measures the change in total pickup energy in that band. Subtracting the waveforms before measuring isolates the change in the coupled output, including phase changes. Neither quantity identifies the energy of a single string or establishes audibility.

A separate short 48 kHz Rust test checks C5 directly. With C5 held silently it receives no hammer input or contact. Only the connected board transfers energy after the C4 strike. All observations are synthetic development evidence. A matched acoustic recording is still required.

From the repository root with the pinned analyzer commit available in Git history and the acoustic Python dependencies installed, use a fresh output path. On Windows append .exe to the renderer name. The recorded pack hash covers Windows CRLF bytes. The script hash uses LF.

~~~sh
cargo test --release -p moonlight-dsp --test sympathetic
cargo build --release -p moonlight-offline
python docs/audio/evidence/full-keyboard/receiver_contrast.py target/release/moonlight-render receiver-run.json
~~~

## Opt-in felt and radiation experiment

[Measurements](radiation-trial.json) compare the unchanged development-88-v2 pack with a [separate generated pack](../../../../fixtures/physical-keyboard/radiation_trial.py). Only the trial changes. Its cubic stiffness multiplier is 16 up through C4 and returns to 1 by C6 with a smoothstep in log space. The damping coefficient scales by the multiplier to the power 3/4. The direct pickup weights order n by 0.8 n / sqrt(1 + (n/7)^4), emphasizing higher orders before rolling off. This is an empirical velocity readout, without a measured acoustic radiation transfer function. The strings, board modes, dampers and solver are unchanged.

| C4 velocity | Power centroid (Hz) | Power ≥1 kHz (%) | Released minus held (dB) |
| --- | ---: | ---: | ---: |
| 49 | 265 / 516 / 579 | 0.0028 / 9.48 / 18.69 | −28.00 / −28.00 / −27.76 |
| 80 | 274 / 584 / 651 | 0.0159 / 15.75 / 24.69 | −28.05 / −28.28 / −29.31 |
| 96 | 279 / 603 / 676 | 0.0383 / 17.20 / 26.81 | −28.07 / −28.36 / −28.04 |

Each cell gives baseline / trial / recording. The source is Beici Liang, [Dataset for Analysing Effects of Piano Pedalling Techniques](https://doi.org/10.5281/zenodo.3242149), Zenodo (2019), CC BY 4.0. Derived measurements use the dry isolated and repetition recordings from the acoustic registry. The first 400 ms uses a symmetric Hann window and summed stereo FFT power through native Nyquist (44.1 kHz recording, 48 kHz render). The isolated strikes supply recorded spectra. The first strike in each dry repetition sequence supplies the release comparison and the model events. Off at frame 19300 with release velocity 85. Subtract stereo RMS levels at 100–250 ms from 540–720 ms, relative to recorded acoustic onset or model note-on. The central time alignment uses one take per velocity. Timing, instrument and pickup differences remain.

The initial direct/board gains of 0.0055/2.4 failed the 0.98 peak check at about 2.36. At 0.001375/0.6 the dry v96 release was −25.25 dB. With 0.001375/0.34 the worst absolute release deviation across the three velocities is 1.02 dB. At v96 the baseline still matches that release more closely. All four 60 ms pedal-down bursts (88 simultaneous or distributed across eight frames, velocity 127, 44.1 and 48 kHz) now peak below 0.59. These short checks do not bound later peaks. High-band energy remains low on all three strikes. C4 informed the changes and provides no independent validation of other notes, pedal response, or perceptual equivalence.

From the repository root, install the acoustic Python dependencies and populate both registered QMUL sources under `work/acoustic-data/raw`. With a fresh output name, run the following. On Windows use the renderer with its .exe suffix. The measurements used the f5e52c1 release renderer. The generator checks the LF-normalized baseline hash and refuses to overwrite a file.

~~~sh
cargo build --offline --release -p moonlight-offline --bin moonlight-render
python fixtures/physical-keyboard/radiation_trial.py --output voice.mlpiano
python -m tools.acoustics.radiation_trial --renderer target/release/moonlight-render --trial voice.mlpiano --output trial.json
python -m unittest discover -s tests/acoustics -p test_radiation_trial.py
~~~

## Asymmetric unison decay experiment

[Rendered evidence](unison-decay.json) · [Analysis](../../../../tools/acoustics/unison_decay.py) · [Pack generator](../../../../fixtures/physical-keyboard/radiation_trial.py)

The control is the previous **radiation trial** from edd2f50. The new opt-in pack changes only the instrument identifier and the detuning of three-string notes (MIDI 52–108). For nominal offsets (−d, 0, d) in cents, add (s, −2s, s) times d and multiply by r. This preserves the mean in cents within rounding. At s = 0.12 and r = 0.62 the two gaps are 0.64 and 1.36 times the new half-span. The physical keyboard default is unchanged.

The idealized sum of three equal-amplitude sinusoids spaced by Δf has an envelope proportional to 1 + 2 cos(2πΔf t). For the old C4 fourth partial the nominal spacing is about 0.69 Hz, predicting a null near 0.48 s. Coupling, unequal losses and dispersion affect the actual dip. The direct pickup sums multiple string velocities coherently.

Selection used MIDI 52, 60 and 72 at velocity 96. At central alignment the mean absolute error across both bands and all four late windows was 3.62 dB for the control. The (s, r) trials (0.1, 1), (0.2, 1), (−0.2, 1), (0.12, 0.3) and (0.12, 0.62) gave 3.07, 2.45, 2.47, 3.14 and 2.18 dB. The last was frozen before testing the other notes. The holdouts are specific to this experiment. Earlier keyboard work may have used these recordings.

| Group | Lower bound 0.5 × f0, control → trial | Lower bound 3.5 × f0, control → trial |
| --- | ---: | ---: |
| Selection | 2.29 → 1.75 | 4.95 → 2.61 |
| Held-out MIDI 56, 64, 68, 76, 80, 84 at v96 | 6.98 → 6.02 | 5.98 → 4.83 |
| C4 at v49 and v80 | 1.52 → 1.88 | 4.05 → 1.98 |

Each cell is mean absolute error in dB relative to Beici Liang's [QMUL Disklavier dry master](https://doi.org/10.5281/zenodo.3242149), CC BY 4.0. For each strike use equal-tempered f0 and an exclusive upper bound of 10.5 × f0 in both bands. Sum stereo channel powers from symmetric Hann FFTs normalized by window length times window energy. Reference each band's 400–600, 700–900, 1000–1200 and 1250–1400 ms levels to its own 100–250 ms level. Use the central scale onset detector on dry recordings and MIDI note-on on renders. All windows precede key release. Repeat with the windows moved together by ±5 ms. The JSON stores rows in shift order, columns in band order and individual strikes at zero shift. Each render is an isolated 1.46 s hold at 48 kHz with 128-frame blocks. The master is 44.1 kHz. One take per gesture and a single instrument limit the conclusions.

The six-note average fell for both bands at all three alignments. Individually the upper band worsened on MIDI 56, 80 and 84. MIDI 80 still has 14.02 dB upper-band error. The two extra C4 velocities regressed in the wider band. The separate dry C4 release check from the preceding section increased from 1.02 to 1.78 dB maximum absolute error. The four all-key burst peaks remained below 0.59.

**Adverse observation.** Play dry C4 v96 with a 0.5 s lead-in, 8 s hold and release velocity 64. Project each channel on 4 × 261.625565 Hz with a 200 ms symmetric Hann window every 10 ms and sum squared magnitudes. Relative to the mean power for centers at 100–250 ms after note-on, the first prominent dip moved from −20.5 dB at 0.45 s to −39.2 dB at 0.66 s. This is a local cancellation in a single partial. Its timing alone cannot establish a beat rate. Even with improved aggregate decay the trial is unsuitable as a replacement. Short diagnostic runs redistributing the outer strings' inverse decay ratios by ±35% of the three-string mean reduced this dip but increased error in one of the two bands in either direction. No loss changes were adopted.

Run with the same renderer and sources as above, including the verified dry master. Use fresh output paths. The last command repeats the release and burst checks against development-88-v2, so compare the trial column to the preceding section's trial column.

~~~sh
python fixtures/physical-keyboard/radiation_trial.py --output radiation.mlpiano
python fixtures/physical-keyboard/radiation_trial.py --unison --output unison.mlpiano
python -m tools.acoustics.unison_decay --renderer target/release/moonlight-render --baseline radiation.mlpiano --trial unison.mlpiano --output decay.json
python -m tools.acoustics.radiation_trial --renderer target/release/moonlight-render --trial unison.mlpiano --output checks.json
python -m unittest discover -s tests/acoustics -p test_unison_decay.py
~~~

## Direct pickup polarity at the bridge

[Probe results](bridge-pickup.json) · [Measurement code](../../../../tools/acoustics/bridge_pickup.py) · [Pack generator](../../../../fixtures/physical-keyboard/radiation_trial.py)

The preceding asymmetric unison trial is the control. The new 88-key pack opts into `direct_pickup=bridge-slope-v1`. At initialization this multiplies each radiating partial's direct output by its existing signed bridge shape. Even orders reverse, odd orders retain their sign and contact-only modes stay silent. The mechanical projection and its reciprocal impulse already use this convention. The model still validates unsigned magnitudes and keeps the previous pickup for packs without the field. The microphone-only path bypasses the direct mix. Older binaries will reject the new field. Use a renderer built from this change.

**Readout check.** For each of nine strikes, compare three fresh one-second renders at 48 kHz with seed 17. The third pack has only odd orders in the direct pickup and its board pickup gain is zero. All three keep the complete mechanics. Every recorded board-side attachment velocity (88 ports, float32), board mode velocity (14 modes, float64) and mechanics report had the same bytes across arms. Rebuild the board term B by applying the pack's stereo weights and gain to its modal velocities. With control M and odd-only O, the predicted signed mix is 2(O + B) − M. The maximum sample error was 6.64 × 10⁻¹⁰ or less across the nine cases. The script allows four float32 epsilons times the largest signal peak.

The JSON reports the board/direct power ratio and the mixed power divided by the sum of component powers in dB. The second value includes the interference cross term. This measures output interaction in a specific digital mix. The recorded piano has no synchronized bridge phase labels.

| C4 v96 | Control board/direct | Control interference | Signed interference |
| --- | ---: | ---: | ---: |
| 0–50 ms | −28.66 | +0.03 | −0.004 |
| 100–250 ms | −16.70 | +0.45 | −0.20 |
| 400–600 ms | −13.37 | +0.91 | −0.63 |
| 800–950 ms | −5.48 | +1.56 | −0.15 |

**Recorded comparison.** The probe releases at 750 ms with release velocity 0.6. Only the first three windows enter the dry comparison. The fourth is a model-only release diagnostic. Use the [QMUL Disklavier dry master](https://doi.org/10.5281/zenodo.3242149) by Beici Liang, Zenodo (2019), CC BY 4.0. Align at the central scale-detector onset on the recording and at note-on on the render with silence before it. Each case gets equal weight. Shift the three windows together by −5, 0 and +5 ms. Levels use stereo mean square. Attack crest uses the maximum absolute channel sample relative to stereo RMS.

| Mean absolute error vs recording, central alignment | Control | Signed |
| --- | ---: | ---: |
| 0–50 ms minus 100–250 ms | 1.84 dB | 1.90 dB |
| 0–50 ms crest | 1.93 dB | 2.10 dB |
| 400–600 ms minus 100–250 ms | 1.84 dB | 2.05 dB |

The attack crest ordering reverses at +5 ms. Treat the small differences cautiously. For the eight-second C4 hold described above, the first fourth-partial dip remains at 0.66 s and −39.2 dB to the displayed precision. Reversing all three strings together at a given order preserves the cancellation within that order. The 60 ms all-key burst maximum fell from 0.5894 to 0.0748 across the four rate/spread cases, but this phase-sensitive peak is a poor proxy for musical sound. The new pickup remains an experimental control.

Run from the repository root with the acoustic dependencies and verified dry master in place. Append .exe on Windows. The probe writes temporary traces and deletes them when each comparison completes. Use a fresh JSON path.

~~~sh
cargo test --release -p moonlight-model -p moonlight-dsp --lib bridge_slope_pickup
cargo build --release -p moonlight-dsp --example full_keyboard_probe
python fixtures/physical-keyboard/radiation_trial.py --unison --output previous.mlpiano
python fixtures/physical-keyboard/radiation_trial.py --bridge-pickup --output bridge.mlpiano
python -m tools.acoustics.bridge_pickup --probe target/release/examples/full_keyboard_probe --original previous.mlpiano --signed bridge.mlpiano --output bridge-pickup-run.json
python -m unittest discover -s tests/acoustics -p test_bridge_pickup.py
~~~

## Polarized sustain and board response

[Long C4 and silent receiver](resonance-decay.json) · [Two-band check](resonance-bands.json) · [Previous release](bridge-release.json) · [Revised release](resonance-release.json)

The opt-in pack `development-88-resonance-v2` starts from the bridge pickup above. It changes the physical coefficients at load time. The default development pack, direct and board gains, bridge spring, hammer, dampers, output processing and real-time code are unchanged.

* For key n, use u = x²(3−2x), with x the minimum of (n−36)/16 and (90−n)/18 clamped to [0,1]. Across MIDI 52–72 the polarization separation in cents triples, the secondary decay time doubles, the reciprocal bridge axis rotates by 15 degrees and the within-key dissipative port resistance halves. In the transitions the factors are 1+2u, 1+u, an offset of 15u degrees and 1−u/2. These are engineering choices. The projected motion of the two axes changes both interference and losses.
* For all keys, halve the 14 modal masses at fixed natural frequencies and reduce board T60s to 65% of the control. The solver derives the corresponding modal stiffness and resistance. Halving the mass alone increases the response to an impulse. The soundboard still participates in reciprocal coupling on every step.

### Sustaining a dry note

At 48 kHz, hold MIDI 60 at velocity 96 from 0.50 to 8.50 seconds without pedal. Each cell is a stereo power change in dB from 100–300 ms after note-on, using 200 ms centered windows. Replaying the two model packs independently reproduced the listening renders' float WAV hashes.

| Time after note-on | 1 s | 2 s | 3 s | 4 s | 5 s | 6 s | 7 s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bridge pickup | −14.7 | −23.3 | −35.5 | −49.0 | −54.0 | −68.2 | −69.2 |
| Resonance v2 | −13.7 | −20.0 | −23.4 | −28.0 | −39.6 | −36.3 | −41.8 |

Mean change over the seven centers from 1.5 to 4.5 s at half-second intervals was +11.43 dB (+11.42 to +11.44 with ±5 ms shifts). Linear fits in dB at the half-second centers from 0.5–2 and 2–7.5 seconds gave −10.90 and −9.16 dB/s for the control, −8.89 and −4.40 dB/s for the trial. These describe the mixed signal. The dip around 5 s and subsequent recovery remain visible. A sum of beating partials can also change local slopes.

Four C4 library observations span −23.8 to −31.1 dB at 4 s and −24.2 to −35.7 dB at 6 s. Alignment uses the first 5 ms block within 40 dB of the peak block's RMS. The registered sources are Alexander Holm's Salamander Grand Piano layers 1 and 16 (CC BY 3.0) and two Princeton bitKlavier Grand layer 8 views ([piano bar](https://doi.org/10.34770/r75s-9j74), [house ORTF](https://doi.org/10.34770/5d16-w750), CC BY 4.0). The JSON retains credits and asset hashes. The two views share an instrument. These levels lack matched velocity, release and pickup conditions.

### Release and transfer

A first parameter set with the same string changes and half board mass retained the original board T60s. Its three dry release errors exceeded 3 dB. Even doubling the C4 damper strength left a worst error of 3.38 dB. Instead, with the initial damper, scaling all board T60s by 0.85, 0.75 and 0.65 gave worst errors of 2.97, 1.78 and 0.96 dB. The last setting was chosen on these three strikes. See the earlier felt trial for the 100–250 and 540–720 ms windows and the Beici Liang QMUL Disklavier attribution.

| Released minus held, dB | v49 | v80 | v96 |
| --- | ---: | ---: | ---: |
| Recorded | −27.76 | −29.31 | −28.04 |
| Bridge pickup | −28.50 | −29.16 | −29.35 |
| Initial resonance | −24.18 | −24.59 | −24.71 |
| Resonance v2 | −27.59 | −28.68 | −29.00 |

For the silent-key pair, hold C5 silently from 20 ms in one arm and leave it at rest in the other. Strike C4 at 100 ms and release it at 350 ms. Compare the stereo mean square of the sample difference from 0.75–1.45 s to the resting arm's 0.15–0.30 s driver level. Disconnecting the board gave identical samples throughout in both packs. With coupling the relative residual increased from −78.74 to −75.99 dB. The difference includes all changes to the mixed waveform. This full-band check has a different reference from the earlier narrow-band measurement. It cannot establish audibility or attribute the output to one string.

Against the same QMUL dry master and alignment procedure as the unison study, the mean absolute error for the six reserved pitches fell from 6.02 to 5.18 dB in the wide band and 4.83 to 4.75 dB in the upper band. Both improved at all three alignments. For the three selection pitches the corresponding figures were 1.76 to 1.34 and 2.60 to 2.79 dB. For C4 at the two other velocities they were 1.96 to 0.70 and 1.98 to 2.19 dB. The upper-band regressions and small six-note change limit the result. The four 60 ms all-key pedal bursts peaked at 0.07184 or below. This evidence supports a listening trial only. Real-time certification and perceptual acceptance remain open.

### Reproduction

From the repository root use the acoustic Python environment and verified assets above in `work/acoustic-data/raw`. Choose fresh output paths. On Windows append .exe to the binary. In the two release reports, compare the **trial** columns because the baseline in each is the original development-88-v2 pack.

~~~sh
cargo build --offline --release -p moonlight-offline --bin moonlight-render
python fixtures/physical-keyboard/radiation_trial.py --bridge-pickup --output bridge.mlpiano
python fixtures/physical-keyboard/radiation_trial.py --resonance --output resonance.mlpiano
python -m tools.acoustics.resonance_decay --renderer target/release/moonlight-render --baseline bridge.mlpiano --trial resonance.mlpiano --output sustain.json
python -m tools.acoustics.unison_decay --renderer target/release/moonlight-render --baseline bridge.mlpiano --trial resonance.mlpiano --output bands.json
python -m tools.acoustics.radiation_trial --renderer target/release/moonlight-render --trial bridge.mlpiano --output previous-release.json
python -m tools.acoustics.radiation_trial --renderer target/release/moonlight-render --trial resonance.mlpiano --output revised-release.json
python -m unittest discover -s tests/acoustics -p test_resonance_decay.py
~~~

## Hammer contact and frequency-dependent board radiation

[Measurements, scores and attribution](attack-radiation.zip) cover the resonance pack above (F), the combined trial (G) and its second pickup and contact balance (H). The shipping defaults are unchanged. **Keep both trials experimental.** H moderates the hard-strike peak, but interpolation, upper-band decay and tuning still fail checks.

### Signal paths

* The felt experiment changes stiffness, dissipation and strike position along the keyboard. The board experiment changes the relative string and board pickup and adds 198 reciprocally coupled bending modes from 58 to 5060 Hz to the original 14. The spacing increases above 1080 Hz. The loss factor varies around 0.026 and the spatial wave number scales with the square root of frequency. See [Boutillon and Ege on soundboard mobility](https://arxiv.org/pdf/1305.3057) and [Chabassier, Chaigne and Joly on piano modelling](https://www.numdam.org/item/M2AN_2014__48_5_1241_0/) for the physical context. The geometry, numerical values and microphone projections here are engineering choices.
* Combining the two also increases the bass partial count from 16 to 24, tapering to 16 by MIDI 54, and changes treble sustain and damper strength. The original courses, polarizations, unison and bridge port settings remain in place. This combination has more changes than the two individual controls. Only the `without-contact-radiation` control isolates the contact readout in G.
* The optional keyboard row `hammer_radiation_mode=frequencyHz,t60Seconds,left,right,shape21,...,shape108` represents one damped contact-pressure response. At load time each of at most 64 rows must meet the frequency guard, a T60 of 0.001–1 s, signed pickup magnitudes up to 0.001 and signed key projections up to 1. The trials use 40 rows spanning 65–9972 Hz. The two existing microphone capture paths continue to observe the shared board alone.
* Per sample, average each hammer's contact force over the solver substeps, including zero-force substeps. Sum the projected forces to get F for each row. With σ = ln(1000)/T60 and ω = 2πf, advance z to exp((−σ+iω)/rate) × (z + F). The velocity scaled by sample rate is Re(z) − σ Im(z)/ω. Its first difference times the signed stereo gains gives the pressure contribution. The sample duration in the contact impulse cancels the time denominator in the acceleration. The observer adds no impulse or work to the mechanics. It responds to recontacts and overlapping keys and resets with the instrument.

The checked-in CSV fixes a single stereo projection per extra mode shared by all keys. It was selected offline using 125 ms of model velocities at velocity 80 across the keyboard. The bounded optimization used energy, spectral and spatial smoothness costs. H also constrains early energy, the first four partial regions, adjacent mono levels and stereo width. The two fits reached their iteration caps (120 and 210). No convergence claim is made. Rescaling each mode's entire spatial vector and pickups by the same factor and its mass by the factor squared preserves reciprocal mobility. H multiplies G's direct pickup by 0.79, reduces the high contact slope exponent from 1.90 to 1.35 and lowers its roll-off frequency from 5600 to 4650 Hz. Both contact bands share the measured force. There is no added attack sample, noise, limiter or room effect.

### Registered dry strikes

Source credit goes to Beici Liang, [Dataset for Analysing Effects of Piano Pedalling Techniques](https://doi.org/10.5281/zenodo.3242149), Zenodo (2019), CC BY 4.0. The licensed dry master and event list are verified before analysis. Each row uses velocities 49, 80 and 96. Recordings use the measured onset from the scale analysis at 44.1 kHz. The independent 48 kHz model renders start at note-on. Measure 0–50, 100–250 and 400–600 ms, shifting every window by −5, 0 and +5 ms. The model has exact silence before note-on. Recorded pre-onset samples are retained.

The table shows mean absolute error at the center alignment. Spectra sum Hann-windowed stereo power over 20 Hz to 10 kHz. Band distance is half the L1 distance between power shares with internal cuts at 500, 1000, 2000 and 4000 Hz. A smaller value means less power differs between bands. Rise time spans the first 1% and 50% crossings of the 125 ms peak in 1 ms power blocks. Partial error averages the available first four bands centered at multiples of the equal-tempered fundamental with a half-fundamental radius. The archive retains all shifts and individual readings.

| Notes and arm | Attack band distance | Attack centroid, Hz | Rise, ms | Attack partials, dB | Body band distance |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development F | 0.172 | 136.8 | 7.10 | 5.07 | 0.133 |
| Felt only | 0.133 | 92.3 | 6.86 | 4.55 | 0.116 |
| Board and pickup only | 0.191 | 102.4 | 5.24 | 4.97 | 0.085 |
| G without contact readout | 0.121 | 82.8 | 6.71 | 4.72 | 0.056 |
| Development G | 0.120 | 86.5 | 5.19 | 4.79 | 0.056 |
| Development H | 0.113 | 65.8 | 5.14 | 3.99 | 0.067 |
| Interpolation F | 0.154 | 84.4 | 6.22 | 3.56 | 0.102 |
| Interpolation G | 0.230 | 154.3 | 5.44 | 5.72 | 0.178 |
| Interpolation H | 0.203 | 128.4 | 4.17 | 4.18 | 0.161 |
| Ends F | 0.281 | 483.4 | 9.21 | 8.92 | 0.228 |
| Ends G | 0.234 | 265.4 | 5.63 | 6.95 | 0.165 |
| Ends H | 0.258 | 246.9 | 5.33 | 6.78 | 0.161 |

The development notes are 36, 44, 52, 60, 68, 76 and 84. Interpolation uses 40, 48, 56, 64, 72 and 80. The ends are 24, 28, 32, 88, 92, 96, 100 and 104. The last two groups were inspected after G was frozen and are regression checks for H. All belong to the calibration material. At −5 ms G narrowly beats H on development attack band distance (0.111 vs 0.112). F beats both on the interpolation group at every shift. H's attack centroid, averaged across the three velocities, is about 233 Hz low at MIDI 64 and 256 Hz low at MIDI 72. The sealed test set was not used.

### Peak, balance and sustain checks

* `anchor.csv` and `probe.csv` run for 13.3 and 16.5 s at 48 kHz with 128-frame blocks. Apply one eight-note anchor gain per pack. G reached +1.20 dBFS at an initial −29 LUFS anchor target. Lowering the **entire** set to −32 LUFS gave F, G and H gains of +30.860, +33.122 and +32.985 dB. For each C4 strike start at 0.5, 2, 3.5 and 5 s, interpolate the first 6000 PCM24 frames using `scipy.signal.resample_poly(x, 4, 1, axis=0)` and find the largest absolute sample across channels. At velocity 120 the estimated peaks were −6.30, −1.80 and −7.95 dBFS at 1.71, 0.41 and 32.34 ms. These are windowed 4× estimates. The listening gain must never be applied to the raw full-key stress test.
* Five C4 library views in `cross-check.json` give a descriptive 6.5–12.1 dB range for the 0–50 ms sample peak above 100–250 ms RMS. Align to the first 1 ms block within 40 dB of the maximum block over 825 ms, padding missing pre-roll with zero. At velocity 120 G and H give 17.9 and 12.2 dB. At 64 they give 11.9 and 13.0 dB. The files include different placements on shared instruments and lack matched velocity. Their range is unsuitable as an acceptance threshold.
* From the first 125 ms at velocity 80, the largest step in stereo RMS between neighboring keys was 1.20, 1.46 and 1.04 dB for F, G and H. Maximum loss when folding to (L+R)/2 was 0.35, 2.51 and 1.51 dB. This checks level only. It cannot certify register timbre or tuning.
* Repeat the preceding C4 sustain and silent receiver protocols. At 4 s, F, G and H were −27.99, −27.48 and −29.22 dB. H falls to −40.23 dB at 5 s and recovers to −37.22 dB at 6 s. The disconnected pair is sample-identical in all three. The connected residuals are −75.99, −72.08 and −72.58 dB relative to the driver. Audibility is unresolved.
* The first pass at the H pickup with G's damper had a 3.24 dB worst release error. After testing two nearby settings, the central damper multiplier was changed from 0.746 to 0.668 of F. The worst C4 release error across the three calibration velocities is 0.96 dB for G and 1.22 dB for H. Four raw full-key, full-pedal bursts per pack at 44.1 and 48 kHz peak at 0.735 and 0.414 respectively, below 0.98. The release files use the stock baseline. The other comparisons use F.
* For the six-note group from the two-band decay check above, the wide and upper band errors were 5.18/4.75 dB for F, 4.21/5.69 for G and 3.97/5.78 for H. Both trials fail the requirement for improvement in both bands at all shifts. These results do not justify replacing F. Real-time operation and perceptual equivalence remain open.

### H at high velocity

At velocity 120 the dominant fundamental of MIDI 84 is 1.235 cents flat at both 44.1 and 48 kHz. MIDI 60 and 108 stay within one cent. Against a separate 4× render, the common-band relative RMS errors for 60, 84 and 108 were 0.1380, 0.0262 and 0.1591 at 44.1 kHz, then 0.1268, 0.0241 and 0.1407 at 48 kHz. Restricting the 4× model to the device's partial band reduced the MIDI 108 errors to 0.1234 and 0.1190. The unrestricted reference fractions of power above the device Nyquist at that key were 0.000328 and 0.000117. A waveform residual includes integration and mechanical bandwidth differences. These six comparisons leave alias safety open. The full data are in `balanced-oversampling.json`.

### Reproduction

Build the release renderer as above and use fresh paths. The attack command generates the three controls internally. For the remaining four checks repeat the loop with both packs as shown. The example uses a POSIX shell and the repository acoustic Python environment.

~~~sh
cargo build --release -p moonlight-dsp --example full_keyboard_probe
renderer=target/release/moonlight-render
probe=target/release/examples/full_keyboard_probe
python fixtures/physical-keyboard/radiation_trial.py --resonance --output F.mlpiano
python -m tools.acoustics.attack_trial --renderer "$renderer" --jobs 2 --output attack.json
for arm in combined balanced
do
  python fixtures/physical-keyboard/attack_trial.py --variant "$arm" --output "$arm.mlpiano"
  python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-release.json"
  python -m tools.acoustics.resonance_decay --renderer "$renderer" --baseline F.mlpiano --trial "$arm.mlpiano" --output "$arm-decay.json"
  python -m tools.acoustics.unison_decay --renderer "$renderer" --baseline F.mlpiano --trial "$arm.mlpiano" --output "$arm-bands.json"
  python -m tools.acoustics.keyboard_balance --probe "$probe" --baseline F.mlpiano --trial "$arm.mlpiano" --output "$arm-balance.json"
done
python scripts/review-full-keyboard.py --notes 60 84 108 --velocities 120 --reference --matched-band --model balanced.mlpiano --output work/attack-over
python -m unittest discover -s tests/acoustics -p test_attack_trial.py
~~~

## Light touch, readout timing and shared stereo voicing

[Touch and voicing measurements](touch-and-voicing.zip) compare the balanced (H), touch (I), midpoint (J) and voicing (K2) trials. All use the same key and course counts. None changes the default instrument. The 39 dry strikes on the 13 development and interpolation pitches are now **calibration data** for K2. The 24 previously inspected end-register strikes provide a regression check. Source and licence are the same Beici Liang dataset credited above. No listening reference is used for the fit.

### Separating the changes

* I adds a linear spring at light felt compression. Its stiffness approaches the hammer mass times (π × fundamental frequency)² by MIDI 78, with another 25% increase toward the top. This sets a half-period for the undamped linear term against a rigid stop. The existing nonlinear force still acts. I also moves the middle strike line away from the seventh partial node, changes the center damper multiplier from 0.668 to 0.650 and applies the checked-in unloaded tuning offsets.
* J changes only the board observer. The optional full-keyboard row `board_pickup=midpoint-velocity-v1` samples velocity at the midpoint of the free step after the bridge impulse. Modal evolution and the bridge work calculation are unchanged. In the C4 release test the 3.1–3.5 s residual fell from −142.92 to −202.22 dBFS at 44.1 kHz and from −139.40 to −212.32 at 48 kHz. This is a numerical check. Both residuals were already extremely small.
* K2 uses J with one shared pair of signed gains per added board and contact mode. The offline fit used modal velocity and contact-pressure traces, stereo projections, attack and body spectra, the change between them, level steps across 88 keys at velocity 80, and a regularization cost. Two bounded optimization passes ran for 130 and 195 iterations. The CSV freezes the result. Where the projection exceeds the pickup limit, divide its two gains and all 88 port shapes by the same factor and the mass by its square. This preserves port mobility. No gain depends on the MIDI velocity or the playing note.

### Measurements and limitations

At 48 kHz, repeat the registered nine velocities on C2, C4 and C6 using one −32 LUFS anchor gain per arm. The C6 body level step from velocity 8 to 16 was 0.19 dB for H and 1.96 dB for I. The step from 32 to 48 was 18.01 and 4.31 dB respectively. All three body ladders increased at every step for both arms at each alignment. The 88-key velocity-80 scan found nine H fundamentals outside one cent, with a 6.70-cent maximum. All 88 passed in I. Including 32 additional I checks at velocities 24 and 120 and both rates, the worst error was 0.721 cent. **K2 failed** the one-cent check at MIDI 33 in a 17-note spot scan.

For each strike take the signed fall in spectral centroid from 0–50 to 100–250 ms. The table lists mean absolute error in this fall against the dry recording, followed by mean attack band distance. Each cell uses the center alignment. The archive includes both 5 ms shifts.

| Group | H, Hz / distance | I, Hz / distance | J, Hz / distance | K2, Hz / distance |
| --- | ---: | ---: | ---: | ---: |
| Development | 89.81 / .113 | 107.44 / .140 | 104.76 / .144 | 46.95 / .061 |
| Interpolation | 87.71 / .203 | 103.85 / .195 | 106.18 / .211 | 60.80 / .087 |
| Ends | 180.84 / .258 | 197.65 / .273 | 199.35 / .289 | 197.30 / .283 |

The end-register checks favor H. Development rise-time error also increased from 5.14 to 7.57 ms in K2. The largest adjacent stereo RMS step fell from 1.04 to 0.78 dB, while the mean step rose from 0.298 to 0.361 dB. The maximum fold-down loss fell from 1.51 to 1.29 dB. The anchored velocity-120 C4 peak reached −6.90 dBFS with 4× interpolation.

| Trial | Signed C4 release error at velocities 49 / 80 / 96, dB | Largest raw burst peak |
| --- | ---: | ---: |
| I | +1.253 / +0.562 / −1.403 | .41044 |
| J | +0.640 / −0.071 / **−2.037** | .40873 |
| K2 | +1.034 / +1.282 / −0.398 | .33026 |

J fails the 2 dB release bound. All four burst configurations per trial remain below 0.98. For the six-note decay regression, the wide / upper errors were 3.97 / 5.78 dB for H, 3.76 / 5.52 for I and 3.61 / 5.70 for K2. I improves on H at every shift in both bands. At +5 ms K2 gives 5.7024 dB against 5.6886 for H in the upper band and fails that requirement.

In the receiver probe, press C5 silently at 20 ms in one take, strike C4 at 100 ms in both, then release C4 at 450 ms. Compare the sample difference at 750–1450 ms to the 150–300 ms resting-control level. Apply an 18 Hz fourth-order causal Butterworth high-pass before measuring audio. Also record the unfiltered receiver string energy and work every 96 frames. With the board disconnected both takes are sample-identical and the receiver gains zero energy. Connected, the peak energy on the silently held key is −68.70 dB relative to hammer input in both J and K2. The audio differences are −70.09 and −72.15 dB. Changing the observer can change the difference signal without increasing energy transfer. This experiment uses a later release and different filtering from the earlier silent-key check.

These results leave tuning, register consistency, real-time certification and perceptual acceptance open.

### Reproduction

Use the renderer and full-keyboard probe from the previous section and a fresh directory for each run. The examples use the repository root. Build H as `balanced.mlpiano` as above. The individual output files must not already exist.

~~~sh
cargo build --release -p moonlight-dsp --example receiver_probe
python fixtures/physical-keyboard/touch_trial.py --output touch.mlpiano
python fixtures/physical-keyboard/touch_trial.py --midpoint --output midpoint.mlpiano
python fixtures/physical-keyboard/voicing_trial.py --output voicing.mlpiano
python -m tools.acoustics.board_readout --renderer "$renderer" --output board-readout.json
for arm in touch midpoint voicing
do
  python -m tools.acoustics.attack_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-attack.json"
  python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-release.json"
done
for arm in touch voicing
do
  python -m tools.acoustics.keyboard_balance --probe "$probe" --baseline balanced.mlpiano --trial "$arm.mlpiano" --output "$arm-balance.json"
  python -m tools.acoustics.unison_decay --renderer "$renderer" --baseline balanced.mlpiano --trial "$arm.mlpiano" --output "$arm-bands.json"
done
for arm in midpoint voicing
do
  python -m tools.acoustics.receiver_transfer --probe target/release/examples/receiver_probe --pack "$arm.mlpiano" --output "$arm-receiver.json"
done
python -m tools.acoustics.listening_replay gain-anchor.mid --rate 48000 --output anchor.csv
python -m tools.acoustics.listening_replay touch.mid --rate 48000 --output touch.csv
for arm in balanced touch
do
  "$renderer" --model "$arm.mlpiano" --events anchor.csv --sample-rate 48000 --block-size 128 --duration 13.3 --float-reference --output-dir "$arm-anchor"
  "$renderer" --model "$arm.mlpiano" --events touch.csv --sample-rate 48000 --block-size 128 --duration 41 --float-reference --output-dir "$arm-touch"
  python -m tools.acoustics.touch_ladder --anchor "$arm-anchor/keyboard-float.wav" --touch "$arm-touch/keyboard-float.wav" --output "$arm-ladder.json"
  python scripts/review-full-keyboard.py --rates 48000 --velocities 80 --model "$arm.mlpiano" --output "work/$arm-88"
done
python scripts/review-full-keyboard.py --notes 32 33 34 60 78 84 96 108 --velocities 24 120 --model touch.mlpiano --output work/touch-spot
python scripts/review-full-keyboard.py --notes 21 32 33 36 45 48 50 55 60 64 72 76 80 84 96 104 108 --rates 48000 --velocities 80 --model voicing.mlpiano --output work/voicing-spot
python -m unittest discover -s tests/acoustics -p test_voicing_evidence.py
~~~

## Register-dependent bridge springs and passive transfer

[Bridge measurements](bridge-loading.zip) compare the K2 voicing above with three opt-in trials. The default pack is unchanged. The generator uses no recorded audio at runtime.

* An optional `board_port_stiffness_profile_n_per_m` specifies one positive spring stiffness per key, A0 through C8. The parser rejects a simultaneous scalar stiffness. Repeating the old scalar in all 88 positions reproduces its output.
* For radiating partial order `n`, `board_slope_limit=L` multiplies the alternating bridge projection by `n / sqrt(1 + (n² − 1)/L²)`. The same projection enters the bridge velocity, reaction and inverse mass. The direct pickup remains independent. The first partial stays at unity, contact-only modes stay isolated, and the default L of one preserves all earlier projections.
* W0 uses L = 4. For the sum of course masses M and the design fundamental f, let D = M (2πf)². Each spring is min(400, 50 + 0.012 D) N/m. A first-order load estimate and a smooth register correction adjust the unloaded tuning. A common board pickup trim and a frequency curve control the additional output. W35 increases the central damper coefficient by 35% with tapered edges. W1 adds tuning offsets to W35.

The initial 48 kHz velocity-80 scan had 26 of 88 keys outside one cent. A0 was 3.943 cents flat. [Tuning corrections](../../../../fixtures/physical-keyboard/bridge-tuning.json) freeze the negative of each error larger than 0.45 cents in magnitude, rounded to 0.001 cent, for 36 keys. The digest covers the ordered MIDI note and signed error pairs. The repeated scan measures the effect of that correction on the calibration keys. A further 18 keys at velocities 24 and 120 at both 44.1 and 48 kHz exercise rate and velocity sensitivity.

All 160 W1 measurements resolved within one cent. The largest absolute deviation was 0.4681 cents on MIDI 34 at velocity 24 and 48 kHz. The largest system energy balance residual in this scan was 5.71 × 10⁻¹³ J or less.

The silent-key test uses the earlier 450 ms release, an unfiltered mechanical trace, and a separate, high-passed stereo difference. The table shows the central alignment. Each connected test measures the maximum energy on the silently held key relative to hammer input. The last two columns give the RMS difference between the two takes at 750–1450 ms relative to the resting control at 150–300 ms.

| Driver → silent key | K2 energy, dB | W1 energy, dB | K2 difference, dB | W1 difference, dB |
| --- | ---: | ---: | ---: | ---: |
| C4 → C5 | −68.70 | −37.85 | −72.15 | −37.76 |
| C3 → C4 | −70.41 | −48.34 | −77.19 | −49.44 |
| G3 → D5 | −93.90 | −61.49 | −95.63 | −57.23 |

Both the receiver energy and the output difference increased on all three intervals. Disconnecting the board yields identical sample streams and zero receiver energy for each pair on each pack. These tests establish a causal path inside the model. The magnitude still needs an independent recorded reference.

The stronger transfer has costs. With C4 held at velocity 96 and no pedal, the level at 4 s relative to 0.2 s falls from −27.38 dB in K2 to **−42.31 dB** in W1. The largest adjacent stereo step at velocity 80 rises from 0.78 to **2.72 dB** between MIDI 46 and 47. The maximum mono loss rises from 1.29 to 1.52 dB. W35 and W1 both pass the separate 2 dB dry C4 release check. At velocities 49, 80 and 96 their signed errors in dB are (+1.724, +1.679, −0.036) and (+1.717, +1.672, −0.043). The largest raw peak across the four full-keyboard bursts is 0.314 for each. The hold and balance regressions keep W1 experimental.

### Reproduction

Build the three release binaries and generate `voicing.mlpiano` as above. The same registered dry masters and raw-data directory are required. The sustain report uses the C4 hold in `resonance_decay`, with 200 ms windows and shifts of −5, 0 and +5 ms. Use the separate receiver probe for the interval table because the older sustain tool uses an earlier release.

~~~sh
for arm in initial damped tuned
do
  python fixtures/physical-keyboard/bridge_trial.py --variant "$arm" --output "$arm.mlpiano"
done
for arm in initial tuned
do
  python scripts/review-full-keyboard.py --model "$arm.mlpiano" --rates 48000 --velocities 80 --output "work/$arm-88"
done
python scripts/review-full-keyboard.py --model tuned.mlpiano --notes 21 24 32 33 34 36 42 48 52 55 60 72 78 84 88 92 96 108 --velocities 24 120 --output work/tuned-spot
python -m tools.acoustics.attack_trial --renderer "$renderer" --trial damped.mlpiano --output damped-attack.json
for arm in damped tuned
do
  python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-release.json"
done
python -m tools.acoustics.keyboard_balance --probe "$probe" --baseline voicing.mlpiano --trial tuned.mlpiano --output tuned-balance.json
python -m tools.acoustics.resonance_decay --renderer "$renderer" --baseline voicing.mlpiano --trial tuned.mlpiano --output hold-comparison.json
for arm in voicing tuned
do
  for pair in 60-72 48-60 55-74
  do
    python -m tools.acoustics.receiver_transfer --probe target/release/examples/receiver_probe --pack "$arm.mlpiano" --driver "${pair%-*}" --receiver "${pair#*-}" --output "$arm-receiver-$pair.json"
  done
done
python -m unittest discover -s tests/acoustics -p 'test_bridge_*.py'
~~~

## Selective decay and loaded partials · development only

[Selective-loss measurements](selective-loss.zip) contain 19 JSON files. The archive identifies the packs and the per-arm executables. The development and interpolation groups, keyboard ends, velocity layers and all eleven decay cases have already informed these trials. Their old group names are retained to reproduce earlier comparisons. None constitutes fresh validation.

### What changed

* **Control (X42)** retains the tuned spring network and revises the middle-register load, damper and string decay. A shared [stereo pickup table](../../../../fixtures/physical-keyboard/sustain-pickups.csv) projects the same 198 added board modes and 40 force-driven modes. Shortening all partials on a string restores a usable C4 sustain curve but loses upper partials too quickly on other keys.
* **Selective (Y0)** allows up to 32 partials in the explicitly extended coupled bass, returns to the independently measured dispersion anchors, and revises the bass felt, string lifetimes and port projections. This comparison spans multiple changes. The optional 88-value `low_order_loss_db_per_s` is nonnegative and bounded at 60. With partial order n starting at one, add L / (1 + (n − 1)⁴) dB/s to 60 / T₆₀ before the existing course and polarization ratios. The fundamental takes the full additional loss, the second half, the third 1/17. No post-render gain envelope is applied.
* **Compensated (R0)** isolates a subsequent loading hypothesis. With explicit unloaded tuning and bridge springs, `bridge_compensation=partial-stiffness-v1` estimates the spring contribution in squared frequency. For radiating order n, the squared unloaded frequency is the nominal stiff-string squared frequency plus (unloaded fundamental² − target fundamental²) × sₙ². Here sₙ is the same normalized slope as the reciprocal bridge port. Modes above the pickup guard only participate in contact and keep their nominal frequencies. This is an approximation to dynamic loading. The X42 and Y0 archive predates this option and neither uses it.

The version-one default pack, single-note renderer capacity, maximum slope limit of 24 and the existing output and solver guards remain unchanged. All new fields are opt-in. The coupled hammer solver uses a fixed 32-entry scratch array.

### Measurements

Dry Disklavier reference by Beici Liang, Queen Mary University of London, [Zenodo 3242149](https://doi.org/10.5281/zenodo.3242149), CC BY 4.0. Each entry below is mean absolute error in dB across four later windows relative to 100–250 ms, averaged across the named strikes. The two bands span 0.5–10.5 and 3.5–10.5 times the key frequency. The table uses the central alignment. The archive also contains ±5 ms results.

| Group | K2 wide / upper | X42 wide / upper | Y0 wide / upper |
| --- | ---: | ---: | ---: |
| MIDI 52, 60, 72 at 96 | 2.64 / 4.04 | 4.78 / 11.13 | 2.48 / 2.13 |
| MIDI 56, 64, 68, 76, 80, 84 at 96 | 3.61 / 5.70 | 7.25 / 23.94 | 3.46 / 2.86 |
| MIDI 60 at 49 and 80 | 2.57 / 2.33 | 4.02 / 1.91 | 4.00 / 2.04 |

Y0 reduces error against K2 in both bands at all three alignments on the six-note group. The lower-velocity C4 wide band still regresses. Across the development strikes, mean absolute attack centroid error rises from 57.46 Hz in X42 to 71.79 Hz in Y0. Body centroid error rises from 39.53 Hz to 103.77 Hz. Improved decay alone is insufficient to select a listening model.

| Same MIDI, 48 kHz unless stated | X42 | Y0 |
| --- | ---: | ---: |
| Held C4 at 96, 4.0 s relative to 0.2 s, dB | −25.45 | −25.35 |
| Dry C4 released-minus-held signed errors, 49 / 80 / 96, dB | +0.65 / +0.95 / −0.75 | +0.77 / +1.05 / −0.64 |
| Largest stereo step between neighbours at 80, dB | 0.93 | 1.05 |
| Largest mono loss, dB | 1.20 | 1.19 |
| Largest raw burst peak, 44.1 and 48 kHz | 0.1903 | 0.2004 |
| C4 → C5 / C3 → C4 / G3 → D5 silent difference, dB | −44.93 / −44.81 / −68.26 | −45.30 / −44.81 / −64.51 |

The receiver test uses the preceding bridge experiment's 150–300 ms reference and 750–1450 ms difference windows. All six disconnected pairs null exactly and carry zero energy into the receiver. The 1-cent fundamental check at velocity 80 covers 18 notes in X42 and all 88 in Y0. The worst Y0 error is 0.6075 cents or less on MIDI 52. These checks do not cover other velocities or establish perceptual agreement.

### Reproduction

Use the same renderer, keyboard probe, receiver probe, licensed raw inputs and K2 `voicing.mlpiano` as above. The level curves in the archive use `resonance_decay.HOLD`, a 9.5 s float render at 48 kHz with 128-frame blocks, and `relative_levels(samples, 24000)`. The attack test renders all 63 strikes separately.

~~~sh
for arm in control selective compensated
do
  python fixtures/physical-keyboard/sustain_trial.py --variant "$arm" --output "$arm.mlpiano"
done
for arm in control selective
do
  python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-release.json"
  python -m tools.acoustics.attack_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-attack.json"
  python -m tools.acoustics.unison_decay --renderer "$renderer" --baseline voicing.mlpiano --trial "$arm.mlpiano" --output "$arm-bands.json"
  python -m tools.acoustics.keyboard_balance --probe "$probe" --baseline voicing.mlpiano --trial "$arm.mlpiano" --output "$arm-balance.json"
  for pair in 60-72 48-60 55-74
  do
    python -m tools.acoustics.receiver_transfer --probe target/release/examples/receiver_probe --pack "$arm.mlpiano" --driver "${pair%-*}" --receiver "${pair#*-}" --output "$arm-receiver-$pair.json"
  done
done
python scripts/review-full-keyboard.py --model control.mlpiano --notes 21 24 32 33 34 36 42 48 52 55 60 72 78 84 88 92 96 108 --rates 48000 --velocities 80 --output work/control-spot
python scripts/review-full-keyboard.py --model selective.mlpiano --rates 48000 --velocities 80 --output work/selective-88
python -m unittest discover -s tests/acoustics -p 'test_sustain_evidence.py'
~~~

## Partial spacing under bridge load

[Paired results and uniform-arm checks](loaded-spacing.zip) include the central comparison and ±5 ms shifts. [The generator](../../../../fixtures/physical-keyboard/loaded_trial.py) adds 24 force-driven pressure modes to the 40 shared by X42 and Y0. All 64 use hammer reaction from the solver. Their signals enter the microphones without feeding back into the bridge. A single [stereo map](../../../../fixtures/physical-keyboard/loaded-pickups.csv) is shared across keys, velocities and both arms. Z13 (`uniform`) applies the same unloaded pitch correction in cents to all partials. R1 (`loaded`) adds only the projected spring correction described above. The measuring tool rejects any other pack difference except the instrument ID.

The earlier 63-strike calibration of Z13 includes all 16 control renders in this study. The new renderer reproduced all 16 control WAV digests exactly. The development group's attack / body centroid errors in Z13 are 48.67 / 58.22 Hz, versus 71.79 / 103.77 Hz in Y0. On the interpolated keys the attack error instead increases from 67.26 to 71.93 Hz. Z13's largest dry C4 release error is 1.03 dB or less. These observations describe Z13 alone.

### Method and result

Play MIDI 24 through 84 in steps of four at velocity 80. Use the same credited dry Disklavier scale. Resample its verified 44.1 kHz strikes to 48 kHz after including 100 ms of pre-onset audio. Sum Hann-windowed stereo power over 100–500 ms with a 131072-point FFT. For orders 1–32 up to 10.5 kHz, choose the strongest local peak near each nominal stiff-string partial. The search radius in Hz is min(0.29 × fundamental, max(0.024 × nominal, 5)). Interpolate in log power. Retain only peaks within 45 cents and within 40 dB of the strongest peak in that window.

Subtract each signal's own fundamental deviation before comparing each higher order with the recording. Match the same orders across all three signals. The mean weights each matched order equally. Missing or weak partials can bias it, so the archive retains every detected peak including unmatched orders. MIDI 32 has no shared fundamental in any window and is excluded from spacing estimates. No pitch correction was applied to the audio.

| Shift | Matched higher orders | Mean absolute cents, Z13 / R1 | At least 10 cents | At least 25 cents |
| ---: | ---: | ---: | ---: | ---: |
| −5 ms | 154 | 15.41 / 6.26 | 96 / 32 | 29 / 6 |
| 0 | 153 | 15.38 / 6.30 | 96 / 32 | 29 / 6 |
| +5 ms | 154 | 15.37 / 6.17 | 97 / 32 | 29 / 6 |

At the central placement, 67 reference peaks are unmatched in Z13 and 47 in R1. The median absolute spacing error falls from 11.98 to 3.40 cents. MIDI 52 still has a mean error of 19.49 cents. MIDI 80 regresses from 0.85 to 1.50 cents. This is a calibration diagnostic on one dry recording per key. It does not replace the 1-cent fundamental gate, a separate test across sample rates and velocities, or human listening.

~~~sh
python fixtures/physical-keyboard/loaded_trial.py --variant uniform --output uniform.mlpiano
python fixtures/physical-keyboard/loaded_trial.py --variant loaded --output loaded.mlpiano
python -m tools.acoustics.partial_spacing --renderer "$renderer" --uniform uniform.mlpiano --loaded loaded.mlpiano --output spacing.json
python -m tools.acoustics.attack_trial --renderer "$renderer" --trial uniform.mlpiano --output uniform-attack.json
python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial uniform.mlpiano --output uniform-release.json
python -m unittest discover -s tests/acoustics -p 'test_partial_spacing.py'
~~~

### Register response and additional low-register anchors

`register-response.zip` contains the R3 stereo projection, B17 dispersion
comparison and the associated measurements. The pack inputs are the CSV
projections and JSON stiffness anchors under `fixtures/physical-keyboard`.
These are development choices. Neither a commercial recording nor an
impulse response from a reference instrument is in the archive.

**Register contour.** Each velocity contributes one relative level observation
per measured key. The median offset over MIDI 40–76 is removed separately
for each velocity. Limit each residual to ±6 dB, smooth with a Gaussian of
5.6 semitones standard deviation, and limit the resulting contour to ±3.7 dB.
It is a fitting target for one fixed stereo projection. There is no per-note
post-gain, sample switch or velocity-specific EQ. All 63 dry strikes, including
the former interpolation and end groups, have informed calibration. The
historical group names in the JSON do not imply an independent evaluation.

Z13 and R3 differ in both spring compensation and radiation weights. Replaying
the 88 keys at velocity 80 and 48 kHz, plus 18 probes at velocities 24 and 120
at each of 44.1 and 48 kHz, yields the following results. The adjacent levels
come from the separate 88-key balance sweep.

| Variant | Outside ±1 cent or unresolved | Worst absolute cents | Largest adjacent stereo / mono step (dB) |
| --- | ---: | ---: | ---: |
| Z13 uniform | 0/160 | 0.6275 | 0.789 / 1.317 |
| R3 register | 0/160 | 0.7542 | 0.955 / 1.425 |
| B17, 18 selected v80 keys only | 0/18 | 0.7218 | unmeasured |

R3 keeps the C4 released-minus-held deviations at +0.62, +1.03 and −0.57 dB
for velocities 49, 80 and 96, with a highest burst sample of 0.2163. The
stereo step increases compared with Z13. Errors at the ends also remain
large. For example, the mean absolute body centroid error there is 276 Hz
for R3 and 254 Hz for Z13. The silent-receiver contrast at C4→C5, C3→C4
and G3→D5 is −46.6, −47.8 and −72.2 dB relative to the driver, respectively.
All three disconnected controls null. No matching real silent-receiver
measurement is available.

**Dispersion only.** B17 keeps R3's observation and changes the stiffness
coefficient B over MIDI 24–55. The source is Beici Liang, [Dataset for
Analysing Effects of Piano Pedalling Techniques](https://doi.org/10.5281/zenodo.3242149),
CC BY 4.0. The earlier 12-order analysis could not qualify MIDI 40, 44
or 48. The new analysis reuses those exact PCM windows. It extends the
series to order 17 and checks each overlapping peak within 0.00001 Hz.
Each fit requires a measured first partial, at least three additional
orders above 12, positive B, R² ≥ 0.95 and a maximum offset from an
integer order below 0.39 times the measured fundamental. All nine
placements per key (three velocities times three placements) must qualify
and the range of their estimates must be less than 10% of the median.
All 27 fits qualified here. The weakest R² was 0.9762. Earlier rejected
12-order fits remain in `recorded-dispersion-surface.zip`.

Use the central velocity-80 estimate for each of the three new anchors.
MIDI 28, 36 and 52 reuse qualified earlier values and now also count as
calibration. Interpolate log B with shape-preserving cubic Hermite curves
within each register, holding the nearest endpoint outside its knots.
The six-key comparison uses identical velocity-80 strikes at 48 kHz.
Compare measured intervals to each signal's own first partial using
`1200 log2(f_j / (j f_1))` before differencing with the recording.
This avoids counting a change of search center as an improvement.

| Window shift | Common higher partials | Mean absolute cents R3 / B17 | ≥10 cents R3 / B17 |
| --- | ---: | ---: | ---: |
| −5 ms | 73 | 7.49 / 2.69 | 18 / 0 |
| 0 | 73 | 7.45 / 2.65 | 18 / 0 |
| +5 ms | 73 | 7.40 / 2.63 | 18 / 0 |

Each placement repeats the peak search with one common B for all three
signals, using R3, B17 and their midpoint in turn. These three shared
searches give the same table. The six R3 float WAV hashes also match the
separately rendered attack sweep. Each arm misses seven reference peaks in
the central window. MIDI 44 regresses from 2.81 to 4.10 cents. No
full-keyboard or release qualification follows from this small B17 set.
P12 (`--variant body`) is a separate R3 pickup experiment. It retains
the original R3 dispersion.

~~~sh
python fixtures/physical-keyboard/loaded_trial.py --variant register --output register.mlpiano
python fixtures/physical-keyboard/register_trial.py --output extended.mlpiano
python -m tools.acoustics.register_dispersion --renderer "$renderer" --control register.mlpiano --trial extended.mlpiano --output dispersion.json
python -m tools.acoustics.attack_trial --renderer "$renderer" --trial register.mlpiano --output register-attack.json
python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial register.mlpiano --output register-release.json
python -m unittest discover -s tests/acoustics -p 'test_register_dispersion.py'
~~~

## Return of a partially lifted damper

[damper-return.zip](damper-return.zip) holds two registered plans, their 258
full-keyboard renders as measurements and digests, and the frozen reference
measurements from [Beici Liang's Disklavier study](https://doi.org/10.5281/zenodo.3242149)
(2019, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). The
analysis used the recordings for calibration. Neither suite is a holdout.

For a coupled key with explicit clearance and a working damper, an optional
`damper_return=note,gap_ratio,coverage` row adds a contact state. The model
distinguishes a closing damper that comes to rest on a partially depressed
pedal from a damper passing the same height on its way to rest. String energy
when the damper settles provides the scale for a dimensionless gap. While the
pedal position is steady, the engine updates the positive loss multiplier
every 64 frames at 44.1 kHz or the nearest equivalent interval. A change
in lift updates it immediately. Partial changes keep the original energy
scale until the damper reaches rest or clears the strings. This is an
independent approximation motivated by [Lehtonen, Askenfelt and Välimäki's
description of part pedaling](https://doi.org/10.1121/1.3162438). Neither
parameter is a measured felt dimension. The default keyboard has no such rows.

### Delayed pedal comparison

At 44.1 kHz and block size 128, depress the pedal 500 ms after the note, lift
the key at 1 s and release the pedal at 2 s. For each observation subtract
the 0.65–0.90 s level from the post-release level, then subtract this result
at CC64 127 from the result at CC64 64. All times are relative to the
attack. Shift all windows together by −25, 0 and +25 ms. Average absolute
differences between modeled and recorded contrasts in dB. The initial
screen checks CC64 96 as an additional unchanged control.

* The initial screen compares the existing keyboard against F2check.
  All 27 control outputs match the earlier overlap trial through their
  audio, PCM, prefix and level records. On the seven damped note/velocity
  pairs, mean error falls from 4.44 to 1.76 dB in the 1.20–1.45 s
  window and from 14.50 to 1.00 dB in the 1.65–1.90 s window at central
  placement. MIDI 84 regresses in the early window at +25 ms.
* The larger grid compares R3 against F2 with only the return profile
  added. It spans MIDI 24 through 88 in steps of four, velocities 49,
  80 and 96 and both pedal depths. All 102 paired signals match before
  key release. All 51 full-pedal pairs match throughout. The largest
  unnormalized absolute sample across the grid is 0.005016.
* Both means improve at all three placements. The table uses the central
  alignment. Counts in parentheses give the number of regressions within
  each group. The velocity rows and register rows partition the same
  51 cases in two ways.

| Group | Cases | 1.20–1.45 s, R3 → F2 | 1.65–1.90 s, R3 → F2 |
| --- | ---: | ---: | ---: |
| All | 51 | 4.76 → 3.48 (22) | 19.80 → 5.17 (2) |
| Velocity 49 | 17 | 5.49 → 4.31 (7) | 21.22 → 6.78 (1) |
| Velocity 80 | 17 | 3.97 → 2.35 (7) | 18.65 → 4.24 (0) |
| Velocity 96 | 17 | 4.81 → 3.78 (8) | 19.53 → 4.50 (1) |
| MIDI 24–47 | 18 | 5.07 → 1.58 (3) | 14.41 → 2.77 (2) |
| MIDI 48–71 | 18 | 2.61 → 2.74 (11) | 16.42 → 3.63 (0) |
| MIDI 72–88 | 15 | 6.96 → 6.65 (8) | 30.33 → 9.91 (0) |

The middle register gets worse immediately after release. At MIDI 72,
velocity 96, the early signed error moves from −0.10 to −3.94 dB. At MIDI
76, velocity 49, the late error still reaches −26.24 dB. The full-pedal
and undamped controls do not establish quality for repedaling or adjacent
pedal depths. The production gate remains open.

### Reproduction

Use an empty output directory for generated files. The reference JSON in
the archive is the prior timing analysis with SHA-256
`e68b942ae951cd59ee450c9bb9dee971a1f8114ab77003388c84f853ffcd0302`.
The test also checks the measurement digests against the earlier archive.

~~~sh
python -m zipfile -e docs/audio/evidence/full-keyboard/damper-return.zip damper-evidence
python -m zipfile -e docs/audio/evidence/full-keyboard/overlap-trial.zip overlap-evidence
python fixtures/physical-keyboard/damper_trial.py --input overlap-evidence/pack.mlpiano --instrument-id development-88-damper-f2check --output screen.mlpiano
python fixtures/physical-keyboard/loaded_trial.py --variant register --output r3.mlpiano
python fixtures/physical-keyboard/damper_trial.py --input r3.mlpiano --instrument-id development-88-damper-f2 --output f2.mlpiano
python -m tools.acoustics.damper_return --renderer "$renderer" --suite screen --reference damper-evidence/reference.json --control overlap-evidence/pack.mlpiano --candidate screen.mlpiano --output screen.json
python -m tools.acoustics.damper_return --renderer "$renderer" --suite grid --reference damper-evidence/reference.json --control r3.mlpiano --candidate f2.mlpiano --output grid.json
python -m unittest discover -s tests/acoustics -p 'test_damper_return.py'
~~~

## Hearing the board and measuring its motion separately

[body-response.zip](body-response.zip) is a calibration record for the F12
development pack. It combines the P12 stereo projection with the F2 damper
profile. R3 in [register-response.zip](register-response.zip) is its
mechanical control for gestures that never settle at a partial pedal stop.

For all 160 native strikes, **the mechanical traces match R3 exactly and
every stereo PCM digest changes**. The dominant pitch stays within 0.630
cent of the target in these checks. The biggest error is +0.6294 cent at
MIDI 52, velocity 24, 44.1 kHz. The body projection changes the balance
of already excited partials. The following contrasts separate what becomes
audible from how much energy reaches a receiving string.

| Played → silently held | R3 difference | F12 difference | F12 receiver energy, resting → held |
| --- | ---: | ---: | ---: |
| C4 → C5 | −46.58 dB | −46.42 dB | −92.03 → −55.09 dB |
| C3 → C4 | −47.75 dB | −44.34 dB | −88.71 → −48.78 dB |
| G3 → D5 | −72.24 dB | −71.83 dB | −124.48 → −83.73 dB |

The first two columns use the pressure difference after release relative
to the played note. The last column uses receiver tail energy relative to
input energy. These have different denominators. Mechanical traces, work
and energy records agree in all twelve rest/held and connected/disconnected
paths across the two packs. Disconnecting the receiver removes the audio
difference in each case. The louder C3 → C4 difference therefore supplies
no evidence of increased physical transfer.

Relative to the 100–300 ms stereo level, dry C4 at four seconds moves from
−27.26 to −23.66 dB. The 88-key 125 ms sweep has a 0.973 dB maximum stereo
step and a **1.517 dB mono step** at MIDI 31 → 32, up from 1.425 dB worst
case in R3. Maximum mono cancellation is 1.297 dB. C4 release errors at
velocities 49, 80 and 96 are +0.675, +1.258 and −0.325 dB. All four 88-key
bursts stay below 0.193 absolute peak.

The trade-off is audible in spectral measures. Against the 63 dry Disklavier
strikes the 0–50 ms centroid mean absolute error increases in each group.
Development rises from 53.9 to 64.1 Hz, interpolation from 79.6 to 114.4 Hz,
and the ends from 164.8 to 212.6 Hz. On the six historical held-out notes
the broad decay-band error rises from 3.27 to 3.38 dB while upper-band error
falls from 2.64 to 2.50 dB. These groups have all been inspected. Keep the
pickup as an experiment with known regressions.

### Reproduction

Use the K2 comparison pack, native executables and licensed inputs described
above. The two scans cover all 88 keys at velocity 80 and 18 additional
positions at velocities 24 and 120 at both host rates. Compare by note,
velocity and rate. For the sustained C4 use the same 9.5 s HOLD trace and
200 ms pressure windows as in the selective decay study.

~~~sh
python fixtures/physical-keyboard/loaded_trial.py --variant body --output p12.mlpiano
python fixtures/physical-keyboard/damper_trial.py --input p12.mlpiano --instrument-id development-88-damper-f12 --output f12.mlpiano
python scripts/review-full-keyboard.py --model f12.mlpiano --rates 48000 --velocities 80 --output work/f12-88
python scripts/review-full-keyboard.py --model f12.mlpiano --notes 21 24 32 33 34 36 42 48 52 55 60 72 78 84 88 92 96 108 --rates 44100 48000 --velocities 24 120 --output work/f12-spots
python -m tools.acoustics.attack_trial --renderer "$renderer" --trial f12.mlpiano --output body-attack.json
python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial f12.mlpiano --output body-release.json
python -m tools.acoustics.unison_decay --renderer "$renderer" --baseline voicing.mlpiano --trial f12.mlpiano --output body-bands.json
python -m tools.acoustics.keyboard_balance --probe "$probe" --baseline voicing.mlpiano --trial f12.mlpiano --output body-balance.json
for pair in 60-72 48-60 55-74
do
  python -m tools.acoustics.receiver_transfer --probe target/release/examples/receiver_probe --pack f12.mlpiano --driver "${pair%-*}" --receiver "${pair#*-}" --output "body-receiver-$pair.json"
done
python -m unittest discover -s tests/acoustics -p 'test_damper_return.py'
~~~

## Three frozen register-decay controls

The [register decay analysis](../../../../tools/acoustics/register_decay.py)
compares pressure trajectories on the standard 88-key offline host with
[Salamander Grand Piano v3 by Alexander Holm](https://github.com/sfzinstruments/SalamanderGrandPiano/tree/3382bf9496bba2486f5ab0de55a264d1dfc38404),
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). All three inputs
were fixed before inspecting these additional layers. The recording set is
inspectable development validation. It shares a piano with the calibration
probes. Any later selection or tuning informed by this study must disclose it.

* **Body (F12)** is the exact pack above.
* **Pressure (LP5)** changes 13 of 64 force-driven modes below 253 Hz.
  It changes their readout, drive weights and selected decay times. This
  feed-forward path has no mechanical feedback.
* **Polarization (LP6)** also scales the frequency difference between the
  two motion directions on each string. It uses 20% of the original
  split across MIDI 57–65 and tapers back to the original at 44 and 78.
  The detuning between the principal string frequencies stays the same.

### Observation rules

Play each of the 30 original pitches A0 through C8 in minor thirds at
velocity 96 with no pedal. Hold for eight seconds. Compare the resulting
48 kHz stereo pressure to layers 3, 8 and 13 at the same pitch. The layer
numbers have no known mapping to MIDI velocity. Report a range across
layers without picking a best match. Unknown strike level, microphone
response and recording release times limit interpretation.

1. Use the event frame for the model. For each recording find the first
   5 ms block within 40 dB of maximum block power. Repeat at 50 and 30 dB.
   Shift all readings together by −5, 0 and +5 ms for each alignment.
   An onset at the left boundary cannot reveal an earlier part of the attack.
2. Measure stereo mean square in 200 ms windows relative to the window
   centered at 0.2 s. Keep all ten readings per alignment. Record attack
   (0–50 ms) and body (100–250 ms) Hann energy centroids and the share
   near the nominal fundamental in the 20 Hz to 10 kHz band as diagnostics.
3. Flag clipped recordings, incomplete windows, zero power, values at or
   below −50 dB relative to the anchor, library readings at or below
   −90 dBFS and those with under 200 ms remaining after the window. These
   are conservative analysis cutoffs. They cannot identify the noise floor
   or distinguish a release from a fade. Do not extrapolate missing tails.
4. For each of the nine later times, report the signed dB distance from
   the central layer range (zero inside). A robust `above` or `below`
   requires separation across all tested placements. An `inside` result
   requires every model placement to fall inside every recording range.
   Other complete observations are `sensitive`. An unavailable anchor or
   reading makes the placement decision `unresolved`. The central statistic
   has a separate count. These descriptive categories do not establish
   listener equivalence.

~~~sh
node scripts/acoustic-data-registry.mjs ingest --source salamander-v3-flac --output work/acoustic-data
for variant in body pressure polarization
do
  python fixtures/physical-keyboard/pressure_trial.py --variant "$variant" --output "$variant.mlpiano"
  python -m tools.acoustics.register_decay --renderer "$renderer" --model "$variant.mlpiano" --output "$variant-decay.json"
done
python -m unittest discover -s tests/acoustics -p 'test_register_decay.py'
~~~

### Frozen results at 48 kHz

`register-decay.zip` contains the protocol, attributed measurements of all
90 recordings and the three reports without duplicate reference data.
The protocol's word “optical” refers to stereo pressure. Each report uses
30 notes × 9 times. The bins count time windows within notes and cannot
be treated as 270 independent performances.

| Trial | Below | Inside | Above | Sensitive | Unresolved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Body | 120 | 7 | 20 | 7 | 116 |
| Pressure | 120 | 7 | 20 | 7 | 116 |
| Polarization | 122 | 6 | 20 | 4 | 118 |

At 2 s, eight of the nine pitches below C3 lie below the recorded range
in all three runs. The median absolute distances from that range are
10.89, 10.89 and 10.89 dB at the central placement. For MIDI 48–71, six
pitches are below and two above in every run. Median distances are 7.25,
7.25 and 7.65 dB. None of the seven pitches from MIDI 90 upward still
has a complete comparison at 2 s. Counting those as matches or losses
would skew the result. These two pressure changes leave the lower-register
shortfall largely intact. Keep these recordings on the development-validation
side of the split and use independent calibration measurements for further
decay work.

## Sub-fundamental pressure during a strike

[pressure-rise.zip](pressure-rise.zip) contains eight JSON files. The three
packs are exactly those defined above. This **calibration** experiment uses
the dry QMUL Disklavier recording. It is separate from the ordinal-layer
validation. Each subband observation is tied by SHA-256 to the matching
whole-strike WAV in the 63-case reports. The body attack and release reports
are in [body-response.zip](body-response.zip). The other two are in this
archive. No waveform or library recording is embedded.

At 14 notes from MIDI 52 to 104 in steps of four, use velocities 49, 80 and
96. Keep 1 s of actual pre-onset recording when resampling from 44.1 to
48 kHz. The model starts at note-on with zero prehistory. Measure stereo
mean square in a 48 ms Hann window, zero-padded to 8192 points. Use bins from
30 Hz up to, but excluding, the smallest of 195 Hz, 0.68 times the nominal
fundamental and 62 Hz below that fundamental. This reduces leakage without
separating physical sources. Reference all levels to 100–250 ms of full-band
stereo. Shift both measurement and reference windows by −5, 0 and +5 ms.

The table shows central mean absolute level errors in dB over five windows
centered at 24, 62, 95, 150 and 225 ms. All three groups improve on this
measure at all three shifts. The last column counts recorded windows more
than 6 dB above the highest power measured at −750, −550, −350 and −150 ms.
The archive retains both summaries. Pre-onset activity can include other
keys or mechanical noise.

| MIDI | Body | Pressure | Polarization | Above background |
| --- | ---: | ---: | ---: | ---: |
| 52–76 | 4.72 | 3.81 | 3.82 | 104 / 105 |
| 80–88 | 7.14 | 5.08 | 5.08 | 45 / 45 |
| 92–104 | 13.68 | 8.67 | 8.67 | 60 / 60 |

There is a tradeoff. On the original 63-case partitions, the central mean
absolute rise-time error increases from 6.00 to 7.33 ms in development and
from 7.39 to 7.78 ms in interpolation for both changes. The ends stay at
8.79 ms. The pressure trial reduces attack centroid error in each partition
but increases fundamental-share error in the first two. The narrowed
polarization split has little effect on subband energy. All three variants
stay inside the 2 dB C4 release and 0.98 burst-peak limits. These measurements
do not qualify a new default, identify sympathetic string energy or establish
perceptual agreement.

~~~sh
for variant in body pressure polarization
do
  python -m tools.acoustics.attack_trial --renderer "$renderer" --trial "$variant.mlpiano" --output "$variant-attack.json"
  python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial "$variant.mlpiano" --output "$variant-release.json"
  python -m tools.acoustics.pressure_rise --renderer "$renderer" --model "$variant.mlpiano" --output "$variant-subband.json"
done
python -m unittest discover -s tests/acoustics -p 'test_pressure_rise.py'
~~~

## Partial contact through the register crossover

[damper-taper.zip](damper-taper.zip) stores the F3 plan and 102 fresh
candidate renders as measurements and digests. The 102 R3 control records
and the hashed QMUL reference are reused from
[damper-return.zip](damper-return.zip). All three models use the same
native renderer, score and gain. The grid was visible during development.
This experiment measures calibration error on a delayed pedal movement.
It cannot validate the timing of a fresh repedal.

F3 varies the felt coverage and the gap along the register using smooth
ramps. It leaves full-pedal PCM, all pre-pedal and all pre-release samples
unchanged on this grid. The half-pedal return changes all 51 damped cases.
The screen also requires unchanged PCM for undamped keys at every depth.
The measured peak across the 102 candidate takes is 0.005016.

| Mean absolute error (dB) | R3 | F2 | F3 | F3 worse than R3 |
| --- | ---: | ---: | ---: | ---: |
| After key release, 1.20–1.45 s | 4.76 | 3.48 | 2.85 | 15 / 51 |
| Before pedal lift, 1.65–1.90 s | 19.80 | 5.17 | 3.76 | 2 / 51 |

All six aggregate errors at −25, 0 and +25 ms are lower than F2.
For MIDI 48–71 the first central error moves from 2.74 to 2.27 dB.
The number of early central regressions against R3 falls from 22 to 15.
All three C4 velocities still regress in that window. The largest remaining
absolute errors at the central placement are on MIDI 80 at velocity 49,
14.47 and 18.68 dB. Keep the tapered profile opt-in.

~~~sh
python -m zipfile -e docs/audio/evidence/full-keyboard/damper-return.zip damper-evidence
python fixtures/physical-keyboard/loaded_trial.py --variant register --output r3.mlpiano
python fixtures/physical-keyboard/damper_trial.py --input r3.mlpiano --variant tapered --instrument-id development-88-damper-f3 --output f3.mlpiano
python -m tools.acoustics.damper_return --renderer "$renderer" --suite grid --reference damper-evidence/reference.json --control r3.mlpiano --candidate f3.mlpiano --output tapered-grid.json
python -m unittest discover -s tests/acoustics -p 'test_damper_return.py'
~~~

## Transfer through the loaded soundboard

[bridge-mobility.zip](bridge-mobility.zip) contains 24 receiver reports
with rest, silent hold and disconnected controls, three release reports,
pickup mean products, two five-strike pitch checks and the input index.
The 88 bridge ports remain active throughout each connected trial. A
two-port screen overstated the benefit at C3. The full layout determines
the measurements below. This is an exploratory engineering comparison.

The [fixture](../../../../fixtures/physical-keyboard/mobility_trial.py)
starts with the body trial (F12). It varies modal mass and port resistance
over smooth frequency and register transitions. U43 and U46 also taper
a reduction of the low-order loss around MIDI 70–76. In the 230–755 Hz
core band, U43 uses 44% of the previous mass, U46 uses 34%. U46 also
shortens modal T60 to 94%, shifts frequency by −0.3% and narrows the
projection span about C4 to 91%, using the same projection for each
direction of energy exchange. Both trials retain all 212 board modes.

U47 changes only the stereo pickup weights of U46 and the instrument
identifier. Its two smooth gain transitions operate on board-mode
frequency. In a preliminary study of 22 strikes the six stereo components
were the direct term, the force-driven radiation and four overlapping
board bands. When measured over the 50–200 ms C3 driver window, the sum
of those six signals has 1.53 dB less power than the sum of their powers.
The archived mean-product matrices include the cross terms. The quadratic
form with the selected weights predicts the three native U47 driver
levels to within 0.0001 dB. All **24 mechanical trace digests** match U46
across six intervals, two key states and two connection states.

The table uses the standard 48 kHz receiver probe. A velocity-96 strike
ends at 350 ms. Open the receiver 80 ms before the strike without firing
its hammer. Compare 650–1350 ms to the same driver with all other dampers
at rest. Mechanical energy uses hammer input as the denominator. The
stereo difference uses the rest-condition driver power after a causal
18 Hz fourth-order high-pass. Each cell gives **driver change / held
receiver energy ratio change / stereo difference ratio change** in dB
relative to F12. No per-note gain is applied.

| Played → silent | Lighter (U43) | Loaded (U46) | Balanced (U47) |
| --- | ---: | ---: | ---: |
| C3 → C4 | −1.02 / +0.04 / −0.53 | −1.83 / +3.10 / +2.80 | −1.41 / +3.10 / +3.68 |
| C4 → C5 | −0.06 / +8.51 / +8.30 | −1.43 / +11.34 / +13.52 | −0.65 / +11.34 / +13.38 |
| G3 → D5 | −0.94 / +13.90 / +12.70 | −1.20 / +15.90 / +16.42 | −0.43 / +15.90 / +16.28 |

U43 weakens the first audio difference and U46 exceeds the 1.5 dB C3 driver
limit. U47 increases both absolute and relative stereo differences across
all three timings. The contrast to a receiver one semitone higher changes
from 37.57 / 50.39 / 43.55 to 24.63 / 46.19 / 45.96 dB. **C3 excitation
is less selective.** All disconnected pairs null exactly and transfer no
receiver energy. Maximum energy error stays below 1e−8 J. U47 signed C4
release errors are +0.83 / +0.81 / −1.00 dB and its largest burst sample
is 0.1983. Neither the driver-normalized readings nor a filtered stereo
difference measure the loudness of an isolated string.

The 1-cent check fails on MIDI 34 in U47. At 48 kHz and velocities 24, 80,
120 and at 44.1 kHz and velocities 24, 120 it reads −1.151 to −1.138 cents.
U48 offsets the unloaded frequency by +1.145 cents, the rounded negative
midrange of those observations. The target stays fixed. Maximum residual
on replay is below 0.125 cents. This five-case correction does not qualify
the full keyboard or transfer the U47 results to U48.

~~~sh
for variant in body lighter loaded balanced bass-correction
do
  generator=mobility_trial.py
  if [ "$variant" = body ]; then generator=pressure_trial.py; fi
  python "fixtures/physical-keyboard/$generator" --variant "$variant" --output "$variant.mlpiano"
  if [ "$variant" != bass-correction ]; then
    for pair in 48-60 60-72 55-74 48-61 60-73 55-75
    do
      python -m tools.acoustics.receiver_transfer --probe target/release/examples/receiver_probe --pack "$variant.mlpiano" --driver "${pair%-*}" --receiver "${pair#*-}" --output "$variant-$pair.json"
    done
    python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial "$variant.mlpiano" --output "$variant-release.json"
  fi
done
for variant in balanced bass-correction
do
  python scripts/review-full-keyboard.py --model "$variant.mlpiano" --notes 34 --rates 48000 --velocities 24 80 120 --output "work/$variant-34-48"
  python scripts/review-full-keyboard.py --model "$variant.mlpiano" --notes 34 --rates 44100 --velocities 24 120 --output "work/$variant-34-44"
done
python -m unittest discover -s tests/acoustics -p 'test_receiver_transfer.py'
python -m unittest discover -s tests/acoustics -p 'test_mobility_trial.py'
~~~

## Synchronous bridge acceleration and binaural pressure across registers

[Bridge decay data](bridge-decay.zip) includes all 48 observations used
for calibration. These are derived summaries of Niko Plath's [Influence
of Playing on the Tonal Characteristics of a Concert Piano – Dataset](https://doi.org/10.5281/zenodo.3271370)
(Zenodo, 2019, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).
The archive records each input digest and channel unit. The raw records
are excluded. This extends the original C2, C4 and C6 observations to
A0 and every sixth semitone from C1 through C8. Use only PROD07 strikes
M0000, M0001 and M0002 on the same instrument for every pitch.

Use the 50 kHz acquisition trigger and repeat at ±25 ms. Retain the
first ten 10 ms RMS values. Compare 200 ms windows centered at 0.5 to 4.5 s
in 0.5 s steps to 0.2 s at the same shift. Measure the PCB accelerometer
and the mean square of the two HSU 3.2 ears separately. An incomplete
window or one at or below 6 dB above the same sensor's pre-trigger RMS
(−270 to −150 ms) cannot support a relative reading. This applies to the
anchor too. The central median needs all three central readings, and a
range needs nine valid readings. Of 160 pitch/time cells including the
anchors, pressure has 112 complete ranges and acceleration has 100.

| Key | Bridge at 2 s, dB | Pressure at 2 s, dB | Pressure range, dB |
| --- | ---: | ---: | ---: |
| C2 | −9.73 | −11.28 | −11.28 to −11.13 |
| F♯2 | −14.26 | −11.93 | −12.44 to −10.71 |
| C3 | −18.08 | −19.31 | −19.53 to −19.06 |
| C4 | −21.72 | −25.27 | −25.68 to −24.73 |
| C6 | −17.12 | −36.04 | −38.45 to −33.67 |

The roughly 19 dB separation between the two C6 decay measures illustrates
why a bridge sensor alone cannot establish the audible tail. The keybed
impact channel does not measure the force at the bridge. Trigger timing,
sensing position, unknown strike velocity, release timing and background
limit comparisons. This material supplies neither the paired near and
audience microphones nor the controlled pedal and silent-key states
needed for formal equivalence.

~~~sh
for source in plath-concert-grand-c4 plath-concert-grand-registers plath-concert-grand-octaves
do
  node scripts/acoustic-data-registry.mjs ingest --source "$source" --output work/acoustic-data
done
python -m tools.acoustics.bridge_decay --output work/acoustic-analysis/bridge-decay.json
python -m unittest discover -s tests/acoustics -p 'test_bridge_decay.py'
~~~

## Continuous hammer velocity on the full keyboard

`hammer_velocity_lift=<note>,<soft>,<medium>` is optional for the 88-key
format. Use at most one row per key. Both offsets are finite and lie in
[0, 8] MIDI units. Their defaults are zero. Before evaluating the hammer
speed law, map the input through the curve with offsets (0, soft, medium,
0) at velocities (1, 49, 80, 96). Between knots interpolate the offset
with 3t² − 2t³. Outside that interval keep the existing speed mapping.
The derivative of the resulting velocity mapping stays at least 0.25.
This changes the hammer's initial energy and contact, while retaining
the incoming MIDI, damper, pedal, release and pickup controls.

The V8 trial starts from balanced (U47). Medium lift is 8 throughout.
Soft lift is 8 through C5 and tapers with the same cubic to 0 at MIDI 80.
Keep the default model unchanged. The exploratory calibration used the
QMUL dry strikes at 21 pitches. Each strike's body level is stereo power
from 100 to 250 ms after onset. For each pitch subtract the level at
velocity 96 from the levels at 49 and 80. Compute signed errors against
the same two intervals in the recordings. A common gain cancels.

| Pitches | Mean absolute error 49 − 96 (dB) | Mean absolute error 80 − 96 (dB) | Attack centroid error (Hz) | Rise error (ms) |
| --- | ---: | ---: | ---: | ---: |
| Development | 2.09 → 0.48 | 2.20 → 0.32 | 63.46 → 62.17 | 7.00 → 6.90 |
| Interpolation | 2.76 → 0.65 | 2.49 → 0.25 | 100.89 → 89.15 | 7.39 → 7.17 |
| Ends | 2.60 → 1.83 | 3.08 → 0.57 | **212.30 → 217.18** | 11.29 → 11.29 |

[Touch response](touch-response.zip) retains the previous and new reports,
including all ±5 ms checks. Both interval errors decrease in each group
at all three timings. The 49 − 96 error at MIDI 76 grows by 0.224 dB at
the central placement. Six earlier-host strikes replay byte for byte on
the new host with the U47 pack. Every velocity-96 waveform is unchanged
in V8. The C4 release errors are +0.36, +0.51 and −1.00 dB. All four
burst traces are identical. A positive three-point level increment does
not demonstrate monotonic pressure at every velocity. MIDI 34 still
misses the one-cent check. Neither trial is a production preset.

~~~sh
for variant in balanced touch
do
  python fixtures/physical-keyboard/mobility_trial.py --variant "$variant" --output "$variant.mlpiano"
  python -m tools.acoustics.attack_trial --renderer "$renderer" --trial "$variant.mlpiano" --output "$variant-attack.json"
  python -m tools.acoustics.touch_response "$variant-attack.json" > "$variant-intervals.json"
  python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial "$variant.mlpiano" --output "$variant-release.json"
done
python -m unittest discover -s tests/acoustics -p 'test_touch_response.py'
~~~

### Fresh strikes and the continuous touch ladder

[Velocity steps](velocity-steps.zip) uses two distinct protocols. In the
first, start the V8 engine afresh for every note and velocity at 48 kHz
with blocks of 128. Take stereo mean square over the full 120 ms and
compute the stereo power centroid using the same Hann-window band as
the attack trial. Subtract adjacent levels and divide the centroid
difference by the lower-velocity centroid. Flag nonpositive level steps,
changes over 0.5 dB or centroid changes over 3% in either direction.

| Key | Smallest increase (dB) | Largest increase (dB) | Largest absolute centroid step | Flags / steps |
| --- | ---: | ---: | ---: | ---: |
| C2 | 0.066 | 0.353 | 1.975% | 0 / 126 |
| C4 | 0.073 | 0.406 | 2.041% | 0 / 126 |
| C6 | 0.089 | 0.448 | 0.364% | 0 / 126 |

The second protocol replays the 27 strikes in `touch.mid` without resets,
once per instrument. Apply the gain from `gain-anchor.mid` targeting
−32 LUFS to the entire corresponding take. The minimum 100–250 ms
body increase stays above 1.95 dB in both U47 and V8 across all three
window placements (−5, 0 and +5 ms). The four-times oversampled peaks
are 0.662 and 0.491. A nine-step ladder cannot certify the steps
between those velocities. The dense scan covers three pitches only.

~~~sh
python -m tools.acoustics.adjacent_touch --renderer "$renderer" --model touch.mlpiano --notes 60 36 84 --output touch-adjacent.json
python -m tools.acoustics.touch_ladder --anchor "$anchor" --touch "$touch" --output ladder.json
python -m unittest discover -s tests/acoustics -p 'test_adjacent_touch.py'
~~~

### Register decay and a fixed stereo projection

[The decay experiment](resistive-decay.zip) separates three decisions.

1. V20 changes the unloaded decay, bridge and unison resistances, and
   low-order damping of V8 with a smooth register profile. MIDI 34
   receives a +1.03 cent unloaded correction. The profile was chosen
   using the calibration measurements and isolated one-key sweeps.
   Replay on the full 88-key mechanism. U47 (balanced) and V8 have
   identical hammer speed at velocity 96. Neither the commercial
   listening reference nor the development-validation layers supplied
   target parameters.
2. V21 reads the same motion through one fixed left/right pair per
   oscillator. It retains all 88 port shapes and the first 14 board
   pickups. The remaining 198 board and 64 hammer pickups use the
   136 leading directions of the mean velocity covariance, scaled
   by pickup size and normalized by each strike's stereo power.
   Fit a smooth 88-key level contour and limit mono cancellation on
   the first 125 ms at velocity 80. Use the stored map to reproduce
   the candidate. This comparison isolates observation from loading.
3. Store bridge projections contiguously per port and keep one shared
   vector of velocities. Each successive port reads the previous
   impulse immediately. The order of modes, arithmetic and coefficients
   is unchanged. Repeat independent builds as described below.

For each of 16 keys, start with 500 ms of silence, strike at 96 with
the pedal up and stay down for 4.75 s. Use the 200 ms stereo RMS window
centered at 200 ms as the denominator for that strike. Compare windows
at 0.5 s intervals through 4.5 s with the [Plath concert grand](https://doi.org/10.5281/zenodo.3271370)
pressure measurements in [bridge-decay.zip](bridge-decay.zip).
The table gives mean absolute differences from the recorded median
at the central placement. The archive separately checks the ranges
over three takes and ±25 ms window shifts. A range overlap is descriptive.
The instruments and strike conditions differ.

| MIDI range | Comparable centers | U47 (dB) | V20 (dB) | Unresolved ranges |
| --- | ---: | ---: | ---: | ---: |
| 21–47 | 41 | 12.98 | 3.14 | 4 / 45 |
| 48–71 | 31 | 6.91 | 4.51 | 6 / 36 |
| 72–89 | 21 | 11.60 | 8.58 | 7 / 27 |
| 90–108 | 5 | 12.04 | 9.34 | 31 / 36 |

At 2 s the C2 reading moves from −20.58 to −11.30 dB against −11.28.
C4 still holds too much energy at −14.52 dB against −25.27. MIDI 66
gets worse across its available centers (3.84 → 5.69 dB). No usable
central comparison survives at MIDI 108. Keep the missing measurements.
The C4 release discrepancies are −0.17, −0.02 and −1.54 dB at the
three velocities. With the V20 projection the held-receiver mechanical
change relative to F12 is +2.06, +12.13 and +17.36 dB at C3→C4, C4→C5
and G3→D5. The first driver falls 1.45 dB. Rerun these controls when
the pickup changes.

The maximum adjacent-key stereo step falls from 3.663 dB (81→82)
to 0.553 dB (22→23) in V21, and the largest mono step falls from
5.256 to 0.751 dB (31→32). Maximum mono loss drops from 2.078 to
1.188 dB. Native probes agree on every key's maximum system energy
error. These are calibration results for a single velocity.

To reproduce the storage check, build the release `full_keyboard_probe`
at 2c14057 and after the port-major change. Use the identical V20 pack,
alternate run order as listed in `retained-layout.json` and run
`full_keyboard_probe --radiation-trace --model decay.mlpiano RATE NOTE VELOCITY DIRECTORY`
into empty directories. Compare SHA-256 for the 32-bit stereo trace,
all 212 mode velocities at 64 bits and the mechanics report. Both
the prototype and the revision retaining the original board type
signatures match all 16 pairs at 44.1 and 48 kHz. On a shared Windows
laptop the retained revision reduced median paired process CPU time
by 9.01% (15/16 faster) and elapsed time by 8.04% (10/16 faster).
The slowest elapsed comparison regressed by 39.89%. Timing includes
startup and trace output. These observations cannot qualify a callback
deadline on a reserved machine.

~~~sh
for variant in decay balanced
do
  python fixtures/physical-keyboard/resistive_decay_trial.py --variant "$variant" --output "$variant.mlpiano"
done
python fixtures/physical-keyboard/mobility_trial.py --variant balanced --output u47.mlpiano
for model in u47 decay
do
  python -m tools.acoustics.held_pressure --renderer "$renderer" --model "$model.mlpiano" --output "$model-pressure.json"
done
python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial decay.mlpiano --output decay-release.json
python -m tools.acoustics.keyboard_balance --probe "$probe" --baseline decay.mlpiano --trial balanced.mlpiano --output balance.json
for pair in "48 60" "60 72" "55 74" "48 61" "60 73" "55 75"
do
  set -- $pair
  python -m tools.acoustics.receiver_transfer --probe "$receiver" --pack decay.mlpiano --driver "$1" --receiver "$2" --output "decay-$1-$2.json"
done
python -m unittest discover -s tests/acoustics -p 'test_held_pressure.py'
~~~

### Separating the pickups from the strings

[radiation-projection.zip](radiation-projection.zip) contains the native
measurements, input digests and calibration settings for three development
packs. Their changes are cumulative.

* **Projection (V25)** uses the loaded V20 strings and one stereo weight
  pair for each of 198 board and 64 contact modes. The first 14 board
  modes and direct output stay fixed. The fit used 136 principal directions
  of the normalized 88-key velocity-80 attacks. It covered level steps,
  21 dry Disklavier notes at velocities 49, 80 and 96, two extra velocities
  (24 and 120), and release. All 21 notes are calibration data.
* **Concert (V28)** adds broad spectral and envelope targets from the three
  takes at each of 16 Plath pitches, plus a constraint on the three
  receiver differences and their upper neighbors. The concert recording
  has no matched strike velocity. The same stereo map applies at every key,
  velocity and time. The opening and held spectra use the two pressure
  channels, with no absolute level transfer from the recordings.
* **Transverse (V30, rejected)** keeps the V28 output. From MIDI 56 to 90
  it changes the common resistance, course width, lifetime, polarization
  separation and low-order loss. For nominal common loss R in dB/s the
  added resistance is total course mass × ln(10) × R / 10. The observed
  decay also depends on phase, mode shapes and bridge coupling.

Each cell below gives the **change in the stereo difference** relative to
the F12 body control in [bridge-mobility.zip](bridge-mobility.zip). Hit
the driver at velocity 96 and release it after 350 ms. Compare the
silent receiver open and resting, each from a cold start. Apply the same
18 Hz high-pass to both signals. Divide the difference power over
650–1350 ms by the resting run's driver power over 50–200 ms. Then compare
these ratios in dB. This check has a different history from a continuous
performance.

| Driver → receiver | Projection | Concert | Transverse |
| --- | ---: | ---: | ---: |
| C3 → C4 | +1.36 | +3.04 | −1.72 |
| C4 → C5 | +12.39 | +13.58 | +10.75 |
| G3 → D5 | +9.95 | +16.76 | +15.52 |

Each driver stays within 1.5 dB of F12. Disconnecting the board nulls all
15 differences. For both observer changes, all four mechanical trace
digests per pair agree with V20 in [resistive-decay.zip](resistive-decay.zip)
across the six pairs. Receiver mechanical energy is unchanged. G3 → D5
gains 6.81 dB of relative stereo response from V25 to V28, while C3 → C4
loses 0.49 dB of separation from its semitone control (26.33 to 25.84 dB).
C4 release errors against the three dry strikes stay within 1.44 dB.

Against the three grand-piano pressure takes, the held C4 at 2 seconds
is 11.51 dB above the median for V28 and 2.29 dB above for V30. At C5
the error worsens from −1.52 to −3.70 dB. V30 also loses 4.76 dB of
C3 → C4 response and the receiver's mechanical tail falls 2.70 dB below
F12. A better C4 envelope alone would select the wrong change. These
measurements qualify neither a production preset nor listening equivalence.

~~~sh
for model in projection concert transverse
do
  python fixtures/physical-keyboard/resistive_decay_trial.py --variant "$model" --output "$model.mlpiano"
  python -m tools.acoustics.held_pressure --renderer "$renderer" --model "$model.mlpiano" --output "$model-held.json"
  for pair in "48 60" "60 72" "55 74" "48 61" "60 73" "55 75"
  do
    set -- $pair
    case "$model-$2" in transverse-61|transverse-73|transverse-75) continue ;; esac
    python -m tools.acoustics.receiver_transfer --probe "$receiver" --pack "$model.mlpiano" --driver "$1" --receiver "$2" --output "$model-$1-$2.json"
  done
done
python -m unittest discover -s tests/acoustics -p 'test_radiation_projection.py'
~~~

### Velocity response after changing the pickups

[Projection touch measurements](projection-touch.zip) use the same V25
(`projection`) and V28 (`concert`) packs and native renderer as the radiation
comparison. Three measurements answer different questions.

| Protocol | V25 | V28 |
| --- | ---: | ---: |
| Independent strikes at MIDI 36, 60, 84, flagged steps / 378 | 0 | 0 |
| Largest level step in the first 120 ms (dB) | 0.450 | 0.446 |
| Largest absolute centroid step relative to the preceding strike | 1.791% | 1.843% |
| Continuous 27-strike pass, minimum body spacing (dB) | 1.958 | 1.947 |
| Continuous pass, 4× oversampled peak at the fixed gain | 0.400 | 0.462 |

Each fresh strike starts from rest. A non-increasing level, a change above
0.5 dB or an absolute centroid change above 3% flags the step. The continuous
pass uses one gain from the eight-note −32 LUFS anchor and 100–250 ms body
windows. Its minimum includes the ±5 ms checks. The three notes leave the
other 85 keys untested at one-step resolution.

For the separate 63 QMUL calibration strikes (21 keys at 49, 80 and 96)
the nominal-trigger mean absolute errors show a tradeoff.

| Group | Rise time, ms V25 → V28 | 0–50 ms centroid, Hz | 100–250 ms centroid, Hz |
| --- | ---: | ---: | ---: |
| Development | 9.86 → 6.33 | 53.80 → 73.28 | 73.62 → 91.80 |
| Interpolation | 9.00 → 5.72 | 101.06 → 136.38 | 61.69 → 93.13 |
| Ends | 10.00 → 5.42 | 197.93 → 229.41 | 279.24 → 307.41 |

The rise from 1% to 50% of the local peak power is closer to the recordings
for V28. Both centroid errors increase in every group. V25 also remains ahead in development
and interpolation late/body error. The archive retains per-strike spectra,
within-key contrasts against velocity 96 and the timing shifts. These are
development comparisons. Neither arm establishes perceptual equivalence.

Rebuild the two packs above. With the licensed QMUL calibration data installed,
use fresh paths for the following runs.

~~~sh
python -m tools.acoustics.listening_replay gain-anchor.mid --rate 48000 --output gain-steps.csv
python -m tools.acoustics.listening_replay touch.mid --rate 48000 --output touch-steps.csv
for arm in projection concert
do
  python -m tools.acoustics.attack_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-attack.json"
  python -m tools.acoustics.adjacent_touch --renderer "$renderer" --model "$arm.mlpiano" --notes 60 36 84 --output "$arm-adjacent.json"
  "$renderer" --model "$arm.mlpiano" --events gain-steps.csv --sample-rate 48000 --block-size 128 --duration 13.3 --float-reference --output-dir "$arm-anchor"
  "$renderer" --model "$arm.mlpiano" --events touch-steps.csv --sample-rate 48000 --block-size 128 --duration 41 --float-reference --output-dir "$arm-touch"
  python -m tools.acoustics.touch_ladder --anchor "$arm-anchor/keyboard-float.wav" --touch "$arm-touch/keyboard-float.wav" --output "$arm-ladder.json"
done
python -m unittest discover -s tests/acoustics -p 'test_projection_touch.py'
~~~

### Extra string modes below middle C

[Bass bandwidth](bass-bandwidth.zip) separates increased string order from
a change in hammer contact. V31 (`orders`) retains the V28 (`concert`)
hammers and pickups. Its 88 partial counts sum to 2,504 instead of 1,736.
Twenty-six keys exceed 32 orders, up to 96 on A0. V32 (`contact`) adds a
continuous bass hammer profile between MIDI 28 and 60. The direct and
board readouts, action and unison layout are shared.

For the Plath calibration, compare the 2.5–6.3 kHz share of 18 Hz–10 kHz
power. The table gives the mean absolute error in dB against the median
of three recorded shares at each nominal trigger. All eight windows on
each note pass the background check in this band.

| MIDI | V28 | V31 | V32 |
| ---: | ---: | ---: | ---: |
| 36 | 88.74 | 7.60 | 3.47 |
| 42 | 89.54 | 12.47 | 9.59 |
| 48 | 12.84 | 10.99 | 7.64 |
| 54 | 5.95 | 3.68 | 3.56 |
| 60 | 4.72 | 4.72 | 4.72 |
| 72 | 9.67 | 9.67 | 9.67 |

The old low-string cutoff leaves almost no power in this band after the
initial transient. For C2 at 175 ms the share moves from −65.09 dB to
−32.30 and −27.34 dB. The measured median is −26.00 dB. By 1.625 s V32
is still 9.49 dB below the median on C2 and 15.59 dB below it on C3.
Very small model powers can produce very large dB errors. Those distances
do not measure the perceived magnitude of a change.

The two recorded pressure channels are resampled from 50 to 48 kHz.
Sum channel powers after a 120 ms Hann window. Centers are 75, 175, 375,
625, 875, 1125, 1375 and 1625 ms. A recorded band must exceed the loudest
of three pre-trigger windows by 10 dB in every take at every trigger
offset (−5, 0, +5 ms). Other bands remain in the denominator even when
their comparison is unavailable. In particular the 6.3–10 kHz observations
are mostly unresolved. The recording has no matched hammer velocity.

Separately, use all nine QMUL pitches below MIDI 60 at velocities 49,
80 and 96. The fixed 27-strike subset gives these nominal-trigger MAEs.

| Measurement | V28 | V31 | V32 |
| --- | ---: | ---: | ---: |
| Rise time (ms) | 7.44 | 6.63 | 6.52 |
| 0–50 ms centroid (Hz) | 101.31 | 96.37 | 110.01 |
| 100–250 ms centroid (Hz) | 118.02 | 119.05 | 118.21 |
| Late/body (dB) | 1.80 | 1.81 | 1.75 |

V31 has the smallest attack centroid error at all three offsets. Modifying
the hammers helps the held upper band but costs attack accuracy. The
archive references the V28 rows in [projection touch](projection-touch.zip)
and includes all 63 V32 strikes plus the 27 low-register V31 controls.

For 16 alternating triplets at 44.1 and 48 kHz the V28 stereo samples,
212 board-mode velocities and mechanical reports are byte-identical on
both sides of the 96-order solver change. Median per-pair CPU time changed
by −0.42% on the same V28 pack. On the new solver, V31 used 21.15% more
CPU time than V28. Each 125 ms trace includes process startup and file I/O
on a shared machine. These timings cannot establish real-time capacity.

Rebuild V28 with the `concert` option above. Use fresh outputs and the
licensed calibration files. For the V31 attack report, filter the ordinary
63-strike run to MIDI below 60 and recompute the group means. To repeat
the timing study, use the rates, notes, velocities and invocation order
in `cost.json` with the full keyboard probes from the parent of `101e560`
and from that commit.

~~~sh
for arm in orders contact
do
  python fixtures/physical-keyboard/bass_bandwidth_trial.py --variant "$arm" --output "$arm.mlpiano"
  python -m tools.acoustics.attack_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-attack.json"
done
for arm in concert orders contact
do
  python -m tools.acoustics.held_spectrum --renderer "$renderer" --model "$arm.mlpiano" --output "$arm-spectrum.json"
done
python -m unittest discover -s tests/acoustics -p 'test_held_spectrum.py'
python -m unittest discover -s tests/acoustics -p 'test_bass_bandwidth.py'
~~~

### Pitch under load and register continuity

[Register tuning](register-tuning.zip) keeps the two measurements from
each native take together. Trigger each of 88 keys at velocity 80 and
48 kHz from rest. Repeat 18 notes at velocities 24 and 120 at both 44.1
and 48 kHz. Each run lasts one second, with key release at 0.75 s. Find
the dominant fundamental over 100–700 ms. Read the first 6,000 frames of
the 48 kHz velocity-80 takes separately for the adjacent level steps.
Steps are the largest absolute difference in dB between neighboring keys.

| Pack | Outside 1 cent or unresolved / 160 | Max absolute cents | Stereo step | Mono step |
| --- | ---: | ---: | ---: | ---: |
| U47 `balanced` | 5 | 1.151 | 3.544 | 5.033 |
| V8 `touch` | 5 | 1.150 | 3.652 | 5.229 |
| V20 `decay` | 0 | 0.743 | 3.663 | 5.256 |
| V25 `projection` | 0 | 0.726 | 0.714 | 0.911 |
| V28 `concert` | 0 | 0.617 | 0.744 | 1.035 |

All ten earlier misses are MIDI 34. V20 adds 1.03 cents to that string's
unloaded tuning and changes register loss. Its largest step is still
81→82, as in U47 and V8. V25 moves the largest step to 23→24 in stereo
and 22→23 in mono. V28 has both maxima at 22→23, with a worst loss on
mono fold-down of 1.293 dB on MIDI 46.

The 160 mechanical reports match byte for byte between V20, V25 and V28.
Each pickup changes all 160 stereo waveforms, including the weights of
nearby spectral lines in the pitch estimator. The last two pitch results
do not imply a change in string tuning. In the separate U47 to V8 control
46 reports and their stereo samples match. Peak absolute system energy
error was at most 5.05 × 10⁻¹³ J across all 800 observations. The matrix
does not cover every velocity or the real-time device gate.

Rebuild each pack with the indicated variant, preserving the two different
generators that both accept `balanced`. The probe executable is pinned
by hash in each arm. Run the two grids separately and join on rate, note
and velocity. Use `tools.acoustics.keyboard_balance.levels` on the first
6,000 stereo frames as float64 for the short-window statistics.

~~~sh
for arm in balanced touch decay projection concert
do
  case "$arm" in
    balanced|touch) fixture=mobility_trial ;;
    *) fixture=resistive_decay_trial ;;
  esac
  python "fixtures/physical-keyboard/$fixture.py" --variant "$arm" --output "$arm.mlpiano"
  python scripts/review-full-keyboard.py --model "$arm.mlpiano" --rates 48000 --velocities 80 --output "all-$arm"
  python scripts/review-full-keyboard.py --model "$arm.mlpiano" --rates 44100 48000 --velocities 24 120 \
    --notes 21 24 32 33 34 36 42 48 52 55 60 72 78 84 88 92 96 108 --output "spots-$arm"
done
python -m unittest discover -s tests/acoustics -p 'test_register_tuning.py'
~~~

### Returning dampers on the loaded middle register

[Loaded release measurements](loaded-release.zip) compare V32 (`contact`),
V33 (`loading`) and V34 (`return`). V33 changes the two polarizations,
relative tuning and loss of the string groups and the local bridge springs.
V34 leaves that system in place. It reduces the damper coefficient by
16% at C4, with a smooth return to the previous profile at MIDI 49 and 71.
There is no change to key-off timing, note velocity, pickups or master gain.

The first table reports the signed error in the released/held level
ratio against the same three dry QMUL strikes. The original ±2 dB limit
applies separately to each velocity. V33 fails at 49 and 96.

| MIDI velocity | V32 (dB) | V33 (dB) | V34 (dB) |
| ---: | ---: | ---: | ---: |
| 49 | +0.05 | −2.46 | +0.79 |
| 80 | +0.56 | −1.90 | +1.39 |
| 96 | −0.89 | −3.34 | −0.05 |

Independently, measure held stereo pressure relative to 0.2 s at velocity
96. Compare to the three Plath pressure takes per pitch, retaining the
background and offset checks in [bridge decay](bridge-decay.zip). Hammer
velocity is unmatched. These readings describe calibration only.

| MIDI | Recorded median at 2 s (dB) | V32 at 2 s | V34 at 2 s | Nominal windows / 9 | MAE over those windows, V32 → V34 (dB) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 60 | −25.27 | −13.76 | −22.95 | 9 | 7.44 → 2.23 |
| 66 | −25.47 | −28.04 | −28.51 | 4 | 3.58 → 1.76 |
| 72 | −24.84 | −26.35 | −22.04 | 7 | 3.94 → 3.49 |
| 78 | −25.67 | −31.81 | −24.43 | 8 | 10.70 → 5.14 |
| 84 | −36.04 | −38.24 | −38.45 | 6 | 13.28 → 7.95 |

Across the same 34 nominal windows the MAE falls from 8.06 to 4.13 dB.
Eleven windows have no usable nominal comparison. At 2 s alone the
absolute error grows on MIDI 66, 72 and 84. This is particularly visible
at C5 where the residual changes sign.

For the silent-key check each cell below is a change in dB from V28.
The pressure ratio compares high-passed stereo power in the late difference
(held minus rest) to the high-passed power of the early driver.
Compare peak and late mechanical energy separately, both relative to
the driver's input. See [the V28 control](radiation-projection.zip).

| Pair | V34 driver | V34 pressure ratio | V34 receiver peak | V34 receiver late mean |
| --- | ---: | ---: | ---: | ---: |
| C3 → C4 | +0.46 | +0.66 | +1.22 | −1.54 |
| C4 → C5 | +0.24 | +0.40 | −0.14 | +0.99 |
| G3 → D5 | +0.02 | +0.24 | −0.01 | +0.49 |

The late C3 → C4 loss remains even as the peak and radiated ratio grow.
The three V34 pressure ratios exceed their one-semitone-higher controls
by 27.82, 42.02 and 48.45 dB at the nominal trigger. All disconnected
controls are byte-identical with zero receiver energy. These six pairs
do not cover the keyboard or the full pedal range.

Use the V32 generator above. Build the receiver example, restore the
licensed QMUL data and run with fresh output paths. For the pressure
report compare MIDI 60, 66, 72, 78 and 84 in each full run.

~~~sh
cargo build --release -p moonlight-dsp --example receiver_probe
for arm in loading return
do
  python fixtures/physical-keyboard/loaded_release_trial.py --variant "$arm" --output "$arm.mlpiano"
done
for arm in contact loading return
do
  python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-off.json"
  python -m tools.acoustics.held_pressure --renderer "$renderer" --model "$arm.mlpiano" --output "$arm-hold.json"
  for notes in 48-60 60-72 55-74 48-61 60-73 55-75
  do
    python -m tools.acoustics.receiver_transfer --probe "$receiver" --pack "$arm.mlpiano" \
      --driver "${notes%-*}" --receiver "${notes#*-}" --output "$arm-$notes.json"
  done
done
python -m unittest discover -s tests/acoustics -p 'test_loaded_release.py'
~~~

### Loaded touch and bass sustain

[Loaded touch measurements](loaded-touch.zip) extend the V32 and V34
comparison to all 16 pressure anchors. The means below use each available
nominal-trigger observation once. Each model is relative to its own 0.2 s
window. The recorded medians use the licensed three-take calibration in
[bridge decay](bridge-decay.zip), with unmatched hammer speed.

| MIDI range | Nominal windows used / total | V32 MAE (dB) | V34 MAE (dB) |
| --- | ---: | ---: | ---: |
| 21–47 | 41 / 45 | 3.12 | 3.10 |
| 48–71 | 31 / 36 | 4.43 | 2.69 |
| 72–89 | 21 / 27 | 9.18 | 5.39 |
| 90–108 | 5 / 36 | 9.38 | 9.27 |
| All | 98 / 144 | 5.15 | 3.78 |

The offset and background checks can also leave a reading unresolved when
the nominal value exists. In particular the five usable central values in
the highest group are too sparse to characterize its decay.

At C2, C4 and C6 the 381 individual strikes per model yielded zero flags
in each set of 378 adjacent velocity steps. The largest level and relative
centroid changes were 0.446 dB and 2.09% for V32, 0.447 dB and 2.11% for
V34. In the continuous 27-strike replay the smallest 100–250 ms body steps
were 1.947 and 1.952 dB respectively, including the ±5 ms shifts. Each
replay used one gain from the independent eight-note anchor.

A separate bass experiment, V35 (`hold`), blends the two earlier hammer
profiles. Between C2 and F♯3 it extends string lifetime and increases the
loss of the lowest orders. The board, key release and unison layout are
unchanged from V34. Compare the same 27 dry QMUL gestures at MIDI 24 to
56 in four-semitone steps, at velocities 49, 80 and 96. These are mean
absolute errors at the nominal trigger.

| Quantity | V32 | V34 | V35 |
| --- | ---: | ---: | ---: |
| Attack centroid (Hz) | 110.01 | 109.02 | 92.54 |
| Body centroid (Hz) | 118.21 | 117.29 | 114.59 |
| Late relative to body (dB) | 1.75 | 1.74 | 1.93 |

The two centroid errors decrease on V35 at all three trigger offsets,
while late/body error grows at all three. For the held 2.5–6.3 kHz power
fraction the eight-window MAE falls from 9.64 to 3.53 dB on MIDI 42 and
from 7.60 to 4.70 dB on MIDI 48. C2 goes from 3.41 to 6.04 dB. In the next
band (6.3–10 kHz) just one of 32 windows below middle C has a usable
comparison. Its error increases from 69.63 to 77.93 dB. V35 has no
all-key tuning or velocity qualification in this comparison.

Use the `contact` and `return` fixtures above with the same held pressure
commands. Repeat the projection touch commands for these two variants,
including the 60, 36, 84 note order. Use the V32 attack report and
recorded spectra from [bass bandwidth](bass-bandwidth.zip). Filter the
V35 attack report to MIDI below 60 and recompute the group means.

~~~sh
python fixtures/physical-keyboard/loaded_release_trial.py --variant hold --output hold.mlpiano
python -m tools.acoustics.attack_trial --renderer "$renderer" --trial hold.mlpiano --output hold-attack.json
for arm in return hold
do
  python -m tools.acoustics.held_spectrum --renderer "$renderer" --model "$arm.mlpiano" --output "$arm-spectrum.json"
done
python -m unittest discover -s tests/acoustics -p 'test_loaded_touch.py'
~~~

### Board loading and the colour of sympathetic response

[Board loading](board-loading.zip) compares V34 (`return`) with V36
(`board`). Both are opt-in development packs. The latter changes the
inertia, decay and interpolated bridge profiles on two families of modes.
It preserves the left and right pickup coefficients per unit modal mass.
The excitation, damper, unison and direct sound maps are unchanged.

The listening question was whether a stronger transfer also filled out
the spectrum after release. Measure pressure from the difference with and
without the silently held receiver. The held key alone is silent in these
renders. The following changes use a common raw gain, at the nominal
trigger. All figures are in dB relative to V34.

| Strike → receiver | Driver level | Difference / driver | Difference level | Peak receiver energy | Late receiver energy |
| --- | ---: | ---: | ---: | ---: | ---: |
| C3 → C4 | −0.52 | +2.06 | +1.54 | +2.72 | +2.73 |
| C4 → C5 | −1.56 | −0.42 | −1.98 | +0.54 | +0.02 |
| G3 → D5 | −0.35 | +3.12 | +2.77 | +4.03 | +3.26 |

The **absolute** change equals the sum of the two preceding columns up
to rounding. At C4 → C5 the driver falls slightly more than 1.5 dB from
V34. Against the older V28 control used in the transfer checks, the
driver shifts are −0.06, −1.33 and −0.32 dB respectively. The low octave
and twelfth gain 2.66 and 3.03 dB in absolute pressure and 3.94 and 4.02 dB
in peak receiver energy over V28. The middle octave loses 0.02 dB in the
ratio and gains 0.40 dB at peak. All raised controls sit at least 26.88 dB
below the corresponding consonant pair over the three offsets. Disconnected
runs have zero receiver energy and identical stereo output. Errors in the
three dry release comparisons are +0.95, +1.38 and −0.09 dB.

The additional spectral check is exploratory. The two windows span
400–650 and 650–1350 ms after the strike. The driver releases at 350 ms.
Apply the same 18 Hz high-pass, taper with a Hann window and sum squared
FFT magnitudes across channels. Use a one-sided power spectrum including
all bins in the denominator. Each band extends 3% on either side of the
nominal harmonic, with a minimum of two frequency bins and a maximum of
40% of the fundamental. The levels in `deltaDbfs` use untapered samples.

| Strike → receiver | Late H1 (%) V34 → V36 | Late H2 (%) V34 → V36 |
| --- | ---: | ---: |
| C3 → C4 | 97.01 → 98.60 | 2.44 → 0.69 |
| C4 → C5 | 99.86 → 99.64 | 0.14 → 0.36 |
| G3 → D5 | 97.49 → 96.86 | 2.51 → 3.13 |

The low octave gets stronger while its second band loses share. The
middle octave still concentrates nearly all its power around the first
harmonic. These are bands in a change of pressure at the pickup. Other
vibrating parts can contribute, and an extremely quiet control can have
large fractions. Only the independent mechanical trace measures energy
in the receiver. No listening tolerance or release qualification follows.

~~~sh
python fixtures/physical-keyboard/board_loading_trial.py --output board.mlpiano
python fixtures/physical-keyboard/loaded_release_trial.py --variant return --output return.mlpiano
for arm in return board
do
  python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial "$arm.mlpiano" --output "$arm-release.json"
  for pair in 48-60 48-61 60-72 60-73 55-74 55-75
  do
    python -m tools.acoustics.receiver_transfer --probe "$receiver" --pack "$arm.mlpiano" \
      --driver "${pair%-*}" --receiver "${pair#*-}" --spectrum --output "$arm-receiver-$pair.json"
  done
done
python -m unittest discover -s tests/acoustics -p 'test_receiver_transfer.py'
python -m unittest discover -s tests/acoustics -p 'test_board_loading.py'
~~~

### Observing string orders separately from pressure

The opt-in `--partials` mode in `receiver_probe` writes the string
energy in joules at each 96-frame boundary to `rest-partials.csv` and
`held-partials.csv`. For each order it sums all strings of one key and both
polarizations, including contact-only orders. The driver and receiver
may have different numbers of orders. The CSV header identifies them
independently. The probe rejects a mismatch with the corresponding total
string energy. A second check in the Python reader validates the column
order, frame numbers and sums before reporting means.

The time series starts at frame 96. The means use block ends in
`(start, stop]`, over 50–200, 400–650 and 650–1350 ms after the strike,
with −5, 0 and +5 ms offsets. Use the unfiltered trace for these mechanical
quantities. A damped key at rest can receive energy with the board
connected. Only the disconnected receiver is required to stay at zero.

~~~sh
cargo build --release --locked -p moonlight-dsp --example receiver_probe
python -m tools.acoustics.receiver_transfer --probe "$receiver" --pack return.mlpiano \
  --driver 60 --receiver 72 --spectrum --partials --output order-60-72.json
cargo test --locked -p moonlight-dsp --lib partial_orders_sum_to_string_energy_without_changing_the_sound
python -m unittest discover -s tests/acoustics -p 'test_receiver_transfer.py'
~~~

### Upper bridge mobility and the second order

[Order transfer](order-transfer.zip) contains three held-key pairs for
V34 (`return`), V36 (`board`) and V39 (`upper`). It also contains the raised
neighbors and all six disconnected controls for V39. Both old packs
reproduced the earlier PCM, energy traces and pressure statistics with
the new observer. Each new disconnected pair has identical stereo
output and zero receiver energy. Every shifted window puts the connected
neighbor at least 26.24 dB below its intended receiver.

[Ege and Boutillon](https://arxiv.org/abs/1210.5688) describe a change
in bridge mobility at higher frequencies on the upright they measured.
We tested an independent hypothesis on the development grand. Reduce
modal mass towards 10% of the V34 value between 1120 and 2450 Hz, with
smooth shoulders from 720 to 3900 Hz. Rescale both pickup coefficients
by the same factor. All 88 ports still interact with the same board.
These are experimental values, not measurements of a particular piano.

The first three columns below show changes from V36 in dB at 650–1350 ms
after the strike. The first compares mean receiver energy in order two
relative to input work. The second compares the absolute pressure-band
estimate, computed as full-window difference level plus 10 log10 of the
Hann H2 fraction. It is not an isolated microphone for that string.
The last column gives the V39 fundamental fraction of the difference.

| Strike → receiver | Order two / input | H2 pressure | Difference / driver | H1 share |
| --- | ---: | ---: | ---: | ---: |
| C3 → C4 | +0.63 | +0.55 | −1.27 | 98.29% |
| C4 → C5 | +9.60 | +9.74 | −0.82 | 95.69% |
| G3 → D5 | +11.26 | +9.76 | +0.79 | 73.03% |

**V39 fails.** The lower octave misses the 3 dB second-order objective.
C4 driver pressure is −62.507 dBFS against −60.977 for V28, outside the
1.5 dB guard. E2 misses the one-cent limit in all five checks on both
V36 and V39. The release errors at 49, 80 and 96 are +1.036, +1.474 and
+0.001 dB on V39. A larger high band on two receivers does not establish
perceptual equivalence or justify changing the default.

~~~sh
python fixtures/physical-keyboard/upper_mobility_trial.py --output upper.mlpiano
for pair in 48-60 48-61 60-72 60-73 55-74 55-75
do
  python -m tools.acoustics.receiver_transfer --probe "$receiver" --pack upper.mlpiano \
    --driver "${pair%-*}" --receiver "${pair#*-}" --spectrum --partials --output "upper-$pair.json"
done
python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial upper.mlpiano --output upper-release.json
for arm in board upper
do
  python scripts/review-full-keyboard.py --model "$arm.mlpiano" --rates 48000 --velocities 80 --notes 40 --output "$arm-e2"
  python scripts/review-full-keyboard.py --model "$arm.mlpiano" --rates 44100 48000 --velocities 24 120 --notes 40 --output "$arm-e2-spots"
done
python -m unittest discover -s tests/acoustics -p 'test_upper_mobility.py'
~~~

### Lower bridge profile and E2 tuning

[Bridge profile](bridge-profile.zip) tests V40 (`profile`) against
[V36](order-transfer.zip). The experiment asks whether all three receivers
can retain more of their second order, including the low octave missed by
V39. Nothing here qualifies the default instrument.

The two mode families receive smooth, shared changes of inverse mass from
105 to 985 Hz, with pickup per unit mass unchanged. The design calculation
loads all 88 ports with the same original string map, opens the two keys
of interest, and drives one of them harmonically. It evaluates receiver
force near each of the first two coincidences, using five offsets in the
neighborhood of the two participating partials. The complex frequency
has real part 3 per second. Compare the sums of squared force magnitudes
using the two board matrices. This approximation omits the nonlinear
hammer transient and the actual return of the damper. Its output is a
design estimate. The ten other intervals in the index have estimates only.

The measured columns below use the independent full-engine replay after
rounding the profiles to four decimals and adjusting unloaded E2. Changes
are in dB. The driver column uses V28 as in the earlier checks. The rest
use V36. The pressure proxy and windows follow the preceding section.

| Strike → receiver | Force estimate, H2 | Order two / input | H2 pressure | Difference / driver | Driver vs V28 |
| --- | ---: | ---: | ---: | ---: | ---: |
| C3 → C4 | +6.08 | +8.14 | +6.43 | +0.45 | −0.70 |
| C4 → C5 | +11.55 | +10.08 | +10.51 | −0.60 | −2.16 |
| G3 → D5 | +13.11 | +11.55 | +10.22 | +1.55 | −1.21 |

The smallest order-two increase across all three timing offsets is
8.13 dB or more. All six disconnected controls retain identical stereo
output and zero receiver motion. The weakest margin over the raised
neighbor is 27.93 dB. But C4 **fails** the 1.5 dB driver guard. Across the
two octaves, 96.34% and 94.36% of the difference still lies near the
receiver fundamental. Increased second-order energy alone does not
resolve this concentration or explain long-note decay.

The unloaded E2 correction is the negative midrange of the five V39
errors rounded to 0.001 cent (+1.247 cents). Its target is unchanged.
All five errors are within 0.20 cent, with seven additional spot checks
within one cent. G2 is close to the boundary at −0.980 cent. The dry
release errors are +0.75, +1.02 and −0.48 dB. These checks do not cover
all velocities, the late release slope, or every key.

~~~sh
python fixtures/physical-keyboard/bridge_profile_trial.py --output profile.mlpiano
python -m tools.acoustics.bridge_profile --output linear.json
for pair in 48-60 48-61 60-72 60-73 55-74 55-75
do
  python -m tools.acoustics.receiver_transfer --probe "$receiver" --pack profile.mlpiano \
    --driver "${pair%-*}" --receiver "${pair#*-}" --spectrum --partials --output "profile-$pair.json"
done
python -m tools.acoustics.radiation_trial --renderer "$renderer" --trial profile.mlpiano --output profile-release.json
python scripts/review-full-keyboard.py --model profile.mlpiano --rates 48000 --velocities 80 --notes 40 41 43 48 60 72 55 74 --output profile-pitch
python scripts/review-full-keyboard.py --model profile.mlpiano --rates 44100 48000 --velocities 24 120 --notes 40 --output profile-e2
python -m unittest discover -s tests/acoustics -p 'test_bridge_profile.py'
~~~

### Damper contact on the second transverse axis

[Native dry and pedal releases, input hashes and calibration](damper-axis.json)
record a **rejected** experiment. Neither pack replaces the default.
The question was whether weaker damping of one transverse direction could
leave a quieter second decay after the first drop. The two polarizations
are a physical motivation ([Weinreich, *The coupled motion of piano strings*](https://www.speech.kth.se/music/5_lectures/weinreic/motion.html)).
The loss ratio is an independent trial assumption, with no measured felt
anisotropy or commercial parameter estimate.

In a coupled keyboard, `secondary_damper_ratio=60,0.35` multiplies only
the damper contribution to resistance of the second axis on key 60.
Allowed values are 0.1 through 1.0 on damped keys. Omission preserves 1.0.
The first resistance, intrinsic losses, width, forcing and bridge are
unchanged. The same lift and contact state drive both directions.
As the damper takes time to lift, a strike from rest can also change
slightly. With full pedal already down, the two arms match sample for
sample through the held strike in the realtime test. Each compiled
partial holds one additional scalar.

J44 (`control`) starts from V40, scaling the cubic felt stiffness by
1/8 on notes 48–68, with smooth shoulders out to 32 and 85. Cubic
dissipation scales with the three-quarter power of that change. V45
(`trial`) differs from J44 only in its identifier and the 0.35 ratio
on damped keys. The earlier V36 has different felt and board parameters
and cannot isolate this change.

Every chord starts from rest at 48 kHz. Strike MIDI 48, 55 and 64 at
100 ms with velocity 82. Release at 600 ms with velocity 64. With
sustain initially engaged, return the pedal at 800 ms. Set time zero
to key or pedal release. Each reading is stereo power in a 40 ms
window relative to −130 through −30 ms, with a causal fourth-order
18 Hz high pass on both channels.

| Condition | 0.20 s | 0.40 s | 0.70 s | 0.90 s |
| --- | ---: | ---: | ---: | ---: |
| Key release, J44 | −21.00 | −37.64 | −63.34 | −79.93 |
| Key release, V45 | −15.51 | −29.69 | −54.07 | −63.45 |
| Pedal return, J44 | −20.63 | −37.15 | −62.23 | −79.41 |
| Pedal return, V45 | −16.24 | −28.55 | −45.27 | −57.19 |

The chord leaves more late sound, but the early release also slows.
The independent dry C4 check compares 0.54–0.72 s to 0.10–0.25 s after
attack. At velocities 49, 80 and 96 the signed errors relative to the
recorded sequence rise from +2.37 / +2.74 / +1.11 dB to
**+11.96 / +12.28 / +10.64 dB**. The softer hammer also suppresses
too much energy above 1 kHz at velocity 49 (2.5% in both arms vs
18.7% in the isolated recording). These independent windows and sources
are distinct from the chord test. Retain both failures. The 88-key
burst peaks stay below 0.202, which only checks headroom.

Reproduction uses the two verified QMUL calibration datasets credited
in the JSON (Beici Liang, Zenodo 2019, CC BY 4.0). Omit `--raw` for
the synthetic chord comparison alone. No commercial recordings enter
this script or the pack generator.

~~~sh
python fixtures/physical-keyboard/damper_axis_trial.py --control control.mlpiano --trial trial.mlpiano
python -m tools.acoustics.damper_axis --renderer "$renderer" --raw work/acoustic-data/raw --output damper-axis.json
python -m unittest discover -s tests/acoustics -p 'test_damper_axis.py'
~~~
