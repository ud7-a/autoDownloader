"""The Downloader's "This week" board (design A): today and the six days after
it, today always first, each followed anime under the weekday its new episode
comes out. Clicking a show opens it in the Downloader below.

Today is the spotlight: when anything airs today (or episodes from earlier days
were never downloaded) its box is twice as wide, with an accent outline. Its
show gets the big poster, what happened to the episode and the one button for
it (Download, Watch, Try again, Create a profile); several out at once get a
poster each, side by side, each with its own Download. Episodes missed on
earlier days wait under today ("Missed earlier") until they are downloaded.
The days ahead just name the episode coming.

The weekday is the one the Watchlist already keeps for each anime (AniList's
next airing; the sites' schedule pages, core/schedule.py, only for a show
AniList couldn't be matched to). Anime whose day isn't known yet are listed
under the board. Those whose season has ended aren't on it (the user's choice,
2026-12-22): only their missed episodes are, under today.
"""

import datetime

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import (QAbstractButton, QFrame, QGridLayout, QHBoxLayout,
                             QSizePolicy, QVBoxLayout, QWidget)

from ui import icons
from ui import theme as t
from ui.name_select import lines_of, selectable

WEEK = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
SHORT = {"monday": "Mon", "tuesday": "Tue", "wednesday": "Wed", "thursday": "Thu",
         "friday": "Fri", "saturday": "Sat", "sunday": "Sun"}
TONES = {"ready": t.MINT, "failed": t.CORAL, "out": t.AMBER, "soon": t.MUTED, "unknown": t.MUTED}

COVER_W, COVER_H = 60, 86          # the poster in a day as wide as a maximized window's
PAD = 7                            # around the poster, inside the show's hover fill


def cover_size(width):
    """The poster's size in a show `width` px wide: full size with room for a
    name beside it, smaller in the narrow days of a small window."""
    scale = 1.0 if width >= 220 else 0.8 if width >= 170 else 0.62
    return round(COVER_W * scale), round(COVER_H * scale)


# ------------------------------------------------------------------ the data

def show_line(entry, day_state, downloaded, failed):
    """(text, tone) under a show on the board.

    day_state is "past", "today" or "" (one of the next six days). latest_max is
    the newest episode the Watchlist has seen on the site.

    A day ahead names the episode coming that day. Last week's episode, if it
    still wants something done, is under today with the other missed ones
    (missed_episodes), not here.
    """
    latest = int(entry.get("latest_max") or 0)
    if not latest:
        return "Not checked yet", "unknown"
    if day_state == "":
        return f"Episode {latest + 1}", "soon"
    if latest in downloaded:
        return f"Episode {latest} ready", "ready"
    if latest in failed:
        return f"Episode {latest} failed", "failed"
    if latest > int(entry.get("seen_max") or 0):
        return f"Episode {latest} not downloaded", "out"
    if day_state == "today":
        return f"Episode {latest + 1}", "soon"
    return f"Episode {latest}", "soon"


def missed_episodes(entry, downloaded, shown=None):
    """The episodes out on the site that should have been downloaded and
    weren't: every one after the newest downloaded (after the last one seen,
    when none is), up to the newest the Watchlist found. A gap further back
    was skipped on purpose and stays out. `shown` is the episode today's
    spotlight is already about, so it isn't listed twice."""
    latest = int(entry.get("latest_max") or 0)
    if not latest:
        return []
    have = set(downloaded or ())
    start = max(have) if have else int(entry.get("seen_max") or 0)
    return [e for e in range(start + 1, latest + 1) if e not in have and e != shown]


def _date(text):
    try:
        return datetime.date.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def air_date(entry, ep, today, latest_is_today=False):
    """The day `ep` came out, counted back a week an episode from the newest:
    that one came out on the anime's weekday on or before the day the Watchlist
    first found it ("latest_on"), or, for an entry from before that was kept,
    before today (today itself when `latest_is_today`). None when the weekday
    isn't known."""
    day = entry.get("release_day") or ""
    latest = int(entry.get("latest_max") or 0)
    if day not in WEEK or not latest:
        return None
    found = _date(entry.get("latest_on"))
    if found and found <= today:
        ref, back_min = found, 0
    else:
        ref, back_min = today, 0 if latest_is_today else 1
    back = (ref.weekday() - WEEK.index(day)) % 7
    if back < back_min:
        back += 7
    return ref - datetime.timedelta(days=back) - datetime.timedelta(weeks=latest - ep)


