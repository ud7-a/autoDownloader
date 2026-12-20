"""The Downloader's season bar (design A's signature): every episode of the season
as one segment, coloured by what has happened to it, with the episodes to
download outlined and bracketed underneath.

Clicking works like the preview: an episode before the chosen range moves its
start, one after it moves its end, one inside it chooses just that episode.

The segments are painted by one widget, like the paused screen's episode grid
(ui/episode_grid.py): a child widget per episode froze the UI on long seasons. A
season longer than fits is shown a page at a time.
"""

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ui import theme as t
from ui import tooltips

# What happened to an episode, in the order the bar's legend reads.
WATCHED, READY, DOWNLOADING, FAILED, MISSING = "w", "r", "d", "x", "m"
CAPTIONS = {WATCHED: "Watched", READY: "Ready", FAILED: "Failed", MISSING: "Not yet"}
DESCRIBE = {WATCHED: "watched", READY: "downloaded", DOWNLOADING: "downloading",
            FAILED: "failed last time", MISSING: "not downloaded"}

SEG_H = 60
GAP = 5
MIN_SEG_W = 58                   # "Not yet" and "Watched" still fit under the number
MAX_PAGE = 24
BRACKET_TOP = 8
BRACKET_H = 12


def mix(color, base, amount):
    """`amount` of `color` over `base` (the preview's color-mix)."""
    a, b = QColor(color), QColor(base)
    return QColor(round(a.red() * amount + b.red() * (1 - amount)),
                  round(a.green() * amount + b.green() * (1 - amount)),
                  round(a.blue() * amount + b.blue() * (1 - amount)))


def corner_path(rect, left, right):
    """A rectangle with `left` radius on its left corners and `right` on its right."""
    r = QRectF(rect)
    path = QPainterPath()
    path.moveTo(r.left() + left, r.top())
    path.lineTo(r.right() - right, r.top())
    path.quadTo(r.right(), r.top(), r.right(), r.top() + right)
    path.lineTo(r.right(), r.bottom() - right)
    path.quadTo(r.right(), r.bottom(), r.right() - right, r.bottom())
    path.lineTo(r.left() + left, r.bottom())
    path.quadTo(r.left(), r.bottom(), r.left(), r.bottom() - left)
    path.lineTo(r.left(), r.top() + left)
    path.quadTo(r.left(), r.top(), r.left() + left, r.top())
    path.closeSubpath()
    return path


