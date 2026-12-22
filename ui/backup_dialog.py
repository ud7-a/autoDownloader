"""Settings > Help > Backups: pick a day to go back to (utils/backup.py)."""
import datetime

from qfluentwidgets import BodyLabel, ComboBox, MessageBoxBase

from ui import theme as t


def _day(d, today):
    words = f"{d:%A} {d.day} {d:%B}"
    days = (today - d).days
    return f"Today, {words}" if days == 0 else f"Yesterday, {words}" if days == 1 else words


def copy_words(copy, today=None):
    """A copy in the list: "Yesterday, Tuesday 22 December"."""
    today = today or datetime.date.today()
    at = copy["at"]
    if copy["before"]:
        return f"Before the restore of {at.day} {at:%B}, {at:%H:%M}"
    return _day(at.date(), today)


def _count(n, one, many):
    return f"{n} {one if n == 1 else many}"


def held_words(copy):
    """What's in it, to tell one day from another."""
    held = []
    if "watch_later.json" in copy["files"]:
        held.append(f"{copy['library']} in the Library")
    if "sites_config.json" in copy["files"]:
        held.append(f"{copy['watchlist']} on the Watchlist")
        held.append(_count(copy["shows"], "website download", "website downloads"))
    if not held:
        return "Only Anime news."
    return "It has " + (", ".join(held[:-1]) + " and " + held[-1] if len(held) > 1 else held[0]) + "."


def last_words(copies, today=None):
    """The Settings row's line."""
    today = today or datetime.date.today()
    days = [c["at"].date() for c in copies if not c["before"]]
    about = "Your settings, Library and Anime news are copied once a day, and the last 7 copies are kept."
    if not days:
        return about + " The first is made the next time the app starts."
    ago = (today - days[0]).days
    when = "today" if ago == 0 else "yesterday" if ago == 1 else f"on {days[0].day} {days[0]:%B}"
    return f"{about} The last one was made {when}."


class RestoreDialog(MessageBoxBase):

    def __init__(self, copies, parent=None):
        super().__init__(parent)
        self.copies = copies
        self.viewLayout.setSpacing(12)
        self.viewLayout.addWidget(t.label("Restore a backup", 24, 800))
        self.viewLayout.addWidget(BodyLabel("Go back to how things were when you opened the app on:"))
        self.combo = ComboBox()
        for c in copies:
            self.combo.addItem(copy_words(c))
        t.fluent_combo(self.combo)
        self.viewLayout.addWidget(self.combo)
        self.lbl_held = t.label("", 14, 400, t.TEXT, wrap=True)
        self.viewLayout.addWidget(self.lbl_held)
        self.viewLayout.addWidget(t.label(
            "The app closes and opens again. Your episodes aren't touched, and what you have now is "
            "kept in this list, so you can come back to it.", 14, 400, t.MUTED, wrap=True))
        self.combo.currentIndexChanged.connect(self._show_held)
        self.combo.setCurrentIndex(0)
        self._show_held(0)
        self.widget.setMinimumWidth(520)
        self.yesButton.setText("Restore and restart")
        self.cancelButton.setText("Cancel")

    def _show_held(self, i):
        if 0 <= i < len(self.copies):
            self.lbl_held.setText(held_words(self.copies[i]))

    def chosen(self):
        return self.copies[self.combo.currentIndex()]["name"]
