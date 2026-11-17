"""Library: what you're watching, what's next, and continue where you left off."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QProgressBar, QVBoxLayout

from .. import data
from ..theme import SIZE
from ..widgets import (Page, Panel, Row, Tabs, button, heading, icon_button, label, page_header,
                       poster, text_column)


class LibraryScreen(Page):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay.addLayout(page_header("Library", "4 watching · 3 for later · 3 completed",
                                       [button("Add from Search", icon_name="plus"),
                                        button("Scan anime folder", icon_name="folder")]))

        # Continue watching: the one big thing on this page.
        title, ep, pct = data.CONTINUE
        self.lay.addWidget(heading("Continue watching"))
        hero = Panel(vertical=False, margins=(16, 16, 20, 16), spacing=20)
        hero.lay.addWidget(poster(data.cover(title), 96, 140, 8))
        col = QVBoxLayout()
        col.setSpacing(8)
        col.addWidget(heading(title, 24, 700))
        col.addWidget(label(f"Episode {ep} · {pct}% watched · 14 minutes left", color="text2"))
        bar = QProgressBar()
        bar.setTextVisible(False)
        bar.setValue(pct)
        bar.setMaximumWidth(420)
        col.addWidget(bar)
        col.addSpacing(6)
        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addWidget(button(f"Play Ep {ep}", "primary", "play"))
        actions.addWidget(button("Episodes and history"))
        actions.addStretch(1)
        col.addLayout(actions)
        col.addStretch(1)
        hero.lay.addLayout(col, 1)
        self.lay.addWidget(hero)

        self.lay.addWidget(Tabs(data.LIBRARY_TABS))
        rows = QVBoxLayout()
        rows.setSpacing(8)
        for name, watched, total, have, line in data.LIBRARY:
            row = Row(margins=(10, 10, 14, 10), spacing=16)
            row.lay.addWidget(poster(data.cover(name), 44, 62))
            row.lay.addLayout(text_column(name, f"{line} · {have} downloaded"), 1)
            prog = QVBoxLayout()
            prog.setSpacing(6)
            prog.addWidget(label(f"{watched} of {total} watched", SIZE["small"], "text2", 500),
                           0, Qt.AlignmentFlag.AlignRight)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setRange(0, total)
            bar.setValue(watched)
            bar.setFixedWidth(160)
            prog.addWidget(bar)
            row.lay.addLayout(prog)
            # Something downloaded and unwatched: play it. Else, episodes still to
            # get: download. Else (caught up, waiting for the next): the episodes.
            if have > watched:
                action = button("Play", icon_name="play", width=130)
            elif have < total and watched == have and "Caught up" not in line:
                action = button("Download", icon_name="download", width=130)
            else:
                action = button("Episodes", width=130)
            row.lay.addWidget(action)
            row.lay.addWidget(icon_button("more", "More"))
            rows.addWidget(row)
        self.lay.addLayout(rows)

        tools = QHBoxLayout()
        tools.setSpacing(10)
        tools.addWidget(button("Free up space", "ghost", "trash", "text2"))
        tools.addWidget(button("Keyboard shortcuts", "ghost", "sliders", "text2"))
        tools.addStretch(1)
        self.lay.addLayout(tools)
        self.finish()
