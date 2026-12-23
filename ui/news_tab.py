"""Anime news: what's next for each anime in the Library.

Each anime with its state from AniList (utils/anime_news.py), in a section per
state (the Shelves design): airing seasons as cards, coming ones as a sideways
shelf of posters, and waiting, finished and the rest as short lists. The search
bar at the top follows an anime that isn't in the Library: it is picked on
AniList and shows up like the rest. A filter strip narrows the list; "Not the right anime?"
fixes a wrong match; an airing season has "Find in Search", which searches the
anime sites for it. A Library anime finished with no next season out yet sits
under "Waiting for next season", just above "Waiting for news", until one is out
(ui/next_season.py).
The app checks once a day in the background and posts a
Windows notification when a season is announced, gets a date or starts airing
(AppWindow._on_news_changes).
"""
import datetime
import itertools
import re
import time
import unicodedata

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPen, QPixmap, QRegion
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from qfluentwidgets import (Action, BodyLabel, CardWidget, IndeterminateProgressRing, InfoBar, InfoBarPosition, LineEdit,
                            MessageBoxBase, PrimaryPushButton, PushButton, RoundMenu,
                            SmoothScrollArea, SubtitleLabel, ToolButton)

from utils import anime_news as news
from utils import watch_later as wl
from utils.config import app_settings, config_lock, save_config
from ui import icons
from ui import theme as t
from ui.name_select import selectable
from ui.smooth_scroll import clock
from ui.watch_later_tab import _muted, _poster

# Filter strip: key, label, the states it shows ("new": any state, news from the
# last 7 days -- the rows tagged "New").
FILTERS = (("all", "All", news.KINDS),
           ("new", "New", news.KINDS),
           ("airing", "Airing", (news.AIRING,)),
           ("coming", "Coming", (news.COMING,)),
           ("waiting", "Waiting", (news.WAITING, news.PAUSED)),
           ("finished", "Finished", (news.FINISHED,)))
ORDER = {k: i for i, k in enumerate((news.AIRING, news.COMING, news.WAITING, news.PAUSED,
                                     news.FINISHED, news.UNKNOWN))}
# The Shelves design (.taste-skill/news_compare, option B): airing seasons as wide
# cards, coming ones as a sideways shelf of posters, the rest as short lists.
CARD_W, CARD_H = 360, 128      # an airing season's card (its width before CardGrid sets it)
CARD_MIN_W = 340               # the narrowest a card gets: the row holds as many as fit
CARD_GAP = 16
CARD_COVER = (74, 104)
TILE_W = 148                   # about how wide a coming season's poster is: tiles_across()
TILE_RATIO = 650 / 460         # its height by its width: AniList's posters
TILE_GAP = 16
SLIDE_MS = 480                 # the shelf's slide to its next page
LIST_COVER = (28, 40)          # a short list row's poster
LIST_ROW_H = 52
SECTION_GAP = 32


def _find_button(followed, height=t.COMPACT_H):
    """An airing card's Find button, a compact secondary one: "Find to download"
    (its download sign in the accent) for a followed anime with nothing
    downloaded yet, "Find in Search" otherwise. Not filled with the accent: three
    airing cards made three primary buttons on one page (the consistency spec)."""
    if followed:
        return t.fluent_button(PushButton(t.accent_icon(icons.Regular.DOWNLOAD), "Find to download"), "normal",
                               level=2, height=height)
    return t.fluent_button(PushButton(icons.Regular.SEARCH, "Find in Search"), "normal", level=2, height=height)


def short_date(parts):
    """'16 Dec 2026', 'Dec 2026' or '2026' from (year, month, day); '' for None."""
    if not parts:
        return ""
    year, month, day = parts
    if month and day:
        return f"{day} {_MONTHS[month - 1][:3]} {year}"
    return f"{_MONTHS[month - 1][:3]} {year}" if month else str(year)


def card_caption(state, now=None):
    """What an airing card's date is: 'Episode 12 airs' (or 'Episode 12 aired'
    once the time has gone by), 'Next episode' / 'Aired' with no number -- so
    the line reads as one sentence: 'Episode 12 airs Thu 24 Dec'."""
    ep = state.get("next_ep")
    caption = when_caption(state, now)
    if not ep:
        return caption
    return f"Episode {ep} aired" if caption == "Aired" else f"Episode {ep} airs"


def list_note(state):
    """A short list row's one line: when the season ended and where its story
    is ('Ended 16 Dec 2026. Story still running'), or what to do about a row."""
    kind = state.get("kind")
    if not kind:
        return "Waiting for the first check."
    if kind == news.UNKNOWN:
        return "AniList found no match. Pick it from the ⋯ menu."
    if kind == news.PAUSED:
        return state.get("headline") or ""
    detail = state.get("detail") or ""
    source = ("Story still running" if "still going" in detail else
              "Story on hiatus" if "on hiatus" in detail else
              "Story finished" if "has ended too" in detail else
              "Original anime" if "original anime" in detail.lower() else "")
    ended = end_date(state)
    return ". ".join(p for p in (f"Ended {short_date(ended)}" if ended else "", source) if p)


def two_lines(text, font, width):
    """`text` wrapped into at most two lines of `width`, the second ending in "…"
    when it doesn't fit. When it fits in two, the break goes where the lines
    come closest in length: a greedy break left "II" alone under "The Iceblade
    Sorcerer Shall Rule the World"."""
    from PyQt6.QtGui import QFontMetrics
    fm = QFontMetrics(font)
    if fm.horizontalAdvance(text) <= width:
        return text
    parts = text.split(" ")
    best = None
    for i in range(1, len(parts)):
        a, b = " ".join(parts[:i]), " ".join(parts[i:])
        wa, wb = fm.horizontalAdvance(a), fm.horizontalAdvance(b)
        if wa <= width and wb <= width and (best is None or max(wa, wb) < best[0]):
            best = (max(wa, wb), a, b)
    if best is not None:
        return best[1] + "\n" + best[2]
    words, first = parts, ""
    while words and fm.horizontalAdvance((first + " " + words[0]).strip()) <= width:
        first = (first + " " + words.pop(0)).strip()
    if not first:                      # one word wider than the line
        return fm.elidedText(text, Qt.TextElideMode.ElideRight, width)
    rest = " ".join(words)
    return first + "\n" + fm.elidedText(rest, Qt.TextElideMode.ElideRight, width)


def checked_text(ts, now=None):
    """'checked today at 09:12', 'checked 30 Oct at 09:12', or 'not checked yet'."""
    if not ts:
        return "not checked yet"
    when = datetime.datetime.fromtimestamp(ts)
    today = datetime.datetime.fromtimestamp(now or time.time()).date()
    day = "today" if when.date() == today else f"{when.day} {when.strftime('%b')}"
    return f"checked {day} at {when.strftime('%H:%M')}"


def in_filter(key, rec):
    """Does a row with this record belong under filter `key`?"""
    if key == "all":
        return True
    if key == "new":
        return news.is_fresh(rec)
    kinds = dict((k, ks) for k, _l, ks in FILTERS)[key]
    return ((rec or {}).get("state") or {}).get("kind") in kinds


_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")
_DATE_TEXT = re.compile(r"(?:(\d{1,2}) )?(?:(" + "|".join(_MONTHS) + r") )?(\d{4})")


def date_from_text(text):
    """(year, month, day) from a date as anime_news words it ('10 January 2027',
    'October 2027', '2027'; None for a part not given), or None. For records saved
    before states kept their dates as numbers."""
    m = _DATE_TEXT.search(text or "")
    if not m:
        return None
    day, month, year = m.groups()
    month = _MONTHS.index(month) + 1 if month else None
    return (int(year), month, int(day) if day and month else None)


def _stored_date(state, field, text):
    parts = state.get(field)
    if isinstance(parts, list) and len(parts) == 3 and isinstance(parts[0], int):
        return tuple(parts)
    return date_from_text(text)


def start_date(state):
    """When an announced season starts: (year, month or None, day or None), or None."""
    when = state.get("when") or ""
    return _stored_date(state, "start", "" if when == "No date yet" else when)


def end_date(state):
    """When the season last seen ended: (year, month or None, day or None), or None."""
    detail = state.get("detail") or ""
    return _stored_date(state, "ended", detail.partition(" ended ")[2])


def _gone_by(parts, now):
    """Has the whole of this date (a day, a month or a year) gone by?"""
    today = datetime.date.fromtimestamp(now)
    year, month, day = parts
    if month and day:
        return today > datetime.date(year, month, day)
    if month:
        return (today.year, today.month) > (year, month)
    return today.year > year


def title_key(title):
    """A title's place among others: case and width ignored, leading brackets and
    marks skipped ("[Oshi no Ko]" under O), numbers by value (Season 2 before
    Season 10)."""
    s = unicodedata.normalize("NFKC", title or "").casefold()
    s = " ".join(re.sub(r"^\W+", "", s).split())
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", s) if p)


