"""Watchlist tab, second pass (2026-12-09): a site page that fails to load
during a check (witanime's fast path answers [] for any error) must not be
taken as "the show has no episodes"."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
__import__("tests")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = []

SITE = "https://witanime.site/anime/show/"
TEMPLATE = "https://witanime.site/episode/show-{x}/"


def _app():
    from PyQt6.QtWidgets import QApplication
    if not _APP:
        _APP.append(QApplication.instance() or QApplication([]))
    return _APP[0]


class EmptyPageTests(unittest.TestCase):
    def setUp(self):
        _app()

    def run_check(self, entry, site):
        from PyQt6.QtCore import Qt
        from ui import watchlist_tab as wt
        th = wt.WatchlistCheckThread([entry])
        done, status = [], []
        direct = Qt.ConnectionType.DirectConnection
        th.entry_done.connect(lambda *a: done.append(a), direct)
        th.entry_status.connect(lambda *a: status.append(a), direct)
        with mock.patch("ui.search_tab._make_headless_driver"), \
                mock.patch("ui.search_tab.AnimeDetailsThread.detect_entries", return_value=site), \
                mock.patch.object(wt, "torrent_latest", side_effect=lambda w, m: m):
            th.run()
        return done, status

    def test_a_show_with_new_episodes_keeps_them_when_its_page_fails(self):
        # Ep 9-10 new, waiting to download; the check's page load comes back empty.
        entry = {"url": SITE, "title": "Show", "seen_max": 8, "latest_max": 10, "site_max": 10,
                 "latest_template": TEMPLATE, "new_count": 2}
        done, status = self.run_check(entry, [])
        self.assertEqual([], done)                               # entry left as it was
        self.assertEqual((SITE, "Check failed"), status[-1])

    def test_a_new_show_with_no_episodes_yet_is_still_baselined_at_0(self):
        entry = {"url": SITE, "title": "Show", "seen_max": None, "latest_max": None,
                 "latest_template": "", "new_count": 0}
        done, _ = self.run_check(entry, [])
        self.assertEqual([(SITE, 0, 0, "", True, 0)], done)
        entry = dict(entry, seen_max=0, latest_max=0, site_max=0)    # still none out
        done, _ = self.run_check(entry, [])
        self.assertEqual([(SITE, 0, 0, "", False, 0)], done)

    def test_a_page_that_loads_still_counts(self):
        entry = {"url": SITE, "title": "Show", "seen_max": 8, "latest_max": 10, "site_max": 10,
                 "latest_template": TEMPLATE, "new_count": 2}
        done, _ = self.run_check(entry, [{"max_ep": 11, "template": TEMPLATE}])
        self.assertEqual([(SITE, 11, 3, TEMPLATE, False, 11)], done)


if __name__ == "__main__":
    unittest.main()
