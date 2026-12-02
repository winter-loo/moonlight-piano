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
# capture.rs allocates fixed column histories at startup. Control points use fixed-size stack geometry.
audited_setup = {
    'capture.rs': '008043d0ae64bf839bcfcdd520a3f4911a34f7987300fc73c8582bc4ba9075e7',
    'lib.rs': '3e3376c0628e3afd0a424afb1b8cf4dc56cd07fe7b330810eaa9d12e66cdf558',
    'unison/storage.rs': 'b5d5b56195140d25b63c25b861f08f98e198e2075bac5b433e8d21588dbfb0a9',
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
