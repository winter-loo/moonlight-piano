"""Supplement the compiler/link boundary with a fail-closed source policy.

Not a general Rust parser or proof: the no_std object and render tests are the
primary checks. New realtime source files/imports require explicit review here.
"""
import pathlib
import hashlib
import re

root = pathlib.Path(__file__).resolve().parents[1]
source = root / 'crates/moonlight-dsp/src'
expected = {'lib.rs', 'capture.rs', 'realtime.rs', 'basic.rs', 'unison.rs', 'unison/storage.rs'}
actual = {p.relative_to(source).as_posix() for p in source.rglob('*.rs')}
if actual != expected:
    raise SystemExit('Realtime source set changed: update audited closure deliberately')
# The thin public wrapper is part of the contract too. A change requires a
# fresh explicit audit, not merely scanning the inner numeric loop.
# Parameter validation, model parsing and octave assembly allocate only in new.
# The render wrappers borrow buffers, update fixed-size state and map errors.
# The concrete mono and stereo render entry points are checked in the independent object audit.
# StringGroup owns a fixed boxed slice prepared in compile_group. Its storage
# module contains type declarations only. Render methods borrow the elements.
# Direct pickup polarity is folded into each existing radiation scalar in compile_group.
# Contact radiation poles and projections are compiled into a boxed slice at startup.
# BoardKeyboard borrows that slice. A render or reset only updates the existing states.
# The board pickup selection is a copied bool. Both readings use the same free step.
# Per-key springs and slope projections are validated and built at startup.
# All bridge operations reuse the compiled scalars and fixed spring array.
# Coupled keys build only the action at startup. The larger modal state is
# fixed-size and low-order losses are compiled before the first render.
# A returning damper keeps scalar energy, loss and a frame countdown in its
# string group. Motion and reset mutate that state without owning a buffer.
# capture.rs allocates fixed column histories at startup. Control points use fixed-size stack geometry.
# lib.rs validates the two hammer offsets and copies them into each KeyAction at setup.
# A strike evaluates the curve using only those scalars and the incoming velocity.
# key_partial_energies_j borrows the active group between blocks. The iterator
# sums fixed-size arrays on demand and is never called by the render path.
# compile_group stores the transverse damper ratio once. Changes of damper
# contact reuse the fixed axis arrays and scale only the second resistance.
# SoundboardConvolver, DuplexBank, SoundboardTailFdn, CabinetSpatializer, and
# per-key longitudinal modes allocate fixed boxed buffers only in setup/compile
# helpers in lib.rs. DryCapture stores fixed inline zone_shapes prepared in
# capture.rs. Render and reset borrow and overwrite those preallocated buffers.
# StringGroup tracks radiating_partials and active_partials as copied indices
# so apply_impulse skips contact-only modes and free_frame runs one fused pass.
audited_setup = {
    'capture.rs': 'c26f162b06c0b5fa144a21f8c23ed7d0d08ce6cb9ffd36a98853017a098183d4',
    'lib.rs': '6a94601b916522083ce55781088a55719d9756b41e78de03f523e19b9d737774',
    'unison/storage.rs': '62159b3ae503ee39ae8c827b9b38f7b50a15cf2e48060a8751f04f075cbf3df6',
}
for filename, expected_hash in audited_setup.items():
    content = (source / filename).read_bytes().replace(b'\r\n', b'\n')
    if hashlib.sha256(content).hexdigest() != expected_hash:
        raise SystemExit(f'{filename} changed: re-audit render ownership, allocation and error paths')
for filename in ('realtime.rs', 'basic.rs', 'unison.rs', '../../moonlight-physics/src/unison/state.rs', '../../moonlight-physics/src/soundboard/state.rs'):
    text = (source / filename).read_text()
    text = re.sub(r'//[^\n]*', '', text)
    for forbidden in [r'\b(?:std|alloc)\s*::', r'\bunsafe\b', r'\bextern\b',
                      r'\b(?:include|include_str|include_bytes|panic|assert|assert_eq|todo|unimplemented)\s*!',
                      r'\b(?:unwrap|expect)\s*\(', r'\bloop\s*\{',
                      r'\b(?:Mutex|RwLock|Vec|Box|String|VecDeque)\b',
                      r'\b(?:print|println|eprint|eprintln|dbg)\s*!']:
        if re.search(forbidden, text):
            raise SystemExit(f'Forbidden realtime construct in {filename}: {forbidden}')
print('Production realtime source policy checked; C4 and octave compiled-object audit is separate')
