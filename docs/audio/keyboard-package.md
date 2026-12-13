# Portable keyboard packages

The 88-key lab and `moonlight-render` accept legacy V1 keyboard text and an optional V2 envelope. The default instrument stays on its existing V1 bytes. A V2 package carries the V1 model, the identity of its calibration record and the compatibility requirements of both hosts. [Experiment registration](https://github.com/winter-loo/moonlight-piano/issues/24#issuecomment-7659178151)

## Make a package

From the repository root, create an output directory and run the following command. Replace the output path on a second run. The tool refuses to overwrite a file.

```sh
mkdir -p work/package
cargo run --release -p moonlight-model --example package_keyboard -- \
  fixtures/physical-keyboard/full-keyboard.mlpiano work/package/development.mlpiano \
  48000 development dry-line keyboard-test-v1 test-fixture \
  fixtures/physical-keyboard/elastic-calibration.json
```

The arguments after the two paths are the check rate in Hz, voicing ID, capture ID, versioned generator ID, source license ID and provenance file. The example labels an engineering fixture. Use the actual source license and retain the calibration record alongside distributed research instruments. For a [decay trial](keyboard-decay-compiler.md), the corresponding record is `fit.json`. Packaging does not establish rights or authenticate the author. Anyone can generate a new checksum. The record stays outside the package. Compare its SHA-256 separately before relying on the stated origin.

The CLI converts CRLF in incoming **V1 parameters** to LF. The provenance digest covers the file as supplied. Do not normalize, reformat or append bytes to a finished package. Git checks out `.mlpiano` files with LF endings.

## Offline verification of a packaged piano

Keep the expected parameter file, external record and origin labels in a separately reviewed build manifest. From a checkout with the test fixture packaged above, run the following command.

```sh
cargo run --release -p moonlight-model --example verify_keyboard -- \
  work/package/development.mlpiano fixtures/physical-keyboard/full-keyboard.mlpiano \
  fixtures/physical-keyboard/elastic-calibration.json test-fixture keyboard-test-v1 development dry-line
```

The argument order is V2 file, original LF parameter file, original record, license, generator, voicing and capture. The verifier parses and reproduces the entire envelope at both 44.1 and 48 kHz. It writes a single JSON record on success. `packageSha256` covers every byte. `packageBodySha256` omits the digest line as specified below. `parameterSha256` and `provenanceSha256` refer to the two external originals. A change to an origin label, a byte in the record, or an equivalent number with a different spelling in the payload fails the match. Using copies extracted from an untrusted package as the expected inputs would defeat this check.

### The rejected 88-key decay trial

The [registered replay](https://github.com/winter-loo/moonlight-piano/issues/34#issuecomment-7663460936) uses the [frozen development records](evidence/full-keyboard/keyboard-decay-chain.zip) and the [local verification report](evidence/full-keyboard/keyboard-decay-provenance.json). Install Node 22, the repository Rust toolchain and the pinned Python dependencies from `tools/acoustics/requirements.txt`. On Windows append `.exe` to the verifier path.

```sh
cargo test -p moonlight-model --example verify_keyboard
cargo build -p moonlight-model --example verify_keyboard
python -m unittest discover -s tests/acoustics -p test_keyboard_provenance.py -v
python -m tools.acoustics.keyboard_provenance --verifier target/debug/examples/verify_keyboard --check-receipt
```

The offline check validates the current source registry and calibration split. It reads the archived script bytes as data and executes the checked-out compiler. Six original SHA-256 values identify the exact generator and estimator sources. The source comparison permits only Git LF/CRLF conversion after these checks. In particular, only lines 156 and 212 of the original `keyboard_decay.py` use CRLF. The parameter, package and record comparisons allow no such conversion. A source change requires a separately reviewed replay or versioned compiler. Preserve the earlier evidence.

| Package | Voicing | Complete SHA-256 |
| --- | --- | --- |
| `trial-v2.mlpiano` in the new archive | `development` | `31f203e0a9139bceca3784afc95391d78d621d660eb0f6387c13b1e5863eb7c6` |
| `decay-v2.mlpiano` in [native switch evidence](evidence/full-keyboard/native-switch.zip) | `decay-v1` | `03b363792877fc95883871780b299f9c01dd5f4e3d10d1eed49c31a0d54ea155` |

Both packages reproduce the V1 payload and `fit.json` from the [original playback archive](evidence/full-keyboard/keyboard-decay-playback.zip). The switch results belong to the second envelope. Starting from the checked-in baseline, the verifier independently permits only the instrument ID and string decay changes at MIDI 21–87. All 88 rows were checked. The recompiled trial and the full comparison from 63 archived pairs reproduced exactly, including all 15 acoustic failures. **The trial remains rejected.** The [separate chord transfer](keyboard-decay-compiler.md#transfer-to-untrained-dry-chords) also remains failed.

For a local source check, add `--raw work/acoustic-data/raw/qmul-disklavier-pedalling`. This checks the registered deposit, MIDI, stereo AIFF and byte ranges and remeasures the scale. The comparison requires exact measurements, which can differ across FFT or math libraries. The original run used Python 3.12.10, NumPy 2.3.5, SoundFile 0.13.1 and libsndfile 1.2.2. Add `--renderer PATH` to hash the original executable without executing it. The local run verified both options. CI replays derived measurements only and records both flags as false. The pin covers the original receipt, including its registry snapshots. Current registry hashes are reported separately so unrelated source additions do not rewrite history.

**Attribution and review scope.** Beici Liang, [Dataset for Analysing Effects of Piano Pedalling Techniques](https://doi.org/10.5281/zenodo.3242149), Zenodo (2019), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The derived measurements and 16-strike loss fit are described in the [compiler notes](keyboard-decay-compiler.md). The archived source assets stay out of Git and the runtime pack. This audit covers one development transformation from a pinned baseline. Release reviewers still need the baseline's own derivation, all inputs and notices for each actual instrument, manual asset inspection, independent design records and qualified review of relevant patent claims.

## Wire format

Use ASCII with one LF after each line, one blank line between declaration and payload, no byte-order mark, comments or other whitespace. The example below uses placeholders in angle brackets. Numeric fields use unsigned decimal without leading zeros. The two digests use 64 lowercase hexadecimal characters.

```text
MOONLIGHT_PHYSICAL_KEYBOARD_V2
sha256=<package digest>
schema=2
native_abi=1
wasm_abi=8
voicing_id=development
capture_id=dry-line
generator=keyboard-test-v1
source_license=test-fixture
provenance_sha256=<record digest>
asset=keyboard-parameters-v1
range_profile=physical-keyboard-v1
limits=24,3,512
instrument_id=development-88-v2
key_count=88
string_count=221
board_modes=<board row count>
payload_bytes=<payload length>

MOONLIGHT_PHYSICAL_KEYBOARD_V1
<complete V1 parameter rows including final LF>
```

Hash the magic line including its LF, then all bytes from `schema=` through the final LF. Omit the entire `sha256=` line including its LF. The whole file hash used in a release manifest is a separate value. The decoder checks the digest and ABIs, parses the parameter payload through the shared V1 model compiler and reconstructs the declaration from the result. Unsupported schemas, unexpected assets, extra fields, changed field order, discrepancies in length or topology, and nested packages fail. Metadata identifiers accept 1–64 ASCII letters, digits, dots, underscores and hyphens.

The range profile refers to the closed [physical keyboard parameter grammar](../../crates/moonlight-model/src/octave.rs). The limits give the maximum partial count per string, strings per key and total board modes. The file cannot raise them. The 24-partial ceiling requires explicit counts above the V1 default of 16. Each of MIDI 21–108 requires a string row, one to three courses, felt and damper mappings. Each course contributes two polarizations. Effective T60 for both must be 0.001–1,000 s, including modes used only during contact. The parser applies the 0.98 Nyquist guard at the requested playback and solver rates. Full-keyboard validation allows 8–384 kHz subject to these guards. A microphone route additionally limits the rate to 192 kHz. Engine construction can still reject an unsupported route or physical configuration.

## Host behavior and rollback

- All model files in the offline host now have a 1 MiB input limit, including C4 and octave files. Legacy full keyboards now enforce the 64-byte instrument name limit before copying the name into each key. V1 keeps its ordinary comment and whitespace rules and has no integrity claim.
- Pass the package using `moonlight-render --model` as for V1. For V2, the JSON report includes `package.schema`, `package.sha256` and `package.provenanceSha256`. Microphone reports give digital full-scale units and the fixed sensitivity of 0.09375 per modeled pascal. The capture ID in the manifest records the calibration, while the selected microphone route controls playback.
- The Web lab checks a selection in a worker with the actual pickup, seed and sample rate. A failed selection keeps the current audio node and prior accepted file. The next explicit start uses the accepted file. Reselect a known-good pack or clear the selection to restore the bundled keyboard. Keep the original V1 for older hosts, which cannot read V2. A future incompatible ABI or range profile requires a package rebuilt and checked for that host.

The lab reads the file once. The verifier and the next worklet get copies of the same private bytes and a clone of the compiled WebAssembly module. If module cloning fails, the sender can retry with the original binary. A changed sample rate, pickup or module requires a fresh check. Download and compilation, file reading, verification and worklet setup each have a 30-second timeout. Canceling one request leaves a concurrent consumer of the same download intact. An expired read or compilation may still finish internally. Its result cannot select an instrument.

On an explicit keyboard restart, the existing keyboard stays connected until the replacement is ready. If the new device rate fails validation, the old keyboard can still receive notes. Replacing the graph resets transport and playing state. No pointer, live engine memory, held key or sounding tail moves between instances. A restart can be audible. Test the verifier with `node --experimental-strip-types --test tests/unit/keyboard-preflight.test.mjs` and the built lab with `npm run test:hammer`.
- WASM status 1 means invalid data or parameters, 2 means engine construction failed, 3 means checksum mismatch, 4 means incompatible ABI, and 5 means invalid manifest. The initialization API installs a new engine only after successful preparation. A caller using WASM memory directly must refresh views after allocations. Use a separate instance for validation.

The worklet still builds its engine at startup. Do not call the pack loader from a render callback. [#24](https://github.com/winter-loo/moonlight-piano/issues/24) still needs live Web handoff, device timing, listening and host integration. The opt-in native interface below supports prepared replacement of whole instruments.

## Checks

Run `cargo test -p moonlight-model --test keyboard_package` and `cargo test -p moonlight-wasm failed_package_replacement`. The former includes truncation, byte mutation, overlong IDs, rehashed bad metadata and rehashed invalid physics. The latter checks both channels during a sustained strike across failed replacements. The browser test in `tests/browser/c4-hammer-lab.test.mjs` also checks the retained selection and the bytes sent to the worklet on restart.

### Recorded playback checks

The [Windows reproduction bundle](evidence/full-keyboard/keyboard-package-v2.zip) contains the two scripts, example package, input scores, sample hashes and microphone reports. Archive SHA-256 is `833bdbf09d2b5ca86b6e74c89b2c5110fad80ec007923d43d3111cb785c0bd70`. Extract it to `work/package-review`. With the acoustic Python environment and Node installed, use a fresh output folder and substitute your own isolated build output if needed.

```sh
cargo build --release -p moonlight-model --example package_keyboard
cargo build --release -p moonlight-offline
cargo build --release -p moonlight-wasm --target wasm32-unknown-unknown
RUSTFLAGS="-C target-feature=+simd128" cargo build --release -p moonlight-wasm --target wasm32-unknown-unknown --target-dir target-simd
python work/package-review/package_probe.py target/release/examples/package_keyboard target/release/moonlight-render work/package-output
node work/package-review/check_hosts.mjs work/package-output/development.mlpiano work/package-output target/wasm32-unknown-unknown/release/moonlight_wasm.wasm target-simd/wasm32-unknown-unknown/release/moonlight_wasm.wasm
```

The 51,987-byte V2 instrument matched the V1 stereo float WAV byte for byte at 44.1 and 48 kHz. MIDI 60–72 sounded together for 300 ms with seed 17. The scalar and SIMD128 WASM builds at 64 and 512 frames all matched the native 128-frame output exactly, including the samples at release. The encoder also rejected oversized input and refused to overwrite an existing model. Corrupt packages produced no render files. To repeat the separate capture check, render each model at 48 kHz with `--events work/package-review/mic.csv --capture inside/xy-cardioid --duration 0.1 --seed 17 --block-size 128 --float-reference`. Both float WAV files matched, peaking at 0.011330 FS. These are engineering comparisons of the same parameters.

## Prepared replacement for a native Rust host

`moonlight_ffi::keyboard::KeyboardControl::open(route, text, gain)` returns a controller and a renderer. Own the controller on a non-audio thread. Move the renderer to a single callback owner and call only `process_stereo_block` there. Return both endpoints to non-audio code for destruction after stopping the stream. Keep the sample rate, seed and pickup fixed for the session.

- Measure a calibration gesture per instrument and route before staging. Supply a constant amplitude trim in (0, 1]. A valid trim alone cannot establish a loudness match.
- Use `prepare_and_queue` on the controller. The control thread parses the pack, checks compatibility, builds the coefficients and engine, and publishes one candidate. A rejected load leaves the active instrument sounding. Repeating identical text and trim is a no-op. A changed trim or parameter set under the active instrument ID returns `InPlaceUpdateRequired` to protect vibrating strings. This API is for whole instruments with distinct identities. It does not implement in-place parameter changes.
- The first eligible block after keys and pedals are up claims the prepared instrument. Unison width and coupling automation defer the switch until an explicit reset. A held or silent key can keep it queued indefinitely. `cancel` wins only if the callback has yet to claim the slot.
- Both engines process the same incoming events during a transition. With N = floor(sample rate / 40), the replacement weight on frame i is `t²(3 − 2t)`, where `t = i / (N − 1)`. The old weight is its complement. A release tail may still be present when a different instrument takes over. Subsequent frames use only the new output.
- An invalid event block cannot advance the fade. If the active DSP resets after nonfinite output, discard the stale candidate too. If the candidate fails during a fade, reconnect the previous output sample to the still-running original over approximately 1 ms. The recovery tests exercise the failure handlers directly. A real DSP fault can be audible.
- Poll `state()` on the controller. Collect the retired instrument with `collect()` after `Applied` or `Rejected`. The returned result preserves the processing error on rejection. New preparation returns `Busy` until collection or successful cancellation. The callback never frees either whole instrument.

One atomic state and one atomic pointer transfer exclusive ownership of the slot. Successful claim and cancellation are mutually exclusive. The accepted state budget is 8 MiB per engine, two engines maximum, plus 128 KiB for a stereo scratch block, two source texts of at most 1 MiB each, identifiers and bookkeeping. These are bounds on retained payloads. Allocator overhead, temporary preparation memory and platform buffers are separate. The transition temporarily renders two instruments.

### Reproduce the native comparison

Extract the [two keyboard packs and playback metadata](evidence/full-keyboard/keyboard-decay-playback.zip) and the [native switch probe and four Moonlight float anchors](evidence/full-keyboard/native-switch.zip) into the same empty `work/switch` directory. Use the acoustic analysis Python environment and the repository toolchain. Windows executables have an additional `.exe` suffix.

```sh
cargo test --release -p moonlight-ffi
cargo build --release -p moonlight-ffi
rustc --edition 2021 -C panic=abort -C opt-level=3 work/switch/host_transition.rs \
  --extern moonlight_ffi=target/release/libmoonlight_ffi.rlib \
  -L dependency=target/release/deps -o work/switch/host_transition
PYTHONPATH=. python work/switch/check_transition.py work/switch work/switch/host_transition
```

The [registered test](https://github.com/winter-loo/moonlight-piano/issues/24#issuecomment-7660434005) used the original V1 and a V2 envelope around the separate decay trial. Its provenance digest covers the supplied `fit.json`. The CC BY 4.0 source label refers to [Beici Liang’s Disklavier data](https://doi.org/10.5281/zenodo.3242149). The trial is an engineering fixture and fails the complete chord validation requirement. Neither instrument is a release candidate.

The switch starts at the attack of the 13-note chord, 50 ms into the 0.5 s render. Measure both anchors first and attenuate the louder arm to the quieter one. The level tolerance is 0.01 LU. An independent calculation on the original Moonlight stereo anchors reproduced the complete output including the fade endpoints and all subsequent frames.

| Rate | Original trim | Trial trim | Both matched levels | Fade frames | Differing stereo samples |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 44,100 | 0.920249045 | 1 | −37.034582 LUFS | 1,102 | 0 |
| 48,000 | 0.920249224 | 1 | −37.038523 LUFS | 1,200 | 0 |

The two unblended signals during the fade differed by up to 0.00488 FS. Release tests observed zero callback allocations or deallocations across the monitored transitions, errors and cancellations. The existing compiled-object audit covers the DSP kernels. These observations do not extend that static audit to the entire host.

## C11 host

The [public header](../../crates/moonlight-ffi/include/moonlight_keyboard_v1.h) defines seven versioned functions. The legacy ABI query still returns 1. The symbol suffix identifies the interface, independent of the V1 or V2 package that it accepts.

1. Use one control thread for `open`, `prepare`, `state`, `cancel`, `collect` and `close`. Supply the actual package byte count, excluding any terminator. The host owns its input storage and can reuse it when the function returns.
2. Use one audio callback owner for `render`. Supply a 64-bit absolute start frame, two disjoint planar buffers and up to 256 events with 32-bit block-relative offsets. The C wrapper reserves 256 Rust events per session. Caller buffers must each fit within a live allocation. Address checks cannot validate their actual capacity or lifetime.
3. Check `state` even when `render` succeeds. An incoming engine can fail while the old one continues. After `APPLIED` or `REJECTED`, call `collect` to free the retired slot and obtain its result. Stop and join the callback before closing the session once.

The [C11 smoke client](../../crates/moonlight-ffi/tests/keyboard_v1_smoke.c) covers corruption, the queue, cancellation, a held key, an invalid block, a transition and shutdown. The Rust integration tests also compare a capacity-sized mixed event batch against Rust at a clock above 2³² on the inside XY route. No allocation or free was observed in the monitored render calls. A bad second event silences the block and leaves subsequent PCM identical to a fresh control.

### Reproduce the C comparison

Extract both native comparison archives above and [the additional checker and results](evidence/full-keyboard/c-switch.zip) into one **fresh** `work/switch` directory. Keep the original Rust `review.json`. The checker reuses its package and mixer digests. In a Visual Studio x64 developer shell run the following from the repository root with the acoustic Python environment.

```powershell
cargo build --release -p moonlight-ffi
cl /nologo /TC /std:c11 /MD /W4 /WX /Fotarget/release/keyboard_v1_smoke.obj /Fetarget/release/keyboard_v1_smoke.exe crates/moonlight-ffi/tests/keyboard_v1_smoke.c /link target/release/moonlight_ffi.dll.lib
target/release/keyboard_v1_smoke.exe fixtures/physical-keyboard/full-keyboard.mlpiano
cl /nologo /TC /std:c11 /MD /W4 /WX /Fotarget/release/keyboard_v1_switch.obj /Fetarget/release/keyboard_v1_switch.exe crates/moonlight-ffi/examples/keyboard_v1_switch.c /link target/release/moonlight_ffi.dll.lib
$env:PYTHONPATH = (Get-Location).Path
python work/switch/c_transition.py target/release/keyboard_v1_switch.exe target/release/moonlight_ffi.dll
```

The [registered comparison](https://github.com/winter-loo/moonlight-piano/issues/24#issuecomment-7660952944) passed on Windows x64. The independent [C client](../../crates/moonlight-ffi/examples/keyboard_v1_switch.c) matched both archived Rust transition hashes and all 92,100 channel samples from the mixer. The two peaks were 0.0568314 and 0.0568209 FS. The same 0.01 LU tolerance and fade clocks apply. This exercises the shared library offline. The audio-device callback still needs its own deadline test.

## Replacement startup and recovery in the browser

The keyboard worklet's ready message is the first step. The engine also waits for the device to run, within the keyboard startup deadline. A processor error, a closed context, a failed gain connection or cancellation rejects the pending start. The host removes the failed graph and its event listener. Playback controls cannot revive a disconnected processor. Restart to create a fresh graph.

The lab checks the attempt, context, engine state and readiness again before detaching the old keyboard. It publishes the new graph in the same JavaScript turn and lets the previous device finish closing separately. The old graph remains playable on a failed start. This protects explicit restarts. It cannot prevent a fault after the new graph takes over.

Before posting a gesture, the Web engine converts every event time to a nonnegative safe integer frame. An unrepresentable release rejects the batch before any note is sent. Absolute sample frames no longer pass through floating-point seconds. Queue capacity and later device failures remain separate concerns.

Run `node --experimental-strip-types --test tests/unit/keyboard-preflight.test.mjs` for cancellation, shared starts, listener removal, closed devices, retry and invalid frame handling. The [lab browser tests](../../tests/browser/c4-hammer-lab.test.mjs) exercise replacement failures while resuming and a deliberately stalled close. They also check that the playable graph can still accept a new strike. The fault and device delays in these tests are injected.

## Shared phrase-boundary diagnostics

Native switching and the full keyboard in WebAssembly use the same block-end conditions. A silently depressed key counts as held even if no string is sounding. A ringing release can have 221 active strings with every key up. The switch decision therefore uses the accepted block report and pedal positions. It never infers key state from an amplitude threshold.

The optional ABI 8 export `moonlight_keyboard_switch_blockers_ptr()` returns a read-only, little-endian u32 address. Request it once after successful full-keyboard initialization and reacquire it after replacing the engine. A missing export or null pointer means unavailable. Older modules and other instruments have no such reading. Interpret a valid word as the bitwise union below.

| Bit value | Condition at the end of the last accepted block |
| ---: | --- |
| 1 | One or more held keys, including silent keys |
| 2 | Sustain above zero |
| 4 | Sostenuto above zero |
| 8 | Grand hammer shift above zero |
| 16 | Width or coupling automation since the last reset |

An invalid event batch leaves the previous reading intact. An internal nonfinite-output reset clears the discarded state. A zero word describes the key, pedal and automation conditions only. The native host also checks its queue, fade and recovery state. The Web display reads a delayed sample on the existing telemetry schedule. It does not initiate a switch. Browser replacement still requires a new graph and its processor still constructs DSP state during startup.

The [two-rate ABI comparison](evidence/full-keyboard/switch-boundary.zip) uses the original 29544b1 module and this change. All 19,456 successful stereo channel samples and 192,104 bytes of prior diagnostics matched bit for bit. Fourteen invalid batches retained their rejection behavior. Extract the archive, build each revision with `cargo build --release -p moonlight-wasm --target wasm32-unknown-unknown` under Rust 1.82.0 and save each `moonlight_wasm.wasm` under a distinct name. Run `node check_boundary.mjs before.wasm after.wasm fresh.json` with Node 24. The check includes identical buffer contents after rejection without counting those buffers as rendered audio.

### Offline WebAssembly switch comparison

[This Node 24 probe](evidence/full-keyboard/wasm-switch.zip) prepares two isolated ABI 8 instances before rendering. It recomputes the fixed gains from the four 500 ms Moonlight anchors, applies them to the individual float streams, and checks the mixed result against those anchors and the previous Rust and C11 hashes. The first run splits the block at 50 ms as in the native probe. The complementary cubic fade covers both endpoints and lasts floor(sample rate / 40) frames.

| Hz | Outgoing gain | Incoming gain | First and last fade frames | Matched channel samples | Wrong denominator changes |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 44,100 | 0.920249045 | 1 | 2,205–3,306 | 44,100 | 2,188 |
| 48,000 | 0.920249224 | 1 | 2,400–3,599 | 48,000 | 2,379 |

Dividing by the number of frames instead of the last frame index gives the differences above. Rounding the length to the nearest frame also changes 2,188 samples at 44.1 kHz.

The second run keeps every block at 128 frames. With automation, silent and sounding keys, and three pedals in the event sequence, the first eligible frame is 1,152. The outgoing instrument still reports 221 active strings. The incoming instrument is silent. The fade retains 2,202 and 2,398 nonzero channel samples respectively. A corrupt candidate is rejected at each rate. Retrying three rejected batches before and during the fade at each rate leaves the complete stream identical to a clean run.

To repeat, extract `keyboard-decay-playback.zip`, `native-switch.zip`, `c-switch.zip` and `wasm-switch.zip` together under `work/switch`. Use the scalar release module built at f3fb4d6 with the command above. Run `node work/switch/check_crossfade.mjs work/switch target/wasm32-unknown-unknown/release/moonlight_wasm.wasm fresh.json` and compare with `work/switch/result.json`. The verifier records both the checker and module digests. A second local run reproduced the complete JSON byte for byte.

This test exercises an offline JavaScript host. It does not transfer an engine into a running AudioWorklet, recover from an internal DSP fault or measure callback deadlines. The Web lab still requires explicit restart.

## Device changes during and after playback

The physical worklet host listens for `statechange` on its current context until the graph fails, closes or is disposed. Suspension keeps the graph loaded so an outstanding key can be released. Closing the context aborts pending initialization and playback changes, detaches the graph and publishes an unavailable keyboard. A late device notification cannot revive a failed processor. Restart is explicit.

The engine lab uses the audio clock for its eight-beat display. A failed suspend leaves that clock advancing. A failed resume leaves it frozen. Both errors are visible and the control retries from the real device state. The regular practice transport retains its performance clock. The lab ignores delayed key releases after graph loss and stops scheduling comparison checks if either graph has failed.

Run `node --experimental-strip-types --test tests/unit/keyboard-preflight.test.mjs tests/unit/transport-clock.test.mjs` and the lab's `tests/browser/c4-hammer-lab.test.mjs` with the matching worklet and WebAssembly module. The new browser tests exercise external context suspension, resumption and closure after the display stops polling, inject one refusal in each direction during playback and inject a processor failure between note-on and its timed release. These tests do not certify physical device removal or real-time deadlines.
