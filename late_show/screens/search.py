"""Search: the canvas's "A · Late Show · Search" artboard."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout

from .. import data
from ..theme import C, SIZE
from ..widgets import (Page, Row, Segmented, button, heading, icon, icon_button, label,
                       page_header, poster)


class SearchScreen(Page):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay.addLayout(page_header("Anime Search & Discovery",
                                       "Search a website and load a show straight into a new download profile."))
        bar = QHBoxLayout()
        bar.setSpacing(10)
        bar.addWidget(Segmented(["witanime", "animerco"]))
        box = QLineEdit()
        box.setPlaceholderText("Enter anime title to search...")
        bar.addWidget(box, 1)
        bar.addWidget(button("Search", "primary"))
        self.lay.addLayout(bar)

        top = QHBoxLayout()
        top.addWidget(heading("Latest on witanime"))
        top.addStretch(1)
        top.addWidget(label(f"{len(data.SEARCH_RESULTS)} shows on this page", SIZE["small"], "text2"))
        self.lay.addLayout(top)

        grid = QGridLayout()
        grid.setSpacing(12)
        for i, (title, in_library, followed) in enumerate(data.SEARCH_RESULTS):
            grid.addWidget(self._card(title, in_library, followed, i == 0), i // 3, i % 3)
        for c in range(3):
            grid.setColumnStretch(c, 1)
        self.lay.addLayout(grid)

        pages = QHBoxLayout()
        pages.setSpacing(18)
        pages.addStretch(1)
        prev = button("‹ Previous")
        prev.setEnabled(False)
        pages.addWidget(prev)
        pages.addWidget(heading("Page 1", SIZE["body"], 600))
        pages.addWidget(button("Next ›"))
        pages.addStretch(1)
        self.lay.addLayout(pages)
        self.finish()

    def _card(self, title, in_library, followed, first):
        row = Row(margins=(12, 12, 16, 12), spacing=16)
        row.lay.addWidget(poster(data.cover(title), 66, 94))
        col = QVBoxLayout()
        col.setSpacing(4)
        t = label(title, 15, weight=600, wrap=True)
        col.addWidget(t)
        note = QHBoxLayout()
        note.setSpacing(8)
        if in_library:
            dot = label()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(f"background: {C['airing']}; border-radius: 2px;")
            note.addWidget(dot)
            note.addWidget(label("In your Library", SIZE["small"], "airing"))
        else:
            note.addWidget(label("witanime", SIZE["small"], "text2"))
        note.addStretch(1)
        col.addLayout(note)
        col.addStretch(1)
        row.lay.addLayout(col, 1)
        heart = icon_button("heart", "Unfollow" if followed else "Follow",
                            C["accent"] if followed else C["text2"])
        if followed:
            heart.setIcon(icon("heart", C["accent"], 18, fill=True))
        row.lay.addWidget(heart, 0, Qt.AlignmentFlag.AlignVCenter)
        row.lay.addWidget(button("Load", "primary" if first else "secondary"), 0, Qt.AlignmentFlag.AlignVCenter)
        return row