def row_order(entry, rec):
    """A row's place among those of its state, after the state itself (airing,
    coming, waiting, on hold, finished, not found):
    airing: next episode soonest first (one just out, not checked again yet, first);
    coming: start soonest first, a month after its exact days ("10 January 2027",
            then "January 2027"), a year after its months, no date last;
    waiting / on hold: the season that ended most recently first;
    then, and for the rest, by name."""
    state = (rec or {}).get("state") or {}
    kind = state.get("kind")
    when = (0, 0, 0)
    if kind == news.AIRING:
        at = state.get("next_at")
        when = (0, at, 0) if isinstance(at, (int, float)) else (1, 0, 0)
    elif kind == news.COMING:
        parts = start_date(state)
        when = (parts[0], parts[1] or 13, parts[2] or 32) if parts else (9999, 13, 32)
    elif kind in (news.WAITING, news.PAUSED):
        # Newest first: an unknown month or day after the known ones of its year.
        parts = end_date(state)
        when = (-parts[0], -(parts[1] or 0), -(parts[2] or 0)) if parts else (1, 0, 0)
    return (ORDER.get(kind, len(ORDER)), when, title_key(entry["title"]))


def when_caption(state, now=None):
    """The date column's caption, past tense once the date has gone by and the
    next daily check hasn't caught up yet."""
    now = now or time.time()
    kind = state.get("kind")
    if kind == news.AIRING:
        at = state.get("next_at")
        return "Aired" if isinstance(at, (int, float)) and at <= now else "Next episode"
    if kind == news.COMING:
        parts = start_date(state)
        return "Was due" if parts and _gone_by(parts, now) else "Starts"
    return ""


def arrange(rows, pinned_at, key):
    """[(heading, [rows])] for the list under filter `key`; rows are (entry,
    others, record). All: one group per state, each under its name, with the
    pinned anime ("Waiting for next season", the latest pinned first) just before
    "Waiting for news", after the airing and coming ones. A filter of one state:
    its rows in their order, no heading. New: the latest news first."""
    order = lambda a: row_order(a[0], a[2])
    if key == "new":
        return [(None, sorted(rows, key=lambda a: (-float((a[2] or {}).get("changed_at") or 0),
                                                   order(a))))]
    if key != "all":
        return [(None, sorted(rows, key=order))]
    out = []
    pinned = sorted((a for a in rows if a[0]["url"] in pinned_at),
                    key=lambda a: (-pinned_at[a[0]["url"]], title_key(a[0]["title"])))
    rest = sorted((a for a in rows if a[0]["url"] not in pinned_at), key=order)
    kind_of = lambda a: ((a[2] or {}).get("state") or {}).get("kind")
    for kind, group in itertools.groupby(rest, key=kind_of):
        if pinned and ORDER.get(kind, len(ORDER)) >= ORDER[news.WAITING]:
            out.append(("Waiting for next season", pinned))
            pinned = []
        out.append((news.KIND_LABELS.get(kind, "Not checked yet"), list(group)))
    if pinned:                                 # nothing waiting or after it
        out.append(("Waiting for next season", pinned))
    return out


def settle_pins(pins, shows, library_urls, unpin=None):
    """The pins still waiting. Those whose Library anime is gone, or whose next
    season is out now (anime_news.pin_settled), are unpinned. No Library at all
    (its file unreadable for a moment) unpins nothing for being gone."""
    over = [u for u, p in pins.items()
            if (library_urls and u not in library_urls) or news.pin_settled(p, shows.get(u))]
    if over:
        (unpin or news.unpin)(*over)
    return {u: p for u, p in pins.items() if u not in over}


def library_shows():
    """The Library anime the page covers: every entry with a title and a link."""
    return [e for e in wl.entries() if e.get("url") and e.get("title")]


def tracked_shows():
    """Every show the page covers: the Library's, then those followed from the
    search bar."""
    return library_shows() + news.followed()


def _season_rank(title):
    """How late a season a Library title names: its number ("2nd Season", "III",
    "Part 2"), with any "Final" season after every numbered one."""
    import re
    from core.schedule import season_number
    n = season_number(title or "") or 1
    return n + 100 if re.search(r"\bfinal\b", title or "", re.IGNORECASE) else n


def _added(entry):
    try:
        return float(entry.get("added") or 0)
    except (TypeError, ValueError):
        return 0.0


def group_record(members, shows):
    """The record a row shows for these Library entries: the one checked most
    recently (another may be a day old), marked new if any of them changed."""
    records = [shows[e["url"]] for e in members if isinstance(shows.get(e["url"]), dict)]
    if not records:
        return None
    best = max(records, key=lambda r: float(r.get("checked_at") or 0))
    changed = [r.get("changed_at") for r in records if isinstance(r.get("changed_at"), (int, float))]
    return dict(best, changed_at=max(changed)) if changed else best


def newest_per_anime(entries, shows):
    """[(entry, [other entries])]: one per anime. Library entries for different
    seasons of one anime ("Black Clover", "Black Clover 2nd Season") lead to the
    same newest season, so they'd show the same news twice; the newest season of
    them stands for all. Entries not matched or not checked yet stay on their own.
    A Library entry leads before one followed from the search bar."""
    groups, order = {}, []
    for e in entries:
        rec = shows.get(e["url"])
        state = (rec.get("state") if isinstance(rec, dict) else None) or {}
        key = ("anime", state["anilist_id"]) if state.get("anilist_id") else ("entry", e["url"])
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(e)

    def newest(e):
        return (not news.is_followed(e.get("url")), _season_rank(e.get("title")), _added(e))
    out = []
    for key in order:
        members = sorted(groups[key], key=newest, reverse=True)
        out.append((members[0], members[1:]))
    return out


def _download(url, timeout=10):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "AutoEpisodesDownloader"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def wants_cover(entry, record=None):
    """A followed anime whose cover isn't the full-size one of the season it
    shows: none on disk, the pick list's 100-px thumbnail (blurry as a 128-px
    poster, 2026-12-19), or an older season's once a sequel is announced."""
    if not news.is_followed((entry or {}).get("url")):
        return False
    return news.needs_cover(entry) or entry.get("cover_id") != news.cover_season(entry, record)


def fill_covers(entries, stop=lambda: False, cover_url=None, download=_download, records=None):
    """Fetch the covers the followed anime among `entries` want (wants_cover), from
    the background with each check: AniList's biggest, of the season each shows.
    One that fails keeps what it had until the next check. Returns the urls given
    a cover."""
    from PyQt6.QtGui import QImage
    from ui.watchlist_tab import _persist_cover
    cover_url = cover_url or news.cover_url
    if records is None:
        records = news.load().get("shows") or {}
    done = []
    for e in entries:
        if stop():
            break
        record = records.get(e.get("url"))
        if not wants_cover(e, record):
            continue
        season = news.cover_season(e, record)
        try:
            address = cover_url(season)
            data = download(address) if address else b""
        except Exception:
            continue
        image = QImage.fromData(data) if data else QImage()
        if image.isNull():
            continue
        path = _persist_cover(e["url"], image)
        if path and news.set_cover(e["url"], path, anilist_id=season):
            done.append(e["url"])
    return done


class CheckThread(QThread):
    done = pyqtSignal(list, list)          # [(title, notice)], [(title, error)]

    def __init__(self, entries, force):
        super().__init__()
        self.entries, self.force = entries, force

    def run(self):
        try:
            _shows, changes, errors = news.check(self.entries, force=self.force,
                                                 stop=self.isInterruptionRequested)
        except Exception as e:                     # never let a thread take the app down
            changes, errors = [], [("AniList", f"{type(e).__name__}: {e}")]
        try:
            fill_covers(self.entries, self.isInterruptionRequested)
        except Exception:
            pass                                   # placeholders until the next check
        self.done.emit(changes, errors)


class SearchThread(QThread):
    """One page of AniList results for the pick list, then their covers."""
    # generation, media list, error ("" when fine), whether AniList has a next page
    results = pyqtSignal(int, list, str, bool)
    # generation, index in AniList's whole answer (over every page), image bytes
    cover = pyqtSignal(int, int, bytes)

    COVER_WORKERS = 6             # covers fetched at once

    def __init__(self, query, generation, page=1):
        super().__init__()
        self.query, self.generation, self.page = query, generation, page

    def run(self):
        try:
            found, more = news.search_page(self.query, self.page)
        except Exception as e:
            self.results.emit(self.generation, [], str(e), False)
            return
        self.results.emit(self.generation, found, "", more)
        offset = (self.page - 1) * news.PICK_RESULTS
        # Covers after the list, so the names show at once, a few at a time, in
        # list order; one failed cover just keeps its placeholder.
        import urllib.request
        from concurrent.futures import ThreadPoolExecutor

        def fetch(m):
            url = (m.get("coverImage") or {}).get("medium")
            if not url or self.isInterruptionRequested():
                return None
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "AutoEpisodesDownloader"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.read()
            except Exception:
                return None
        with ThreadPoolExecutor(self.COVER_WORKERS) as pool:
            for i, data in enumerate(pool.map(fetch, found)):
                if self.isInterruptionRequested():
                    return
                if data:
                    self.cover.emit(self.generation, offset + i, data)


class ElidedLabel(QLabel):
    """One line that ends in "…" when it doesn't fit, with the whole text as its
    tooltip then: a long AniList name never pushes a card past the dialog's edge."""

    def __init__(self, text, style, parent=None):
        super().__init__(parent)
        self.full_text = text
        self.setTextFormat(Qt.TextFormat.PlainText)     # a title like "<Infinite...>"
        self.setStyleSheet(style)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        shown = self.fontMetrics().elidedText(self.full_text, Qt.TextElideMode.ElideRight,
                                              self.width())
        self.setText(shown)
        self.setToolTip(self.full_text if shown != self.full_text else "")


