"""Anime news: what's next for each anime in the Library.

One card per Library anime with its state from AniList (utils/anime_news.py):
airing now, a new season coming, waiting for news, or finished. The search bar at
the top follows an anime that isn't in the Library: it is picked on AniList and
gets a card like the rest. A filter strip narrows the list; "Not the right anime?"
fixes a wrong match; an airing season has "Find in Search", which searches the
anime sites for it. A Library anime finished with no next season out yet leads
the list under "Waiting for next season" until one is (ui/next_season.py).
The app checks once a day in the background and posts a
Windows notification when a season is announced, gets a date or starts airing
(AppWindow._on_news_changes).
"""
import datetime
import time

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QRectF, QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPen
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from qfluentwidgets import (Action, BodyLabel, CardWidget, FluentIcon as FIF,
                            IndeterminateProgressRing, InfoBar, InfoBarPosition, LineEdit,
                            MessageBoxBase, PrimaryPushButton, PushButton, RoundMenu,
                            SmoothScrollArea, SubtitleLabel, ToolButton)

from utils import anime_news as news
from utils import watch_later as wl
from utils.config import app_settings, config_lock, save_config
from ui import theme as t
from ui.watch_later_tab import _muted, _poster

# Filter strip: key, label, the states it shows ("new": any state, news from the
# last 7 days -- the rows tagged "New").
FILTERS = (("all", "All", news.KINDS),
           ("new", "New", news.KINDS),
           ("airing", "Airing", (news.AIRING,)),
           ("coming", "Coming", (news.COMING,)),
           ("waiting", "Waiting", (news.WAITING, news.PAUSED)),
           ("finished", "Finished", (news.FINISHED,)))
# Each state's colour (design A, ui/theme.py): (dot, word). Finished and unknown
# keep a faint dot but a readable word.
def kind_colors():
    """{kind: (dot, word) colour}, read when drawn so a new accent shows."""
    return {news.AIRING: (t.ACCENT, t.ACCENT), news.COMING: (t.MINT, t.MINT),
            news.WAITING: (t.AMBER, t.AMBER), news.PAUSED: (t.AMBER, t.AMBER),
            news.FINISHED: (t.FAINT, t.MUTED), news.UNKNOWN: (t.FAINT, t.MUTED)}
ORDER = {k: i for i, k in enumerate((news.AIRING, news.COMING, news.WAITING, news.PAUSED,
                                     news.FINISHED, news.UNKNOWN))}
# A card's date column: what its date is, and the column's width (px).
WHEN_CAPTIONS = {news.AIRING: "Next episode", news.COMING: "Starts"}
WHEN_WIDTH = 170           # fits "February 2027" at the date's 20 px
COVER_W, COVER_H = 60, 84  # a row's poster
MORE_SIZE = 40             # the ⋯ button
_FIND_WIDTH = []


def _find_button(followed):
    """A row's Find button, in the design's look: primary for a followed anime
    (there is nothing of it downloaded yet), a plain one otherwise."""
    if followed:
        return t.fluent_button(PrimaryPushButton(FIF.DOWNLOAD, "Find to download"), "primary")
    return t.fluent_button(PushButton(FIF.SEARCH, "Find in Search"), "normal", level=2)


def _find_width():
    """The Find buttons' one width (the wider label's), so every row's actions
    take the same room and the date column lines up."""
    if not _FIND_WIDTH:
        widths = []
        for followed in (False, True):
            btn = _find_button(followed)
            btn.ensurePolished()
            widths.append(btn.sizeHint().width())
            btn.deleteLater()
        _FIND_WIDTH.append(max(widths))
    return _FIND_WIDTH[0]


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


def row_order(entry, rec):
    """Rows by state (airing first), airing ones by their next episode, soonest
    first, then by name."""
    state = (rec or {}).get("state") or {}
    kind = state.get("kind")
    soon = state.get("next_at") if kind == news.AIRING else None
    return (ORDER.get(kind, len(ORDER)), soon if isinstance(soon, (int, float)) else float("inf"),
            entry["title"].lower())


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


