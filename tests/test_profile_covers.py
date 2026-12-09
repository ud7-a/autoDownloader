"""Covers for Downloader profiles that are neither in the Library nor followed
(utils/profile_covers.py): the carousel showed the empty tile for them.

Run with: py -m unittest discover -s tests
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")

from utils import profile_covers as pc   # noqa: E402

IMAGE = b"\xff\xd8\xff" + b"\0" * 2048


def anilist(found):
    """A fake request: AniList knows the names in `found` ({name: cover url})."""
    asked = []

    def request(url, data=None, headers=None, timeout=None):
        if url == pc.ANILIST_URL:
            name = json.loads(data)["variables"]["s"]
            asked.append(name)
            media = {"coverImage": {"extraLarge": found[name], "large": None}} if name in found else None
            return json.dumps({"data": {"Media": media}}).encode()
        return IMAGE
    return request, asked


class ProfileCovers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aed_pcovers_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(pc, "FOLDER", self.tmp)
        p.start()
        self.addCleanup(p.stop)

    def test_a_cover_is_found_saved_and_then_used(self):
        request, asked = anilist({"Tensei Shitara Ken Deshita": "https://img/ken.jpg"})
        self.assertTrue(pc.wanted("Tensei Shitara Ken Deshita II"))
        path = pc.fetch("Tensei Shitara Ken Deshita II", request=request)
        self.assertEqual(path, pc.cached("Tensei Shitara Ken Deshita II"))
        with open(path, "rb") as f:
            self.assertEqual(IMAGE, f.read())
        # Not on AniList as "... II": found without the season words.
        self.assertEqual(["Tensei Shitara Ken Deshita II", "Tensei Shitara Ken Deshita"], asked)
        self.assertFalse(pc.wanted("Tensei Shitara Ken Deshita II"))   # saved: not asked again

    def test_nothing_found_is_tried_again_after_a_day(self):
        request, asked = anilist({})
        self.assertEqual("", pc.fetch("Unknown Show", request=request))
        self.assertFalse(pc.wanted("Unknown Show"))
        self.assertTrue(pc.wanted("Unknown Show", now=time.time() + pc.RETRY_SECONDS + 1))
        down = mock.Mock(side_effect=__import__("utils.arabic_subs").arabic_subs.SubsError("URLError"))
        self.assertEqual("", pc.fetch("Other", request=down))           # offline: no crash

    def test_the_downloader_uses_it_when_the_library_and_watchlist_have_none(self):
        from ui.downloader_tab import DownloaderWidget
        request, _asked = anilist({"One Piece": "https://img/op.jpg"})
        saved = pc.fetch("One Piece", request=request)
        fake = mock.Mock()
        with mock.patch("utils.watch_later.entries", return_value=[]), \
                mock.patch("utils.config.get_watchlist", return_value=[]):
            covers = DownloaderWidget._profile_covers(fake, ["One Piece", "Nothing Yet"])
        self.assertEqual([saved, ""], covers)


if __name__ == "__main__":
    unittest.main()