def episodes_text(eps):
    """"Ep 11", "Ep 10 and 11", "Ep 8 to 10", "Ep 7, 9 and 11", "5 episodes"."""
    eps = sorted(eps)
    if len(eps) == 1:
        return f"Ep {eps[0]}"
    if eps == list(range(eps[0], eps[-1] + 1)):
        return f"Ep {eps[0]} and {eps[1]}" if len(eps) == 2 else f"Ep {eps[0]} to {eps[-1]}"
    if len(eps) <= 3:
        return "Ep " + ", ".join(map(str, eps[:-1])) + f" and {eps[-1]}"
    return f"{len(eps)} episodes"


def missed_line(entry, eps, failed, today, latest_is_today=False):
    """(text, tone) for a row of "Missed earlier"."""
    if len(eps) == 1:
        if eps[0] in failed:
            return f"Ep {eps[0]} failed", "failed"
        when = air_date(entry, eps[0], today, latest_is_today)
        return (f"Ep {eps[0]} from {SHORT[WEEK[when.weekday()]]} {when.day}" if when
                else f"Ep {eps[0]}"), "out"
    return episodes_text(eps), "failed" if set(eps) <= set(failed) else "out"


def today_action(item):
    """What the spotlight's button does for an item of today:
    ("download" | "retry", [episodes]), ("watch", episode), ("profile", None)
    or None when there is nothing to do yet."""
    latest = int(item["entry"].get("latest_max") or 0)
    if not item.get("profile"):
        return ("profile", None)
    tone = item.get("tone")
    if tone == "out":
        return ("download", [latest])
    if tone == "failed":
        return ("retry", [latest])
    if tone == "ready":
        return ("watch", latest)
    return None


def build_week(watchlist, today, profile_of, downloaded_of, failed_of):
    """What the board shows.

    Returns {"days": [(day key, date, "today" | "", [item])], "unknown": [item],
    "missed": [item]} where an item is {"title", "cover",
    "profile", "line", "tone", "url"}: today first, then the six days after it.
    "unknown": no day known yet (a season AniList says has ended is left out).
    Today's items also have "action" (today_action); a missed item has "episodes".
    profile_of(entry) names the Downloader profile for an anime (or None);
    downloaded_of / failed_of(profile) give episode numbers.
    """
    days, unknown, missed = [], [], []
    by_day = {key: [] for key in WEEK}
    today_key = WEEK[today.weekday()]
    for entry in watchlist or []:
        profile = profile_of(entry)
        day = entry.get("release_day") or ""
        item = {"title": entry.get("title") or profile or "", "cover": entry.get("cover") or "",
                "profile": profile, "url": entry.get("url") or "", "entry": entry}
        if day in by_day:
            by_day[day].append(item)
        elif not entry.get("finished"):
            unknown.append(item)
    for i in range(7):
        date = today + datetime.timedelta(days=i)
        key = WEEK[date.weekday()]
        state = "today" if i == 0 else ""
        for item in by_day[key]:
            have = downloaded_of(item["profile"]) if item["profile"] else set()
            bad = failed_of(item["profile"]) if item["profile"] else set()
            item["line"], item["tone"] = show_line(item["entry"], state, have, bad)
            if state == "today":
                item["action"] = today_action(item)
                if not item["profile"]:          # nothing it can download with yet
                    item["line"], item["tone"] = "No profile yet", "unknown"
        days.append((key, date, state, by_day[key]))
    for item in unknown:
        have = downloaded_of(item["profile"]) if item["profile"] else set()
        bad = failed_of(item["profile"]) if item["profile"] else set()
        item["line"], item["tone"] = show_line(item["entry"], "past", have, bad)
    # Missed earlier: only anime with a profile, which the button can download.
    for entry in watchlist or []:
        profile = profile_of(entry)
        if not profile:
            continue
        have, bad = downloaded_of(profile), failed_of(profile)
        latest = int(entry.get("latest_max") or 0)
        shown = None
        if (entry.get("release_day") or "") == today_key and show_line(
                entry, "today", have, bad)[1] in ("out", "failed"):
            shown = latest                       # today's own news, in the spotlight
        eps = missed_episodes(entry, have, shown)
        if not eps:
            continue
        line, tone = missed_line(entry, eps, bad, today, latest_is_today=shown is not None)
        missed.append({"title": entry.get("title") or profile, "cover": entry.get("cover") or "",
                       "profile": profile, "url": entry.get("url") or "", "entry": entry,
                       "episodes": eps, "line": line, "tone": tone})
    return {"days": days, "unknown": unknown, "missed": missed}


