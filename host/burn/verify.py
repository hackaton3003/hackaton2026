#!/usr/bin/env python3
"""Read a burned disc back and compare it with the ISO (PRD BRN-3, BRN-8).

    verify.py DEVICE ISO

Reads exactly size(ISO) bytes from DEVICE and compares sha256 values. Prints `PROGRESS verify <percent>`
lines while reading, then the ISO's sha256 on the last line. Exit status: 0 = match, 1 = mismatch or read
error (reason on stderr). Waits up to 90 s for the drive to report the medium again after growisofs
reloads the tray.
"""
import hashlib
import sys
import time

CHUNK = 4 * 1024 * 1024
WAIT_S = 90


def sha256_file(path: str) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def open_device(device: str, wait_s: float):
    deadline = time.monotonic() + wait_s
    while True:
        try:
            return open(device, "rb", buffering=0)
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)


def read_back(device: str, size: int, wait_s: float = WAIT_S) -> str:
    h, done, last = hashlib.sha256(), 0, -1
    with open_device(device, wait_s) as f:
        while done < size:
            chunk = f.read(min(CHUNK, size - done))
            if not chunk:
                raise OSError(f"short read: {done} of {size} bytes")
            h.update(chunk)
            done += len(chunk)
            pct = done * 100 // size
            if pct != last:
                print(f"PROGRESS verify {pct}", flush=True)
                last = pct
    return h.hexdigest()


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: verify.py DEVICE ISO", file=sys.stderr)
        return 2
    device, iso = argv[1], argv[2]
    try:
        want, size = sha256_file(iso)
        got = read_back(device, size)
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
