# Web physical C4 tracer

The engine lab at `/lab/engine` can select **Rust 物理 C4** and compare it with
the accepted Rust basic piano and the legacy Web Audio baselines. The basic
piano remains the production default.

## Build

```sh
rustup target add wasm32-unknown-unknown
npm run audio:wasm
npm run dev
```

`npm run audio:wasm` builds `moonlight-wasm` and copies the raw module to
`public/audio/moonlight_wasm.wasm`.

## Realtime boundary

- The AudioWorklet owns the WebAssembly instance.
- Model parsing and Rust engine construction happen once during worklet initialization.
- The normal render path makes exactly one JS/WASM call per render quantum:
  `moonlight_process_block`.
- Events are expressed as absolute sample frames in the application boundary and
  converted to offsets only when their render quantum is reached.
- The worklet render callback uses fixed-capacity typed arrays and performs no JSON
  parsing, model parsing, logging, or array construction.
- The Rust wrapper delegates to the same `PianoEngine::process_block` used by the
  offline host. Its native ABI test calls the exported C interface and requires
  exact PCM and contact-diagnostic equality with the direct core.
- A separate executable conformance test runs the actual production `.wasm`
  against native output at 44.1/48 kHz and 64/128/512-frame blocks. It checks PCM,
  all 15 diagnostics, sample offsets, restrikes and reset, with maximum absolute
  PCM error `2e-6` and relative RMS error `1e-5`. See
  [the measurement guide](c4-hammer-quality.md) for observed results and scope.

## Diagnostics

The developer lab exposes the actual `AudioContext.sampleRate`, current render
block size, latest render-deadline ratio, current WebAssembly memory size,
deadline overruns, and late-event count. WASM fetch/instantiation failures and
AudioWorklet processor failures are reported through `SoundEngineSnapshot.lastError`.
Deadline timing depends on a high-resolution clock being available inside the
worklet. Hosts without that clock currently report zero; that value does not
establish deadline compliance. Native benchmark results and browser audio
correctness are separate checks.

ABI version **5** adds `moonlight_hammer_diagnostics_ptr`. The worklet resolves
this pointer once during initialization. Every ordinary process call updates a
fixed 16-element `f64` buffer; slots 0–14 contain, in order:

1. current and peak contact force (N);
2. current and peak felt compression (m);
3. initial and current hammer velocity (m/s);
4. contact duration (s);
5. hammer, string, total, dissipated and supplied energy (J);
6. maximum absolute cumulative energy-balance residual (J);
7. contact count and contact-active flag.

Slot 15 is reserved and zero. The basic piano reports zero contact diagnostics.
The worklet reads this buffer after rendering and reuses a preallocated telemetry
object at its existing reporting interval, so diagnostics add no per-block
JS/WASM call. The lab shows peak force, compression, initial speed, contact time
and energy accounting for the physical C4 engine.

`NOW` note events receive a two-quantum scheduling lead so UI/message-port jitter
does not pretend to be sample-accurate. Explicit future sample-frame events retain
their requested absolute frame. Events that arrive after their requested frame are
counted as late and are not silently moved to a different sample.

## A/B scope

The lab registry keeps the physical tracer and both legacy engines side by side.
The descriptor-level `labLevel` calibration is outside the Rust model: changing
A/B listening level therefore cannot alter the physical state or the offline
reference numerics.

This ticket remains deliberately C4-only. Chord controls are disabled while the
physical tracer is selected.

The C4 controls include a continuous velocity slider, seven-step ppp–fff
listening sequence and full MIDI 1–127 sweep. The full sweep has 254 scheduled
note events; its preceding reset also fits the fixed 256-event queue. Starting
or stopping a sweep cancels previously queued events. Live sequences preserve
string history between notes, while the offline measurement sweep starts each
velocity from rest. Note-off does not yet implement a damper in the C4 model;
continuous release and repedal behavior remain issue #8.

## Validate the web path

To audition a full-keyboard calibration, open `/lab/engine`, select the
88-key physical keyboard, choose the same `.mlpiano` file used with
`moonlight-render --model`, and start the engine. The browser reads the file
locally. A dedicated worker builds the candidate with the same Rust validator
at the device sample rate. The V1 full-keyboard text pack limit is 1 MiB,
including comments. Playback continues while the candidate is checked. An
invalid file leaves the running instrument and the previously selected pack
available. The lab shows the accepted model for the next explicit start.
Select **恢复内置模型** to stage the bundled instrument. Startup currently
builds the selected model again in the new worklet.

The external-pack parity test sets the string readout gain to `0.044` and compares
the rendered samples with native PCM16 at 44.1 and 48 kHz, using 64- and
512-frame blocks. Scalar and SIMD128 WASM produced identical samples in
these runs. Both stayed within half a PCM16 step of the native render.

```sh
npm run build
npx playwright install chromium
npm run test:hammer
npm run test:score-audio
```

