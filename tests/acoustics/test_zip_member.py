import io
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools.acoustics.zip_member import read_member


class NonSeekable(io.BytesIO):
    def seek(self, *args):
        raise io.UnsupportedOperation()


class ZipMemberTest(unittest.TestCase):
    def test_known_sizes_and_trailing_descriptors(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "source.entry"
            for output in (io.BytesIO(), NonSeekable()):
                with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr("study/data", b"sample"*128)
                payload = output.getvalue()
                with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                    member = payload[:archive.start_dir]
                path.write_bytes(member)
                self.assertEqual(read_member(path, "study/data", 768), b"sample"*128)
                with self.assertRaises(ValueError):
                    read_member(path, "other/data", 768)
                with self.assertRaises(ValueError):
                    read_member(path, "study/data", 767)
                damaged = bytearray(member)
                uses_descriptor = struct.unpack_from("<H", damaged, 6)[0] & 8
                crc_offset = len(damaged)-12 if uses_descriptor else 14
                damaged[crc_offset] ^= 1
                path.write_bytes(damaged)
                with self.assertRaises(ValueError):
                    read_member(path, "study/data", 768)
