"""Supplement the compiler/link boundary with a fail-closed source policy.

Not a general Rust parser or proof: the no_std object and render tests are the
primary checks. New realtime source files/imports require explicit review here.
"""
import pathlib
import hashlib
import re

root = pathlib.Path(__file__).resolve().parents[1]
source = root / 'crates/moonlight-dsp/src'
expected = {'lib.rs', 'realtime.rs', 'basic.rs', 'unison.rs'}
actual = {str(p.relative_to(source)) for p in source.rglob('*.rs')}
if actual != expected:
    raise SystemExit('Realtime source set changed: update audited closure deliberately')
# The thin public wrapper is part of the contract too. A change requires a
# fresh explicit audit, not merely scanning the inner numeric loop.
# Parameter validation, model parsing and octave assembly allocate only in new.
# The render wrappers borrow buffers, update fixed-size state and map errors.
# The concrete mono and stereo render entry points are checked in the independent object audit.
expected_wrapper_sha256 = '9d116402fc01ac586e15322121326708b3778cf4235bccc57374d0b363b5e43e'
wrapper = (source / 'lib.rs').read_bytes().replace(b'\r\n', b'\n')
if hashlib.sha256(wrapper).hexdigest() != expected_wrapper_sha256:
    raise SystemExit('Public render wrapper changed: re-audit call closure and allocation/error paths')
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
