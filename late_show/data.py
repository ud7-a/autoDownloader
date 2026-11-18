"""Sample content for the prototype. Nothing here is live: no site, no download,
no settings file is touched.

Covers: when the real app's Library is on this PC, its saved covers are shown
for the matching titles (read-only); otherwise the placeholder tile.
"""

import json
import os

LIBRARY_FILE = r"C:\Auto Episodes Downloader\watch_later.json"


def _covers():
    try:
        with open(LIBRARY_FILE, encoding="utf-8") as f:
            entries = json.load(f).get("entries") or []
    except (OSError, ValueError):
        return {}
    return {e.get("title"): e.get("cover") for e in entries
            if e.get("title") and e.get("cover") and os.path.exists(e["cover"])}


COVERS = _covers()


def cover(title):
    return COVERS.get(title, "")


VERSION = "5.2.0"

# ------------------------------------------------------------------ Downloader

PROFILES = ["Black Clover 2nd Season", "Tensei Shitara Ken Deshita II",
            "Hyouken no Majutsushi ga Sekai wo Suberu II", "Sousou no Frieren 2nd Season", "One Piece"]
OVERVIEW = {
    "Black Clover 2nd Season": ("Black Clover 2nd Season", 6, 26, 5, "7-26"),
    "Tensei Shitara Ken Deshita II": ("Tensei Shitara Ken Deshita II", 7, 12, 3, "8-12"),
    "Hyouken no Majutsushi ga Sekai wo Suberu II": ("Hyouken no Majutsushi ga Sekai wo Suberu II", 6, 12, 6, "7-12"),
    "Sousou no Frieren 2nd Season": ("Sousou no Frieren 2nd Season", 10, 10, 10, ""),
    "One Piece": ("One Piece", 0, 1150, 0, ""),
}
SOURCES = [("The website", "Arabic subtitles in the video"),
           ("Torrent", "Nyaa and Torrentio · Arabic subtitles added")]
HD_CHOICES = [("Ask me each time", "A question when it happens"),
              ("Download HD right away", "Don't wait for the better version"),
              ("Wait up to 10 minutes for FHD", "Then HD if FHD still isn't there")]
WATCH_SOURCES = [("Torrent first, then the website", "The website takes episodes no torrent has"),
                 ("The website only", "Arabic subtitles in the video")]
SHADERS = [("Anime4K · balanced", "Sharper upscaling, light on the graphics card"),
           ("Anime4K · quality", "Sharpest, needs a stronger graphics card"),
           ("Off", "The picture as it is")]
SOUNDS = ["Default (built-in)", "None", "chime.wav"]
RECENT = [  # day, month · time, anime, episodes, result
    ("16", "Nov · 9:46 PM", "Black Clover 2nd Season", "Ep 6", "Success"),
    ("15", "Nov · 1:12 AM", "Tensei Shitara Ken Deshita II", "Ep 1-7", "Success"),
    ("14", "Nov · 8:30 PM", "Black Clover 2nd Season", "Ep 7", "Failed"),
    ("13", "Nov · 12:38 AM", "Tensei Shitara Ken Deshita", "Ep 1-12", "Partial"),
    ("12", "Nov · 7:05 PM", "Hyouken no Majutsushi ga Sekai wo Suberu II", "Ep 6", "Success"),
]
SAVE_FOLDER = r"C:\Users\Admin\Desktop\Other stuff\animes"

# ------------------------------------------------------------------ Active Tasks

TASK_EPISODES = [  # episode, percent, line
    (7, 64, "8.4 MB/s · 64% of 1.6 GB · 339 seeders"),
    (8, 31, "6.1 MB/s · 31% of 1.6 GB · 288 seeders"),
    (9, 0, "Finding peers..."),
]

# ------------------------------------------------------------------ Search

SEARCH_RESULTS = [  # title, in library, followed
    ("Black Clover 2nd Season", True, True),
    ("Hyouken no Majutsushi ga Sekai wo Suberu II", True, True),
    ("Tensei Shitara Ken Deshita", True, True),
    ("BLEACH: Sennen Kessen-hen - Kashin-tan -", True, False),
    ("Sousou no Frieren 2nd Season", True, False),
    ("Tongari Boushi no Atelier", True, False),
    ("Sousou no Frieren", True, False),
    ("FateZero", False, False),
    ("Tengen Toppa Gurren Lagann", False, False),
]

