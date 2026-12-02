"""Supplement the compiler/link boundary with a fail-closed source policy.

Not a general Rust parser or proof: the no_std object and render tests are the
primary checks. New realtime source files/imports require explicit review here.
"""
import pathlib
import hashlib
import re

root = pathlib.Path(__file__).resolve().parents[1]
source = root / 'crates/moonlight-dsp/src'
expected = {'lib.rs', 'realtime.rs', 'basic.rs', 'unison.rs', 'unison/storage.rs'}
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
audited_setup = {
    'lib.rs': '3c035c57aa3833acd7c032c1600ded71a86253d353304060bdba4bad180b0484',
    'unison/storage.rs': 'bfd3a765fe8458e16d01826b1282a8f0551ebdd7334a658757a388a33d087a9e',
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
