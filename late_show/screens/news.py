"""Anime news: the canvas's "A · Late Show" artboard, as a Qt screen."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from .. import data
from ..theme import SIZE, SPACE
from ..widgets import (Page, Panel, Row, Switch, Tabs, button, date_block, elided, heading,
                       icon_button, label, page_header, poster, section, status, tag, text_column)


class NewsScreen(Page):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = self.lay
        lay.addLayout(page_header("Anime news", "17 shows from your Library · checked 20 minutes ago",
                                  [button("Check now", icon_name="refresh")]))
        find = QHBoxLayout()
        find.setSpacing(10)
        box = QLineEdit()
        box.setPlaceholderText("Search AniList to follow an anime that isn't in your Library...")
        find.addWidget(box, 1)
        find.addWidget(button("Search", "primary"))
        lay.addLayout(find)
        lay.addWidget(Tabs(data.NEWS_TABS))

        body = QHBoxLayout()
        body.setSpacing(SPACE["xxl"])
        left = QVBoxLayout()
        left.setSpacing(26)
        for name, rows in data.NEWS_GROUPS:
            group = QVBoxLayout()
            group.setSpacing(8)
            group.addWidget(heading(name))
            for row in rows:
                group.addWidget(self._row(*row))
            left.addLayout(group)
        left.addStretch(1)
        body.addLayout(left, 3)

        side = QVBoxLayout()
        side.setSpacing(22)
        for name, items in data.NEWS_SIDE:
            block = QVBoxLayout()
            block.setSpacing(2)
            block.addLayout(section(name, len(items)))
            block.addSpacing(6)
            for item in items:
                link = button("", "ghost")
                link.setStyleSheet("min-height: 30px; padding: 0;")
                inner = QHBoxLayout(link)
                inner.setContentsMargins(10, 0, 10, 0)
                text = elided(item, SIZE["small"], "text2")
                text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                inner.addWidget(text)
                block.addWidget(link)
            side.addLayout(block)
        notify = Panel(vertical=False, margins=(16, 14, 16, 14), spacing=14)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label("Notify me when something changes", weight=600, wrap=True))
        words.addWidget(label("A Windows notification when a new season is announced, gets a date, "
                              "or starts airing.", SIZE["caption"], "text2", wrap=True))
        notify.lay.addLayout(words, 1)
        notify.lay.addWidget(Switch(True), 0, Qt.AlignmentFlag.AlignVCenter)
        side.addWidget(notify)
        side.addStretch(1)
        side_widget = QWidget()
        side_widget.setLayout(side)
        side_widget.setMinimumWidth(280)
        side_widget.setMaximumWidth(340)
        body.addWidget(side_widget, 1)
        lay.addLayout(body)
        self.finish()

    def _row(self, day, sub, title, detail, kind, color, primary, new):
        row = Row()
        row.lay.addWidget(date_block(day, sub, "accent" if new else "text"))
        row.lay.addWidget(poster(data.cover(data.NEWS_COVER.get(title, title)), 44, 62))
        row.lay.addLayout(text_column(title, detail, tag() if new else None), 1)
        row.lay.addWidget(status(kind, color))
        row.lay.addWidget(button("Find to download" if primary else "Find in Search",
                                 "primary" if primary else "secondary", width=150))
        row.lay.addWidget(icon_button("more", "More"))
        return row