def profile_for(entry, profiles):
    """The Downloader profile that downloads this followed anime, or None.

    Profiles made from Search are named after the anime, as Watchlist downloads
    name theirs (DownloaderWidget.start_watch_download); otherwise the profile
    whose episode link is the one the Watchlist last saw.
    """
    from utils.naming import safe_folder_name
    from core.anilist_search import anilist_id_of
    # A show no site has: the torrent profile made for it from Search.
    aid = anilist_id_of(entry.get("url"))
    if aid:
        from ui.search_tab import torrent_profile_for
        found = torrent_profile_for(profiles, aid)
        if found:
            return found
    title = (entry.get("title") or "").strip()
    for name in (title, safe_folder_name(title)):
        if name and name in profiles:
            return name
    template = (entry.get("latest_template") or "").rstrip("/")
    if template:
        for name, data in profiles.items():
            if (data.get("url") or "").rstrip("/") == template:
                return name
    return None


# --------------------------------------------------------------- the widgets

def _two_lines(text, metrics, width):
    """Wrap `text` onto at most two lines of `width`, eliding the second."""
    words = (text or "").split()
    first = ""
    while words and metrics.horizontalAdvance((first + " " + words[0]).strip()) <= width:
        first = (first + " " + words.pop(0)).strip()
    if not first and words:                  # one very long word
        return [metrics.elidedText(" ".join(words), Qt.TextElideMode.ElideRight, width)]
    rest = " ".join(words)
    if not rest:
        return [first]
    return [first, metrics.elidedText(rest, Qt.TextElideMode.ElideRight, width)]


