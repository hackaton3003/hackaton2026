"""verify.py read-back: a drive still spinning up after the tray reload is not a bad disc (BRN-7/8)."""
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

DATA = b"disc bytes " * 1000


class FlakyDrive:
    """Opens fine, but the first `fail_reads` opens fail on their first read (EIO), or return b''."""

    def __init__(self, fail_reads, empty=False):
        self.fail_reads, self.empty, self.opens = fail_reads, empty, 0

    def open(self, path, mode="rb", buffering=-1):
        self.opens += 1
        f = io.BytesIO(DATA)
        if self.opens <= self.fail_reads:
            if self.empty:
                f = io.BytesIO(b"")
            else:
                def read(_n=-1):
                    raise OSError(errno.EIO, "Input/output error")
                f.read = read
        return f


class ReadBackTest(unittest.TestCase):
    def run_read_back(self, drive, wait_s=90, clock=None):
        with mock.patch.object(verify, "open", drive.open, create=True), \
             mock.patch.object(verify.time, "sleep"), \
             mock.patch("sys.stdout", io.StringIO()) as out:
            if clock:
                with mock.patch.object(verify.time, "monotonic", clock):
                    return verify.read_back("/dev/sr0", len(DATA), wait_s), out.getvalue()
            return verify.read_back("/dev/sr0", len(DATA), wait_s), out.getvalue()

    def test_first_read_eio_is_retried(self):
        drive = FlakyDrive(fail_reads=3)
        got, out = self.run_read_back(drive)
        self.assertEqual(got, hashlib.sha256(DATA).hexdigest())
        self.assertEqual(drive.opens, 4)
        self.assertIn("PROGRESS verify 100", out)

    def test_empty_first_read_is_retried(self):
        drive = FlakyDrive(fail_reads=2, empty=True)
        got, _ = self.run_read_back(drive)
        self.assertEqual(got, hashlib.sha256(DATA).hexdigest())

    def test_gives_up_after_the_deadline(self):
        ticks = iter(range(0, 1000, 10))
        with self.assertRaises(OSError):
            self.run_read_back(FlakyDrive(fail_reads=10**6), wait_s=30, clock=lambda: next(ticks))

    def test_short_read_after_start_is_an_error(self):
        class Short(FlakyDrive):
            def open(self, path, mode="rb", buffering=-1):
                return io.BytesIO(DATA[:100])
        with self.assertRaises(OSError) as cm:
            self.run_read_back(Short(0))
        self.assertIn("short read", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
