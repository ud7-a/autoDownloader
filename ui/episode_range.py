"""Choosing episodes: the Downloader's From/To ranges, and the compact spec
("1-5, 8-12") they are saved and shown as. Moved out of ui/downloader_tab.py."""
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout

from ui import icons
from ui import theme as t


def compact_episode_spec(nums):
    """Collapse a list of episode numbers into a compact spec string ('1-5, 8-12')."""
    nums = sorted(set(nums))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(out)


def episodes_phrase(nums):
    """What a download would fetch, as the Downloader says it: "Episode 7",
    "4 episodes: 9, 10, 11 and 12", "24 episodes: 1 to 24". Runs of five or more
    are given as "from to", shorter ones listed."""
    nums = sorted(set(nums))
    if not nums:
        return "No episodes chosen"
    if len(nums) == 1:
        return f"Episode {nums[0]}"
    parts = []
    for token in compact_episode_spec(nums).split(", "):
        a, _, b = token.partition("-")
        if not b:
            parts.append(a)
        elif int(b) - int(a) >= 4:
            parts.append(f"{a} to {b}")
        else:
            parts.extend(str(n) for n in range(int(a), int(b) + 1))
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"{len(nums)} episodes: {listed}"


def spec_to_ranges(text):
    """Parse a spec string ('1-5, 8-12', '5') into a list of (from, to) tuples.
    Tolerant -- unparseable tokens are skipped. Used to seed the range picker."""
    ranges = []
    for tok in (text or "").split(","):
        tok = tok.strip().replace("–", "-").replace("—", "-")   # normalize en/em dashes
        if not tok:
            continue
        if "-" in tok:
            parts = [p.strip() for p in tok.split("-")]
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                ranges.append((int(parts[0]), int(parts[1])))
        elif tok.isdigit():
            ranges.append((int(tok), int(tok)))
    return ranges


def opening_spec(stored, missing):
    """The episodes shown chosen when an anime is opened in the Downloader: the
    ones remembered from last time -- unless nothing is remembered, or all of it
    is downloaded already while the Library knows of episodes that aren't. Then
    the first of those (it offered episode 1 of a show watched up to 5 and
    downloaded up to 8)."""
    if missing:
        remembered = {ep for a, b in spec_to_ranges(stored) for ep in range(a, min(b, a + 5000) + 1)}
        if not remembered & set(missing):
            return str(min(missing))
    return stored or "1"