def fill_covers(entries, stop=lambda: False, cover_url=None, download=_download):
    """Fetch the covers the followed anime among `entries` are missing (from the
    background, with each check). One that fails stays a placeholder until the
    next check. Returns the urls given a cover."""
    from PyQt6.QtGui import QImage
    from ui.watchlist_tab import _persist_cover
    cover_url = cover_url or news.cover_url
    done = []
    for e in entries:
        if stop():
            break
        if not news.needs_cover(e):
            continue
        try:
            address = cover_url(int(e["url"][len(news.FOLLOW_PREFIX):]))
            data = download(address) if address else b""
        except Exception:
            continue
        image = QImage.fromData(data) if data else QImage()
        path = _persist_cover(e["url"], image) if not image.isNull() else ""
        if path and news.set_cover(e["url"], path):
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
        top.addWidget(self.title, 1)
        if current:
            top.addWidget(t.label("Current match", 13, 600, t.ACCENT))
        text.addLayout(top)
        muted = (f"color: {t.MUTED}; background: transparent; font-family: {t.css_family()}; "
                 f"font-size: 13px;")
        other = news.other_title(m)
        if other:
            text.addWidget(ElidedLabel(other, muted))
        text.addWidget(ElidedLabel(news.candidate_line(m), muted))
        text.addStretch(1)
        row.addLayout(text, 1)
        self.tick = t.IconView(t.tinted(FIF.ACCEPT, t.ACCENT), 16, box=18)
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
        self.btn_more = PushButton(FIF.DOWN, "Show more results")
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


