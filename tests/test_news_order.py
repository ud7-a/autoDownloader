"""The Anime news list's order (ui/news_tab.row_order, arrange) and the dates
it sorts on (utils/anime_news.describe's start / ended)."""
import datetime
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils import anime_news as news
from ui import news_tab as nt


def row(title, kind, changed_at=None, **state):
    rec = {"state": {"kind": kind, **state}}
    if changed_at:
        rec["changed_at"] = changed_at
    return ({"url": title, "title": title}, [], rec)


def titles(rows):
    return [a[0]["title"] for a in rows]


class DatesTest(unittest.TestCase):
    def test_states_keep_their_dates_as_numbers(self):
        coming = news.describe({"id": 1, "status": "NOT_YET_RELEASED", "title": {"romaji": "A"},
                                "startDate": {"year": 2027, "month": 7, "day": None}}, None)
        self.assertEqual([2027, 7, None], coming["start"])
        ended = news.describe({"id": 2, "status": "FINISHED", "title": {"romaji": "B"},
                               "endDate": {"year": 2026, "month": 12, "day": 16}}, "RELEASING")
        self.assertEqual([2026, 12, 16], ended["ended"])
        # A date AniList holds wrongly keeps what of it is valid.
        wrong = news.describe({"id": 3, "status": "NOT_YET_RELEASED", "title": {"romaji": "C"},
                               "startDate": {"year": 2027, "month": 2, "day": 30}}, None)
        self.assertEqual([2027, 2, None], wrong["start"])

    def test_records_saved_before_read_their_dates_from_the_words(self):
        self.assertEqual((2027, 1, 10), nt.start_date({"when": "10 January 2027"}))
        self.assertEqual((2027, 10, None), nt.start_date({"when": "October 2027"}))
        self.assertEqual((2027, None, None), nt.start_date({"when": "2027"}))
        self.assertIsNone(nt.start_date({"when": "No date yet"}))
        self.assertEqual((2022, 9, 27), nt.end_date(
            {"detail": "Overlord IV ended 27 September 2022. The story it adapts is still going."}))
        self.assertIsNone(nt.end_date({"detail": "Cyberpunk: Edgerunners has ended."}))


class OrderTest(unittest.TestCase):
    def test_coming_soonest_first_with_a_month_after_its_days(self):
        rows = [row("No date", news.COMING, when="No date yet"),
                row("Year", news.COMING, when="2027"),
                row("October", news.COMING, when="October 2027"),
                row("Jan 19", news.COMING, start=[2027, 1, 19]),
                row("January", news.COMING, when="January 2027"),
                row("Jan 10", news.COMING, when="10 January 2027"),
                row("Next year", news.COMING, start=[2028, 1, 5])]
        self.assertEqual(["Jan 10", "Jan 19", "January", "October", "Year", "Next year", "No date"],
                         titles(nt.arrange(rows, {}, "coming")[0][1]))

    def test_waiting_most_recently_ended_first(self):
        rows = [row("Overlord IV", news.WAITING, detail="Overlord IV ended 27 September 2022."),
                row("Unknown end", news.WAITING, detail="It has ended."),
                row("Sword 2", news.WAITING, ended=[2026, 12, 16]),
                row("Late 2022", news.WAITING, ended=[2022, None, None]),
                row("Blue Exorcist", news.WAITING, ended=[2025, 3, 23])]
        self.assertEqual(["Sword 2", "Blue Exorcist", "Overlord IV", "Late 2022", "Unknown end"],
                         titles(nt.arrange(rows, {}, "waiting")[0][1]))

    def test_airing_next_episode_soonest_first(self):
        now = time.time()
        rows = [row("Later", news.AIRING, next_at=now + 9 * 86400),
                row("No time", news.AIRING),
                row("Just out", news.AIRING, next_at=now - 3600),
                row("Tomorrow", news.AIRING, next_at=now + 86400)]
        self.assertEqual(["Just out", "Tomorrow", "Later", "No time"],
                         titles(nt.arrange(rows, {}, "airing")[0][1]))

    def test_names_ignore_brackets_case_and_count_numbers(self):
        rows = [row("Season 10", news.FINISHED), row("[Oshi no Ko]", news.FINISHED),
                row("season 2", news.FINISHED), row("Naruto", news.FINISHED)]
        self.assertEqual(["Naruto", "[Oshi no Ko]", "season 2", "Season 10"],
                         titles(nt.arrange(rows, {}, "finished")[0][1]))

    def test_all_groups_rows_by_state_after_the_pinned(self):
        rows = [row("F", news.FINISHED), row("W", news.WAITING), row("C", news.COMING, when="2027"),
                row("A", news.AIRING, next_at=time.time() + 60),
                row("P1", news.WAITING), row("P2", news.WAITING)]
        out = nt.arrange(rows, {"P1": 100.0, "P2": 200.0}, "all")
        # The pinned sit with the waiting ones, after airing and coming.
        self.assertEqual([(news.KIND_LABELS[news.AIRING], ["A"]),
                          (news.KIND_LABELS[news.COMING], ["C"]),
                          ("Waiting for next season", ["P2", "P1"]),
                          (news.KIND_LABELS[news.WAITING], ["W"]),
                          (news.KIND_LABELS[news.FINISHED], ["F"])],
                         [(h, titles(g)) for h, g in out])
        # With nothing waiting, still after airing and coming, before finished.
        out = nt.arrange([r for r in rows if r[0]["title"] != "W"], {"P1": 1.0, "P2": 2.0}, "all")
        self.assertEqual(["Airing now", "New season coming", "Waiting for next season", "Finished"],
                         [h for h, _g in out])
        # Only pinned and airing: last.
        out = nt.arrange([r for r in rows if r[0]["title"] in ("A", "P1")], {"P1": 1.0}, "all")
        self.assertEqual(["Airing now", "Waiting for next season"], [h for h, _g in out])

    def test_a_state_filter_has_no_headings_and_keeps_pinned_rows_in_place(self):
        rows = [row("B", news.WAITING, ended=[2020, 1, 1]), row("A", news.WAITING, ended=[2025, 1, 1])]
        self.assertEqual([(None, ["A", "B"])],
                         [(h, titles(g)) for h, g in nt.arrange(rows, {"B": 1.0}, "waiting")])

    def test_new_shows_the_latest_news_first(self):
        rows = [row("Old news", news.COMING, changed_at=100, when="2027"),
                row("Latest", news.FINISHED, changed_at=300),
                row("Middle", news.AIRING, changed_at=200)]
        self.assertEqual(["Latest", "Middle", "Old news"], titles(nt.arrange(rows, {}, "new")[0][1]))


class CaptionTest(unittest.TestCase):
    def test_a_date_gone_by_is_said_in_the_past(self):
        now = datetime.datetime(2027, 1, 12, 12).timestamp()
        self.assertEqual("Aired", nt.when_caption({"kind": news.AIRING, "next_at": now - 60}, now))
        self.assertEqual("Next episode", nt.when_caption({"kind": news.AIRING, "next_at": now + 60}, now))
        self.assertEqual("Was due", nt.when_caption({"kind": news.COMING, "start": [2027, 1, 10]}, now))
        self.assertEqual("Starts", nt.when_caption({"kind": news.COMING, "start": [2027, 1, None]}, now))
        self.assertEqual("Starts", nt.when_caption({"kind": news.COMING, "when": "No date yet"}, now))
        self.assertEqual("Was due", nt.when_caption({"kind": news.COMING, "when": "December 2026"}, now))


if __name__ == "__main__":
    unittest.main()
