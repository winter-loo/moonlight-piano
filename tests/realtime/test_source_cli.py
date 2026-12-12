from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


class SourcePolicy(unittest.TestCase):
    def test_line_endings_preserve_the_audited_wrapper_but_edits_fail(self):
        with tempfile.TemporaryDirectory() as temporary:
            copy = Path(temporary)
            checker = copy / 'scripts/check-realtime-source.py'
            checker.parent.mkdir()
            shutil.copyfile(ROOT / 'scripts' / checker.name, checker)
            for name in ('moonlight-dsp', 'moonlight-physics'):
                source = Path('crates') / name / 'src'
                shutil.copytree(ROOT / source, copy / source)
            wrapper = copy / 'crates/moonlight-dsp/src/lib.rs'
            lf = wrapper.read_bytes().replace(b'\r\n', b'\n')
            for eol in (b'\n', b'\r\n'):
                with self.subTest(eol=eol):
                    wrapper.write_bytes(lf.replace(b'\n', eol))
                    check = subprocess.run([sys.executable, str(checker)], capture_output=True,
                                           text=True, timeout=10)
                    self.assertEqual(check.returncode, 0, check.stderr)
            wrapper.write_bytes(lf + b'pub fn changed_wrapper() {}\n')
            check = subprocess.run([sys.executable, str(checker)], capture_output=True,
                                   text=True, timeout=10)
            self.assertNotEqual(check.returncode, 0)
            self.assertIn('re-audit', check.stderr)
