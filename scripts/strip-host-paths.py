#!/usr/bin/env python3
"""Remove build-host paths from a cross-compiled binary.

Two things need fixing after a cross build:

  * A DT_NEEDED entry can carry the absolute path of a vendor library that has
    no SONAME (libMali.so).  The device provides it under its plain name, so the
    entry is shortened in place.
  * RPATH and string literals may still name build-only directories.  They are
    blanked with spaces so every ELF offset stays valid.

Usage: strip-host-paths.py BINARY PREFIX [PREFIX ...]
"""
import pathlib
import sys


def shorten_needed(data, prefixes):
    changed = False
    for prefix in prefixes:
        needle = prefix + b"/"
        start = 0
        while True:
            idx = data.find(needle, start)
            if idx < 0:
                break
            end = data.find(b"\0", idx)
            if end < 0:
                break
            name = bytes(data[idx:end])
            base = name.rsplit(b"/", 1)[-1]
            if base.startswith(b"lib"):
                data[idx:idx + len(base)] = base
                for i in range(idx + len(base), end):
                    data[i] = 0
                changed = True
            start = end
    return changed


def blank_paths(data, prefixes):
    changed = False
    for prefix in prefixes:
        start = 0
        while True:
            idx = data.find(prefix, start)
            if idx < 0:
                break
            for i in range(idx, idx + len(prefix)):
                data[i] = 0x20
            changed = True
            start = idx + len(prefix)
    return changed


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    binary = pathlib.Path(sys.argv[1])
    prefixes = [p.encode() for p in sys.argv[2:]]
    data = bytearray(binary.read_bytes())
    changed = shorten_needed(data, prefixes)
    changed = blank_paths(data, prefixes) or changed
    if changed:
        binary.write_bytes(data)
        print(f"cleaned build-host paths from {binary.name}")


if __name__ == "__main__":
    main()
