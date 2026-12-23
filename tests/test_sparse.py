"""Downloads don't write the drive full of zeros (utils/sparse.py)."""
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

from utils import sparse

FAR = 64 * 1024 * 1024
SPARSE = 0x200               # FILE_ATTRIBUTE_SPARSE_FILE


def is_sparse(path):
    return bool(os.stat(path).st_file_attributes & SPARSE)


def on_drive(path):
    import ctypes
    high = ctypes.c_ulong()
    low = ctypes.windll.kernel32.GetCompressedFileSizeW(ctypes.c_wchar_p(path), ctypes.byref(high))
    return (high.value << 32) | (low & 0xFFFFFFFF)


@unittest.skipUnless(sys.platform == "win32", "Windows drives only")
class SparseTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)

    def path(self, *parts):
        path = os.path.join(self.folder, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return path

    def until(self, ok):
        end = time.monotonic() + 5
        while not ok() and time.monotonic() < end:
            time.sleep(0.01)
        return ok()

    def test_a_part_far_into_the_file_takes_only_its_own_room(self):
        path = self.path("Pack", "Ep2.mkv")
        marker = sparse.Marker(self.folder).start()
        self.addCleanup(marker.stop)
        with open(path, "wb", buffering=0) as f:           # open for writing elsewhere, as in aria2
            self.assertTrue(self.until(lambda: is_sparse(path)))
            f.seek(FAR)
            f.write(b"x" * 16384)
        self.assertEqual(FAR + 16384, os.path.getsize(path))
        self.assertLess(on_drive(path), 1024 * 1024)
        marker.stop()
        with open(path, "rb") as f:
            f.seek(FAR)
            self.assertEqual(b"x" * 16384, f.read())

    def test_only_the_downloads_own_files(self):
        for name in ("Ep1.mkv", "Ep1.mkv.aria2", "release.torrent", "Other.mkv"):
            open(self.path(name), "wb").close()
        marker = sparse.Marker(self.folder, "Ep1.mkv")     # a folder other downloads use too
        self.assertTrue(marker.look())
        self.assertFalse(marker.look())                    # once is enough
        self.assertEqual(["Ep1.mkv"], [n for n in sorted(os.listdir(self.folder)) if is_sparse(self.path(n))])
        sparse.Marker(self.folder).look()
        self.assertEqual(["Ep1.mkv", "Other.mkv"],
                         [n for n in sorted(os.listdir(self.folder)) if is_sparse(self.path(n))])

    def test_a_drive_that_cant_do_it(self):
        open(self.path("Ep1.mkv"), "wb").close()
        marker = sparse.Marker(self.folder)
        with mock.patch.object(sparse, "mark", return_value=False) as asked:
            for _ in range(50):
                marker.look()
        self.assertEqual(20, asked.call_count)             # it gives up on that file
        self.assertFalse(sparse.mark(self.path("gone.mkv")))


if __name__ == "__main__":
    unittest.main()