class EpisodeRangePicker(QWidget):
    """Pick episodes as one or more inclusive From/To ranges.

    One range is always shown; 'Add range' (at the end of the last range) adds
    more so gaps are possible (e.g. 1-5 and 8-12). No syntax for the user to get
    wrong -- the number boxes can't hold letters or negatives. Emits `changed`
    on any edit, and serializes to/from the compact spec string used elsewhere.
    """
    changed = pyqtSignal()
    LABEL_W = 80                   # the Download form's label column: "Episodes" / "and" / "Save to"
    ROW_SPACING = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []
        self._limits = None        # (first, last) episode the anime has, if known

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._rows_box = QVBoxLayout()
        self._rows_box.setSpacing(8)
        root.addLayout(self._rows_box)

        # Rides at the end of the last range (moved there as ranges come and go),
        # not on a row of its own under them.
        self.btn_add = t.make_button("Add range", "normal", icons.Regular.ADD)
        self.btn_add.setParent(self)
        self.btn_add.clicked.connect(self._on_add_clicked)

        self._add_row()   # always start with one range

    def _on_add_clicked(self):
        self._add_row()
        self.changed.emit()

    def _add_row(self, a=1, b=1):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(self.ROW_SPACING)

        # "Episodes [− 9 +] to [− 12 +]", and "and [..] to [..]" for each extra range.
        lbl_from = t.label("Episodes", 14, 600)
        lbl_from.setFixedWidth(self.LABEL_W)
        sp_from = t.Stepper()
        sp_to = t.Stepper()
        for sp, val in ((sp_from, a), (sp_to, b)):
            self._apply_limits(sp)
            sp.setValue(val)          # clamped into the anime's episodes when known
            sp.setFixedWidth(136)
        lbl_to = t.label("to", 14, 400, t.MUTED)
        sp_from.valueChanged.connect(self.changed.emit)
        sp_to.valueChanged.connect(self.changed.emit)

        btn_rm = t.make_button("", "normal", icons.Regular.CLOSE,
                               extra="QPushButton { padding: 0; }")    # the icon centred in 40 x 40
        btn_rm.setFixedSize(40, 40)
        btn_rm.setToolTip("Remove this range")

        h.addWidget(lbl_from)
        h.addWidget(sp_from)
        h.addWidget(lbl_to)
        h.addWidget(sp_to)
        h.addWidget(btn_rm)
        h.addStretch(1)

        entry = {"widget": row, "from": sp_from, "to": sp_to, "rm": btn_rm, "label": lbl_from}
        btn_rm.clicked.connect(lambda: self._remove_row(entry))
        self._rows.append(entry)
        self._rows_box.addWidget(row)
        self._update_remove_buttons()
        return entry

    def _remove_row(self, entry):
        if len(self._rows) <= 1:
            return
        self._rows.remove(entry)
        self._drop_row(entry["widget"])
        self._update_remove_buttons()
        self.changed.emit()

    def _drop_row(self, widget):
        # Hidden and deleted in place. setParent(None) made the row a window of
        # its own, and the show Qt queued when it joined the layout then opened it
        # as an empty "python" window (set_spec runs twice in a row on a load).
        if self.btn_add.parent() is widget:      # 'Add range' lives on; the row doesn't
            widget.layout().removeWidget(self.btn_add)
            self.btn_add.setParent(self)
        self._rows_box.removeWidget(widget)
        widget.hide()
        widget.deleteLater()

    def _update_remove_buttons(self):
        # No point removing the only range -- hide its ✕.
        only = len(self._rows) <= 1
        for i, e in enumerate(self._rows):
            e["rm"].setVisible(not only)
            e["label"].setText("Episodes" if i == 0 else "and")
        self._dock_add_button()

    def _dock_add_button(self):
        """Put 'Add range' after the last range's boxes (and its ✕)."""
        if not self._rows:
            return
        row = self._rows[-1]["widget"]
        if self.btn_add.parent() is row:
            return
        old = self.btn_add.parentWidget()
        if old is not None and old is not self and old.layout() is not None:
            old.layout().removeWidget(self.btn_add)
        h = row.layout()
        h.insertWidget(h.count() - 1, self.btn_add)      # before the row's stretch
        self.btn_add.show()

    def _apply_limits(self, sp):
        if self._limits:
            first, last = self._limits
            sp.setRange(first, last)
            sp.setToolTip(f"This anime has episodes {first}–{last}.")
        else:
            sp.setRange(0, 99999)
            sp.setToolTip("")

    def set_limits(self, limits):
        """Cap every box to (first, last) -- the anime's real episodes -- or lift
        the cap with None. Values already outside are pulled inside."""
        self._limits = tuple(limits) if limits else None
        for e in self._rows:
            for sp in (e["from"], e["to"]):
                self._apply_limits(sp)

    def limits(self):
        return self._limits

    def ranges(self):
        return [(e["from"].value(), e["to"].value()) for e in self._rows]

    def episodes(self):
        """Return (sorted_unique_episode_list, None) or ([], error_message)."""
        eps = set()
        for a, b in self.ranges():
            if a > b:
                return [], f"{a} to {b} runs backwards. Put the smaller number first."
            eps.update(range(a, b + 1))
        if not eps:
            return [], "Pick at least one episode."
        return sorted(eps), None

    def spec(self):
        """Compact spec string for saving/history; falls back to raw ranges if invalid."""
        eps, err = self.episodes()
        if not err:
            return compact_episode_spec(eps)
        return ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in self.ranges())

    def set_spec(self, text):
        """Fill the boxes with a spec ("1-5, 8-12").

        A spec handed in -- a saved range, a History re-download -- names episodes
        that do exist (they were picked or downloaded before), so it widens the
        limits rather than being bent to fit them: replacing it once turned a "25-26"
        re-download into all 24 episodes. The limits only stop typing past them.
        """
        ranges = spec_to_ranges(text) or [(1, 1)]
        if self._limits:
            first, last = self._limits
            lo = min([first] + [a for a, _b in ranges])
            hi = max([last] + [b for _a, b in ranges])
            if (lo, hi) != (first, last):
                self.set_limits((lo, hi))
        for e in list(self._rows):
            self._drop_row(e["widget"])
        self._rows.clear()
        for a, b in ranges:
            self._add_row(a, b)
        self._update_remove_buttons()