`test:hammer` includes native/WASM conformance, a real Chromium AudioWorklet
test at 44.1 and 48 kHz, and a production lab lifecycle test. The worklet test starts audio through a user
gesture, checks nonzero finite output and velocity-dependent contact, then
checks silence and cleared diagnostics after reset. The lab test also verifies
that a full sweep can pause after the eight-beat timing probe completes, resume
without losing sample-frame progress, stop, and switch back to the basic piano.
`test:score-audio` protects
the existing basic piano's standalone practice-player integration. A preinstalled
compatible Chromium can be selected with `PIANO_CHROMIUM_PATH`.

In the 88-key lab, select a key and attack velocity to compare six equal strikes at 2 or 8 Hz. Each press lasts 80 ms, leaving 420 or 45 ms before the next strike. The two release gestures hold the same note for 400 ms and vary only the MIDI release velocity (16 or 112). Each button starts from reset so that damper and string history within a sequence are repeatable.

### Key return and fast repetition

Generate an experimental full keyboard with `python fixtures/physical-keyboard/generate.py --key-return-ms 120 --output work/return-120.mlpiano` after creating the `work` directory. Load that pack in the lab before starting the 88-key engine, or pass it to `moonlight-render --model`. Repeat the same gestures with the bundled keyboard for the immediate-return control. The optional field `key_return_ms` accepts a single finite time from 1 to 1000 ms. Omitting it retains the original action and all existing packs.

Standard MIDI provides note and release commands without a continuous key-position sensor. Each key tracks its own recovery in rendered frames. The first press after initialization or reset has full travel. A struck or silently depressed key spends that travel. Recovery starts once the key is up and the rebounding hammer has reached the backcheck. It proceeds independently of sustain, sostenuto and whether the note has a damper. A second press before any recovery holds the key down without changing the current hammer, shift contact or stored string motion. A nonpositive note-on acts as a release at velocity zero. Additional releases of an already raised key leave recovery and damper speed unchanged.

For an eligible press, divide the available frames by the full-return frame count and cap the result `u` at one. The hammer starts with its existing velocity curve multiplied by `u(2−u)`. The kinetic work of the player therefore scales with the square of that fraction. This changes the initial condition of the nonlinear contact solve. The acoustic output retains the previous string and board motion. Release velocity changes the damper closing rate from 20 to 80 normalized lift units per second. At 48 kHz the slow lab gesture allows full travel. For a caught hammer and a 45 ms gap the 120 ms pack launches at 60.94% of fresh speed.