class CardTitle(ElidedLabel):
    """A news card's anime name: its full width while there's room, so the tags
    stay beside it; "…" when there isn't. A long name ("Ore dake Level Up na Ken:
    Season 2 -Arise from the Shadow-") made every card wider than a small window,
    cutting off its buttons."""

    def __init__(self, text, parent=None, px=15):
        super().__init__(text, f"color: {t.TEXT}; background: transparent; font-family: {t.css_family()};"
                               f" font-size: {px}px; font-weight: 600;", parent)
        self.setFont(t.font(px, 600))
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.full_text) + 2,
                     super().sizeHint().height())

    def changeEvent(self, event):
        # The stylesheet's bold arrives after the layout first asked for a size:
        # ask again, or the name ends in "…" with room to spare.
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.updateGeometry()


class ResultCard(CardWidget):
    """One AniList entry in the pick list: cover, names, what it is. Click picks it,
    double-click picks it and closes the dialog."""
    chosen = pyqtSignal()

    COVER_W, COVER_H = 46, 64

    def __init__(self, m, current=False, parent=None):
        super().__init__(parent)
        self.media = m
        self.image = None                   # the cover, once loaded (kept on follow)
        self.selected = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(84)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 10, 14, 10)
        row.setSpacing(12)
        from ui.styles import placeholder_poster
        self.cover = QLabel()
        self.cover.setFixedSize(self.COVER_W, self.COVER_H)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setPixmap(placeholder_poster(self.COVER_W, self.COVER_H, 5))
        self.cover.setStyleSheet("background: transparent;")
        row.addWidget(self.cover)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addStretch(1)                  # centred, with or without a second name
        top = QHBoxLayout()
        top.setSpacing(8)
        # Design A (ui/theme.py): a raised row on the dialog's sheet, the entry
        # followed now named in the accent.
        self.title = ElidedLabel(news.display_title(m), f"color: {t.TEXT}; background: transparent; "
                                                        f"font-family: {t.css_family()}; "
                                                        f"font-size: 15px; font-weight: 600;")
        selectable(self.title)
        top.addWidget(self.title, 1)
        if current:
            top.addWidget(t.label("Current match", 13, 600, t.ACCENT))
        text.addLayout(top)
        muted = (f"color: {t.MUTED}; background: transparent; font-family: {t.css_family()}; "
                 f"font-size: 13px;")
        other = news.other_title(m)
        if other:
            text.addWidget(selectable(ElidedLabel(other, muted)))
        text.addWidget(ElidedLabel(news.candidate_line(m), muted))
        text.addStretch(1)
        row.addLayout(text, 1)
        self.tick = t.IconView(t.tinted(icons.CHECK, t.ACCENT), 16, box=18)
        self.tick.setVisible(False)
        row.addWidget(self.tick)

    def set_cover(self, data):
        image = QImage.fromData(data)
        if image.isNull():
            return
        self.image = image
        from ui.styles import rounded_from_image
        self.cover.setPixmap(rounded_from_image(image, self.COVER_W, self.COVER_H, 5))

    def set_selected(self, on):
        self.selected = bool(on)
        self.tick.setVisible(self.selected)
        self.update()

    def mouseDoubleClickEvent(self, event):
        super().mouseDoubleClickEvent(event)
        self.chosen.emit()

    RADIUS = 14

    def _normalBackgroundColor(self):
        return QColor(t.RAISED)

    def _hoverBackgroundColor(self):
        return QColor(t.RAISED2)

    def _pressedBackgroundColor(self):
        return QColor(t.RAISED)

    def paintEvent(self, event):
        # The row filled, no Fluent border; the picked one outlined in the accent.
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.backgroundColor)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
        if self.selected:
            pen = QPen(QColor(t.ACCENT))
            pen.setWidthF(1.6)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
        p.end()


class MatchDialog(MessageBoxBase):
    """Pick the AniList entry a Library anime really is -- or, with `follow`, an
    anime to follow that isn't in the Library (`title` is then what was typed).

    Searches once on opening, then only on Search or Enter, never while typing.
    Each result shows its cover, both its names and what it is (format, year,
    episodes, finished or airing), since several seasons and spin-offs share a
    name; the entry the show follows now is marked. AniList answers 50 at a time:
    "Show more results" at the end of the list adds the next 50."""

    ROW_STEP = 90                 # a result card and the gap after it
    MORE_STEP = 52                # the "Show more results" button and its margin
    VISIBLE_ROWS = 6              # the list grows to this many, then scrolls...
    CHROME_H = 370                # ...or less, so the dialog fits the window: the
                                  # height of everything else in it, with margins

    def __init__(self, title, current_id=None, parent=None, follow=False):
        super().__init__(parent)
        self.picked = None
        self.picked_image = None  # the picked card's cover, when it had loaded
        self.current_id = current_id
        self._threads = []
        self._cards = []
        self._order = []          # card position -> index in AniList's answer
        self._generation = 0
        self._query = ""          # what the shown results were searched for
        self._page = 1            # AniList pages shown
        self._series_only = True  # films and specials left out (the first page had series)
        self.viewLayout.setSpacing(12)
        if follow:
            self.viewLayout.addWidget(SubtitleLabel("Follow an anime"))
            lead = BodyLabel("Pick the anime to follow. Its news shows here with your "
                             "Library's, and you're told when a new season is announced, "
                             "gets a date or starts airing.")
        else:
            self.viewLayout.addWidget(SubtitleLabel("Which anime is this?"))
            lead = BodyLabel(f"Pick the AniList entry for “{title}” from your Library. Its "
                             "news follows that entry from now on.")
            selectable(lead, title)
        lead.setWordWrap(True)
        self.viewLayout.addWidget(lead)
        # The Search tab's search bar (ui/search_tab.py): the same field and button,
        # at the same size.
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.search_box = LineEdit()
        self.search_box.setPlaceholderText("Enter anime title to search...")
        self.search_box.setFixedHeight(40)
        self.search_box.setText((title or "").strip() if follow else news.search_text(title))
        self.search_box.returnPressed.connect(lambda: self._search(self.search_box.text()))
        bar.addWidget(self.search_box, 1)
        self.btn_search = PrimaryPushButton("Search")
        self.btn_search.setFixedSize(120, 40)
        self.btn_search.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_search.clicked.connect(lambda: self._search(self.search_box.text()))
        bar.addWidget(self.btn_search)
        self.viewLayout.addLayout(bar)

        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.spinner = IndeterminateProgressRing()
        self.spinner.setFixedSize(16, 16)
        self.spinner.setStrokeWidth(2)
        status_row.addWidget(self.spinner)
        self.status = _muted("", 12)
        self.status.setTextFormat(Qt.TextFormat.PlainText)    # it quotes what was typed
        status_row.addWidget(self.status, 1)
        self.viewLayout.addLayout(status_row)

        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.scroll.setFixedHeight(self.ROW_STEP)
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        self.list_col = QVBoxLayout(host)
        self.list_col.setContentsMargins(0, 0, 8, 0)
        self.list_col.setSpacing(6)
        self.list_col.setAlignment(Qt.AlignmentFlag.AlignTop)
        # Under the last card, while AniList has more: cards go in above it.
        self.btn_more = PushButton(icons.Regular.EXPAND, "Show more results")
        self.btn_more.setFixedHeight(40)
        self.btn_more.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_more.clicked.connect(self._load_more)
        self.btn_more.hide()
        self.list_col.addWidget(self.btn_more)
        self.scroll.setWidget(host)
        self.viewLayout.addWidget(self.scroll)

        self.yesButton.setText("Follow" if follow else "Use this anime")
        self.yesButton.setEnabled(False)
        self.cancelButton.setText("Cancel")
        self.widget.setMinimumWidth(600)
        self._search(self.search_box.text())

    def _search(self, query):
        query = (query or "").strip()
        if not query:
            return
        self._generation += 1
        self._query, self._page = query, 1
        self.btn_more.hide()
        self.status.setText(f"Searching AniList for “{query}”…")
        self._start(SearchThread(query, self._generation), self._show)

    def _start(self, t, on_results, new_search=True):
        if new_search:                  # an older search's covers aren't wanted now
            for old in self._threads:
                old.requestInterruption()
        self.spinner.show()
        t.results.connect(on_results)
        t.cover.connect(self._cover)
        t.finished.connect(lambda t=t: self._threads.remove(t) if t in self._threads else None)
        self._threads.append(t)
        t.start()

    def _load_more(self):
        """AniList's next 50, added under the cards already shown."""
        self.btn_more.setEnabled(False)
        self.btn_more.setText("Loading…")
        self._start(SearchThread(self._query, self._generation, self._page + 1), self._more,
                    new_search=False)

    def _ranked(self, found, offset):
        """[(index in AniList's whole answer, media)] to show: series only -- or
        everything, when the first page had no series at all -- closest name first,
        AniList's own order breaking ties, each entry once."""
        shown = {c.media.get("id") for c in self._cards}
        picked = []
        for i, m in enumerate(found):
            if self._series_only and m.get("format") not in news.SERIES_FORMATS:
                continue
            if m.get("id") in shown:
                continue                    # shown already, or twice in AniList's answer
            shown.add(m.get("id"))
            picked.append((offset + i, m))
        return sorted(picked, key=lambda im: (-round(news.similarity(self._query, im[1]), 1), im[0]))

    def _add(self, ranked):
        for index, m in ranked:
            card = ResultCard(m, current=bool(self.current_id) and m.get("id") == self.current_id)
            card.clicked.connect(lambda c=card: self._pick(c))
            card.chosen.connect(lambda c=card: (self._pick(c), self.accept()))
            self.list_col.insertWidget(self.list_col.count() - 1, card)    # above "Show more"
            self._cards.append(card)
            self._order.append(index)

    def _count_text(self):
        n = len(self._cards)
        return (f"{n} result{'s' if n != 1 else ''}. Click one to pick it, or double-click to "
                "use it right away.")

    def _fit(self, more):
        """The list's height for its cards (and "Show more"), up to list_height()."""
        self.btn_more.setVisible(more)
        self.btn_more.setEnabled(True)
        self.btn_more.setText("Show more results")
        content = max(len(self._cards), 1) * self.ROW_STEP + (self.MORE_STEP if more else 0)
        self.scroll.setFixedHeight(min(content, self.list_height()))
        self.scroll.setVisible(bool(self._cards) or more)

    def _show(self, generation, found, error, more=False):
        if generation != self._generation:
            return                                  # an older search, typed over
        self.spinner.hide()
        for c in self._cards:
            self.list_col.removeWidget(c)
            c.deleteLater()
        self._cards, self._order = [], []
        self.picked = self.picked_image = None
        self.yesButton.setEnabled(False)
        # Films and specials only show for a name that has no series at all.
        self._series_only = any(m.get("format") in news.SERIES_FORMATS for m in found)
        self._add(self._ranked(found, 0))
        if error:
            self.status.setText(f"{error}. Check your connection and press Enter to try again.")
        elif not self._cards:
            self.status.setText(f"Nothing on AniList is called “{self._query}”. Try a shorter "
                                "name, or its English or Japanese title.")
        else:
            self.status.setText(self._count_text())
        self._fit(more and not error)
        self.scroll.verticalScrollBar().setValue(0)

    def _more(self, generation, found, error, more=False):
        if generation != self._generation:
            return                                  # the search changed meanwhile
        self.spinner.hide()
        if error:
            self.status.setText(f"{error}. Check your connection and press “Show more results” "
                                "to try again.")
            self._fit(True)
            return
        self._page += 1
        if not found:
            # AniList said there was more, then had nothing: the end all the same.
            self.status.setText(f"{self._count_text()} AniList has nothing more for "
                                f"“{self._query}”.")
            self._fit(False)
            return
        added = self._ranked(found, (self._page - 1) * news.PICK_RESULTS)
        self._add(added)
        self.status.setText(self._count_text() if added else
                            f"{len(self._cards)} results. The next {len(found)} on AniList were "
                            "films, specials or ones shown already.")
        self._fit(more)

    def list_height(self):
        """The most the result list grows to before it scrolls: VISIBLE_ROWS rows,
        or what the window has room for, never under 2 rows. A window's room is
        used to the pixel, so a part-shown last card says there is more below."""
        most = self.VISIBLE_ROWS * self.ROW_STEP
        host = self.parentWidget()
        if host is None:
            return most
        return max(2 * self.ROW_STEP, min(most, host.height() - self.CHROME_H))

    def _cover(self, generation, index, data):
        if generation == self._generation and index in self._order:
            self._cards[self._order.index(index)].set_cover(data)

    def _pick(self, card):
        for c in self._cards:
            c.set_selected(c is card)
        self.picked = card.media
        self.yesButton.setEnabled(True)

    def accept(self):
        # The cover as it is now: it may have loaded after the card was picked.
        card = next((c for c in self._cards if c.selected), None)
        self.picked_image = card.image if card else None
        super().accept()

    def done(self, result):
        for th in self._threads:
            th.requestInterruption()
        for th in self._threads:
            th.wait(3000)
        super().done(result)


