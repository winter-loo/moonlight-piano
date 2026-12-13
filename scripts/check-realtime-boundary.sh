#!/bin/sh
# Run from the repository root, on Linux CI or a developer toolchain.
set -eu
mkdir -p work/realtime
# Compile the actual production render closure, not a parallel test renderer.
cat > work/realtime/audit.rs <<'RUST'
#![no_std]
extern crate self as moonlight_physics;
#[path="../../crates/moonlight-physics/src/unison/state.rs"] pub mod unison;
#[path="../../crates/moonlight-physics/src/soundboard/state.rs"] pub mod soundboard;
#[path="../../crates/moonlight-dsp/src/realtime.rs"] pub mod realtime;
#[path="../../crates/moonlight-dsp/src/unison.rs"] pub mod unison_keyboard;
RUST
for ports in 13 88; do
cat >> work/realtime/audit.rs <<RUST
#[no_mangle]
pub fn BoardKeyboard${ports}_process_block(e: &mut unison_keyboard::BoardKeyboard<'_, $ports>, start: u64, events: &[realtime::PianoEvent], out: &mut [f32]) -> Result<realtime::BlockReport, realtime::RenderError> {
    e.process_block(start, events, out)
}
#[no_mangle]
pub fn BoardKeyboard${ports}_process_stereo_block(e: &mut unison_keyboard::BoardKeyboard<'_, $ports>, start: u64, events: &[realtime::PianoEvent], l: &mut [f32], r: &mut [f32]) -> Result<realtime::BlockReport, realtime::RenderError> {
    e.process_stereo_block(start, events, l, r)
}
RUST
done
rustc --edition=2021 --crate-type lib --emit=obj -C opt-level=3 -C panic=abort \
  -C overflow-checks=no work/realtime/audit.rs -o work/realtime/audit.o
nm -g work/realtime/audit.o > work/realtime/defined-symbols.txt
nm -u work/realtime/audit.o > work/realtime/undefined-symbols.txt
# Both parts are required: real render code must survive compilation, and the
# object may depend only on reviewed bounded memory intrinsics (ELF or Mach-O).
python3 scripts/check-realtime-symbols.py \
  work/realtime/defined-symbols.txt work/realtime/undefined-symbols.txt
python3 scripts/check-realtime-source.py