The [initial calibration](evidence/full-keyboard/README.md#hammer-return-during-fast-repetition) selected 120 ms on the dry C4/96 recording. Other takes showed both improvements and regressions. The number represents equivalent controller travel, with no measured physical key position or jack geometry. The [follow-up comparison](https://github.com/winter-loo/moonlight-piano/issues/15#issuecomment-7652994604) uses all 15 MIDI commands in each recorded sequence.

### Una corda on grand models

The unison, board and full physical keyboard accept continuous grand hammer shift in the lab's Una corda slider and as `una_corda` in offline scores. Each strike latches the current position. On two- and three-string notes the outer string progressively leaves the hammer footprint, with the remaining strings carrying the contact force. The omitted string can still receive bridge energy. A single-string note keeps its normal projection. Softer felt at a different impact location and the upright's shorter hammer travel require separate models. WebAssembly ABI 8 adds event kind 9 and reports pedal position as diagnostic 18 (zero-based). [Isolated and coupled string measurements](evidence/full-keyboard/grand-shift-control.zip)

To replay a coupled control, run `cargo run --release -p moonlight-dsp --example full_keyboard_probe -- --grand-shift 0.5 48000 36 80 work/shift-c2`. Compare the SHA-256 of `stereo.f32le` with the archive's `una-corda/rows.json` entry for `[36,48000,false,0.5]`. The same command accepts MIDI 24, 36 and 60, rates 44100 and 48000, and positions 0, 0.5 and 1 for the 18 coupled controls.

### Dry microphone placement and motion

In the 88-key lab, choose the microphone position and pair under **下次启动的拾音机位**, then start the engine. Performer, inside and audience positions each support an 18 cm spaced omni pair and a coincident 90° XY cardioid pair. The lab displays the earliest propagation delay, the filter storage, stereo correlation and the level change on folding to mono. The last two readings require a measurable signal. To compare positions, replay the same gesture with one monitor gain.

The offline renderer accepts the same positions. Add `--capture inside/xy-cardioid --float-reference` to a full-keyboard render to save the floating-point stereo output alongside the PCM16 audition. Each channel uses a fixed digital sensitivity of 3/32 per modeled pascal, independent of line gains, distance and direction. For a pressure comparison, divide the floating-point capture by 3/32 before computing absolute levels. See the [60-case output study](evidence/full-keyboard/README.md#digital-headroom-for-the-microphone-pair) for the overload controls and rounding error. To specify that geometry in metres, use `--capture 0.18,0.05,0.25/xy-cardioid --capture-aim 0,0,0`. The center must sit at least 5 cm above the source plane and within 8 m of its origin. The XY pair aims at the origin by default. These renders include direct radiation from the bridge strip. In **演奏中移动麦克风**, adjust left/right position, front/back position and height while the strings are sounding. XY also lets you slide its point of aim across the source plane. Each control eases over half a second of engine time and the metre readouts show the applied coordinates. Lid and cabinet radiation, occlusion and room reflections remain open.

To render a half-second move from inside to the audience at 48 kHz, add `--move-to 0,2,1.2 --move-frames 6000,30000` to the native capture command. For a turn in place, use `--move-to 0.18,0.05,0.25 --move-frames 6000,30000 --end-aim 0.8,0,0` with the inside XY pair. The target pose and frame interval appear in the render report. Both hosts interpolate propagation delay and pickup strength between successive receiver positions. The native control interval is 128 frames regardless of output block size. For an independent per-sample bridge-field comparison, use the Python tool's `--orientation focus` option.

### Sostenuto on the physical keyboard

In the board or full-keyboard lab choose **三踏板交叠 · 捕获 C5 后击 G4**. A C5 strike precedes the sostenuto catch. With the hammer shifted to 75% and sustain at 50%, the player releases C5 and strikes G4. Sustain releases first, followed by the shift and then the latch. The three sliders display the engine's applied positions. At 44.1 and 48 kHz, the board-octave stereo control changed by up to 77, 40 and 179 PCM16 steps when sustain, sostenuto and una corda were individually removed. Run `python scripts/review-soundboard.py` and inspect the four `threePedals` render directories under each rate in `work/board-review/resonance`. [Score and stereo control hashes](evidence/full-keyboard/three-pedal-gesture.json)

The middle pedal catches depressed keys on crossing MIDI controller position 0.5, including a silently depressed key with a damper. Notes played later remain independent until another pedal press. The held damper stays lifted while the key returns. Releasing the latch restores the ordinary continuous sustain and key-controlled damper trajectory. The full-keyboard lab and board lab expose the slider. **中踏板捕获 C5** releases the silent receiver before playing the driver so the catch can be heard and inspected. Offline CSV uses `sostenuto` with a position between 0 and 1. WebAssembly carries the same sample-timed event as kind 8 and reports the applied position.

In the board-octave control, releasing C5 under sostenuto produced the same stereo PCM16 file as holding the key until the latch released, at 44.1 and 48 kHz. Both differed from the damped control by up to eight PCM16 steps. The native integration test also exercises later strikes, partial sustain, repeated controller messages and reset. [Control hashes and release-tail measurements](evidence/full-keyboard/sostenuto-receiver.json)

### Key, backcheck, damper and pedal sound

In the 88-key lab raise **机械声音量** and select **依次踩放三个踏板** to hear the sustain, sostenuto and shift pedals in sequence without a key strike. Compare **机构磨损** at the two ends of the slider, then try **三踏板交叠 · 捕获 C5 后击 G4**, the fast repeats and the two release speeds. Use **关闭机械声** for the original instrument. Each demo starts from reset and reapplies the current controls. Engine reset itself restores zero level and wear.

The four-column event file accepts `mechanical_level` and `mechanical_wear` in [0, 1] with note field zero. The worklet uses `mechanical-level` and `mechanical-wear` (WASM event kinds 10 and 11). These controls apply to the 88-key engine. For example, at 48 kHz the following score allows full gain to settle, moves one pedal, strikes C4 and releases the key under sustain.

```csv
0,mechanical_level,0,1
0,mechanical_wear,0,0.35
3840,sustain,0,1
9600,note_on,60,0.7
19200,note_off,60,0.9
28800,sustain,0,0
```

A real launch drives the key-bed response. A repeated press with no hammer travel contributes no new strike. The backcheck sounds on the transition out of flight. The key-up impulse follows release speed. A separate damper impulse waits for the moving felt to cross below string clearance. Reaching the boundary and holding it leaves the string free. A zero-clearance damper lands at zero lift. A key without a damper cannot excite the rail.

The three pedals track their own targets. Excitation uses the change in controller value times the remaining travel of a 10 ms first-order follower. A duplicate target adds no impulse. Four pairs of damped resonators carry the key, backcheck, rail and pedal signals. Wear changes edge excitation and seeded friction. The longest tail is 396 ms. Level slews through its full range in 20 ms. Each channel adds at most 0.02 full scale before final float rounding. No action recording is embedded in a pack.

The action signal is a separate dry stereo pickup mixed after the line or microphone path. Its delay and level do not follow the microphone. Mute it for pressure measurements, transfer estimates and comparisons of the bridge radiation. The resonator settings and pan weights are engineering choices. See the [gesture measurements and limits](evidence/full-keyboard/README.md#mechanical-sound-under-isolated-and-combined-gestures).