class NewsItem(t.HoverRow):
    """One anime on the page, in whichever form its state takes (AiringCard,
    ComingTile, ListRow): its signals, the hover detail and the ⋯ menu."""
    pick = pyqtSignal(str)                 # url -- choose the AniList entry
    recheck = pyqtSignal(str)              # url -- check this show now
    find = pyqtSignal(str)                 # url -- look the airing season up in Search
    unfollow = pyqtSignal(str)             # url -- stop following (followed rows)
    unpin = pyqtSignal(str)                # url -- stop waiting for its next season
    anilist = pyqtSignal(str)              # url -- open the season on AniList
    watch_order = pyqtSignal(str)          # url -- a coming season: the ones before it, to download
    menu_opened = pyqtSignal(object)       # the ⋯ menu, open: the page waits to rebuild rows

    def __init__(self, entry, record, also=(), parent=None, followed=False, pinned=False):
        super().__init__(parent)
        self.url = entry.get("url", "")
        self.entry = entry
        self.record = record
        self.followed = followed           # this row stands for a followed anime
        self.pinned = pinned               # waiting for its next season (ui/next_season.py)
        self.lead_followed = news.is_followed(self.url)
        self.state = (record or {}).get("state") or {}
        self.kind = self.state.get("kind")
        self.btn_find = None
        self.when_caption = None           # what the date is ("Episode 12", "Was due")
        self.when = None                   # the date
        # AniList is in the menu, not a button of its own on every item.
        self.site = self.state.get("site_url") or ""
        self.anilist.connect(lambda _url: QDesktopServices.openUrl(QUrl(self.site)))
        # The rest is there on hover: the news in full, the detail, which AniList
        # entry it matched, and the other Library seasons this item stands for.
        detail = self.state.get("detail") or ""
        match = (record or {}).get("match_title")
        self.extra = [line for line in (
            self.state.get("headline") or "",
            detail,
            f"Matched to {match} on AniList" if match else "",
            ("Also in your Library: " + ", ".join(e.get("title", "") for e in also)) if also else "",
        ) if line]
        tip = list(self.extra)
        if self.kind == news.COMING:
            # Clicked anywhere but its menu: what there is to watch before it.
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.clicked.connect(lambda: self.watch_order.emit(self.url))
            tip.append("Click for its watch order")
        if tip:
            self.setToolTip("\n".join(tip))

    def _new_tag(self, px=13):
        """"New" for news from the last 7 days (the New filter's rows), or None:
        plain accent text beside the date, never a filled badge (no pills)."""
        if not news.is_fresh(self.record):
            return None
        tag = QLabel("New")
        tag.setTextFormat(Qt.TextFormat.PlainText)
        tag.setToolTip("Its news changed in the last 7 days")
        t.styled(tag, lambda: f"background: transparent; color: {t.ACCENT}; font-family:"
                              f" {t.css_family()}; font-size: {px}px; font-weight: 700;")
        return tag

    def _more_button(self, size=36, level=3):
        more = t.fluent_tool(ToolButton(icons.MORE), level=level, size=size)
        more.setToolTip("Open on AniList, check this show now, or stop following it"
                        if self.lead_followed else
                        "Open on AniList, fix the match, or check this show now")
        more.clicked.connect(lambda: self._menu(more))
        return more

    def actions(self):
        """The ⋯ menu: (icon, text, signal). A followed anime was picked on
        AniList itself, so it has no match to fix."""
        out = []
        if self.kind == news.COMING:
            out.append((icons.Regular.ORDER, "Watch order", self.watch_order))
        if self.site:
            out.append((icons.Regular.LINK, "Open on AniList", self.anilist))
        if not self.lead_followed:
            out.append((icons.Regular.EDIT, "Not the right anime?", self.pick))
        out.append((icons.Regular.REFRESH, "Check this show", self.recheck))
        if self.pinned:
            out.append((icons.Regular.UNPIN, "Stop waiting for the next season", self.unpin))
        if self.followed:
            out.append((icons.Regular.REMOVE, "Stop following", self.unfollow))
        return out

    def _menu(self, anchor):
        menu = RoundMenu(parent=self)
        for icon, text, signal in self.actions():
            action = Action(icon, text)
            action.triggered.connect(lambda _c=False, s=signal: s.emit(self.url))
            menu.addAction(action)
        self.menu_opened.emit(menu)
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))


class AiringCard(NewsItem):
    """An airing season: a wide card with its poster, the next episode and
    Find, which takes it to Search to download (Shelves design)."""

    RADIUS = 16
    TEXT_INSET = 24 + CARD_COVER[0] + 14       # the card's width the poster and margins take

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # As tall as ever; as wide as its column (CardGrid), at least CARD_MIN_W.
        self.setFixedHeight(CARD_H)
        self.setMinimumWidth(CARD_MIN_W)
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(14)
        root.addWidget(_poster(self.entry.get("cover", ""), *CARD_COVER, 10), 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(4)
        root.addLayout(col, 1)
        self._title_text = self.entry.get("title", "Anime")
        self.title = t.label(two_lines(self._title_text, t.font(15, 600), CARD_W - self.TEXT_INSET), 15, 600)
        self.title.full_text = self._title_text
        col.addWidget(selectable(self.title))
        line = QHBoxLayout()
        line.setSpacing(6)
        if self.state.get("when"):
            self.when_caption = t.label(card_caption(self.state), 13, 600, t.MUTED)
            self.when = t.label(self.state["when"], 13, 600)
            line.addWidget(self.when_caption)
            line.addWidget(self.when)
        else:
            line.addWidget(t.label("No date for the next episode yet", 13, 400, t.MUTED))
        tag = self._new_tag()
        if tag:
            line.addSpacing(4)
            line.addWidget(tag)
        line.addStretch(1)
        col.addLayout(line)
        col.addStretch(1)
        acts = QHBoxLayout()
        acts.setSpacing(6)
        # Airing means the sites have its episodes: one click to the season's page
        # in Search, to follow it in the Watchlist or download it. A followed
        # anime has no episodes here yet, so that's what it offers.
        self.btn_find = _find_button(self.lead_followed)
        self.btn_find.setToolTip("Search the anime sites for it. On its result, the heart button "
                                 "downloads each new episode for you." if self.lead_followed else
                                 "Search the anime sites for this season")
        self.btn_find.clicked.connect(lambda: self.find.emit(self.url))
        acts.addWidget(self.btn_find)
        acts.addWidget(self._more_button(t.COMPACT_H))
        acts.addStretch(1)
        col.addLayout(acts)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # The name wraps at the card's width now (its column's), not the old fixed one.
        self.title.setText(two_lines(self._title_text, t.font(15, 600),
                                     max(60, self.width() - self.TEXT_INSET)))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.RAISED if self.underMouse() or self.hasFocus() else t.SHEET))
        p.drawRoundedRect(QRectF(self.rect()), self.RADIUS, self.RADIUS)
        p.end()
        QFrame.paintEvent(self, event)


