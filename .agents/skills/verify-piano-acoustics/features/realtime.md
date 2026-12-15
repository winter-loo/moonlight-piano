# Real-time engine contract

## Sub-features

Preserve timing across host buffers and reject unsupported loads.

## How to get to it (user POV)

Use the Rust DSP entry point exercised by crates/moonlight-dsp/tests/realtime_contract.rs.

## Driving it with verify.py

Run `python .agents/skills/verify-piano-acoustics/verify.py` from the repository root. Inspect commands.log for cargo test --release -p moonlight-dsp --test realtime_contract. Require successful allocation guards, negative control, partition, oversized buffer and event flood tests.

## Gotchas

For performance follow docs/audio/realtime-budget.md and .github/workflows/realtime-safety.yml. Contract tests do not measure hardware latency.
