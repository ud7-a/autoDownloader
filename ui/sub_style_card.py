"""Video Player tab: the "Subtitle style" card's contents -- a font list drawn in
each font, a preview of the subtitles, and Harbor-like look controls (size,
bold, colour, outline / shadow / box). utils/sub_style.py saves the choice and
the player's aed-subs.lua applies it to English and Arabic subtitles alike."""

import os

from PyQt6.QtCore import Qt, QTimer, QRectF, QSize, pyqtSignal
from PyQt6.QtGui import (QColor, QFont, QFontDatabase, QFontMetrics, QFontMetricsF, QPainter, QPainterPath,
                         QPen, QTextLayout, QTextOption)
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QBoxLayout, QListWidgetItem
from qfluentwidgets import (BodyLabel, CaptionLabel, SwitchButton, Slider, SearchLineEdit, ListWidget,
                            SegmentedWidget, ColorPickerButton, PushButton, PrimaryPushButton,
                            isDarkTheme)
from qfluentwidgets.components.widgets.list_view import ListItemDelegate

from utils import mpvnet, sub_style
from utils.config import app_settings
from ui import icons

MUTED = (QColor(96, 96, 96), QColor(160, 160, 160))   # (light, dark) theme text
# The font Crunchyroll's subtitles and the app's Arabic files use: what "each
# subtitle's own font" looks like in most episodes.
OWN_FONT = "Roboto Medium"
DIALOGUE_SIZE = 26               # the dialogue style's font size (BottomCenter, 360-line scripts)
SAMPLE_EN = "Glad to be here, Senpai."
SAMPLE_AR = "سعيدة لوجودي هنا يا سينباي."
LIST_SAMPLE_AR = "ترجمة عربية"
SCENE = QColor(47, 56, 68)       # the preview's picture: a mid-dark scene, so outline and box both show
FONT_ROLE = Qt.ItemDataRole.UserRole
ARABIC_ROLE = Qt.ItemDataRole.UserRole + 1
NAME_ROLE = Qt.ItemDataRole.UserRole + 2     # the font can write its own name
STACK_BELOW = 980                # px of card width: under this the font list goes above the preview
SAVE_DELAY = 300                 # ms after the last change (a dragged slider saves once)


def muted(label):
    label.setTextColor(*MUTED)
    label.setWordWrap(True)
    return label


def _has_letters(metrics, text):
    return all(metrics.inFontUcs4(ord(c)) for c in text if not c.isspace())


def usable_fonts():
    """[(family, has Arabic letters, can write its own name)] of the fonts
    installed on this PC that can show subtitles. Checked against the font's
    actual letters, not what it claims to support: some list Arabic or Latin
    and draw empty boxes. Vertical "@" fonts, private ones, fonts with neither
    Latin nor Arabic letters (symbols, icons) and Windows' old bitmap fonts
    (.fon: Fixedsys, Terminal, MS Sans Serif...) are left out -- DirectWrite,
    which mpv.net's subtitles use too, can't open those, and measuring them
    printed a warning for each."""
    out = []
    for family in QFontDatabase.families():
        if (family.startswith("@") or QFontDatabase.isPrivateFamily(family)
                or not QFontDatabase.isSmoothlyScalable(family)):
            continue
        systems = QFontDatabase.writingSystems(family)
        font = QFont(family)
        font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)
        metrics = QFontMetrics(font)
        # Symbol fonts (Wingdings, Webdings, AGA Arabesque) draw pictures where
        # the Latin letters go, so having those glyphs isn't enough.
        symbol = (QFontDatabase.WritingSystem.Symbol in systems
                  and QFontDatabase.WritingSystem.Latin not in systems)
        latin = not symbol and _has_letters(metrics, "AaBbEeSs")
        arabic = QFontDatabase.WritingSystem.Arabic in systems and _has_letters(metrics, LIST_SAMPLE_AR)
        if latin or arabic:
            out.append((family, arabic, _has_letters(metrics, family)))
    return out


def has_family(family):
    return family in QFontDatabase.families()