def tiles_across(width):
    """(how many posters go side by side, how wide each is) for a page `width`:
    as near TILE_W as fills the width with whole ones."""
    n = max(1, round((width + TILE_GAP) / (TILE_W + TILE_GAP)))
    return n, max(1, int((width + TILE_GAP) / n - TILE_GAP))


def tile_x(i, n, width):
    """The left edge of the `i`th poster when `n` fill `width`."""
    return int(i * (width + TILE_GAP) / n + .5)


class WholePoster(QWidget):
    """A coming season's picture, all of it (styles.whole_pixmap). Made when it
    is first seen; while the window is being resized the last one is stretched."""

    def __init__(self, cover, radius=12, parent=None):
        super().__init__(parent)
        self.cover, self.radius, self._pix, self._made = cover, radius, None, None
        self._settle = QTimer(self, singleShot=True, interval=120)
        self._settle.timeout.connect(self._make)

    def _make(self):
        from ui.styles import placeholder_poster, whole_pixmap
        size = (self.width(), self.height())
        self._pix = whole_pixmap(self.cover, *size, self.radius) or placeholder_poster(*size, self.radius)
        self._made = (*size, self.devicePixelRatioF())
        self.update()

    def ready(self):
        return self._made == (self.width(), self.height(), self.devicePixelRatioF())

    def paintEvent(self, _event):
        if not self.ready():
            if self._pix is None:
                self._make()
            else:
                self._settle.start()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._made[:2] == (self.width(), self.height()):
            p.drawPixmap(0, 0, self._pix)
        else:
            p.drawPixmap(self.rect(), self._pix)
        p.end()


class ComingTile(NewsItem):
    """A coming season on the shelf: its poster (⋯ on it under the pointer), its
    whole name, and when it starts with "New" beside the date. Shelf and
    TileGrid give it its width (fit)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        self.poster = WholePoster(self.entry.get("cover", ""))
        col.addWidget(self.poster)
        self.more = self._more_button(30, level=2)
        self.more.setParent(self.poster)
        self.more.hide()
        col.addSpacing(6)
        self.title = selectable(t.label(self.entry.get("title", "Anime"), 14, 600, wrap=True))
        col.addWidget(self.title)
        start = start_date(self.state)
        if start and _gone_by(start, time.time()):
            self.when_caption = t.label("Was due", 13, 600, t.MUTED)
            col.addWidget(self.when_caption)
        # A coming date in plain text: mint says ready, and nothing here is yet.
        self.when = t.label(short_date(start) or "No date yet", 14, 600 if start else 400,
                            t.TEXT if start else t.MUTED)
        line = QHBoxLayout()
        line.setSpacing(8)
        line.addWidget(self.when)
        tag = self._new_tag(14)
        if tag:
            line.addWidget(tag)
        line.addStretch(1)
        col.addLayout(line)
        col.addStretch(1)                     # a short name's date stays under it
        self._w = None
        self.fit(TILE_W)

    def fit(self, width):
        """Take `width`; returns the height it needs."""
        if width != self._w:
            self._w = width
            self.setFixedWidth(width)
            self.poster.setFixedSize(width, round(width * TILE_RATIO))
            self.more.move(width - 36, 6)
            self.title.ensurePolished()
            # First: heightForWidth() counts the old width, and height, as its least.
            self.title.setFixedWidth(width)
            self.title.setMinimumHeight(0)
            self.title.setFixedHeight(self.title.heightForWidth(width))
            self.layout().invalidate()
        return self.layout().sizeHint().height()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.more.show()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if not self.more.underMouse():
            self.more.hide()

    def paintEvent(self, event):
        QFrame.paintEvent(self, event)        # the poster is the tile: no hover sheet


class ListRow(NewsItem):
    """A waiting, finished, on-hold or unmatched anime: one short line with its
    small poster, its name and when it ended."""

    RADIUS = 12

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setMinimumHeight(LIST_ROW_H)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 8, 6)
        row.setSpacing(14)
        row.addWidget(_poster(self.entry.get("cover", ""), *LIST_COVER, 6))
        self.title = selectable(CardTitle(self.entry.get("title", "Anime"), px=15))
        row.addWidget(self.title, 1)
        tag = self._new_tag()
        if tag:
            row.addWidget(tag)
        row.addStretch(0)
        self.note = t.label(list_note(self.state), 14, 400, t.MUTED)
        row.addWidget(self.note)
        row.addWidget(self._more_button(34))


class CardGrid(QWidget):
    """Airing cards in equal columns across the whole row: as many columns as
    cards of CARD_MIN_W fit, each card as wide as its column. Fixed 360 px cards
    left the row's last ~200 px empty at 1440 px (the consistency spec); one
    card alone still takes one column, not the whole row."""

    def __init__(self, cards, gap=CARD_GAP, parent=None):
        super().__init__(parent)
        self.cards, self.gap = list(cards), gap
        for card in self.cards:
            card.setParent(self)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def columns(self, width):
        return max(1, (width + self.gap) // (CARD_MIN_W + self.gap))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        rows = -(-len(self.cards) // self.columns(width)) if self.cards else 0
        return rows * CARD_H + max(0, rows - 1) * self.gap

    def sizeHint(self):
        return QSize(CARD_W, self.heightForWidth(3 * CARD_W + 2 * self.gap))

    def minimumSizeHint(self):
        return QSize(CARD_MIN_W, CARD_H if self.cards else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.width()
        cols = self.columns(width)
        col_w = (width - (cols - 1) * self.gap) / cols
        for i, card in enumerate(self.cards):
            row, col = divmod(i, cols)
            x = round(col * (col_w + self.gap))
            card.setGeometry(x, row * (CARD_H + self.gap), round((col + 1) * (col_w + self.gap) - self.gap) - x,
                             CARD_H)
        need = self.heightForWidth(width)
        if self.minimumHeight() != need:         # a layout that skips heightForWidth still fits it
            self.setMinimumHeight(need)


class TileGrid(QWidget):
    """Every coming season's poster, in rows that fill the width."""

    def __init__(self, tiles, parent=None):
        super().__init__(parent)
        self.tiles = list(tiles)
        for tile in self.tiles:
            tile.setParent(self)
        self.setMinimumWidth(TILE_W)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange(self.width())

    def arrange(self, width):
        n, tile_w = tiles_across(width)
        y = 0
        for start in range(0, len(self.tiles), n):
            row = self.tiles[start:start + n]
            high = max(tile.fit(tile_w) for tile in row)
            for i, tile in enumerate(row):
                tile.setGeometry(tile_x(i, n, width), y, tile_w, high)
            y += high + TILE_GAP + 8
        self.setFixedHeight(max(0, y - TILE_GAP - 8))


class ShelfSlide(QWidget):
    """The shelf on its way to another page: pictures of the page it leaves and
    the one it comes to, moved by the app's scroll clock (smooth_scroll.clock)
    at the screen's refresh rate. Moving the tiles themselves painted every
    poster and name again for each step, on Qt's ~60 Hz animation clock."""

    def __init__(self, shelf):
        super().__init__(shelf)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)      # nothing under it is painted for a step
        self.shelf, self.dist, self._at = shelf, 0, 0
        self._from = self._to = None
        self._ground = QColor(t.GROUND)
        self.hide()

    def begin(self, leaving, coming, dist, moving=False):
        """From one page's picture to the other's, `dist` px to the right (or
        left). `moving`: it was already sliding, so it doesn't start from still."""
        from PyQt6.QtCore import QEasingCurve
        self._from, self._to, self.dist, self._at = leaving, coming, dist, 0
        self._ground = QColor(t.GROUND)
        self._place = self.shelf.mapTo(self.window(), QPoint(0, 0))
        self.setGeometry(self.shelf.rect())
        self.show()
        self.raise_()
        ease = QEasingCurve(QEasingCurve.Type.OutCubic)
        if not moving:                                           # off gently, a soft stop
            ease = QEasingCurve(QEasingCurve.Type.BezierSpline)
            ease.addCubicBezierSegment(QPointF(.25, .1), QPointF(.25, 1), QPointF(1, 1))
        clock().start(self, 0, dist, SLIDE_MS, ease)

    def cancel(self):
        clock().stop(self)
        self.hide()
        self._from = self._to = None

    def at(self):
        return self._at

    @property
    def val(self):
        return self._at

    @val.setter
    def val(self, value):                      # set by the clock
        self._at = value
        # There; or the page was scrolled meanwhile: the pictures are only of
        # what was on screen.
        if value == self.dist or self.shelf.mapTo(self.window(), QPoint(0, 0)) != self._place:
            self.shelf.settle()
        else:
            self.update()

    def picture(self):
        """What the window shows where the shelf is, on the screen's own pixels:
        grab() starts a picture at the widget's corner, which at 125 % falls
        between two pixels, and the posters moved a hair as the slide began and
        ended."""
        window, dpr = self.window(), self.devicePixelRatioF()
        corner = self.shelf.mapTo(window, QPoint(0, 0))
        x, y = int(corner.x() * dpr), int(corner.y() * dpr)
        pix = QPixmap(int(self.shelf.width() * dpr) + 2, int(self.shelf.height() * dpr) + 2)
        pix.setDevicePixelRatio(dpr)
        pix.fill(self._ground)
        p = QPainter(pix)
        p.translate(-x / dpr, -y / dpr)
        window.render(p, corner, QRegion(QRect(corner, self.shelf.size())), QWidget.RenderFlag.DrawChildren)
        p.end()
        return pix

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(event.rect(), self._ground)
        if self._from is not None:
            dpr = self.devicePixelRatioF()
            corner = self.mapTo(self.window(), QPoint(0, 0))
            ox, oy = (int(v * dpr) / dpr - v for v in (corner.x(), corner.y()))
            pages = [(self.dist - self._at, self._to), (-self._at, self._from)]
            if abs(self._at) * 2 > abs(self.dist):         # where they overlap: the nearer one's
                pages.reverse()
            for x, pix in pages:
                p.drawPixmap(QPointF(ox + round(x * dpr) / dpr, oy), pix)
        p.end()