class _Segments(QWidget):
    """The painted row of one page of episodes."""

    clicked = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.episodes = []           # [(episode, kind, percent)] on this page
        self.chosen = set()          # the episodes to download
        self._hover = None
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(SEG_H + BRACKET_TOP + BRACKET_H + 2)

    def _rects(self):
        n = len(self.episodes)
        if not n:
            return []
        w = (self.width() - GAP * (n - 1)) / n
        return [QRectF(i * (w + GAP), 0, w, SEG_H) for i in range(n)]

    def _at(self, pos):
        for i, r in enumerate(self._rects()):
            if r.adjusted(-GAP / 2, 0, GAP / 2, 0).contains(QPointF(pos)):
                return i
        return None

    def mouseMoveEvent(self, e):
        i = self._at(e.position())
        if i != self._hover:
            self._hover = i
            tooltips.hide_tip()          # another episode: its hint comes when the mouse rests
            self.update()

    def leaveEvent(self, _e):
        self._hover = None
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            i = self._at(e.position())
            if i is not None:
                self.clicked.emit(self.episodes[i][0])

    def event(self, e):
        if e.type() == e.Type.ToolTip:
            i = self._at(e.position() if hasattr(e, "position") else e.pos())
            if i is not None:
                ep, kind, pct = self.episodes[i]
                extra = f", {pct}%" if kind == DOWNLOADING else ""
                # The app's Fluent tooltip, above the episode (not Qt's white box).
                tooltips.show_tip(self, f"Episode {ep}, {DESCRIBE[kind]}{extra}", self._rects()[i])
            else:
                tooltips.hide_tip()
            return True
        return super().event(e)

    def paintEvent(self, _e):
        rects = self._rects()
        if not rects:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        num_font, cap_font = t.font(17, 600), t.font(11, 400)
        last = len(rects) - 1
        runs, run = [], []           # chosen segments, in unbroken runs
        for i, (rect, (ep, kind, pct)) in enumerate(zip(rects, self.episodes)):
            left = 16 if i == 0 else 8
            right = 16 if i == last else 8
            path = corner_path(rect, left, right)
            hover = i == self._hover
            fill, cap = QColor(t.RAISED2 if hover else t.RAISED), QColor(t.MUTED)
            num = QColor(t.TEXT)
            if kind == WATCHED:
                num = cap = QColor(t.MUTED)
            elif kind == READY:
                fill, cap = mix(t.MINT, t.SHEET, .24 if hover else .17), QColor(t.MINT)
            elif kind == FAILED:
                fill, cap = mix(t.CORAL, t.SHEET, .24 if hover else .17), QColor(t.CORAL)
            elif kind == MISSING:
                fill = QColor(t.RAISED if hover else t.SHEET)
            elif kind == DOWNLOADING:
                cap = QColor(t.ACCENT)
            p.fillPath(path, fill)
            if kind == DOWNLOADING and pct:
                p.save()
                p.setClipPath(path)
                p.fillRect(QRectF(rect.left(), rect.top(), rect.width() * min(pct, 100) / 100,
                                  rect.height()), mix(t.ACCENT, t.RAISED, .22))
                p.restore()
            chosen = ep in self.chosen
            if chosen or kind == MISSING:
                pen = QPen(QColor(t.ACCENT if chosen else t.RAISED2), 2)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(corner_path(rect.adjusted(1, 1, -1, -1), max(left - 1, 1), max(right - 1, 1)))
            if chosen:
                run.append(rect)
            elif run:
                runs.append(run)
                run = []
            p.setPen(num)
            p.setFont(num_font)
            p.drawText(QRectF(rect.left(), rect.top() + 9, rect.width(), 24),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, str(ep))
            p.setPen(cap)
            p.setFont(cap_font)
            caption = f"{pct}%" if kind == DOWNLOADING else CAPTIONS[kind]
            caption = p.fontMetrics().elidedText(caption, Qt.TextElideMode.ElideRight, int(rect.width()) - 4)
            p.drawText(QRectF(rect.left(), rect.top() + 34, rect.width(), 16),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, caption)
        if run:
            runs.append(run)
        p.setPen(QPen(QColor(t.ACCENT), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for run in runs:
            # A bracket under each run of chosen episodes: open at the top, round
            # below. One episode alone has its outline already: no second mark.
            if len(run) < 2:
                continue
            x0, x1 = run[0].left() + 4, run[-1].right() - 4
            y0 = SEG_H + BRACKET_TOP
            y1 = y0 + BRACKET_H
            r = min(10, (x1 - x0) / 2)
            bracket = QPainterPath(QPointF(x0, y0))
            bracket.lineTo(x0, y1 - r)
            bracket.quadTo(x0, y1, x0 + r, y1)
            bracket.lineTo(x1 - r, y1)
            bracket.quadTo(x1, y1, x1, y1 - r)
            bracket.lineTo(x1, y0)
            p.drawPath(bracket)
        p.end()


class EpisodeBar(QWidget):
    """The whole season bar: the painted segments, and page arrows when the
    season doesn't fit. range_picked(first, last) when an episode is clicked."""

    range_picked = pyqtSignal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self._all = []               # [(episode, kind, percent)], the whole season
        self._chosen = set()         # the episodes to download
        self._page = 0
        self._follow = True          # keep the page on the chosen range
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        self.pager = QWidget()
        nav = QHBoxLayout(self.pager)
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(4)
        self.lbl_page = t.label("", 16, 600)          # a subsection label, not a caption
        nav.addWidget(self.lbl_page)
        nav.addStretch(1)
        self.btn_prev = self._nav_button("‹", -1, "Earlier episodes")
        self.btn_next = self._nav_button("›", 1, "Later episodes")
        nav.addWidget(self.btn_prev)
        nav.addWidget(self.btn_next)
        col.addWidget(self.pager)
        self.segments = _Segments()
        self.segments.clicked.connect(self._on_click)
        col.addWidget(self.segments)
        # The line above the boxes is always there, so the sheet keeps its height
        # from one anime to the next: a season that fits on one page just has no
        # arrows (they keep their room).
        self.pager.setFixedHeight(32)
        for btn in (self.btn_prev, self.btn_next):
            keep = btn.sizePolicy()
            keep.setRetainSizeWhenHidden(True)
            btn.setSizePolicy(keep)
            btn.hide()

    def _nav_button(self, glyph, step, tip):
        btn = QPushButton(glyph)
        btn.setFixedSize(32, 32)
        btn.setToolTip(tip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        t.styled(btn, lambda: (
            f"QPushButton {{ background: {t.RAISED}; border: none; border-radius: 10px; color: {t.TEXT};"
            f" font-family: {t.css_family()}; font-size: 18px; font-weight: 700; padding-bottom: 2px; }}"
            f"QPushButton:hover {{ background: {t.RAISED2}; }}"
            f"QPushButton:disabled {{ color: {t.FAINT}; background: {t.SHEET}; }}"))
        btn.clicked.connect(lambda: self._turn(step))
        return btn

    # ----------------------------------------------------------------- data
    def set_episodes(self, episodes):
        """[(episode, kind, percent)] for the whole season, in order."""
        self._all = sorted(episodes)
        self._follow = True
        self._layout_pages()

    def set_selection(self, episodes):
        """Outline `episodes` (the episode boxes changed). Doesn't emit."""
        self._chosen = set(episodes or [])
        self._follow = True
        self._layout_pages()

    def selection(self):
        return sorted(self._chosen)

    def episodes(self):
        return [ep for ep, _k, _p in self._all]

    def page_episodes(self):
        return [ep for ep, _k, _p in self.segments.episodes]

    # ---------------------------------------------------------------- pages
    def page_size(self):
        width = max(self.width(), 300)
        return max(6, min(MAX_PAGE, int((width + GAP) // (MIN_SEG_W + GAP))))

    def _layout_pages(self):
        size = self.page_size()
        pages = max(1, -(-len(self._all) // size))
        if self._follow and self._all:
            eps = self.episodes()
            target = max(self._chosen) if self._chosen else eps[-1]
            idx = next((i for i, ep in enumerate(eps) if ep >= target), len(eps) - 1)
            self._page = idx // size
        self._page = min(max(self._page, 0), pages - 1)
        start = self._page * size
        shown = self._all[start:start + size]
        self.segments.episodes = shown
        self.segments.chosen = self._chosen
        self.btn_prev.setVisible(pages > 1)
        self.btn_next.setVisible(pages > 1)
        if not shown:
            self.lbl_page.setText("")
        elif pages > 1:
            self.lbl_page.setText(f"Episodes {shown[0][0]} to {shown[-1][0]} of {len(self._all)}")
            self.btn_prev.setEnabled(self._page > 0)
            self.btn_next.setEnabled(self._page < pages - 1)
        elif len(shown) == 1:
            self.lbl_page.setText(f"Episode {shown[0][0]}")
        else:
            self.lbl_page.setText(f"Episodes {shown[0][0]} to {shown[-1][0]}")
        self.segments.update()

    def _turn(self, step):
        self._follow = False
        self._page += step
        self._layout_pages()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.oldSize().width() != e.size().width():
            self._layout_pages()

    # ---------------------------------------------------------------- click
    def _on_click(self, ep):
        if self._chosen:
            lo, hi = min(self._chosen), max(self._chosen)
            if ep < lo:
                lo = ep
            elif ep > hi:
                hi = ep
            else:
                lo = hi = ep
        else:
            lo = hi = ep
        self._chosen = set(range(lo, hi + 1))
        self._follow = False         # the page under the mouse stays put
        self._layout_pages()
        self.range_picked.emit(lo, hi)
