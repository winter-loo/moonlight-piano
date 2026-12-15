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
# StringCourse::t60_seconds runs in compile_group only. The PCM trim is a shared constant.
# KeyboardSwitchBlockers folds the accepted event slice and three pedal values into one u32.
audited_setup = {
    'capture.rs': 'd3a4cd6f0fe2cab34906660f456794148fef0db170d4b0d646d4ec46fe127680',
    'lib.rs': '9fe9cf89d33af9775ece2365de6efc7012f8cf61129839b7cedd5296955d18ac',
    'unison/storage.rs': '1a8318fcd25878e86ee43bfe87d48a0da8d2ecaacdf5fd5d8aa085c251698386',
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
