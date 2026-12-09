"""The Downloader tab's covers (ui/sharp_cover.py): made once and cached, and a
missing or broken image file gives the placeholder instead of an error.

Run with: py -m unittest discover -s tests
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")


class SharpCovers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls._app = QApplication.instance() or QApplication([])

    def image(self, w, h, name="cover.png"):
        from PyQt6.QtGui import QColor, QImage
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(folder, ignore_errors=True))
        img = QImage(w, h, QImage.Format.Format_RGB32)
        img.fill(QColor("#808080"))
        path = os.path.join(folder, name)
        img.save(path, "PNG")
        return path

    def test_made_once_then_cached(self):
        from ui.sharp_cover import sharp_cover
        path = self.image(164, 234)
        pix = sharp_cover(path, 60, 86, 12, 1.0)
        self.assertFalse(pix.isNull())
        self.assertIs(pix, sharp_cover(path, 60, 86, 12, 1.0))

    def test_missing_and_broken_files_give_the_placeholder(self):
        from ui.sharp_cover import cover_or_placeholder, sharp_cover
        broken = os.path.join(os.path.dirname(self.image(10, 10)), "broken.jpg")
        with open(broken, "wb") as f:
            f.write(b"not an image")
        self.assertIsNone(sharp_cover(broken, 60, 86, 12, 1.0))
        for path in (broken, "", os.path.join(os.path.dirname(broken), "gone.jpg")):
            self.assertFalse(cover_or_placeholder(path, 60, 86, 12, 1.0).isNull(), path)


if __name__ == "__main__":
    unittest.main()