class Shelf(QWidget):
    """A sideways row of posters, a page at a time: the arrows in its heading
    (or a sideways wheel) slide it; nothing scrolls on its own. The posters are
    as wide as makes a whole number of them fill it: none is cut at the edge."""

    def __init__(self, tiles, parent=None):
        super().__init__(parent)
        self.strip = QWidget(self)
        self.tiles = list(tiles)
        for tile in self.tiles:
            tile.setParent(self.strip)
        self.setMinimumWidth(TILE_W)
        self.arrows = None                 # (back, forward), set by the page
        self.controls = []                 # shown only when the posters don't all fit
        self._first = 0                    # the poster at the left edge
        self.slide = ShelfSlide(self)
        self._wheel, self._wheel_at = 0, 0.0
        # The posters of the next pages, one at a time once the page is still:
        # made on the click, they held up the slide's first frame.
        self._ahead = QTimer(self, interval=20)
        self._ahead.timeout.connect(self._prepare)

    def _prepare(self):
        late = next((tile.poster for tile in self.tiles if not tile.poster.ready()), None)
        if late is None or not self.isVisible():
            self._ahead.stop()
        elif not self.slide.isVisible():
            late._make()

    def _across(self):
        return tiles_across(self.width())[0]

    def _last_first(self):
        return max(0, len(self.tiles) - self._across())

    def _left(self):
        return QPoint(-tile_x(self._first, self._across(), self.width()), 0)

    def overflows(self):
        return self._last_first() > 0

    def page(self, step):
        """Slide by the tiles that fit, back (-1) or forward (1)."""
        first = max(0, min(self._last_first(), self._first + step * self._across()))
        if first != self._first:
            self._first = first
            for tile in self.tiles:
                tile.more.hide()
            if self.isVisible():
                self._slide_to(self._left())
            else:
                self.strip.move(self._left())
        self._update_arrows()

    def _slide_to(self, end):
        moving = self.slide.isVisible()
        if moving:                             # clicked again on the way: on from there
            x = self._from_x - self.slide.at()
        else:
            x = self.strip.x()
        leaving = self.slide.picture()
        self.slide.cancel()
        self.strip.move(end)
        coming = self.slide.picture()
        self.strip.move(end.x(), self.height() + 8)      # out of sight, not hidden: nothing to lay out again
        self._from_x = x
        self.slide.begin(leaving, coming, x - end.x(), moving)

    def settle(self):
        """The slide is over (or cut short): the posters themselves again."""
        self.slide.cancel()
        self.strip.move(self._left())

    def _update_arrows(self):
        for w in self.controls:
            t.set_shown(w, self.overflows())
        if self.arrows:
            back, forward = self.arrows
            back.setEnabled(self._first > 0)
            forward.setEnabled(self._first < self._last_first())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange(self.width())

    def arrange(self, width):
        n, tile_w = tiles_across(width)
        high = max((tile.fit(tile_w) for tile in self.tiles), default=0)
        for i, tile in enumerate(self.tiles):
            tile.setGeometry(tile_x(i, n, width), 0, tile_w, high)
        self._first = min(self._first, max(0, len(self.tiles) - n))
        self.slide.cancel()
        self._ahead.start()
        self.strip.setGeometry(-tile_x(self._first, n, width), 0, tile_x(len(self.tiles), n, width), high)
        self.setFixedHeight(high)
        self._update_arrows()

    def wheelEvent(self, event):
        dx = event.angleDelta().x() or (event.angleDelta().y()
                                        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0)
        if dx:
            # A page a notch. A touchpad sends dozens of small steps for one
            # swipe: they add up to a notch, and one page slides at a time.
            now = time.monotonic()
            if self.slide.isVisible() or now - self._wheel_at > .3:
                self._wheel = 0
            self._wheel_at = now
            if not self.slide.isVisible():
                self._wheel += dx
                if abs(self._wheel) >= 120:
                    self.page(-1 if self._wheel > 0 else 1)
                    self._wheel = 0
            event.accept()
        else:
            event.ignore()                 # an ordinary wheel scrolls the page