def text_lines(text, font, rtl=False, max_width=100000.0):
    """[(outline path, width, height)] of `text` in `font`, wrapped at
    `max_width` like the player wraps a long line -- shaped and in reading
    order, Arabic included (QTextLayout does both). Each path starts at x 0 and
    has the top of its line at y 0."""
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setTextDirection(Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight)
    option.setWrapMode(QTextOption.WrapMode.WordWrap)
    layout.setTextOption(option)
    layout.beginLayout()
    lines = []
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max_width)
        lines.append(line)
    layout.endLayout()
    out = []
    for line in lines:
        path = QPainterPath()
        for run in layout.glyphRuns(line.textStart(), line.textLength()):
            raw = run.rawFont()
            for glyph, pos in zip(run.glyphIndexes(), run.positions()):
                glyph_path = raw.pathForGlyph(glyph)
                glyph_path.translate(pos)
                path.addPath(glyph_path)
        # Joined Arabic letters overlap where they connect: as separate outlines
        # the overlaps filled as holes (odd-even rule) and the outline look drew
        # seams inside words. One merged outline, filled by winding, has neither.
        path.setFillRule(Qt.FillRule.WindingFill)
        path = path.simplified()
        left = path.boundingRect().left() if not path.isEmpty() else 0
        path.translate(-left, -line.y())
        out.append((path, path.boundingRect().width(), line.height()))
    return out


def box_pad(unit):
    """The box look's padding around the letters: aed-subs.lua's Outline 2 (720 units)."""
    return max(1.0, 2 * unit)


def own_font():
    """The font "each subtitle's own font" shows in: Roboto Medium, or what
    mpv's libass picks when it isn't installed -- Arial (seen in mpv 0.41)."""
    return OWN_FONT if has_family(OWN_FONT) else "Arial"


def arabic_family(family):
    """The font mpv.net shows Arabic in for `family`: itself when it has Arabic
    letters, else Arial -- libass's fallback (measured: a Roboto Medium Arabic
    line came out exactly as wide as an Arial one, in mpv 0.41)."""
    font = QFont(family)
    font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)
    return family if _has_letters(QFontMetrics(font), SAMPLE_AR) else "Arial"


def libass_font(family, size_px, bold=False):
    """`family` at an ASS font size of `size_px`. libass takes the size as the
    whole line's height (the font's ascent + descent), Qt as the em, which is
    smaller -- so the same number drew the text about 15% too big."""
    font = QFont(family)
    font.setBold(bool(bold))
    font.setPixelSize(100)
    metrics = QFontMetricsF(font)
    cell = metrics.ascent() + metrics.descent()
    font.setPixelSize(max(6, round(size_px * 100 / cell)) if cell > 0 else max(6, round(size_px)))
    return font


