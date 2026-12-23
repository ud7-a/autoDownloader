"""Anime names can be selected with the mouse and copied, wherever the app shows one.
Only the names: a label is selectable once it went through selectable().

Drag over a name to select part of it, double-click for a word, triple-click for all
of it; Ctrl+C or a right-click copies. A name cut off with "…" is shown whole, over
what is around it, from the start of a selection until it is copied or ended.

Many names sit on something that is clicked itself (a poster, a Library row). There a
press on the name is held back: without a drag it is passed on as the click it was, with
one the card never hears of it. A finger still scrolls and taps as before.

Not Qt's own TextSelectableByMouse: it takes every click from the card below, draws the
text again a fraction of a pixel off, and doesn't know names a widget paints itself.
"""
from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (QColor, QFontMetricsF, QKeySequence, QMouseEvent, QPainter, QTextLayout,
                         QTextOption)
from PyQt6.QtWidgets import QAbstractScrollArea, QApplication, QWidget

from ui import theme as t
from ui.touch import is_touch

LEFT = Qt.MouseButton.LeftButton
REACH = 4                    # px beside a name that still count as on it
_current = None              # the NameSelect with something selected: one at a time
_watch = None


def selectable(widget, name=None):
    """Make the anime name `widget` shows selectable; returns `widget`.

    `name`: the name when the text says more than that ("Select episodes — Naruto"), or a
    list of them, or a function that returns either, "" for none right now. Left out, the
    whole text is one. A QLabel, or a widget that paints its text and has name_lines()."""
    widget._name_select = NameSelect(widget, name)
    return widget


def selectable_in(box, names):
    """The same for the anime a question (qfluentwidgets' MessageBox) is about."""
    for label in (getattr(box, "titleLabel", None), getattr(box, "contentLabel", None)):
        if isinstance(label, QWidget):
            selectable(label, names)


class Line:
    """One line of text as it is on screen. `start`: where it starts in the whole text."""

    def __init__(self, text, font, rect, start=0):
        layout = QTextLayout(text, font)
        layout.beginLayout()
        line = layout.createLine()
        layout.endLayout()
        self._keep, self.line, self.offset, self.text = layout, line, start, text
        self.rect = QRectF(rect.x(), rect.y(), line.naturalTextWidth(), rect.height())
        self.start, self.end = start, start + len(text)

    def index(self, x):
        return self.offset + self.line.xToCursor(x - self.rect.x())

    def x(self, index):
        return self.rect.x() + self.line.cursorToX(index - self.offset)[0]


def lines_of(texts, font, x, y, width, height):
    """name_lines() for a widget that paints `texts` below each other, `height` each."""
    out, start = [], 0
    for i, text in enumerate(texts):
        out.append(Line(text, font, QRectF(x, y + i * height, width, height), start))
        start += len(text) + 1
    return out


def _label_lines(label):
    """The lines of a QLabel, broken where QLabel breaks them."""
    text, box = label.text(), QRectF(label.contentsRect())
    option = QTextOption(Qt.AlignmentFlag.AlignLeft)
    option.setWrapMode(QTextOption.WrapMode.WordWrap if label.wordWrap() else QTextOption.WrapMode.ManualWrap)
    layout = QTextLayout(text.replace("\n", "\u2028"), label.font(), label)
    layout.setTextOption(option)
    found, y, leading = [], 0.0, label.fontMetrics().leading()
    layout.beginLayout()
    while (line := layout.createLine()).isValid():
        line.setLineWidth(box.width() if label.wordWrap() else 1e6)
        y += leading if found else 0
        found.append((line, y))
        y += line.height()
    layout.endLayout()
    align = label.alignment()
    top = box.y() + (0 if align & Qt.AlignmentFlag.AlignTop else
                     box.height() - y if align & Qt.AlignmentFlag.AlignBottom else (box.height() - y) / 2)
    out = []
    for line, at in found:
        wide = line.naturalTextWidth()
        x = box.x() + (box.width() - wide if align & Qt.AlignmentFlag.AlignRight else
                       (box.width() - wide) / 2 if align & Qt.AlignmentFlag.AlignHCenter else 0)
        item = Line.__new__(Line)
        item._keep, item.line, item.offset = layout, line, 0
        item.rect = QRectF(x, top + at, wide, line.height())
        item.start, item.end = line.textStart(), line.textStart() + line.textLength()
        item.text = text[item.start:item.end]
        out.append(item)
    return out


