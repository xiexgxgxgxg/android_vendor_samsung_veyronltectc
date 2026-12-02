#!/usr/bin/env python3
"""Retarget libsec-ril.so's protobuf DT_NEEDED entry at the vendor-only copy.

The stock 6.0.1 blob is linked against protobuf 2.x ("libprotobuf-cpp-full.so").
AOSP 11 ships protobuf 3.x under that exact name, and /system/lib64 is searched
before /vendor/lib64, so the NEEDED entry can only ever resolve to the
incompatible system library: dlopen then fails with

    cannot locate symbol "_ZNK6google8protobuf7Message9SpaceUsedEv"

(plus empty_string_once_init_, CodedInputStream::ReadVarint32Fallback, ...).

The 2.x build is shipped in /vendor/lib64 under a vendor-only name,
libprotobuf-2x.so.  This script rewrites the DT_NEEDED string in .dynstr in
place.  "libprotobuf-cpp-full.so" -> "libprotobuf-2x.so" is shorter, so the
file layout, the section sizes and the ELF headers are untouched; the st_name
offset still points at the (now NUL-padded) string.

Usage: tools/patch_rild_protobuf_needed.py <libsec-ril.so> [--check]
"""

import struct
import sys

OLD = b"libprotobuf-cpp-full.so\x00"
NEW = b"libprotobuf-2x.so"
MAGIC = b"\x7fELF"


def sections(data):
    """Yield (name, sh_offset, sh_size) for every section."""
    if data[:4] != MAGIC or data[4] != 2:
        raise SystemExit("not an ELF64 file")
    e_shoff, = struct.unpack_from("<Q", data, 0x28)
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 0x3A)
    hdrs = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        name, _typ, _flags, _addr, sh_off, sh_size, _link, _info, _align, _ent = \
            struct.unpack_from("<IIQQQQIIQQ", data, off)
        hdrs.append((name, sh_off, sh_size))
    strtab_off = hdrs[e_shstrndx][1]
    out = []
    for name, sh_off, sh_size in hdrs:
        end = data.index(b"\x00", strtab_off + name)
        out.append((data[strtab_off + name:end].decode(), sh_off, sh_size))
    return out


def dynstr(data):
    for name, sh_off, sh_size in sections(data):
        if name == ".dynstr":
            return sh_off, sh_size
    raise SystemExit("no .dynstr section")


def tied_needed(data, str_off, str_size):
    """Offsets inside .dynstr referenced by DT_NEEDED entries."""
    for name, sh_off, sh_size in sections(data):
        if name != ".dynamic":
            continue
        for i in range(sh_size // 16):
            tag, val = struct.unpack_from("<qQ", data, sh_off + i * 16)
            if tag == 0:
                break
            if tag == 1 and str_off <= val < str_off + str_size:
                end = data.index(b"\x00", str_off + val)
                yield str_off + val, data[str_off + val:end]


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    path = sys.argv[1]
    check = "--check" in sys.argv
    data = bytearray(open(path, "rb").read())
    str_off, str_size = dynstr(data)

    hits = list(tied_needed(data, str_off, str_size))
    patched = 0
    for off, cur in hits:
        if cur == NEW:
            print("%s: already patched" % path)
            continue
        if cur != OLD[:-1]:
            continue
        if len(NEW) >= len(cur) + 1:
            raise SystemExit("replacement does not fit")
        if check:
            print("%s: WOULD patch DT_NEEDED %r -> %r" % (path, cur, NEW))
            patched += 1
            continue
        data[off:off + len(cur)] = NEW + b"\x00" * (len(cur) - len(NEW))
        patched += 1
        print("%s: DT_NEEDED %s -> %s" % (path, cur.decode(), NEW.decode()))

    if patched and not check:
        open(path, "wb").write(data)
        print("%s: written, %d bytes (unchanged)" % (path, len(data)))
    elif not hits:
        raise SystemExit("%s: no protobuf DT_NEEDED entry found" % path)


if __name__ == "__main__":
    main()