class SubtitlePreview(QWidget):
    """An English and an Arabic line drawn the way mpv.net shows them: the
    bottom of a 16:9 picture as wide as the preview, the episodes' dialogue
    style (26 units of a 360-line script, 23 from the bottom), sized the way
    libass sizes fonts, the two lines stacked like two subtitles at once.
    Measured against frames from mpv 0.41 (vo=image) at 1280x720."""

    MIN_H, MAX_H = 220, 340      # MAX_H: stacked under a narrow window's font list, full width

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(self.MIN_H)
        # The whole 16:9 picture, as wide as the preview: the section grows with
        # it (it was a 220 px strip, with half the window empty under the card).
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.settings = dict(sub_style.DEFAULTS)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return min(self.MAX_H, max(self.MIN_H, round(width * 9 / 16)))

    def sizeHint(self):
        return QSize(400, self.heightForWidth(400))

    def set_settings(self, settings):
        self.settings = dict(settings)
        self.update()

    def _look(self):
        s = self.settings
        if s["custom"]:
            return s
        own = dict(sub_style.DEFAULTS)       # each subtitle's own look: white, black outline
        own["custom"] = False
        return own

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(frame, 8, 8)
        p.setClipPath(clip)
        p.fillRect(frame, SCENE)
        s = self._look()
        h = frame.width() * 9 / 16                       # the whole picture's height
        family = s["font"] if s["custom"] and s["font"] else own_font()
        unit = h / 720                                   # mpv's sizes are px of a 720-line picture
        size = DIALOGUE_SIZE / 360 * h * s["scale"] / 100
        fonts = {False: libass_font(family, size, s["bold"]),
                 True: libass_font(arabic_family(family), size, s["bold"])}
        bottom = frame.bottom() - 23 / 360 * h           # the episodes' bottom margin
        max_width = frame.width() - 2 * 20 / 360 * h     # and side margins
        # libass stacks two subtitles by their boxes, which take in the outline
        # (or the box's padding) above and below the letters.
        border = {"outline": s["outline"] * unit, "box": box_pad(unit), "shadow": 0}[s["look"]]
        for text, rtl in ((SAMPLE_EN, False), (SAMPLE_AR, True)):   # bottom subtitle first
            lines = text_lines(text, fonts[rtl], rtl, max_width)
            top = bottom - sum(height for _path, _w, height in lines)
            y = top
            for path, width, height in lines:
                x = frame.center().x() - width / 2
                path.translate(x, y)
                self._draw_line(p, path, QRectF(x, y, width, height), s, unit)
                y += height
            bottom = top - 2 * border                    # the next one: right above, borders apart
        p.end()

    @staticmethod
    def _draw_line(p, path, box, s, unit):
        text = QColor(s["color"])
        text.setAlphaF(s["opacity"] / 100)
        edge = QColor(s["edge_color"])
        p.setPen(Qt.PenStyle.NoPen)
        if s["look"] == "box":
            back = QColor(s["box_color"])
            back.setAlphaF(s["box_opacity"] / 100)
            pad = box_pad(unit)
            p.fillRect(box.adjusted(-pad, -pad, pad, pad), back)
        elif s["look"] == "shadow":
            offset = s["shadow"] * unit
            p.fillPath(path.translated(offset, offset), edge)
        elif s["outline"] > 0:
            pen = QPen(edge, 2 * s["outline"] * unit)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.strokePath(path, pen)
        p.fillPath(path, text)


class FontDelegate(ListItemDelegate):
    """A font list row: the font's name written in that font, and an Arabic
    sample when it has Arabic letters (else says it doesn't)."""

    ROW = 46

    def sizeHint(self, option, index):
        return QSize(1, self.ROW)            # the list's width; a wide hint scrolled it sideways

    def paint(self, painter, option, index):
        super().paint(painter, option, index)            # hover, selection; the item has no text
        from ui import theme as t                        # its own words: the app's font
        family = index.data(FONT_ROLE)
        dark = isDarkTheme()
        fg = QColor(255, 255, 255) if dark else QColor(0, 0, 0)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(18, 0, -14, 0)
        if not family:
            title = "Each subtitle's own font"
            painter.setFont(t.font(14))
            painter.setPen(fg)
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
            title_w = painter.fontMetrics().horizontalAdvance(title)
            painter.setFont(t.font(12))
            painter.setPen(MUTED[dark])
            note = (f"{OWN_FONT} in most episodes" if has_family(OWN_FONT)
                    else f"{OWN_FONT} in most episodes, shown as Arial (not installed)")
            # In the room the title leaves: drawn over it, the two ran together.
            side = rect.adjusted(title_w + 16, 0, 0, 0)
            note = painter.fontMetrics().elidedText(note, Qt.TextElideMode.ElideRight, int(side.width()))
            painter.drawText(side, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, note)
            painter.restore()
            return
        arabic = index.data(ARABIC_ROLE)
        sample = QFont(family)
        sample.setPixelSize(17)
        sample.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)   # its own letters, not a fallback's
        right_w = rect.width() * 0.42
        name_rect = rect.adjusted(0, 0, -right_w - 12, 0)
        if index.data(NAME_ROLE) is False:              # e.g. an Arabic-only font: name in the UI font
            painter.setFont(t.font(15))
        else:
            painter.setFont(sample)
        painter.setPen(fg)
        name = painter.fontMetrics().elidedText(family, Qt.TextElideMode.ElideRight, int(name_rect.width()))
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
        side = QRectF(rect.right() - right_w, rect.top(), right_w, rect.height())
        if arabic:
            painter.setFont(sample)
            painter.drawText(side, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, LIST_SAMPLE_AR)
        else:
            painter.setFont(t.font(12))
            painter.setPen(MUTED[dark])
            painter.drawText(side, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "No Arabic letters")
        painter.restore()


