#!/usr/bin/python3
"""Read-only provenance assertions for normal Nothing OS 1045 ABL behavior.

Input is one independently extracted public OEM firmware component. Never
opens a block/USB device, executes/distributes bytes, or permits an installer.
The retained allowlist below names normal commands; it deliberately does not
exercise unregistered, diagnostic, or proprietary transport operations.
"""
import hashlib
import lzma
import os
import stat
import struct
import sys
import uuid

ABL_BYTES = 274432
ABL_HASH = 'd08f41bd51f9de5f2b2bf50edf3ec06f4701cf8d43ea3a7b82bcbe4d6ba5ae9e'
FV_HASH = 'edc258d10f27c96172e70e9cc216c90c19234f732b8d5bbcb1738ccb85a0ecca'
COMPRESSION = uuid.UUID('ee4e5898-3914-4259-9d6e-dc7bd79403cf').bytes_le


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(x):
    return hashlib.sha256(x).hexdigest()


def corroborate(abl):
    require(len(abl) == ABL_BYTES and digest(abl) == ABL_HASH and abl.startswith(b'\x7fELF'),
            'Not the exact publicly hashed 1045 ABL')
    offset = abl.index(COMPRESSION)
    require(abl.count(COMPRESSION) == 1 and abl[offset-1] == 2, 'Unexpected LZMA UEFI section')
    start = offset - 4
    tail = start + int.from_bytes(abl[start:start+3], 'little')
    head = start + int.from_bytes(abl[offset+16:offset+18], 'little')
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
    fv = dec.decompress(abl[head:tail], max_length=1 << 20)
    require(len(fv) == 495816 and digest(fv) == FV_HASH, 'Unexpected decoded authenticated ABL hash')
    pe = memoryview(fv)[0xb8:]
    peoff, = struct.unpack_from('<I', pe, 60)
    require(bytes(pe[:2]) == b'MZ' and bytes(pe[peoff:peoff+4]) == b'PE\x00\x00' and
            struct.unpack_from('<H', pe, peoff+4)[0] == 0xaa64, 'Not the expected AArch64 PE')

    def little(off):
        return struct.unpack_from('<I', pe, off)[0]

    def string(off):
        return bytes(pe[off:off+65]).split(b'\x00')[0]

    def target(off):
        raw = little(off)
        require(raw >> 26 == 0b100101, 'Exact ordinary BL was not found')
        displacement = (raw & 0x3ffffff) ^ 0x2000000
        return off + 4*(displacement - 0x2000000)

    names = {}
    for rva in range(0x555e8, 0x55778, 16):
        text, handler = struct.unpack_from('<QQ', pe, rva)
        name = string(text)
        require(name and name not in names and 0x1000 <= handler < 0x59000, 'Novel ABL registration entry')
        names[name] = handler
    require(len(names) == 25 and names[b'flash:'] == 0x352dc and names[b'getvar:'] == 0x376b8 and
            names[b'set_active'] == 0x33424 and all(b'success' not in name for name in names),
            'Expected ordinary slot reporting, no success-marking firmware command')
    require(bytes(pe[0x4ff70:0x4ff76]) == '_a\0'.encode('utf-16le') and
            bytes(pe[0x4ff7e:0x4ff84]) == '_b\0'.encode('utf-16le') and
            bytes(pe[0x46a90:0x46a9a]) == 'boot\0'.encode('utf-16le') and
            target(0x3848c) == 0x38658 and target(0x386b4) == 0x3150,
            'Explicit suffixed boot partition not recognized')
    require(target(0x35b40) == 0x38434 and target(0x38558) == 0x38780 and target(0x38884) == 0x228b8 and
            little(0x38870) == 0x9248f56a and little(0x38874) == 0xd2e0076b and
            little(0x3892c) == 0x528000e3 and string(0x5416a) == b'no',
            'Ordinary successful write no longer clears/reports success and resets retries')
    print('SPACEWAR1045_EXACT_STATIC_BOOT_FLASH_CLEARS_SUCCESS_RESETS_RETRIES_NO_MARK_COMMAND')


def main(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        s = os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_size == ABL_BYTES, 'Only the static exact firmware file')
        with os.fdopen(os.dup(fd), 'rb') as f:
            corroborate(f.read(ABL_BYTES+1))
    finally:
        os.close(fd)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(64)
    main(sys.argv[1])
