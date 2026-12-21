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
audited_setup = {
    'capture.rs': 'd3a4cd6f0fe2cab34906660f456794148fef0db170d4b0d646d4ec46fe127680',
    'lib.rs': '41955fedd9d59a2abadd21d468648813694199e18f5f49595157cc80543eac99',
    'unison/storage.rs': 'a2d07591b2ee4e4471163e193068d5e4e7ea6529d3af6e2b36c738e66f9186db',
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