class NewsRow(t.HoverRow):
    """One anime in the list (design A's .w-nr): its cover, its name with its
    state under it and what's next; the date in a column of its own; Find and
    the ⋯ menu."""
    pick = pyqtSignal(str)                 # url -- choose the AniList entry
    recheck = pyqtSignal(str)              # url -- check this show now
    find = pyqtSignal(str)                 # url -- look the airing season up in Search
    unfollow = pyqtSignal(str)             # url -- stop following (followed rows)
    unpin = pyqtSignal(str)                # url -- stop waiting for its next season
    anilist = pyqtSignal(str)              # url -- open the season on AniList
    menu_opened = pyqtSignal(object)       # the ⋯ menu, open: the page waits to rebuild rows

    def __init__(self, entry, record, also=(), parent=None, followed=False, pinned=False):
        super().__init__(parent)
        self.url = entry.get("url", "")
        self.followed = followed           # this row stands for a followed anime
        self.pinned = pinned               # waiting for its next season (ui/next_season.py)
        self.lead_followed = news.is_followed(self.url)
        state = (record or {}).get("state") or {}
        kind = state.get("kind")
        root = QHBoxLayout(self)
        # The preview's 10 px padding around lines 1.5 high: Qt's lines are
        # tighter, so the room goes around and between them instead.
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(20)
        root.addWidget(_poster(entry.get("cover", ""), COVER_W, COVER_H, 12),
                       0, Qt.AlignmentFlag.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(5)
        root.addLayout(info, 1)
        info.addStretch(1)
        self.title = CardTitle(entry.get("title", "Anime"), px=17)
        info.addWidget(self.title)
        tags = QHBoxLayout()
        tags.setSpacing(12)
        dot, word = kind_colors().get(kind, (t.FAINT, t.MUTED))
        tags.addWidget(t.DotLabel(news.KIND_LABELS.get(kind, "Not checked yet"), dot, word))
        if self.lead_followed:
            # Not in the Library: followed from the search bar.
            tags.addWidget(t.label("Following", 13, 600, t.MUTED))
        if news.is_fresh(record):
            # The New filter's rows: news from the last 7 days (not "since the
            # last check", which it never meant).
            new = t.label("New", 13, 700, t.ACCENT)
            new.setToolTip("Its news changed in the last 7 days")
            tags.addWidget(new)
        tags.addStretch(1)
        info.addLayout(tags)
        # It names the season: plain text. Not matched: the tag above already
        # says so, and a second line saying it again was on every such row.
        if kind != news.UNKNOWN:
            info.addWidget(t.label(state.get("headline") or "Waiting for the first check.", 14, 400,
                                   t.MUTED, wrap=True))
        info.addStretch(1)
        # The rest is there on hover, not as more lines on every row: the
        # detail, which AniList entry it matched, and the other seasons in the
        # Library that this row stands for.
        detail = state.get("detail") or ""
        match = (record or {}).get("match_title")
        if match:
            detail += (" · " if detail else "") + f"matched to {match}"
        self.extra = [line for line in (
            detail,
            ("Also in your Library: " + ", ".join(e.get("title", "") for e in also)) if also else "",
        ) if line]
        if self.extra:
            self.setToolTip("\n".join(self.extra))

        # The date, in a column of the same width on every row, so the dates line
        # up down the list; named, since it is the next episode for one show and
        # the start of a season for another.
        when_col = QWidget()
        when_col.setFixedWidth(WHEN_WIDTH)
        when_lay = QVBoxLayout(when_col)
        when_lay.setContentsMargins(0, 0, 0, 0)
        when_lay.setSpacing(2)
        self.when_caption = None
        self.when = None
        if state.get("when"):
            self.when_caption = t.label(WHEN_CAPTIONS.get(kind, ""), 13, 600, t.MUTED)
            when_lay.addWidget(self.when_caption)
            self.when = t.label(state["when"], 20, 700)
            when_lay.addWidget(self.when)
        # Centred, not stretched: stretches inside it made every row grow to fill
        # the list when a filter showed only a few.
        root.addWidget(when_col, 0, Qt.AlignmentFlag.AlignVCenter)

        # Actions, also one width everywhere: Find (airing only), then the menu.
        acts = QWidget()
        acts.setFixedWidth(_find_width() + 6 + MORE_SIZE)
        acts_lay = QHBoxLayout(acts)
        acts_lay.setContentsMargins(0, 0, 0, 0)
        acts_lay.setSpacing(6)
        acts_lay.addStretch(1)
        if kind == news.AIRING:
            # Airing means the sites have its episodes: one click to the season's
            # page in Search, to follow it in the Watchlist or download it. A
            # followed anime has no episodes here yet, so that's what it offers.
            self.btn_find = _find_button(self.lead_followed)
            if self.lead_followed:
                self.btn_find.setToolTip("Search the anime sites for it. On its result, the "
                                         "heart button downloads each new episode for you.")
            else:
                self.btn_find.setToolTip("Search the anime sites for this season")
            self.btn_find.setFixedWidth(_find_width())
            self.btn_find.clicked.connect(lambda: self.find.emit(self.url))
            acts_lay.addWidget(self.btn_find)
        else:
            self.btn_find = None
        # AniList is in the menu: a third button on every row was most of its
        # noise, and greyed out on the ones not matched.
        self.site = state.get("site_url") or ""
        self.anilist.connect(lambda _url: QDesktopServices.openUrl(QUrl(self.site)))
        # Ghost, as the preview's .w-ico: bare until the pointer is on it.
        more = t.fluent_tool(ToolButton(FIF.MORE), level=3, size=MORE_SIZE)
        more.setToolTip("Open on AniList, check this show now, or stop following it"
                        if self.lead_followed else
                        "Open on AniList, fix the match, or check this show now")
        more.clicked.connect(lambda: self._menu(more))
        acts_lay.addWidget(more)
        root.addWidget(acts)

    def actions(self):
        """The ⋯ menu: (icon, text, signal). A followed anime was picked on
        AniList itself, so it has no match to fix."""
        out = []
        if self.site:
            out.append((FIF.LINK, "Open on AniList", self.anilist))
        if not self.lead_followed:
            out.append((FIF.EDIT, "Not the right anime?", self.pick))
        out.append((FIF.SYNC, "Check this show", self.recheck))
        if self.pinned:
            out.append((FIF.UNPIN, "Stop waiting for the next season", self.unpin))
        if self.followed:
            out.append((FIF.REMOVE_FROM, "Stop following", self.unfollow))
        return out

    def _menu(self, anchor):
        menu = RoundMenu(parent=self)
        for icon, text, signal in self.actions():
            action = Action(icon, text)
            action.triggered.connect(lambda _c=False, s=signal: s.emit(self.url))
            menu.addAction(action)
        self.menu_opened.emit(menu)
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))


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
        self._headings = []       # "Waiting for next season" / "Other anime", when any wait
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
        header.setContentsMargins(0, 16, 0, 18)
        header.setSpacing(10)
        heading = QVBoxLayout()
        heading.setSpacing(8)
        heading.addWidget(t.label("Anime news", 36, 800))
        self.lead = t.label("", 15, 400, t.MUTED)
        heading.addWidget(self.lead)
        header.addLayout(heading, 1)
        self.spinner = IndeterminateProgressRing()
        self.spinner.setFixedSize(24, 24)
        self.spinner.hide()
        header.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignBottom)
        self.btn_check = t.fluent_button(PushButton(FIF.SYNC, "Check now"))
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
        self.search_box.setPlaceholderText("Follow an anime that isn't in your Library")
        self.search_box.setToolTip("Searches AniList")
        self.search_box.setClearButtonEnabled(True)
        t.search_glass(self.search_box)
        self.search_box.returnPressed.connect(self.follow_search)
        bar.addWidget(self.search_box, 1)
        self.btn_search = t.fluent_button(PushButton(FIF.SEARCH, "Search"))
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

        sheet = QFrame()
        sheet.setObjectName("NewsList")
        t.rounded_panel(sheet, "SHEET", 24)
        self.list_col = QVBoxLayout(sheet)
        self.list_col.setContentsMargins(8, 8, 8, 10)
        self.list_col.setSpacing(0)
        self.list_col.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.empty = t.label("", 14, 400, t.MUTED, wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setStyleSheet(self.empty.styleSheet() + " padding: 40px 24px;")
        self.list_col.addWidget(self.empty)
        page.addWidget(sheet)

        # Design A's settings row (.w-group / .w-row).
        page.addSpacing(12)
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

    def refresh(self):
        if self._menu_is_open():
            self._refresh_due = True
            return
        self._refresh_due = False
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

        for r in self._rows + self._headings:
            self.list_col.removeWidget(r)
            r.deleteLater()
        self._rows, self._headings = [], []
        shown = [a for a in anime if in_filter(self._filter, a[2])]
        waiting = {e["url"] for e, others, _r in shown if any(x["url"] in pins for x in [e] + others)}
        # Anime finished and waiting for their next season lead, under a heading
        # of their own; the rest follow under theirs.
        shown.sort(key=lambda a: (a[0]["url"] not in waiting, row_order(a[0], a[2])))
        headings = {}
        if waiting:
            headings[shown[0][0]["url"]] = "Waiting for next season"
            rest = next((e["url"] for e, _o, _r in shown if e["url"] not in waiting), None)
            if rest:
                headings[rest] = "Other anime"
        for e, others, rec in shown:
            if e["url"] in headings:
                heading = t.label(headings[e["url"]], 15, 700)
                heading.setContentsMargins(12, 14 if self._rows else 8, 12, 6)
                self.list_col.addWidget(heading)
                self._headings.append(heading)
            # "Also in your Library" names only Library seasons; a followed copy of
            # the same anime just makes the row offer "Stop following".
            library_others = [o for o in others if not news.is_followed(o["url"])]
            followed = any(news.is_followed(x["url"]) for x in [e] + others)
            row = NewsRow(e, rec, library_others, followed=followed, pinned=e["url"] in waiting)
            row.pick.connect(self.pick_match)
            row.recheck.connect(self.recheck)
            row.find.connect(self.find_in_search)
            row.unfollow.connect(self.unfollow)
            row.unpin.connect(self.unpin)
            row.menu_opened.connect(self._menu_opened)
            self.list_col.addWidget(row)
            self._rows.append(row)
        if not entries:
            self.empty.setText("Add anime to your Library, or search above to follow one, and "
                               "what's next for each shows up here.")
        elif not shown:
            self.empty.setText("No news in the last 7 days." if self._filter == "new"
                               else "No shows here right now.")
        self.empty.setVisible(not shown)

    @staticmethod
    def lead_text(anime, when):
        """'5 shows from your Library · checked ...', with the followed ones counted
        apart: '5 shows from your Library, 2 followed · ...'."""
        if not anime:
            return "Nothing to show yet"
        followed = sum(1 for e, _o, _r in anime if news.is_followed(e["url"]))
        library = len(anime) - followed
        parts = []
        if library:
            parts.append(f"{library} show{'s' if library != 1 else ''} from your Library")
        if followed:
            parts.append(f"{followed} followed" if library
                         else f"{followed} followed show{'s' if followed != 1 else ''}")
        return ", ".join(parts) + f" · {when}"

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