def _flat(text):
    return text.replace("\n", " ").replace("\u2028", " ")


def _place(full, shown, index):
    """Where `index` of `shown` is in `full`: they differ in their spaces and line ends,
    and in where `shown` stops."""
    letters = len("".join(shown[:index].split()))
    for i, c in enumerate(full):
        if not letters and not c.isspace():
            return i
        letters -= not c.isspace()
    return len(full)


def _holder(widget):
    """(what a whole name is shown on, the part of it on screen): the page `widget`
    scrolls with, or its window."""
    w = widget
    while not w.isWindow() and w.parentWidget() is not None:
        view = w.parentWidget()
        if isinstance(view.parentWidget(), QAbstractScrollArea) and view.parentWidget().viewport() is view:
            return w, QRect(w.mapFromParent(QPoint(0, 0)), view.size()) & w.rect()
        w = view
    return w, w.rect()


class _Whole(QWidget):
    """A name that is cut off, whole, over what is around it: nothing on the page moves,
    and neither do the letters that were on screen already (the pointer is on them)."""
    PAD_X, PAD_Y, RADIUS, MIN_W = 8, 6, 8, 240

    def __init__(self, owner, full, lines, at, cut):
        widget = owner.widget
        holder, room = _holder(widget)
        super().__init__(holder)
        self.owner, self.full, self.under = owner, full, owner.shown_text()
        self.chain = []                       # when one of these moves, the name under it did
        w = widget
        while w is not holder and w is not None:
            self.chain.append(w)
            w = w.parentWidget()
        offset = widget.mapTo(holder, QPoint(0, 0))
        room = room.translated(-offset)
        font, last, start = lines[-1]._keep.font(), lines[-1].rect, at(lines[-1].start)
        self._font = font
        metrics = QFontMetricsF(font)
        # The last line goes on to the end of the word it was cut in, the rest below it.
        end = full.find(" ", cut)
        need = metrics.horizontalAdvance(full[start:end if end >= 0 else len(full)]) + 2
        wide = min(max(need, self.MIN_W, *(li.rect.width() for li in lines)),
                   room.right() - self.PAD_X - last.x())
        step = lines[1].rect.y() - lines[0].rect.y() if len(lines) > 1 else max(last.height(), metrics.lineSpacing())
        self.lines = [Line(li.text.rstrip(), font, li.rect, at(li.start)) for li in lines[:-1]]
        option = QTextOption(Qt.AlignmentFlag.AlignLeft)
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout = QTextLayout(full[start:], font)
        layout.setTextOption(option)
        layout.beginLayout()
        y = last.y()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(max(20.0, wide))
            a = start + line.textStart()
            self.lines.append(Line(full[a:a + line.textLength()].rstrip(), font,
                                   QRectF(last.x(), y, 0, last.height()), a))
            y += step
        layout.endLayout()
        box = self.lines[0].rect
        for li in self.lines[1:]:
            box = box.united(li.rect)
        box = box.adjusted(-self.PAD_X, -self.PAD_Y, self.PAD_X, self.PAD_Y).toAlignedRect()
        up = max(0, min(box.bottom() - room.bottom(), box.top() - room.top()))    # at the window's bottom
        for li in self.lines:
            li.rect.translate(0, -up)
        box.translate(0, -up)
        self.at = box.topLeft()               # its corner, seen from the name's widget
        self.setGeometry(box.translated(offset))
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.installEventFilter(owner)
        widget.destroyed.connect(self.deleteLater)
        self.show()
        self.raise_()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(t.RAISED2))
        p.drawRoundedRect(QRectF(self.rect()), self.RADIUS, self.RADIUS)
        p.translate(-QPointF(self.at))
        self.owner.mark(p)
        p.setFont(self._font)
        p.setPen(QColor(t.TEXT))
        for li in self.lines:
            p.drawText(li.rect.adjusted(0, 0, 4, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                       | Qt.TextFlag.TextSingleLine | Qt.TextFlag.TextDontClip, li.text)
        p.end()

    # A press on it is never one on the card below.
    def mousePressEvent(self, event):
        event.accept()

    mouseMoveEvent = mouseReleaseEvent = mouseDoubleClickEvent = mousePressEvent


class NameSelect(QObject):
    def __init__(self, widget, name=None):
        super().__init__(widget)
        self.widget, self.name = widget, name
        self.anchor = self.head = 0           # the selection, in the text on screen
        self.shown = None                     # that text, when it was selected
        self.range = (0, 0)                   # the name it is in
        self._press = None                    # (position, index) of a press held back
        self._drag = self._passing = False
        self._swallow = False                 # the release that ends a double or triple click
        self._after_double = False            # a third click selects the whole name
        self._over = False
        self._whole = None                    # the name shown whole meanwhile (_Whole)
        self._cursor = widget.cursor() if widget.testAttribute(Qt.WidgetAttribute.WA_SetCursor) else None
        widget.setMouseTracking(True)
        widget.installEventFilter(self)

    # ---- the text
    def lines(self):
        if self._whole is not None:
            return self._whole.lines
        own = getattr(self.widget, "name_lines", None)
        return own() if own else _label_lines(self.widget)

    def text(self):
        return self._whole.full if self._whole is not None else self.shown_text()

    def shown_text(self):
        """What the widget itself shows, cut off or not."""
        own = getattr(self.widget, "name_lines", None)
        return "\n".join(line.text for line in own()) if own else self.widget.text()

    def ranges(self):
        """[(start, end)] of the names in the text on screen."""
        shown = _flat(self.text())
        names = self.name() if callable(self.name) else self.name
        if names is None:
            return [(0, len(shown))]
        names = [_flat(n) for n in ([names] if isinstance(names, str) else names) if n]
        if _flat(getattr(self.widget, "full_text", "")) in names:
            return [(0, len(shown))]          # nothing but the name, maybe cut off
        found = []
        for name in sorted(names, key=len, reverse=True):       # "Naruto Shippuden" before "Naruto"
            at = shown.find(name)
            while at >= 0:
                if all(at >= b or at + len(name) <= a for a, b in found):
                    found.append((at, at + len(name)))
                at = shown.find(name, at + len(name))
        return found

    def selected(self):
        """What a copy gives, "" for nothing."""
        if self._whole is not None and self.shown_text() != self._whole.under:
            self.clear()                      # another name there now
        shown = self.text()
        if self.shown is None or shown != self.shown or self.anchor == self.head:
            return ""
        a, b = sorted((self.anchor, self.head))
        full = getattr(self.widget, "full_text", None)
        if full and self.range == (0, len(shown)):
            whole = b == len(shown) and shown.endswith("…") and not full.endswith("…")
            start = _place(full, shown, a)
            end = len(full) if whole or b == len(shown) else _place(full, shown, b)
            return " ".join(full[start:end].split())
        return " ".join(_flat(shown[a:b]).split())

    # ---- a name that is cut off
    def _unfold(self):
        """A selection starts: show all of a name that ends in "…"."""
        shown = self.shown_text()
        full = " ".join((getattr(self.widget, "full_text", None) or "").split())
        if self._whole is not None or self.range != (0, len(shown)) or not shown.endswith("…"):
            return
        letters, there = "".join(full.split()), "".join(shown.split())
        if letters == there or not letters.startswith(there[:-1]):
            return
        flat = _flat(shown)

        def at(i):
            return i if full[:i] == flat[:i] else _place(full, shown, i)
        cut = at(len(shown) - 1)
        self._whole = _Whole(self, full, self.lines(), at, cut)
        self.range = (0, len(full))
        if self._press is not None:
            pos, index, modifiers = self._press
            self._press = (pos, min(cut, at(min(index, len(shown) - 1))), modifiers)

    def _fold(self):
        whole, self._whole = self._whole, None
        if whole is None:
            return
        self.range = (0, len(self.shown_text()))
        if not sip.isdeleted(whole):
            whole.hide()
            whole.deleteLater()

    # ---- the mouse
    def _index(self, pos):
        """The place in the name nearest to `pos`."""
        lines = self.lines()
        line = min(lines, key=lambda li: max(li.rect.top() - pos.y(), pos.y() - li.rect.bottom(), 0))
        low, high = self.range
        return max(low, min(high, max(line.start, min(line.end, line.index(pos.x())))))

    def _name_at(self, pos):
        """The (start, end) of the name under `pos`, or None."""
        ranges = self.ranges()
        for line in self.lines():
            if not line.rect.top() <= pos.y() <= line.rect.bottom():
                continue
            for low, high in ranges:
                a, b = max(low, line.start), min(high, line.end)
                if a < b:
                    x = sorted((line.x(a), line.x(b)))
                    if x[0] - REACH <= pos.x() <= x[1] + REACH:
                        return low, high
        return None

    def _point(self, over):
        if over != self._over:
            self._over = over
            if over:
                self.widget.setCursor(Qt.CursorShape.IBeamCursor)
            elif self._cursor is not None:
                self.widget.setCursor(self._cursor)
            else:
                self.widget.unsetCursor()

    def _clickable(self):
        """It sits on something that a click does something to."""
        if self._cursor is not None:
            return self._cursor.shape() == Qt.CursorShape.PointingHandCursor
        w = self.widget.parentWidget()
        while w is not None:
            if w.testAttribute(Qt.WidgetAttribute.WA_SetCursor):
                return w.cursor().shape() == Qt.CursorShape.PointingHandCursor
            if w.isWindow():
                break
            w = w.parentWidget()
        return False

    def eventFilter(self, widget, event):
        kind = event.type()
        whole = self._whole
        over = whole is not None and widget is whole
        if over and kind in (QEvent.Type.Paint, QEvent.Type.Hide, QEvent.Type.Leave):
            return False
        if kind == QEvent.Type.Paint:
            if whole is not None:
                if self.shown_text() != whole.under:
                    QTimer.singleShot(0, self.clear)      # another name there now
            elif _current is self and not hasattr(widget, "name_lines"):
                p = QPainter(widget)
                self.paint(p)                 # under the text, which is painted next
                p.end()
            return False
        if kind in (QEvent.Type.Hide, QEvent.Type.Leave):
            if kind == QEvent.Type.Hide:
                self._press, self._drag = None, False
                self.clear()
            elif not self._drag:
                self._point(False)
            return False
        if kind == QEvent.Type.ContextMenu:
            if _current is self and self.selected():
                self._menu(event.globalPos())
                event.accept()
                return True
            return False
        if self._passing or kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove,
                                         QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
            return False
        if is_touch(event) and not over:
            return False
        pos = event.position() + QPointF(whole.at) if over else event.position()
        if kind == QEvent.Type.MouseMove:
            return self._moved(event, pos, over)
        if event.button() != LEFT:
            return False
        if kind == QEvent.Type.MouseButtonRelease:
            return self._released(event)
        name = self.range if over else self._name_at(pos)
        if name is None:
            self.clear()
            return False
        if kind == QEvent.Type.MouseButtonDblClick:
            if self._clickable() and not over:
                return False                  # the card's own double-click
            self.range = name
            self._unfold()
            self._word(self._index(pos))
            self._after_double = self._swallow = True
            QTimer.singleShot(QApplication.doubleClickInterval(), self._forget_double)
        elif self._after_double:
            self.select(*self.range)
            self._swallow = True
        else:
            self._swallow = False
            if not over:
                self.clear()
            self.range = name
            self._press = (QPointF(pos), self._index(pos), event.modifiers())
            if over:                          # another part of it, or a click that ends it
                self.select(self._press[1], self._press[1])
        event.accept()
        return True

    def _forget_double(self):
        self._after_double = False

    def _moved(self, event, pos, over=False):
        if self._press is None:
            if not event.buttons() and not over:
                self._point(self._name_at(pos) is not None)
            return False
        if not self._drag and (pos - self._press[0]).manhattanLength() >= QApplication.startDragDistance():
            self._drag = True
            self._unfold()
        if self._drag:
            self.select(self._press[1], self._index(pos))
        event.accept()
        return True

    def _released(self, event):
        if self._swallow:
            self._swallow = False
            event.accept()
            return True
        if self._press is None:
            return False
        pos, modifiers = self._press[0], self._press[2]
        dragged = self._drag and self.anchor != self.head
        self._press, self._drag = None, False
        event.accept()
        if not dragged:
            whole = self._whole is not None
            self.clear()
            if not whole:                     # a click, for whatever the name is on
                self._pass_on(pos, modifiers)
        return True

    def _pass_on(self, pos, modifiers):
        widget = self.widget
        self._passing = True
        for kind, buttons in ((QEvent.Type.MouseButtonPress, LEFT),
                              (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
            QApplication.sendEvent(widget, QMouseEvent(kind, pos, widget.mapToGlobal(pos), LEFT, buttons, modifiers))
            if sip.isdeleted(widget):         # the click rebuilt the page
                return
        self._passing = False

    # ---- the selection
    def _word(self, index):
        shown, (low, high) = _flat(self.text()), self.range
        a = b = index
        while a > low and not shown[a - 1].isspace():
            a -= 1
        while b < high and not shown[b].isspace():
            b += 1
        self.select(a, b)

    def select(self, anchor, head):
        global _current, _watch
        if _current is not self:
            clear()
            _current = self
            if _watch is None or sip.isdeleted(_watch):
                _watch = _Watch()
            QApplication.instance().installEventFilter(_watch)
        self.anchor, self.head, self.shown = anchor, head, self.text()
        (self._whole or self.widget).update()

    def clear(self):
        global _current
        if self._press is not None:           # in the middle of a drag: it ends here
            self._press, self._drag, self._swallow = None, False, True
        self._fold()
        if _current is self:
            _current = None
            QApplication.instance().removeEventFilter(_watch)
            self.anchor = self.head = 0
            self.widget.update()

    def copy(self):
        text = self.selected()
        if text:
            QApplication.clipboard().setText(text)
            if self._whole is not None:
                self.clear()                  # back to its short form
        return bool(text)

    def _menu(self, pos):
        from ui import icons
        from ui.menus import QuietMenu
        menu = QuietMenu(parent=self.widget)
        menu.add(icons.Regular.COPY, "Copy", self.copy)
        menu.exec(pos)

    def paint(self, p):
        """The selection's colour, for a widget that paints its name: before the text."""
        if self._whole is None:
            self.mark(p)

    def mark(self, p):
        if _current is not self or self.text() != self.shown:
            return
        a, b = sorted((self.anchor, self.head))
        color = QColor(t.ACCENT)
        color.setAlpha(110)                   # the text keeps its own colour on it
        for line in self.lines():
            x = sorted((line.x(max(a, line.start)), line.x(min(b, line.end)))) if (
                max(a, line.start) < min(b, line.end)) else None
            if x:
                p.fillRect(QRectF(x[0], line.rect.y(), x[1] - x[0], line.rect.height()), color)


def clear():
    if _current is not None:
        if sip.isdeleted(_current):
            _drop()
        else:
            _current.clear()


def _drop():
    global _current
    _current = None
    QApplication.instance().removeEventFilter(_watch)


class _Watch(QObject):
    """While a name is selected: Ctrl+C copies it, a press elsewhere or typing ends it,
    and so does the page moving under a name shown whole."""
    MODIFIERS = (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride,
                        QEvent.Type.Move, QEvent.Type.Resize):
            return False
        if _current is None or sip.isdeleted(_current):
            _drop()
            return False
        widget, whole = _current.widget, _current._whole
        if kind in (QEvent.Type.Move, QEvent.Type.Resize):
            if whole is not None and any(obj is w for w in whole.chain):
                _current.clear()
            return False
        if not isinstance(obj, QWidget) or obj.window() is not widget.window():
            return False                      # a menu, another window
        if kind == QEvent.Type.MouseButtonPress:
            at = event.globalPosition().toPoint()
            if not any(w.rect().contains(w.mapFromGlobal(at)) for w in (widget, whole) if w is not None):
                _current.clear()
        elif event.matches(QKeySequence.StandardKey.Copy):
            if not _current.selected():
                return False
            if kind == QEvent.Type.KeyPress:
                _current.copy()
            event.accept()
            return True
        elif kind == QEvent.Type.KeyPress and event.key() not in self.MODIFIERS:
            _current.clear()
        return False
