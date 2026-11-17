"""Watchlist: the anime you follow, by the day they air."""

from PyQt6.QtWidgets import QVBoxLayout

from .. import data
from ..widgets import (Page, Row, button, date_block, heading, icon_button, page_header, poster,
                       status, tag, text_column)

STATE = {"new": ("New episode", "accent"), "airing": ("Airing", "airing"),
         "finished": ("Finished", "finished")}


class WatchlistScreen(Page):
    def __init__(self, parent=None):
        super().__init__(parent)
        new = sum(n for *_x, n in data.WATCHLIST)
        self.lay.addLayout(page_header(
            "Watchlist", "Checked on launch and every 30 minutes for the anime airing today.",
            [button("Check all now", icon_name="refresh"),
             button(f"Download all new  {new}", "primary", "download")]))
        group = QVBoxLayout()
        group.setSpacing(8)
        group.addWidget(heading("This week"))
        for day, sub, title, state, detail, count in data.WATCHLIST:
            text, color = STATE[state]
            row = Row()
            row.lay.addWidget(date_block(day, sub, "accent" if state == "new" else "text"))
            row.lay.addWidget(poster(data.cover(title), 44, 62))
            row.lay.addLayout(text_column(title, detail, tag() if count else None), 1)
            row.lay.addWidget(status(text, color, width=120))
            if count:
                row.lay.addWidget(button("Download new", "primary", "download", width=150))
            else:
                row.lay.addWidget(button("Check", width=150))
            row.lay.addWidget(icon_button("more", "More"))
            group.addWidget(row)
        self.lay.addLayout(group)
        self.finish()