class ShowButton(QAbstractButton):
    """One anime on the board: cover, name (two lines at most), this week's news."""

    def __init__(self, item, parent=None):
        super().__init__(parent)
        self.item = item
        self.full_text = item["title"]
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setToolTip(item["title"] if item.get("profile") else
                        f"{item['title']}: no profile yet. Create one from Search to download here.")
        self.setAccessibleName(f"{item['title']}, {item['line']}")
        # Made when drawn, at the size the column gives it and for this screen
        # (ui/sharp_cover.py), and drawn 1:1.
        self._cover_path = item.get("cover") or ""
        self.setMinimumHeight(COVER_H + 2 * PAD)
        selectable(self)

    def _title(self):
        """(font, lines, x, top, width, line height) of the name as it is painted."""
        cw = cover_size(self.width())[0]
        x = PAD + cw + 12
        width = int(self.width() - x - PAD)
        font = t.font(15 if cw == COVER_W else 14, 700)
        metrics = QFontMetrics(font, self)
        lines, line_h = _two_lines(self.full_text, metrics, width), metrics.height()
        return font, lines, x, (self.height() - (line_h * len(lines) + 4 + line_h)) / 2, width, line_h

    def name_lines(self):
        font, lines, x, top, width, line_h = self._title()
        return lines_of(lines, font, x, top, width, line_h)

    def cover_pixmap(self, cw, ch):
        from ui.sharp_cover import cover_or_placeholder
        return cover_or_placeholder(self._cover_path, cw, ch, 12 * cw / COVER_W, self.devicePixelRatioF())

    def sizeHint(self):
        return QSize(160, COVER_H + 2 * PAD)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        if self.isChecked() or self.underMouse():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.RAISED))
            p.drawRoundedRect(r, 14, 14)
        if self.isChecked():
            p.setPen(QPen(QColor(t.ACCENT), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 13, 13)
        if self.hasFocus() and not self.isChecked():
            p.setPen(QPen(QColor(t.ACCENT), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 13, 13)
        if not self.item.get("profile"):
            p.setOpacity(0.6)
        cw, ch = cover_size(self.width())
        y = (self.height() - ch) / 2
        from ui.sharp_cover import draw_crisp
        draw_crisp(p, PAD, y, self.cover_pixmap(cw, ch))
        title_font, lines, x, top, width, line_h = self._title()
        p.setFont(title_font)
        news_font = t.font(13, 600)
        self._name_select.paint(p)
        p.setPen(QColor(t.TEXT))
        for i, line in enumerate(lines):
            p.drawText(QRectF(x, top + i * line_h, width, line_h),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
        p.setFont(news_font)
        p.setPen(QColor(TONES.get(self.item["tone"], t.MUTED)))
        news = self.item["line"]
        if p.fontMetrics().horizontalAdvance(news) > width:      # a narrow window: "Ep 8 ready"
            news = news.replace("Episode ", "Ep ")
        news = p.fontMetrics().elidedText(news, Qt.TextElideMode.ElideRight, width)
        p.drawText(QRectF(x, top + line_h * len(lines) + 4, width, line_h),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, news)
        p.end()


class DayColumn(QFrame):
    """One weekday: its date, its name (or Today), and the anime out that day."""

    def __init__(self, key, date, state, parent=None, lit=False, min_width=96):
        super().__init__(parent)
        self.setObjectName("ADay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if state == "today" and lit:
            # Something to do today: the spotlight's accent outline.
            t.styled(self, lambda: f"#ADay {{ background: {t.SHEET}; border: 2px solid {t.ACCENT};"
                                   f" border-radius: 20px; }}")
        elif state == "today":
            t.styled(self, lambda: f"#ADay {{ background: transparent; border: 2px solid {t.RAISED};"
                                   f" border-radius: 20px; }}")
        else:
            t.styled(self, lambda: f"#ADay {{ background: {t.SHEET}; border-radius: 20px; }}")
        self.setMinimumHeight(146)
        # Columns as wide as their stretch whatever is in them: the size hints of
        # a day with a show would otherwise widen it at the expense of the others.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(min_width)
        col = QVBoxLayout(self)
        inset = 2 if state == "today" else 0     # inside today's 2 px outline
        side = 14 if lit else 10
        self._margins = (side - inset, 14 - inset, side - inset, (14 if lit else 10) - inset)
        col.setContentsMargins(*self._margins)
        col.setSpacing(8)
        head = self.head = QHBoxLayout()
        head.setContentsMargins(6, 0, 6, 0)
        num = t.label(str(date.day), 32, 800, t.MUTED if state == "past" else t.TEXT)
        name = t.label("Today" if state == "today" else SHORT[key], 14, 600,
                       t.ACCENT if state == "today" else t.MUTED)
        head.addWidget(num, 0, Qt.AlignmentFlag.AlignBottom)
        head.addStretch(1)
        head.addWidget(name, 0, Qt.AlignmentFlag.AlignBottom)
        col.addLayout(head)
        self.shows = QVBoxLayout()
        self.shows.setSpacing(4)
        col.addLayout(self.shows)
        self.empty = t.label("Nothing airs today" if state == "today" else "Nothing airs",
                             13, 400, t.MUTED, wrap=True)
        self.empty.setContentsMargins(6, 2, 6, 0)
        col.addWidget(self.empty)
        self.below = QVBoxLayout()               # today: "Missed earlier"
        self.below.setSpacing(2)
        col.addLayout(self.below)
        col.addStretch(1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # A thin day (a small window, beside a wide today): tighter edges, so
        # its date and name still fit side by side.
        thin = self.width() < 112
        left, top, right, bottom = self._margins
        self.layout().setContentsMargins(min(left, 6) if thin else left, top,
                                         min(right, 6) if thin else right, bottom)
        self.head.setContentsMargins(*((2, 0, 2, 0) if thin else (6, 0, 6, 0)))


# ------------------------------------------------------- today's spotlight

ACTION_TEXT = {"download": ("Download Episode {ep}", "Download"),
               "retry": ("Try again", "Try again"),
               "watch": ("Watch Episode {ep}", "Watch"),
               "profile": ("Create a profile", "Create a profile")}


def action_icon(kind):
    return {"download": icons.Regular.DOWNLOAD, "retry": icons.Regular.REFRESH, "watch": icons.Regular.PLAY, "profile": icons.Regular.ADD}[kind]


def small_button(text, kind="normal", icon=None, height=34):
    """A design A button in a day: 34 high (40 for the spotlight's)."""
    big = height >= 40
    extra = (f"QPushButton {{ min-height: {height}px; max-height: {height}px;"
             f" border-radius: {12 if big else 10}px; padding: 0 {16 if big else 12}px;"
             f" font-size: {14 if big else 13}px; font-weight: 700; }}")
    btn = t.make_button(text, kind, icon, extra=extra)
    btn.setIconSize(QSize(16, 16) if big else QSize(14, 14))
    btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return btn


class Poster(QWidget):
    """A cover drawn crisp at its size (ui/sharp_cover.py); `dim` for an anime
    with no profile yet."""

    def __init__(self, path, w, h, radius, dim=False, parent=None):
        super().__init__(parent)
        self._path, self._radius, self.dim = path or "", radius, dim
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.set_size(w, h)

    def set_path(self, path):
        if (path or "") != self._path:
            self._path = path or ""
            self.update()

    def set_size(self, w, h):
        w, h = int(w), int(h)
        if (w, h) != (self.minimumWidth(), self.minimumHeight()):
            self.setFixedSize(w, h)
            self.update()

    def paintEvent(self, _e):
        from ui.sharp_cover import cover_or_placeholder, draw_crisp
        p = QPainter(self)
        if self.dim:
            p.setOpacity(0.6)
        draw_crisp(p, 0, 0, cover_or_placeholder(self._path, self.width(), self.height(),
                                                 self._radius, self.devicePixelRatioF()))
        p.end()


class Clamp(QWidget):
    """Text wrapped onto at most two lines, the second elided; as tall as its
    lines (always two with `fixed`, so tiles side by side line up)."""

    def __init__(self, text, px, weight, color=None, fixed=False, parent=None):
        super().__init__(parent)
        self.full_text = text or ""
        self._font = t.font(px, weight)
        self._color = color or t.TEXT
        self._fixed = fixed
        self._lines = [self.full_text]
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._fit(400)
        selectable(self)

    def name_lines(self):
        return lines_of(self._lines, self._font, 0, 0, self.width(), self._line_h())

    def set_px(self, px, weight):
        if self._font.pixelSize() != px:
            self._font = t.font(px, weight)
            self._fit(self.width() or 400)

    def _line_h(self):
        return QFontMetrics(self._font).height()

    def _fit(self, width):
        self._lines = _two_lines(self.full_text, QFontMetrics(self._font), max(20, width))
        self.setFixedHeight(self._line_h() * (2 if self._fixed else max(1, len(self._lines))))
        self.update()

    def sizeHint(self):
        return QSize(QFontMetrics(self._font).horizontalAdvance(self.full_text), self.height())

    def minimumSizeHint(self):
        return QSize(0, self.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit(self.width())

    def paintEvent(self, _e):
        p = QPainter(self)
        self._name_select.paint(p)
        p.setFont(self._font)
        p.setPen(QColor(self._color))
        lh = self._line_h()
        for i, line in enumerate(self._lines):
            p.drawText(QRectF(0, i * lh, self.width(), lh),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
        p.end()


class EpElided(t.Elided):
    """One line that says "Ep 11" for "Episode 11" before it has to end in "…"."""

    def _elide(self):
        text = self.full_text
        if self.fontMetrics().horizontalAdvance(text) > self.width():
            text = text.replace("Episode ", "Ep ")
        shown = self.fontMetrics().elidedText(text, self.mode, max(0, self.width()))
        self.setText(shown if self.width() > 0 else self.full_text)
        self.setToolTip(self.full_text if shown != self.full_text else "")


class Spotlight(t.HoverRow):
    """Today's show, big: the poster, its name, what happened to the episode and
    the button for it. While that episode downloads, its progress instead."""

    action = pyqtSignal(object, object)          # (item, action)

    def __init__(self, item, parent=None):
        super().__init__(parent)
        self.item = item
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{item['title']}, {item['line']}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(12)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        outer.addLayout(row)
        self._narrow = False
        self.poster = Poster(item.get("cover"), 112, 160, 14, dim=not item.get("profile"))
        row.addWidget(self.poster, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.setContentsMargins(0, 0, 0, 0)
        self.title = Clamp(item["title"], 20, 750)
        col.addWidget(self.title)
        col.addSpacing(6)
        self.status = EpElided(item["line"], 14, 650, TONES.get(item["tone"], t.MUTED))
        col.addWidget(self.status)
        col.addSpacing(14)
        self.progress = t.ProgressLine(0)
        self.progress.setMaximumWidth(260)
        col.addWidget(self.progress)
        self.progress.hide()
        self.eta = t.label("", 13, 400, t.MUTED)
        col.addSpacing(6)
        col.addWidget(self.eta)
        self.eta.hide()
        self.btn = None
        act = item.get("action")
        if act:
            kind = "primary" if act[0] in ("download", "retry") else "normal"
            self.btn = small_button("", kind, action_icon(act[0]), height=40)
            self.btn.clicked.connect(lambda: self.action.emit(self.item, self.item.get("action")))
            col.addWidget(self.btn, 0, Qt.AlignmentFlag.AlignLeft)
        col.addStretch(1)
        row.addLayout(col, 1)
        self._col, self._outer = col, outer
        self._labels()

    def _place_button(self, narrow):
        """In a narrow today the button goes under the poster, full width,
        where its words still fit."""
        if self.btn is None or narrow == self._narrow:
            return
        self._narrow = narrow
        (self._outer if not narrow else self._col).removeWidget(self.btn)
        if narrow:
            self.btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            self._outer.addWidget(self.btn)
        else:
            self.btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            self._col.insertWidget(self._col.count() - 1, self.btn, 0, Qt.AlignmentFlag.AlignLeft)

    def _labels(self, width=None):
        width = width or self.width()
        act = self.item.get("action")
        if self.btn is not None and act:
            full, short = ACTION_TEXT[act[0]]
            ep = act[1][0] if isinstance(act[1], list) else act[1]
            self.btn.setText((full if width >= 380 else short).format(ep=ep))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.width()
        self.poster.set_size(*((112, 160) if w >= 380 else (84, 120) if w >= 300 else (64, 92)))
        self.title.set_px(20 if w >= 300 else 16, 750)
        self._place_button(w < 300)
        self._labels(w)

    def set_live(self, live):
        """live: {episode: percent} of this anime's download running now."""
        act = self.item.get("action")
        eps = act[1] if act and isinstance(act[1], list) else [int(self.item["entry"].get("latest_max") or 0)]
        running = [e for e in eps if e in (live or {})]
        if running:
            pct = int(live[running[0]])
            self.status.set_full_text(f"Downloading Episode {running[0]}")
            self.progress.percent = float(pct)
            self.progress.update()
            self.eta.setText(f"{pct}%")
        else:
            self.status.set_full_text(self.item["line"])
        color = t.TEXT if running else TONES.get(self.item["tone"], t.MUTED)
        self.status.setStyleSheet(f"background: transparent; color: {color}; font-family: {t.css_family()};"
                                  f" font-size: 14px; font-weight: 650;")
        for w in (self.progress, self.eta):
            w.setVisible(bool(running))
        if self.btn is not None:
            self.btn.setVisible(not running)


class Tile(QWidget):
    """One of several shows out today: a poster, its name, the episode and its
    own button."""

    action = pyqtSignal(object, object)

    def __init__(self, item, parent=None):
        super().__init__(parent)
        self.item = item
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        self.poster = Poster(item.get("cover"), 112, 160, 14, dim=not item.get("profile"))
        col.addWidget(self.poster)
        col.addSpacing(4)
        self.title = Clamp(item["title"], 14, 700, fixed=True)
        col.addWidget(self.title)
        line = item["line"].replace("Episode ", "Ep ").replace(" not downloaded", " is out")
        self.status = EpElided(line, 13, 600, TONES.get(item["tone"], t.MUTED))
        col.addWidget(self.status)
        act = item.get("action")
        self.btn = None
        if act:
            kind = "primary" if act[0] in ("download", "retry") else "normal"
            self.btn = small_button(ACTION_TEXT[act[0]][1], kind, action_icon(act[0]))
            self.btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            self.btn.clicked.connect(lambda: self.action.emit(self.item, self.item.get("action")))
            col.addSpacing(4)
            col.addWidget(self.btn)
        col.addStretch(1)


class TileGrid(QWidget):
    """Today's shows side by side, as many to a row as fit."""

    MIN_W, MAX_W, GAP, PAD = 112, 150, 14, 6

    def __init__(self, tiles, parent=None):
        super().__init__(parent)
        self.tiles = tiles
        for tile in tiles:
            tile.setParent(self)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._place(400)

    def columns(self, width):
        return max(1, (width - 2 * self.PAD + self.GAP) // (self.MIN_W + self.GAP))

    def _place(self, width):
        if not self.tiles:
            self.setFixedHeight(0)
            return
        cols = self.columns(width)
        tw = min(self.MAX_W, (width - 2 * self.PAD - self.GAP * (cols - 1)) / cols)
        for tile in self.tiles:
            tile.poster.set_size(tw, tw * 160 / 112)
            tile.setFixedWidth(int(tw))
        th = max(tile.sizeHint().height() for tile in self.tiles)
        for i, tile in enumerate(self.tiles):
            r, c = divmod(i, cols)
            tile.setGeometry(int(self.PAD + c * (tw + self.GAP)), int(r * (th + self.GAP)), int(tw), th)
        rows = (len(self.tiles) + cols - 1) // cols
        self.setFixedHeight(rows * th + (rows - 1) * self.GAP)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place(self.width())


class MissedRow(t.HoverRow):
    """An anime with episodes out on earlier days that were never downloaded:
    a small poster, its name, which episodes, and Download."""

    action = pyqtSignal(object, object)

    def __init__(self, item, parent=None):
        super().__init__(parent)
        self.item = item
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{item['title']}, missed {item['line']}")
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 6, 6, 6)
        row.setSpacing(10)
        row.addWidget(Poster(item.get("cover"), 42, 60, 9))
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addStretch(1)
        col.addWidget(selectable(t.Elided(item["title"], 14, 700)))
        self.status = t.Elided(item["line"], 13, 600, TONES.get(item["tone"], t.AMBER))
        col.addWidget(self.status)
        col.addStretch(1)
        row.addLayout(col, 1)
        self.btn = small_button("Download", "normal", action_icon("download"))
        self.btn.clicked.connect(lambda: self.action.emit(self.item, ("download", self.item["episodes"])))
        row.addWidget(self.btn)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # Narrow: just the download arrow, so the name and episodes keep room.
        narrow = self.width() < 290
        self.btn.setText("" if narrow else "Download")
        self.btn.setToolTip(f"Download {self.item['line']}" if narrow else "")
        self.btn.setAccessibleName(f"Download {self.item['line']}")
        if narrow:
            self.btn.setFixedWidth(38)
        else:
            self.btn.setMinimumWidth(0)
            self.btn.setMaximumWidth(16777215)

    def set_live(self, live):
        running = [e for e in self.item["episodes"] if e in (live or {})]
        self.status.set_full_text(f"Downloading Ep {running[0]}, {int(live[running[0]])}%"
                                  if running else self.item["line"])
        self.btn.setVisible(not running)


class TodayMany(QWidget):
    """Several new episodes out today: how many, then a poster each side by
    side with its own Download; in a today too narrow for two posters, the
    shows as a list like any other day's."""

    def __init__(self, items, board, parent=None):
        super().__init__(parent)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        n = sum(1 for i in items if (i.get("action") or ("",))[0] == "download")
        self.sum = t.label(f"{n} new episodes out today", 13, 650, t.AMBER)
        self.sum.setContentsMargins(6, 0, 6, 0)
        col.addWidget(self.sum)
        tiles = []
        for item in items:
            tile = Tile(item)
            tile.action.connect(board._act)
            tiles.append(tile)
        self.grid = TileGrid(tiles)
        col.addWidget(self.grid)
        self.list = QWidget()
        rows = QVBoxLayout(self.list)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(4)
        for item in items:
            rows.addWidget(board._button(item))
        col.addWidget(self.list)
        self.list.hide()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        wide = self.grid.columns(self.width()) >= 2
        self.grid.setVisible(wide)
        self.list.setVisible(not wide)


TODAY_STRETCH = 23                 # against 10 for every other day: the preview's 2.3fr
TODAY_MIN = 220


class WeekBoard(QWidget):
    """The board. show_chosen(profile) when an anime with a profile is clicked;
    needs_profile(title) for one that has none yet; download_requested(profile,
    episodes) and watch_requested(profile, episode) from today's buttons."""

    show_chosen = pyqtSignal(str)
    needs_profile = pyqtSignal(str)
    download_requested = pyqtSignal(str, list)
    watch_requested = pyqtSignal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self.buttons = []
        self.spots = []
        self._live = ("", {})
        self._lit_col = None
        self._selected = ""
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(12)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(10)
        col.addWidget(self.grid_host)
        # Under the board: shows on no day of it.
        self.unknown_host, self.unknown_row = self._side_row("Day not known yet")
        col.addWidget(self.unknown_host)

    @staticmethod
    def _side_row(heading):
        host = QWidget()
        lay = QHBoxLayout(host)
        lay.setContentsMargins(4, 0, 0, 0)
        lay.setSpacing(6)
        label = t.label(heading, 13, 600, t.MUTED)
        label.setFixedWidth(128)
        lay.addWidget(label)
        row = QHBoxLayout()
        row.setSpacing(6)
        lay.addLayout(row)
        lay.addStretch(1)
        host.hide()
        return host, row

    def has_shows(self):
        return bool(self.buttons or self.spots)

    def set_week(self, week):
        """Fill the board from build_week()."""
        for b in self.buttons:
            b.deleteLater()
        self.buttons, self.spots = [], []
        self._lit_col = None
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        missed = week.get("missed") or []
        for i, (key, date, state, items) in enumerate(week["days"]):
            lit = state == "today" and bool(items or missed)
            if state == "today":
                day = DayColumn(key, date, state, lit=lit, min_width=TODAY_MIN if lit else 96)
                self._fill_today(day, items, missed)
            else:
                day = DayColumn(key, date, state, min_width=84 if self._today_lit(week) else 96)
                for item in items:
                    day.shows.addWidget(self._button(item))
                day.empty.setVisible(not items)
            self.grid.addWidget(day, 0, i)
            # Shown now: a widget added to a parent already on screen is only
            # shown on the event loop's next pass, and until then the layout
            # leaves it out. At start-up (the Downloader's showEvent) that left
            # the board without its days for as long as the other tabs took to
            # build.
            day.show()
            # Today twice as wide (and a bit) when it has something to show.
            if lit:
                self._lit_col = i
            self.grid.setColumnStretch(i, self._today_stretch() if lit else 10)
        self.set_live(*self._live)
        while self.unknown_row.count():
            w = self.unknown_row.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        unknown = week.get("unknown") or []
        for item in unknown:
            b = self._button(item)
            b.setFixedWidth(220)
            self.unknown_row.addWidget(b)
            b.show()                             # as the days above
        self.unknown_host.setVisible(bool(unknown))
        self.set_selected(self._selected)

    def _today_stretch(self):
        """2.3 days wide in a wide window; 1.6 in a narrow one, where the
        other six would be left too thin."""
        return TODAY_STRETCH if self.width() >= 1200 else 16

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._lit_col is not None:
            self.grid.setColumnStretch(self._lit_col, self._today_stretch())

    @staticmethod
    def _today_lit(week):
        days = week.get("days") or []
        return bool(week.get("missed")) or bool(days and days[0][2] == "today" and days[0][3])

    def _fill_today(self, day, items, missed):
        """Today: the spotlight (one show, or the first with the rest listed
        under it), or a poster each when several are out, then what was missed."""
        out = [i for i in items if (i.get("action") or ("",))[0] == "download"]
        if len(out) > 1:
            many = TodayMany(items, self)
            day.shows.addWidget(many)
        elif items:
            first, *rest = items
            day.shows.addWidget(self._spot(first))
            for item in rest:
                day.shows.addWidget(self._button(item))
        day.empty.setText("Nothing new today" if missed else "Nothing airs today")
        day.empty.setVisible(not items)
        if missed:
            day.below.addSpacing(6)
            head = t.label("Missed earlier", 13, 650, t.MUTED)
            head.setContentsMargins(6, 2, 6, 2)
            day.below.addWidget(head)
            for item in missed:
                row = MissedRow(item)
                row.clicked.connect(lambda it=item: self._open(it))
                row.action.connect(self._act)
                self.spots.append(row)
                day.below.addWidget(row)

    def _spot(self, item):
        s = Spotlight(item)
        s.clicked.connect(lambda it=item: self._open(it))
        s.action.connect(self._act)
        self.spots.append(s)
        return s

    def _open(self, item):
        if item.get("profile"):
            self.set_selected(item["profile"])
            self.show_chosen.emit(item["profile"])
        else:
            self.needs_profile.emit(item["title"])

    def _act(self, item, act):
        kind, arg = act
        if kind in ("download", "retry"):
            self.download_requested.emit(item["profile"], list(arg))
        elif kind == "watch":
            self.watch_requested.emit(item["profile"], int(arg))
        else:
            self.needs_profile.emit(item["title"])

    def set_live(self, profile, live):
        """The download running now, {episode: percent} for `profile`: today's
        spotlight and missed rows show its progress in place of their button."""
        self._live = (profile or "", dict(live or {}))
        for s in self.spots:
            s.set_live(self._live[1] if profile and s.item.get("profile") == profile else {})

    def _button(self, item):
        b = ShowButton(item)
        b.clicked.connect(lambda _c=False, btn=b: self._clicked(btn))
        self.buttons.append(b)
        return b

    def _clicked(self, btn):
        profile = btn.item.get("profile")
        if profile:
            self.set_selected(profile)
            self.show_chosen.emit(profile)
        else:
            btn.setChecked(False)
            self.needs_profile.emit(btn.item["title"])

    def set_selected(self, profile):
        """Outline the anime whose profile is open in the Downloader."""
        self._selected = profile or ""
        for b in self.buttons:
            b.setChecked(bool(self._selected) and b.item.get("profile") == self._selected)
