# Grand staff audio

## Sub-features

Play, pause, isolate hands, preview notes, switch timbre and recover from failed loading.

## How to get to it (user POV)

Open /docs/practiced-songs/bicycle-built-for-two-grand-staff.html on the harness loopback origin.

## Driving it with Playwright

Run npm run audio:wasm in an exclusive checkout, then npm run test:score-audio. Save TAP and exit code under work/verification in a new run directory. tests/browser/bicycle-score-audio.test.mjs clicks #btn-play, #btn-stop, .pitch-badge-treble, #track-rh and #track-lh. Require onsets 41 and 65 together, 65 and 41 separately, stereo RMS above 0.0001, silence on pause and stop. Check #timbre-warm enables #reverb-slider and #btn-reset restores measure 1. Require the failed-load retry test too.

## Gotchas

Requires the pinned Rust toolchain and wasm32-unknown-unknown. Fail if assets are missing. The harness injects delayed and failed WASM responses only for recovery checks. Preserve any existing generated assets before rebuilding.
