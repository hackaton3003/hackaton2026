"""verify.py read-back (BRN-7/8): exact sectors only, a spinning-up drive is retried, no medium is its own case."""
import errno
import hashlib
import importlib.util
import io
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("verify", HERE.parent / "verify.py")
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)

SECTOR = verify.SECTOR
DATA = bytes(range(256)) * (SECTOR * 5 // 256)  # 5 sectors


class FakeDrive:
    """A disc of `data` behind open_direct/pread_into. The first `fail` opens fail with `errno_` on open
    (ENOMEDIUM) or on the first read (EIO), or read nothing (`empty`). Reads past the end fail with EIO,
    as a DVD does, and every read is recorded."""

    def __init__(self, data=DATA, fail=0, errno_=errno.EIO, empty=False, short=False):
        self.data, self.fail, self.errno_, self.empty, self.short = data, fail, errno_, empty, short
        self.opens, self.reads, self.closed = 0, [], 0

    def open_direct(self, device):
        self.opens += 1
        if self.opens <= self.fail and self.errno_ == errno.ENOMEDIUM:
            raise OSError(errno.ENOMEDIUM, "No medium found")
        return self.opens

    def pread_into(self, fd, view, offset):
        self.reads.append((offset, len(view)))
        if offset % SECTOR or len(view) % SECTOR:
            raise OSError(errno.EINVAL, "O_DIRECT needs whole sectors")
        if fd <= self.fail:
            if self.empty:
                return 0
            raise OSError(self.errno_, "Input/output error")
        if offset + len(view) > len(self.data):
            raise OSError(errno.EIO, "Logical block address out of range")
        n = SECTOR if self.short else len(view)  # short: the drive returns one sector per call
        view[:n] = self.data[offset:offset + n]
        return n

    def close(self, fd):
        self.closed += 1


class ReadBackTest(unittest.TestCase):
    def read_back(self, drive, size=None, wait_s=90, clock=None):
        size = len(DATA) if size is None else size
        patches = [mock.patch.object(verify, "open_direct", drive.open_direct),
                   mock.patch.object(verify, "pread_into", drive.pread_into),
                   mock.patch.object(verify.os, "close", drive.close),
                   mock.patch.object(verify.time, "sleep"),
                   mock.patch("sys.stdout", io.StringIO())]
        if clock:
            patches.append(mock.patch.object(verify.time, "monotonic", clock))
        for p in patches:
            p.start()
        try:
            return verify.read_back("/dev/sr0", size, wait_s)
        finally:
            for p in reversed(patches):
                p.stop()

    def test_reads_exactly_the_iso_sectors(self):
        # The disc has more readable blocks than the ISO (lead-out padding): never read past the ISO.
        drive = FakeDrive(data=DATA + b"\0" * SECTOR * 4)
        self.assertEqual(self.read_back(drive), hashlib.sha256(DATA).hexdigest())
        self.assertEqual(sum(n for _, n in drive.reads), len(DATA))
        self.assertLessEqual(max(o + n for o, n in drive.reads), len(DATA))
        self.assertEqual(drive.closed, 1)

    def test_more_than_one_chunk(self):
        data = bytes(range(256)) * ((verify.CHUNK * 2 + SECTOR * 3) // 256)
        drive = FakeDrive(data=data)
        self.assertEqual(self.read_back(drive, size=len(data)), hashlib.sha256(data).hexdigest())
        self.assertEqual([n for _, n in drive.reads], [verify.CHUNK, verify.CHUNK, SECTOR * 3])

    def test_short_reads_are_continued(self):
        drive = FakeDrive(short=True)
        self.assertEqual(self.read_back(drive), hashlib.sha256(DATA).hexdigest())

    def test_first_read_eio_is_retried(self):
        drive = FakeDrive(fail=3)
        self.assertEqual(self.read_back(drive), hashlib.sha256(DATA).hexdigest())
        self.assertEqual(drive.opens, 4)
        self.assertEqual(drive.closed, 4)

    def test_empty_first_read_is_retried(self):
        drive = FakeDrive(fail=2, empty=True)
        self.assertEqual(self.read_back(drive), hashlib.sha256(DATA).hexdigest())

    def test_medium_back_in_time_is_fine(self):
        drive = FakeDrive(fail=5, errno_=errno.ENOMEDIUM)
        self.assertEqual(self.read_back(drive), hashlib.sha256(DATA).hexdigest())

    def test_no_medium_until_the_deadline_is_its_own_error(self):
        ticks = iter(range(0, 1000, 10))
        with self.assertRaises(verify.NoMedium):
            self.read_back(FakeDrive(fail=10**6, errno_=errno.ENOMEDIUM), wait_s=30, clock=lambda: next(ticks))

    def test_eio_until_the_deadline_is_a_read_error(self):
        ticks = iter(range(0, 1000, 10))
        with self.assertRaises(OSError) as cm:
            self.read_back(FakeDrive(fail=10**6), wait_s=30, clock=lambda: next(ticks))
        self.assertNotIsInstance(cm.exception, verify.NoMedium)

    def test_disc_shorter_than_the_iso_is_an_error(self):
        # The first read already asks for more than the disc holds, so it is retried until the deadline.
        ticks = iter(range(0, 1000, 10))
        with self.assertRaises(OSError):
            self.read_back(FakeDrive(data=DATA[:SECTOR * 2]), wait_s=30, clock=lambda: next(ticks))

    def test_iso_size_must_be_whole_sectors(self):
        with self.assertRaises(OSError) as cm:
            self.read_back(FakeDrive(), size=len(DATA) - 1)
        self.assertEqual(cm.exception.errno, errno.EINVAL)


class MainTest(unittest.TestCase):
    def main(self, read_back):
        iso = Path(self.enterContext(__import__("tempfile").TemporaryDirectory())) / "disc.iso"
        iso.write_bytes(DATA)
        with mock.patch.object(verify, "read_back", read_back), \
             mock.patch("sys.stdout", io.StringIO()) as out, mock.patch("sys.stderr", io.StringIO()) as err:
            code = verify.main(["verify.py", "/dev/sr0", str(iso)])
        return code, out.getvalue(), err.getvalue()

    def test_match_prints_the_sha(self):
        code, out, _ = self.main(lambda d, s: hashlib.sha256(DATA).hexdigest())
        self.assertEqual((code, out.strip()), (0, hashlib.sha256(DATA).hexdigest()))

    def test_no_medium_exits_3(self):
        def no_medium(d, s):
            raise verify.NoMedium(errno.ENOMEDIUM, "no medium in /dev/sr0")
        code, _, err = self.main(no_medium)
        self.assertEqual(code, verify.EXIT_NO_MEDIUM)
        self.assertIn("no_medium", err)

    def test_mismatch_exits_1(self):
        code, _, err = self.main(lambda d, s: "0" * 64)
        self.assertEqual((code, err.strip()), (1, "mismatch"))


if __name__ == "__main__":
    unittest.main()
