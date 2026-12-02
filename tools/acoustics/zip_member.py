"""Load an integrity-checked local ZIP member without unpacking the source corpus."""
import struct
import zlib


def read_member(path, expected_name, limit):
    raw = path.read_bytes()
    sig, _, flags, method, _, _, crc, compressed, size, name_size, extra_size = struct.unpack_from("<I5H3I2H", raw)
    start = 30 + name_size + extra_size
    name = raw[30:30+name_size].decode("ascii")
    if sig != 0x04034B50 or flags not in (0, 8) or method != 8 or name != expected_name:
        raise ValueError(f"unexpected ZIP entry in {path.name}")
    end = len(raw)
    if flags & 8:
        end -= 16
        marker, crc, compressed, size = struct.unpack_from("<4I", raw, end)
        if marker != 0x08074B50:
            raise ValueError(f"missing data descriptor in {name}")
    if compressed != end-start or not 0 < size <= limit:
        raise ValueError(f"invalid member size for {name}")
    stream = zlib.decompressobj(-15)
    plain = stream.decompress(raw[start:end], size+1)
    if len(plain) != size or not stream.eof or stream.unused_data or zlib.crc32(plain) != crc:
        raise ValueError(f"incomplete or corrupt member {name}")
    return plain