class SubtitleStyleSection(QWidget):
    """The card's body. `pill` is the card header's status pill."""
    changed = pyqtSignal()

    def __init__(self, pill, parent=None):
        super().__init__(parent)
        self.pill = pill
        self._exe = None
        self._loading = False
        self._timer = QTimer(self, singleShot=True, interval=SAVE_DELAY)
        self._timer.timeout.connect(self.save)

        # Design A (ui/theme.py): each switch a row of the Video player's
        # "Subtitles and audio" group, the style's controls a block under them.
        from ui import theme as t
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(2)

        def switch_row(title, caption):
            switch = t.bare_switch(SwitchButton())
            switch.checkedChanged.connect(self._on_change)
            row = t.SettingRow(title, caption, switch)
            root.addWidget(row)
            return switch, row

        # Arabic subtitles and Japanese audio are always on (settings()): nobody
        # was turning them off, so the page no longer asks.
        self.switch, style_row = switch_row(
            "Use my own subtitle style",
            "Off: every subtitle keeps the look it came with. On: pick a font and look for "
            "English and Arabic subtitles; signs and lines keep their place.")

        # Everything below the switch: hidden while the style is off.
        self.body = t.SettingBlock(margins=(20, 16, 20, 18), spacing=14)
        body = self.body.body
        root.addWidget(self.body)
        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.columns.setSpacing(20)
        body.addLayout(self.columns)

        # Fonts
        fonts = QVBoxLayout()
        fonts.setSpacing(8)
        self.search = SearchLineEdit()
        self.search.setPlaceholderText("Search your fonts")
        t.fluent_field(self.search)
        self.search.textChanged.connect(self._filter)
        fonts.addWidget(self.search)
        self.font_list = ListWidget()
        self.font_list.setItemDelegate(FontDelegate(self.font_list))
        self.font_list.delegate = self.font_list.itemDelegate()
        self.font_list.setUniformItemSizes(True)
        self.font_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.font_list.setMinimumHeight(330)
        self.font_list.currentItemChanged.connect(lambda *_: self._on_change())
        fonts.addWidget(self.font_list, 1)
        self._fill_fonts()
        self.columns.addLayout(fonts, 5)

        # Preview and look
        right = QVBoxLayout()
        right.setSpacing(10)
        self.preview = SubtitlePreview()
        right.addWidget(self.preview)
        self.arabic_note = muted(CaptionLabel())
        self.arabic_note.hide()
        right.addWidget(self.arabic_note)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        row = 0

        def add(label, widget, value=None):
            nonlocal row
            grid.addWidget(BodyLabel(label), row, 0)
            grid.addWidget(widget, row, 1)
            if value is not None:
                grid.addWidget(value, row, 2)
            row += 1
            return grid.itemAtPosition(row - 1, 0).widget()

        self.size = self._slider(50, 200, 5)
        self.size_value = self._value_label()
        add("Size", self.size, self.size_value)
        self.bold = SwitchButton()
        self.bold.checkedChanged.connect(self._on_change)
        add("Bold", self.bold)
        colour_row = QHBoxLayout()
        colour_row.setSpacing(12)
        self.color = ColorPickerButton(QColor(sub_style.DEFAULTS["color"]), "text colour")
        self.color.colorChanged.connect(self._on_change)
        self.opacity = self._slider(10, 100, 5)
        colour_row.addWidget(self.color)
        colour_row.addWidget(self.opacity, 1)
        colour_box = QWidget()
        colour_box.setLayout(colour_row)
        colour_row.setContentsMargins(0, 0, 0, 0)
        self.opacity_value = self._value_label()
        add("Text", colour_box, self.opacity_value)

        self.look = SegmentedWidget()
        for key, text in (("outline", "Outline"), ("shadow", "Shadow"), ("box", "Box")):
            self.look.addItem(key, text)
        self.look.setCurrentItem("outline")
        self.look.currentItemChanged.connect(lambda _key: self._on_change())
        add("Look", self.look)

        edge_row = QHBoxLayout()
        edge_row.setContentsMargins(0, 0, 0, 0)
        edge_row.setSpacing(12)
        self.edge = ColorPickerButton(QColor(sub_style.DEFAULTS["edge_color"]), "outline colour")
        self.edge.colorChanged.connect(self._on_change)
        self.thickness = self._slider(0, 80, 2)              # tenths of mpv's units
        edge_row.addWidget(self.edge)
        edge_row.addWidget(self.thickness, 1)
        edge_box = QWidget()
        edge_box.setLayout(edge_row)
        self.thickness_value = self._value_label()
        self.edge_label = add("Outline", edge_box, self.thickness_value)
        self._edge_widgets = (self.edge_label, edge_box, self.thickness_value)

        box_row = QHBoxLayout()
        box_row.setContentsMargins(0, 0, 0, 0)
        box_row.setSpacing(12)
        self.box_color = ColorPickerButton(QColor(sub_style.DEFAULTS["box_color"]), "box colour")
        self.box_color.colorChanged.connect(self._on_change)
        self.box_opacity = self._slider(0, 100, 5)
        box_row.addWidget(self.box_color)
        box_row.addWidget(self.box_opacity, 1)
        box_box = QWidget()
        box_box.setLayout(box_row)
        self.box_value = self._value_label()
        box_label = add("Box", box_box, self.box_value)
        self._box_widgets = (box_label, box_box, self.box_value)
        right.addLayout(grid)
        right.addStretch(1)
        self.columns.addLayout(right, 6)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        bottom.addStretch(1)
        self.btn_reset = PushButton(icons.Regular.RESET, "Reset")
        self.btn_reset.setToolTip("Back to the default look (white, black outline, each subtitle's own font)")
        self.btn_reset.clicked.connect(self.reset)
        self.btn_try = PrimaryPushButton(icons.Regular.PLAY, "Try in mpv.net")
        self.btn_try.setToolTip("Opens your most recent download in mpv.net with this style")
        self.btn_try.clicked.connect(self.try_in_player)
        t.fluent_button(self.btn_reset)
        t.fluent_button(self.btn_try, "primary")
        for b in (self.btn_reset, self.btn_try):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            bottom.addWidget(b)
        body.addLayout(bottom)
        # Below everything, shown whether the style part is open or not: what was
        # saved, and when it takes effect.
        # Under the style switch's own line.
        self.status = t.label("", 13, 400, t.MUTED, wrap=True)
        style_row.add_below(self.status)
        # Without mpv.net the body is hidden too: this says why.
        self.install_note = t.label("Install mpv.net first.", 13, 600, t.AMBER, wrap=True)
        style_row.add_below(self.install_note)
        self._sync()

    # ------------------------------------------------------------ widgets

    def _slider(self, low, high, step):
        s = Slider(Qt.Orientation.Horizontal)
        s.setRange(low, high)
        s.setSingleStep(step)
        s.setPageStep(step * 4)
        s.setMinimumWidth(120)
        s.valueChanged.connect(self._on_change)
        return s

    @staticmethod
    def _value_label():
        label = BodyLabel()
        label.setMinimumWidth(44)
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return label

    def _fill_fonts(self, extra=None):
        self.font_list.clear()
        own = QListWidgetItem()
        own.setData(FONT_ROLE, "")
        own.setData(Qt.ItemDataRole.AccessibleTextRole, "Each subtitle's own font")
        self.font_list.addItem(own)
        fonts = usable_fonts()
        if extra and extra not in (f for f, _a, _n in fonts):
            fonts.insert(0, (extra, False, True))            # saved, but not installed any more
        for family, arabic, own_name in fonts:
            item = QListWidgetItem()
            item.setData(FONT_ROLE, family)
            item.setData(ARABIC_ROLE, arabic)
            item.setData(NAME_ROLE, own_name)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, family)
            item.setToolTip(family)
            self.font_list.addItem(item)

    def _filter(self, text):
        text = text.strip().lower()
        for i in range(self.font_list.count()):
            item = self.font_list.item(i)
            family = (item.data(FONT_ROLE) or "").lower()
            self.font_list.setRowHidden(i, bool(text) and text not in family)

    def _select_font(self, family):
        for i in range(self.font_list.count()):
            if (self.font_list.item(i).data(FONT_ROLE) or "") == family:
                self.font_list.setCurrentRow(i)
                self.font_list.scrollToItem(self.font_list.item(i))
                return
        self._fill_fonts(extra=family)
        self._select_font(family)

    # ------------------------------------------------------------ state

    def settings(self):
        item = self.font_list.currentItem()
        return sub_style.clean({
            "arabic": True,             # the Arabic track as a file opens, always
            "japanese": True,           # the Japanese voices in dual-audio releases, always
            "custom": self.switch.isChecked(),
            "font": (item.data(FONT_ROLE) if item else "") or "",
            "scale": self.size.value(),
            "bold": self.bold.isChecked(),
            "color": self.color.color.name(),
            "opacity": self.opacity.value(),
            "look": self.look.currentRouteKey() or "outline",
            "edge_color": self.edge.color.name(),
            "outline": self.thickness.value() / 10 if self.look.currentRouteKey() != "shadow"
            else self._outline,
            "shadow": self.thickness.value() / 10 if self.look.currentRouteKey() == "shadow"
            else self._shadow,
            "box_color": self.box_color.color.name(),
            "box_opacity": self.box_opacity.value(),
        })

    def load(self, settings):
        """Show `settings` (sub_style.clean()ed) without saving them again."""
        self._loading = True
        try:
            s = sub_style.clean(settings)
            self._outline, self._shadow = s["outline"], s["shadow"]
            self.switch.setChecked(s["custom"])
            self._select_font(s["font"])
            self.size.setValue(s["scale"])
            self.bold.setChecked(s["bold"])
            self.color.setColor(QColor(s["color"]))
            self.opacity.setValue(s["opacity"])
            self.look.setCurrentItem(s["look"])
            self.edge.setColor(QColor(s["edge_color"]))
            self.thickness.setValue(round((s["shadow"] if s["look"] == "shadow" else s["outline"]) * 10))
            self.box_color.setColor(QColor(s["box_color"]))
            self.box_opacity.setValue(s["box_opacity"])
        finally:
            self._loading = False
        self._sync()

    def _on_change(self, *_args):
        look = self.look.currentRouteKey()
        if not self._loading and hasattr(self, "_outline"):
            # One slider serves the outline and the shadow: switching the look
            # shows that look's own value.
            if look != getattr(self, "_shown_look", look):
                self._loading = True
                self.thickness.setValue(round((self._shadow if look == "shadow" else self._outline) * 10))
                self._loading = False
            elif look == "shadow":
                self._shadow = self.thickness.value() / 10
            else:
                self._outline = self.thickness.value() / 10
        self._shown_look = look
        self._sync()
        if not self._loading:
            self._timer.start()
            self.changed.emit()

    def _sync(self):
        if not hasattr(self, "_outline"):
            self._outline = sub_style.DEFAULTS["outline"]
            self._shadow = sub_style.DEFAULTS["shadow"]
        s = self.settings()
        self.preview.set_settings(s)
        look = s["look"]
        self.size_value.setText(f"{s['scale']}%")
        self.opacity_value.setText(f"{s['opacity']}%")
        self.thickness_value.setText(f"{self.thickness.value() / 10:.1f}")
        self.box_value.setText(f"{s['box_opacity']}%")
        self.edge_label.setText("Shadow" if look == "shadow" else "Outline")
        for w in self._edge_widgets:
            w.setVisible(look != "box")
        for w in self._box_widgets:
            w.setVisible(look == "box")
        on = bool(self._exe) and s["custom"]
        for w in (self.search, self.font_list, self.size, self.bold, self.color, self.opacity, self.look,
                  self.edge, self.thickness, self.box_color, self.box_opacity, self.btn_reset):
            w.setEnabled(on)
        self.switch.setEnabled(bool(self._exe))
        self.btn_try.setEnabled(bool(self._exe))
        self.body.setVisible(on)                         # off: the card collapses to the switch
        self.install_note.setVisible(not self._exe)
        self.status.setVisible(bool(self._exe))
        item = self.font_list.currentItem()
        notes = []
        if on and s["font"] and item is not None and not item.data(ARABIC_ROLE):
            notes.append(f"{s['font']} has no Arabic letters, so mpv.net shows Arabic subtitles in Arial.")
        elif on and not s["font"] and arabic_family(own_font()) == "Arial" and own_font() != "Arial":
            notes.append(f"{own_font()} has no Arabic letters, so mpv.net shows Arabic subtitles in Arial.")
        self.arabic_note.setText(" ".join(notes))
        self.arabic_note.setVisible(bool(notes))
        # The state only speaks up when something is missing: one "On/Off" beside
        # the switch would say nothing new.
        self.pill.set_state("off", "Needs mpv.net")
        from ui import theme as t
        t.set_shown(self.pill, not self._exe)          # the pill may not be in its row yet

    # ------------------------------------------------------------ actions

    def refresh(self, exe):
        """Show what's saved for this mpv.net (None: not installed)."""
        # A change still waiting for its save (SAVE_DELAY) is saved first: it was
        # read back over from the file and then the old look saved again.
        if self._timer.isActive() and self._exe:
            self.save()
        self._exe = exe
        saved = sub_style.read_settings(mpvnet.config_dir(exe)) if exe else sub_style.DEFAULTS
        self.load(saved)
        if exe and not (saved["arabic"] and saved["japanese"]):
            # Turned off back when the page had switches for them: on again.
            sub_style.write_settings(mpvnet.config_dir(exe), self.settings())
        self.status.setText("Changes apply to the next episode you open in mpv.net.")

    def save(self):
        self._timer.stop()
        if not self._exe:
            return False
        cfg = mpvnet.config_dir(self._exe)
        if not sub_style.write_settings(cfg, self.settings()):
            self.status.setText(f"Couldn't save to {os.path.join(cfg, sub_style.SETTINGS_FILE)}.")
            return False
        mpvnet.ensure_progress_script()          # puts the newest aed-subs.lua in place
        self.status.setText("Saved. Applies to the next episode you open in mpv.net.")
        return True

    def reset(self):
        defaults = dict(sub_style.DEFAULTS, custom=self.switch.isChecked())
        self.load(defaults)
        self._timer.start()

    def try_in_player(self):
        if self._timer.isActive():
            self.save()
        folder = app_settings.get("download_dir")
        path = sub_style.latest_episode(folder)
        if not path:
            self.status.setText(f"No downloaded episode found in {folder}.")
            return None
        try:
            mpvnet.open_videos([path])
        except OSError as e:
            self.status.setText(f"Couldn't open {os.path.basename(path)}: {e}")
            return None
        self.status.setText(f"Opened {os.path.basename(path)} in mpv.net.")
        return path

    def hideEvent(self, event):
        # Another tab, or the app closing: a change made in the last SAVE_DELAY
        # ms was never saved (the timer died with the window).
        super().hideEvent(event)
        if self._timer.isActive():
            self.save()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = (QBoxLayout.Direction.TopToBottom if self.width() < STACK_BELOW
                     else QBoxLayout.Direction.LeftToRight)
        if self.columns.direction() != direction:
            self.columns.setDirection(direction)