class NewsWidget(QWidget):
    # [(title, notice)] from a background check, for the Windows notification.
    changes_found = pyqtSignal(list)
    # query, site domain ("" for the one picked in Search): Find in Search.
    search_requested = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._threads = []
        self._filter = "all"
        self._rows = []
        self._headings = []       # under All: "Waiting for next season", then one per state
        self._group = {}          # row's url -> the entries it stands for
        self._manual = False
        self._pending = []        # followed, re-picked or re-checked while a check was running
        self._pending_manual = False   # one of them asked for by hand: say how it went
        # A row's ⋯ menu belongs to the row: a refresh while it's open (a check
        # ending) deleted the row, the menu with it, and the click on "Stop
        # following" went nowhere (seen 2026-12-09). The refresh waits for it.
        self._open_menu = None
        self._refresh_due = False

        # Design A (ui/theme.py): the page on its own ground, all of it scrolling,
        # as the Downloader: heading, the follow bar, the filter, then the list
        # on one sheet and the notification setting under it.
        t.page_ground(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        page = QVBoxLayout(host)
        page.setContentsMargins(28, 4, 28, 48)
        page.setSpacing(0)
        self.scroll.setWidget(host)
        outer.addWidget(self.scroll)

        header = QHBoxLayout()
        header.setContentsMargins(*t.HEADER_MARGINS)
        header.setSpacing(10)
        heading = QVBoxLayout()
        heading.setSpacing(t.LEAD_GAP)
        heading.addWidget(t.page_title("Anime news"))
        self.lead = t.label("", 15, 400, t.MUTED)
        heading.addWidget(self.lead)
        header.addLayout(heading, 1)
        self.spinner = IndeterminateProgressRing()
        self.spinner.setFixedSize(24, 24)
        self.spinner.hide()
        header.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignBottom)
        self.btn_check = t.fluent_button(PushButton(icons.Regular.REFRESH, "Check now"))
        self.btn_check.setToolTip("Ask AniList about every show now (it is checked once "
                                  "a day on its own)")
        self.btn_check.clicked.connect(lambda: self.check(force=True, manual=True))
        header.addWidget(self.btn_check, 0, Qt.AlignmentFlag.AlignBottom)
        page.addLayout(header)

        # Follow an anime that isn't in the Library; the results open in the
        # AniList picker.
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.search_box = t.fluent_field(LineEdit())
        self.search_box.setPlaceholderText("Follow another anime")
        self.search_box.setToolTip("Search AniList for an anime that isn't in your Library")
        self.search_box.setClearButtonEnabled(True)
        t.search_glass(self.search_box)
        self.search_box.returnPressed.connect(self.follow_search)
        bar.addWidget(self.search_box, 1)
        # Words only: the field has its magnifier already (as Search's button).
        self.btn_search = t.fluent_button(PushButton("Search"))
        self.btn_search.clicked.connect(self.follow_search)
        bar.addWidget(self.btn_search)
        page.addLayout(bar)

        # The filter. A filter with nothing in it is hidden (refresh), so the
        # strip only offers what there is.
        # With nothing but All to offer it is hidden, and its room with it.
        page.addSpacing(20)
        self.seg_box = QWidget()
        seg_lay = QVBoxLayout(self.seg_box)
        seg_lay.setContentsMargins(0, 14, 0, 0)
        self.seg = t.Segments()
        for key, label, _kinds in FILTERS:
            self.seg.addItem(key, label, onClick=lambda _checked=False, k=key: self._switch(k))
        self.seg.setCurrentItem(self._filter)
        seg_lay.addWidget(self.seg, 0, Qt.AlignmentFlag.AlignLeft)
        page.addWidget(self.seg_box)
        page.addSpacing(12)

        # The sections (Shelves design): a heading each, then cards, a shelf of
        # posters or a short list on a sheet. Rebuilt by refresh().
        sections = QWidget()
        self.list_col = QVBoxLayout(sections)
        self.list_col.setContentsMargins(0, 0, 0, 0)
        self.list_col.setSpacing(0)
        self.list_col.setAlignment(Qt.AlignmentFlag.AlignTop)
        # Nothing to show: the app's one empty state (theme.EmptyState), on the
        # page's ground. Its action follows what would fill the page.
        self.btn_empty = t.fluent_button(PushButton(""))
        self.btn_empty.clicked.connect(self._empty_action)
        self.empty_box = t.EmptyState(icons.Regular.NEWS, "", "", self.btn_empty)
        self.empty = self.empty_box.hint
        self.list_col.addWidget(self.empty_box)
        page.addWidget(sections)
        self._coming_grid = False          # "View all" opened the coming shelf into a grid
        self._hold = 0                     # how long the page is kept (_toggle_coming_grid)
        self.scroll.verticalScrollBar().valueChanged.connect(self._let_go)

        # Design A's settings row (.w-group / .w-row).
        page.addSpacing(SECTION_GAP)
        card = QFrame()
        card.setObjectName("NewsNotify")
        t.rounded_panel(card, "SHEET", 20)
        card.setMinimumHeight(64)
        row = QHBoxLayout(card)
        row.setContentsMargins(20, 12, 20, 12)
        row.setSpacing(24)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(t.label("Notify me when something changes", 15, 600))
        text.addWidget(t.label("A Windows notification when a new season is announced, gets a "
                               "date, or starts airing.", 14, 400, t.MUTED, wrap=True))
        row.addLayout(text, 1)
        self.switch = t.SwitchRow("")
        self.switch.setAccessibleName("Notify me when something changes")
        self.switch.setChecked(bool(app_settings.get("news_notify", True)))
        self.switch.toggled.connect(self._on_notify_toggled)
        row.addWidget(self.switch)
        page.addWidget(card)
        page.addStretch(1)

    # ---- lifecycle
    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def stop_threads(self):
        for th in self._threads:
            th.requestInterruption()
        return [th for th in self._threads if th.isRunning()]

    # ---- list
    def _switch(self, key):
        self._filter = key
        self.refresh()

    def show_filter(self, key):
        """Show one filter, as if its segment were clicked."""
        self.seg.setCurrentItem(key)
        self._switch(key)

    def _menu_opened(self, menu):
        self._open_menu = menu
        menu.closedSignal.connect(self._menu_closed)

    def _menu_closed(self):
        self._open_menu = None
        if self._refresh_due:
            self._refresh_due = False
            QTimer.singleShot(0, self.refresh)

    def _menu_is_open(self):
        menu = self._open_menu
        return menu is not None and not sip.isdeleted(menu) and menu.isVisible()

    def _section(self, text, count):
        """A section of the page: (its widget, its heading's row, its body's
        layout). The heading is the group's name and how many it has
        (theme.section_heading); actions added to the row go at its right."""
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, SECTION_GAP if self._headings else 8, 0, 0)
        col.setSpacing(12)
        head, _heading, _count = t.section_heading(text, count)
        col.addLayout(head)
        return box, head, col

    def _empty_action(self):
        """The empty state's button: back to All under a filter, else the
        follow field."""
        if self._filter != "all":
            self.show_filter("all")
        else:
            self.search_box.setFocus()

    def _toggle_coming_grid(self):
        self._coming_grid = not self._coming_grid
        # Folded while scrolled down, the page gets too short for where it is
        # scrolled to and all of it jumped: it stays that long until scrolled up.
        self._hold = self.scroll.verticalScrollBar().value() + self.scroll.viewport().height()
        self.refresh()

    def _let_go(self, *_args):
        """End what _toggle_coming_grid held, once the page is long enough without it."""
        if not self.scroll.viewport().updatesEnabled():
            return                             # refresh() moves it while it rebuilds
        bar, host = self.scroll.verticalScrollBar(), self.scroll.widget()
        if self._hold and bar.value() + self.scroll.viewport().height() <= host.layout().sizeHint().height():
            self._hold = 0
            host.setMinimumHeight(0)

    def _settle(self):
        """Lay the rebuilt page out now, before it is painted: left to the event
        loop, it was painted once with the new sections in the old page's
        height, and shook."""
        host, sections = self.scroll.widget(), self.list_col.parentWidget()
        for box in self._headings:
            for body in box.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
                if isinstance(body, (Shelf, TileGrid)) and self.isVisible():
                    body.arrange(sections.width())
        for _ in range(2):                     # a height that follows from a width takes a second
            for box in self._headings:
                box.layout().activate()
            self.list_col.activate()
            host.layout().activate()
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        if self._hold > host.layout().sizeHint().height():
            host.setMinimumHeight(self._hold)
        else:
            self._hold = 0
            host.setMinimumHeight(0)
        QApplication.sendPostedEvents(host, QEvent.Type.LayoutRequest)

    def _item(self, e, others, rec, pinned):
        """The anime's item in the form its section shows: a card, a poster or a row."""
        # "Also in your Library" names only Library seasons; a followed copy of
        # the same anime just makes the item offer "Stop following".
        library_others = [o for o in others if not news.is_followed(o["url"])]
        followed = any(news.is_followed(x["url"]) for x in [e] + others)
        kind = ((rec or {}).get("state") or {}).get("kind")
        cls = (ListRow if pinned else AiringCard if kind == news.AIRING else
               ComingTile if kind == news.COMING else ListRow)
        item = cls(e, rec, library_others, followed=followed, pinned=pinned)
        item.pick.connect(self.pick_match)
        item.recheck.connect(self.recheck)
        item.find.connect(self.find_in_search)
        item.unfollow.connect(self.unfollow)
        item.unpin.connect(self.unpin)
        # Queued, so once the click is over: a check ending while the window is
        # open rebuilds the page, and the item clicked with it.
        item.watch_order.connect(self.show_watch_order, Qt.ConnectionType.QueuedConnection)
        item.menu_opened.connect(self._menu_opened)
        self._rows.append(item)
        return item

    def refresh(self):
        if self._menu_is_open():
            self._refresh_due = True
            return
        self._refresh_due = False
        view = self.scroll.viewport()
        view.setUpdatesEnabled(False)
        at = self.scroll.verticalScrollBar().value()
        try:
            self._rebuild()
            self._settle()
            self.scroll.verticalScrollBar().setValue(at)
        finally:
            view.setUpdatesEnabled(True)

    def _rebuild(self):
        entries = tracked_shows()
        data = news.load()
        shows = data.get("shows", {})
        pins = settle_pins(news.pinned(), shows, {e["url"] for e in entries})
        anime = [(e, others, group_record([e] + others, shows))
                 for e, others in newest_per_anime(entries, shows)]
        # Which entries each row stands for, for "Check this show" and "Stop following".
        self._group = {e["url"]: [e] + others for e, others, _r in anime}
        offered = 0
        for key, label, _kinds in FILTERS:
            n = sum(1 for _e, _o, rec in anime if in_filter(key, rec))
            item = self.seg.widget(key)
            item.setText(f"{label}  {n}")
            # Nothing in it: not offered (All and the one shown stay).
            on = bool(n) or key in ("all", self._filter)
            item.setVisible(on)
            offered += on
        # All alone filters nothing: the lead already says how many there are.
        t.set_shown(self.seg_box, offered > 1)
        # When the whole list was last checked: its least recently checked row. The
        # newest check of any one show (Check this show, a show just followed) would
        # say every show was checked then.
        checked = [float((rec or {}).get("checked_at") or 0) for _e, _o, rec in anime]
        when = checked_text(min((t for t in checked if t), default=0))
        self.lead.setText(self.lead_text(anime, when))
        self.lead.setToolTip(self.lead_tip(anime))

        for r in self._headings:
            # Off the page at once (a section's items are gone from it now, not
            # at the next pass of the event loop), deleted after.
            self.list_col.removeWidget(r)
            r.hide()
            r.setParent(None)
            r.deleteLater()
        self._rows, self._headings = [], []
        shown = [a for a in anime if in_filter(self._filter, a[2])]
        # When each row's anime was pinned (any of its seasons), latest first. The
        # pinned group leads All only; under a filter they keep their place.
        pinned_at = {}
        for e, others, _r in shown:
            since = [float(pins[x["url"]].get("since") or 0) for x in [e] + others if x["url"] in pins]
            if since:
                pinned_at[e["url"]] = max(since)
        lead_pins = pinned_at if self._filter == "all" else {}
        # Shelves: a section per state, each in its own form.
        for heading_text, group in arrange(shown, lead_pins, "all"):
            if self._filter == "new":          # the latest news first within each
                group = sorted(group, key=lambda a: -float((a[2] or {}).get("changed_at") or 0))
            box, head, col = self._section(heading_text, len(group))
            items = [self._item(e, o, rec, e["url"] in lead_pins) for e, o, rec in group]
            kind = items[0].kind if not isinstance(items[0], ListRow) else None
            if kind == news.AIRING:
                col.addWidget(CardGrid(items))
            elif kind == news.COMING and self._filter == "all" and not self._coming_grid:
                shelf = Shelf(items)
                col.addWidget(shelf)
                back = t.fluent_tool(ToolButton(icons.BACK), level=3, size=34)
                forward = t.fluent_tool(ToolButton(icons.FORWARD), level=3, size=34)
                back.setToolTip("Back")
                forward.setToolTip("More")
                back.clicked.connect(lambda _c=False, s=shelf: s.page(-1))
                forward.clicked.connect(lambda _c=False, s=shelf: s.page(1))
                view_all = t.fluent_button(PushButton(f"View all {len(items)}"), "normal", level=2,
                                           height=34)
                view_all.clicked.connect(self._toggle_coming_grid)
                for w in (back, forward, view_all):
                    head.addWidget(w)
                shelf.arrows = (back, forward)
                shelf.controls = [back, forward, view_all]
            elif kind == news.COMING:
                if self._filter == "all":
                    fold = t.fluent_button(PushButton("Show as a row"), "normal", level=2, height=34)
                    fold.clicked.connect(self._toggle_coming_grid)
                    head.addWidget(fold)
                col.addWidget(TileGrid(items))
            else:
                sheet = QFrame()
                t.rounded_panel(sheet, "SHEET", 16)
                lay = QVBoxLayout(sheet)
                lay.setContentsMargins(4, 4, 4, 4)
                lay.setSpacing(0)
                for item in items:
                    lay.addWidget(item)
                col.addWidget(sheet)
            self.list_col.addWidget(box)
            box.show()                         # now, not at the event loop's next turn
            self._headings.append(box)
        if not entries:
            self.empty_box.set("No shows to check",
                               "Add anime to your Library, or search above to follow one, and "
                               "what's next for each shows up here.")
            self.btn_empty.setText("Follow an anime")
        elif not shown:
            self.empty_box.set("No recent changes" if self._filter == "new" else "Nothing here",
                               "No news in the last 7 days." if self._filter == "new"
                               else "No shows here right now.")
            self.btn_empty.setText("Show all")
        self.empty.setVisible(not shown)
        self.empty_box.setVisible(not shown)

    @staticmethod
    def lead_text(anime, when):
        """'Tracking 7 shows. Last checked today at 09:12.' (or 'Not checked
        yet.'): sentences, no middle dot. Where they come from is lead_tip."""
        if not anime:
            return "Nothing to show yet"
        n = len(anime)
        checked = "Not checked yet" if when == checked_text(0) else f"Last {when}"
        return f"Tracking {n} show{'s' if n != 1 else ''}. {checked}."

    @staticmethod
    def lead_tip(anime):
        """The lead's tooltip: '5 shows from your Library, 2 followed'."""
        followed = sum(1 for e, _o, _r in anime if news.is_followed(e["url"]))
        library = len(anime) - followed
        parts = []
        if library:
            parts.append(f"{library} show{'s' if library != 1 else ''} from your Library")
        if followed:
            parts.append(f"{followed} followed" if library
                         else f"{followed} followed show{'s' if followed != 1 else ''}")
        return ", ".join(parts)

    # ---- checking
    def check(self, force=False, manual=False, entries=None):
        """Ask AniList. In the background (`manual` False) only shows not checked
        today are asked, and nothing is said unless something changed."""
        if any(isinstance(t, CheckThread) and t.isRunning() for t in self._threads):
            return False
        entries = tracked_shows() if entries is None else entries
        if not entries:
            return False
        self._manual = manual
        self.btn_check.setEnabled(False)
        self.spinner.show()
        t = CheckThread(entries, force)
        t.done.connect(self._on_checked)
        t.finished.connect(lambda t=t: self._threads.remove(t) if t in self._threads else None)
        t.finished.connect(self._check_pending)
        self._threads.append(t)
        t.start()
        return True

    def recheck(self, url):
        """Check this show: the row's Library entry and the other seasons it
        stands for."""
        urls = {e["url"] for e in self._group.get(url, [])} or {url}
        self._check_or_queue([e for e in tracked_shows() if e["url"] in urls], manual=True)

    def _check_or_queue(self, entries, manual=False):
        """Check these shows now, or right after the check that is running. Asked
        during one, "Check this show" and a new pick were dropped without a word:
        a show re-matched kept "Not checked yet" until the next day's check
        (2026-12-09)."""
        if not entries:
            return
        if self.check(force=True, manual=manual, entries=entries):
            return
        have = {e["url"] for e in self._pending}
        self._pending += [e for e in entries if e["url"] not in have]
        self._pending_manual = getattr(self, "_pending_manual", False) or manual
        if manual:
            InfoBar.info("Checking next", "A check is running. This show is checked as soon as it ends.",
                         position=InfoBarPosition.TOP, duration=4000, parent=self)

    def _on_checked(self, changes, errors):
        self.btn_check.setEnabled(True)
        self.spinner.hide()
        self.refresh()
        if changes:
            self.changes_found.emit(changes)
        if not self._manual:
            return
        if errors:
            InfoBar.warning("Couldn't check every show",
                            f"{len(errors)} couldn't be checked: {errors[0][1]}",
                            position=InfoBarPosition.TOP, duration=8000, parent=self)
        elif changes:
            InfoBar.success("Anime news", " ".join(msg for _t, msg in changes[:3]),
                            position=InfoBarPosition.TOP, duration=8000, parent=self)
        else:
            InfoBar.info("Anime news", "Checked. Nothing new since last time.",
                         position=InfoBarPosition.TOP, duration=4000, parent=self)

    def show_watch_order(self, url):
        """A coming season was clicked: the story's order, with Download on the
        seasons before it (ui/watch_order.py)."""
        from ui.watch_order import show_watch_order
        item = next((r for r in self._rows if r.url == url), None)
        if item is not None:
            # The coming season's own id: a Library entry's is the season it holds.
            show_watch_order(self.window(), {"url": url, "title": item.entry.get("title"),
                                             "anilist_id": item.state.get("anilist_id")})

    def find_in_search(self, url):
        """Search the show's own site for it, without season words: the site lists
        each season as its own result, and the new one is among them."""
        entry = next((e for e in tracked_shows() if e["url"] == url), None)
        if entry is None:
            return
        # A followed anime: its romaji name, the one the sites use.
        title = entry.get("site_name") or entry.get("title", "")
        self.search_requested.emit(news._norm(title) or title, entry.get("domain") or "")

    def pick_match(self, url):
        entry = next((e for e in library_shows() if e["url"] == url), None)
        if entry is None:
            return
        current = (news.load()["shows"].get(url) or {}).get("anilist_id")
        dlg = MatchDialog(entry.get("title", "Anime"), current, self.window())
        if dlg.exec() and dlg.picked:
            try:
                news.set_match(url, dlg.picked["id"], news.display_title(dlg.picked))
            except news.NewsError as e:
                self._not_saved(e)
            else:
                self.refresh()
                self._check_or_queue([entry], manual=True)
        dlg.deleteLater()           # with any tooltip window of its own

    def _not_saved(self, error):
        InfoBar.warning("Not saved", str(error), position=InfoBarPosition.TOP, duration=6000, parent=self)

    # ---- following anime that aren't in the Library
    def tracked_ids(self):
        """AniList ids the page already covers: each show's match and newest season."""
        ids = set()
        shows = news.load()["shows"]
        for e in tracked_shows():
            rec = shows.get(e["url"]) or {}
            ids.update(i for i in (rec.get("anilist_id"), (rec.get("state") or {}).get("anilist_id")) if i)
        return ids

    def follow_search(self):
        """Search AniList for what's typed and follow the anime picked."""
        query = self.search_box.text().strip()
        if not query:
            self.search_box.setFocus()
            return
        dlg = MatchDialog(query, None, self.window(), follow=True)
        if dlg.exec() and dlg.picked:
            self.follow(dlg.picked, dlg.picked_image)
        dlg.deleteLater()           # with any tooltip window of its own

    def follow(self, m, image=None):
        name = news.display_title(m)
        if m.get("id") in self.tracked_ids():
            InfoBar.info("Already here", f"{name} is already in Anime news.",
                         position=InfoBarPosition.TOP, duration=4000, parent=self)
            return None
        cover = ""
        if image is not None:
            from ui.watchlist_tab import _persist_cover
            cover = _persist_cover(f"{news.FOLLOW_PREFIX}{m['id']}", image)
        try:
            entry = news.follow(m, cover)
        except news.NewsError as e:
            self._not_saved(e)
            return None
        if entry is None:
            return None
        self.search_box.clear()
        self.refresh()
        InfoBar.success("Following", f"{name}. Its news shows here in a moment.",
                        position=InfoBarPosition.TOP, duration=4000, parent=self)
        # Quietly: a first check has no news to report, only the state to show. A
        # check already running takes it up when it ends.
        self._check_or_queue([entry])
        return entry

    def _check_pending(self):
        pending, self._pending = self._pending, []
        manual, self._pending_manual = getattr(self, "_pending_manual", False), False
        if pending and not self.check(force=True, manual=manual, entries=pending):
            self._pending = pending + self._pending
            self._pending_manual = manual

    def unfollow(self, url):
        """Stop following the followed anime this row stands for."""
        gone = [news.unfollow(e["url"]) for e in self._group.get(url, [{"url": url}])
                if news.is_followed(e["url"])]
        gone = [g for g in gone if g]
        if not gone:
            return
        self.refresh()
        InfoBar.info("Stopped following", gone[0]["title"],
                     position=InfoBarPosition.TOP, duration=4000, parent=self)

    def unpin(self, url):
        """Stop waiting for the next season of the anime this row stands for."""
        if news.unpin(*[e["url"] for e in self._group.get(url, [{"url": url}])]):
            self.refresh()

    def _on_notify_toggled(self, on):
        with config_lock:
            app_settings["news_notify"] = bool(on)
        save_config()
