# Coupled unison octave

The independent prototype spans C4–C5 with 33 strings. C4 has one string, C♯4–E4 two and F4–C5 three. These boundaries exercise the model-pack topology. Each string has two transverse polarizations with independent tuning, decay and mass. Eight partials per polarization at 44.1/48 kHz give 528 persistent coordinates. One moving felt hammer per key acts on their combined compliance. The damper trajectory follows key and sustain events. The per-partial reciprocal load dissipates power proportional to squared projected bridge velocity. A soundboard shared across different keys is tracked in #11.

Width changes the stiffness of existing coordinates. Zero, normal and double detuning are compiled into stiffness anchors. Values between them interpolate stiffness, with a full-range slew of 40 ms. The energy balance includes the work required to change stiffness at the current displacement. Reset restores the pack's width. The lab's ordinary key, pedal, width and restrike controls synthesize live.

## A4 auditions and measurements

Run `python scripts/review-unison.py --check-lab` using Rust, FFmpeg and the Python versions recorded in the [report](unison-review.json). The script renders 44.1 and 48 kHz from the pack through the production offline entry point. Generated WAV files and event lists remain under `work/unison-review`. The lab's matched audition uses a fresh live engine. It applies the measured gain only to that audition at the matching device rate. Each setting uses velocity 0.72, attack at 0.1 s, key release at 8.1 s and a nine-second observation. The target is −32 integrated LUFS on the mono program before device channel routing.

| Width | Verified LUFS at both rates | Held-note fundamental envelope minima, seconds from start |
| --- | ---: | --- |
| Zero | −31.98 | None resolved |
| Narrow | −32.04 | 1.13, 2.31 |
| Normal | −32.03 | 0.65, 1.25, 2.45, 3.04 |
| Wide | −31.98 | 0.39, 0.68, 1.28, 1.58, 2.18, 2.47 |

A complex demodulator centered on 440 Hz isolates the acoustic fundamental. Troughs need 3 dB prominence and both flanking peaks above −78 dBFS. The 10 ms envelope grid limits timing resolution. The JSON gives the reciprocal intervals, early/late dB slopes and unwrapped phase slopes. Three-string interference can produce unevenly spaced minima. An interval identifies an observed modulation rate, without identifying a particular string pair. Fits with insufficient above-floor observations remain null.

At normal width the first two minima persisted through an identical second strike at 2.1 s. Subsequent minima moved to 2.65 and 3.24 s. At 48 kHz the first 80 ms after restrike departed from the sum of a damped first strike and an isolated second strike by 0.000102 RMS. These controls retain the performance history and show the joint effect of hammer and damper motion.

## Register boundaries

The first register sweep found a 16.4% rise in pitch-normalized attack centroid at the single/double boundary at MIDI velocity 120. Matching the aggregate modal mass and averaging the projected bridge velocity across strings reduced the spectral step. Grading detuning near each transition reduced the 500 ms RMS level step. At both rates, at velocities 32, 80 and 120, the final two boundaries measured at most 0.23 dB absolute level change and 0.2% absolute normalized centroid change. The JSON includes all 13 isolated keys and adjacent differences. These are synthetic cross-key measurements. §17.1's adjacent-velocity limits apply to a different sweep. [Earlier measurements](initial-register-transitions.json)

## Callback measurements

Run `moonlight-bench --mode smoke --scene unison-octave-chords-v1 --blocks 2048 --device-id DEVICE --output RUN.json --trace RUN.csv`. All five retained runs used the same shared Windows laptop. The last run used the graded model. The [archive](windows-polyphony.zip) contains the original ordered CSVs and JSONs with their source revisions, state size, model fingerprint and checksums.

| Build | Callbacks across 8 cases | Deadline misses | Worst deadline ratio |
| --- | ---: | ---: | ---: |
| 4e4fc73, shared hammer | 2,048 | 1,467 | 2.819 |
| 407b467, free tails processed per partial | 2,048 | 58 | 2.068 |
| 1759d60, combined contact and energy calculations | 2,048 | 8 | 1.202 |
| 1759d60, longer run | 16,384 | 689 | 2.131 |
| 09a6a53, graded model | 16,384 | 527 | 2.236 |

At 1759d60 the engine reported 165,168 bytes of state. All 33 strings and 528 coordinates sounded in the dense scene. The long run had 250 misses at 48 kHz/64 frames. Host scheduling and load varied; every run exceeded the absolute deadline. The neighboring-key and A4 evidence supplies neither reserved-device performance certification nor Pianoteq perceptual-equivalence judgments.
