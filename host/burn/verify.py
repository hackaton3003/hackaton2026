#!/usr/bin/env python3
"""Read a burned disc back and compare it with the ISO (PRD BRN-3, BRN-7, BRN-8).

    verify.py DEVICE ISO

Reads exactly size(ISO) / 2048 sectors from DEVICE with O_DIRECT into page-aligned buffers, and compares
sha256 values. O_DIRECT bypasses the page cache, so the kernel's readahead never asks the drive for sectors
past the end of the burned data, which a DVD answers with EIO although the disc is good.

Prints `PROGRESS verify <percent>` lines while reading, then the ISO's sha256 on the last line.
Exit status:
  0  match
  1  mismatch or read error (reason on stderr): the disc is bad
  3  no medium: the drive reported ENOMEDIUM until the deadline. growisofs ejects and reloads the tray
     after burning, and a slim drive can't pull its tray back in. The disc is probably fine: burn.sh
     answers `RESULT bad reinsert_disc`, and the same plan can be run again to verify only.
Waits up to 90 s for the drive to open and return its first sectors.
"""
import errno
import hashlib
import mmap
import os
import sys
import time

SECTOR = 2048
CHUNK = 2 * 1024 * 1024  # a multiple of SECTOR and of the page size
WAIT_S = 90
EXIT_NO_MEDIUM = 3


class NoMedium(OSError):
    pass


def sha256_file(path: str) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def open_direct(device: str) -> int:
    return os.open(device, os.O_RDONLY | os.O_DIRECT | os.O_NOCTTY | os.O_CLOEXEC)


def pread_into(fd: int, view: memoryview, offset: int) -> int:
    return os.preadv(fd, [view], offset)


def read_exact(fd: int, buf: mmap.mmap, offset: int, n: int) -> bytes:
    """Read n bytes (a multiple of SECTOR) at offset into buf; short reads are continued, never padded."""
    got = 0
    with memoryview(buf) as view:
        while got < n:
            with view[got:n] as part:
                r = pread_into(fd, part, offset + got)
            if r <= 0:
                raise OSError(errno.EIO, f"short read at byte {offset + got}")
            got += r
    return buf[:n]


def open_device(device: str, first: int, buf: mmap.mmap, wait_s: float) -> tuple[int, bytes]:
    """Open DEVICE and read its first `first` bytes, retrying both until wait_s has passed.

    After growisofs reloads the tray the drive can open while the medium is still spinning up, and the
    first read then fails (EIO, ENOMEDIUM) or returns nothing. Neither means the disc is bad (BRN-7/8).
    Raises NoMedium if the last failure before the deadline was ENOMEDIUM.
    """
    deadline = time.monotonic() + wait_s
    while True:
        fd = None
        try:
            fd = open_direct(device)
            return fd, read_exact(fd, buf, 0, first)
        except OSError as e:
            err = e
        if fd is not None:
            os.close(fd)
        if time.monotonic() >= deadline:
            if err.errno == errno.ENOMEDIUM:
                raise NoMedium(errno.ENOMEDIUM, f"no medium in {device}") from err
            raise err
        time.sleep(2)


def read_back(device: str, size: int, wait_s: float = WAIT_S) -> str:
    if size % SECTOR:
        raise OSError(errno.EINVAL, f"ISO size {size} is not a whole number of {SECTOR}-byte sectors")
    h, done, last = hashlib.sha256(), 0, -1
    if size == 0:
        return h.hexdigest()
    buf = mmap.mmap(-1, CHUNK)  # page-aligned, as O_DIRECT needs
    try:
        fd, chunk = open_device(device, min(CHUNK, size), buf, wait_s)
        try:
            while True:
                h.update(chunk)
                done += len(chunk)
                pct = done * 100 // size
                if pct != last:
                    print(f"PROGRESS verify {pct}", flush=True)
                    last = pct
                if done >= size:
                    break
                chunk = read_exact(fd, buf, done, min(CHUNK, size - done))
        finally:
            os.close(fd)
    finally:
        buf.close()
    return h.hexdigest()


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: verify.py DEVICE ISO", file=sys.stderr)
        return 2
    device, iso = argv[1], argv[2]
    try:
        want, size = sha256_file(iso)
        got = read_back(device, size)
    except NoMedium as e:
        print(f"no_medium {e}", file=sys.stderr)
        return EXIT_NO_MEDIUM
    except OSError as e:
        print(f"read_error {e}", file=sys.stderr)
        return 1
    if got != want:
        print("mismatch", file=sys.stderr)
        return 1
    print(want, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