# ------------------------------------------------------------------ Watchlist

WATCHLIST = [  # weekday, date line, title, state, detail, new episodes
    ("Sat", "Today", "Black Clover 2nd Season", "new", "Ep 7 is out · you have up to Ep 6", 1),
    ("Wed", "Nov 18", "Tensei Shitara Ken Deshita II", "airing", "Ep 8 next · you have up to Ep 7", 0),
    ("Thu", "Nov 19", "Hyouken no Majutsushi ga Sekai wo Suberu II", "airing", "Ep 7 next · you have up to Ep 6", 0),
    ("Fri", "Nov 20", "Sousou no Frieren 2nd Season", "finished", "Finished · all 10 episodes downloaded", 0),
]

# ------------------------------------------------------------------ Library

CONTINUE = ("Black Clover 2nd Season", 6, 40)          # title, episode, percent
LIBRARY_TABS = [("Watching", 4), ("Watch later", 3), ("Completed", 3)]
LIBRARY = [  # title, watched, total, downloaded, status line
    ("Black Clover 2nd Season", 5, 26, 6, "Ep 6 · 40% watched"),
    ("Tensei Shitara Ken Deshita II", 3, 12, 7, "Next: Ep 4"),
    ("Hyouken no Majutsushi ga Sekai wo Suberu II", 6, 12, 6, "Caught up · Ep 7 on Thursday"),
    ("Tongari Boushi no Atelier", 0, 13, 0, "Not started"),
]

# ------------------------------------------------------------------ Anime news

NEWS_TABS = [("All", 17), ("New", 1), ("Airing", 3), ("Coming", 8), ("Waiting", 3), ("Finished", 3)]
NEWS_GROUPS = [
    ("This week", [  # day, sub, title, detail, kind, color, primary, new
        ("14", "Sat · today", "Black Clover 2nd Season", "Episode 7 comes out next · Started 3 October 2026",
         "Airing now", "airing", True, True),
        ("18", "Wed · Nov", "Tensei Shitara Ken Deshita II", "Episode 8 comes out next · Started 1 October 2026",
         "Airing now", "airing", False, False),
        ("19", "Thu · Nov", "Hyouken no Majutsushi ga Sekai wo Suberu II",
         "Episode 7 comes out next · Started 9 October 2026", "Airing now", "airing", False, False),
    ]),
    ("Coming, with a date", [
        ("9", "Jan 2027", "MASHLE: MAGIC AND MUSCLES The Tri-Magicathlon Divine Visionary Final Exam Arc",
         "Announced", "New season coming", "coming", False, False),
        ("Jul", "2027", "Tensei Shitara Slime Datta Ken 4th Season Part 3", "Announced",
         "New season coming", "coming", False, False),
        ("Oct", "2027", "Sousou no Frieren 3rd Season", "Announced", "New season coming", "coming", False, False),
    ]),
]
NEWS_SIDE = [
    ("Coming, no date yet", ["Witch Hat Atelier Season 2", "Kingdom (Zoku-hen)", "[Oshi no Ko] Final Season",
                             "Tsue to Tsurugi no Wistoria Season 3",
                             "Yuusha Party wo Oidasareta Kiyou Binbou 2nd Season"]),
    ("Waiting for news", ["Overlord IV", "Cyberpunk: Edgerunners",
                          "Re:ZERO -Starting Life in Another World- Season 4"]),
    ("Finished", ["Gurren Lagann", "Fate/stay night", "BLEACH: Thousand-Year Blood War - The Calamity"]),
]
# News titles shown with the Library's covers.
NEWS_COVER = {"Black Clover 2nd Season": "Black Clover 2nd Season",
              "Tensei Shitara Ken Deshita II": "Tensei Shitara Ken Deshita II",
              "Hyouken no Majutsushi ga Sekai wo Suberu II": "Hyouken no Majutsushi ga Sekai wo Suberu II",
              "Sousou no Frieren 3rd Season": "Sousou no Frieren 2nd Season"}

# ------------------------------------------------------------------ Video Player

MPV_VERSION = "7.1.1.4"

# ------------------------------------------------------------------ Profiles

PROFILE_PATHS = ["FHD - Mediafire", "FHD - workupload", "FHD - gofile", "FHD - wtsrv", "FHD - mp4upload"]
