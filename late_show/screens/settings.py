"""Settings, Video Player and the Profile Manager: the screens made of setting rows."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QHBoxLayout, QLineEdit, QSlider, QSpinBox, QVBoxLayout,
                             QWidget)

from .. import data
from ..theme import SIZE, SPACE
from ..widgets import (Page, Panel, Row, Switch, button, heading, icon_button, label, page_header,
                       status, text_column)


def setting(title, detail, control):
    """One setting: what it does on the left, its control on the right."""
    row = QHBoxLayout()
    row.setSpacing(SPACE["xl"])
    col = QVBoxLayout()
    col.setSpacing(2)
    col.addWidget(label(title, weight=600))
    if detail:
        col.addWidget(label(detail, SIZE["caption"], "text2", wrap=True))
    row.addLayout(col, 1)
    if isinstance(control, QWidget):
        row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
    else:
        row.addLayout(control)
    return row


def group(page, title, rows):
    page.lay.addWidget(heading(title, 18, 600))
    panel = Panel(margins=(18, 16, 18, 16), spacing=18)
    for r in rows:
        panel.lay.addLayout(r)
    page.lay.addWidget(panel)


def combo(items, width=300):
    c = QComboBox()
    c.addItems(items)
    c.setFixedWidth(width)
    return c


class SettingsScreen(Page):
    profiles_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay.addLayout(page_header("Settings"))

        folder = QHBoxLayout()
        folder.setSpacing(8)
        path = QLineEdit(data.SAVE_FOLDER)
        path.setReadOnly(True)
        path.setFixedWidth(340)
        folder.addWidget(path)
        folder.addWidget(button("Browse", icon_name="folder"))
        auto = QHBoxLayout()
        auto.setSpacing(10)
        spin = QSpinBox()
        spin.setRange(1, 6)
        spin.setValue(3)
        spin.setFixedWidth(64)
        spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        spin.setEnabled(False)
        auto.addWidget(label("Automatic", color="text2"))
        auto.addWidget(Switch(True))
        auto.addWidget(spin)
        key = QLineEdit()
        key.setPlaceholderText("SubDL API key")
        key.setEchoMode(QLineEdit.EchoMode.Password)
        key.setFixedWidth(300)
        group(self, "Downloads", [
            setting("Download folder", "Each anime gets its own folder inside it.", folder),
            setting("Episodes at the same time",
                    "Automatic starts at 3 and adjusts to keep each episode around a minute and a half.", auto),
            setting("Hidden browser", "Websites open without a window while they download.", Switch(True)),
            setting("New episode only in HD so far",
                    "Watchlist and Discord downloads. Downloads you start yourself take HD when FHD isn't there.",
                    combo(["Ask me each time", "Download HD right away", "Wait up to 10 minutes for FHD"])),
            setting("Watchlist and Discord downloads from", "",
                    combo(["Torrent first, then the website", "The website only"])),
            setting("Arabic subtitles for torrents",
                    "A free SubDL key finds human translations, lined up with the release.", key),
        ])

        sound = QHBoxLayout()
        sound.setSpacing(8)
        sound.addWidget(combo(["Default (built-in)", "None", "chime.wav"], 220))
        sound.addWidget(icon_button("play", "Play"))
        volume = QSlider(Qt.Orientation.Horizontal)
        volume.setRange(0, 100)
        volume.setValue(80)
        volume.setFixedWidth(140)
        sound.addWidget(volume)
        hook = QLineEdit()
        hook.setPlaceholderText("https://discord.com/api/webhooks/...")
        hook.setEchoMode(QLineEdit.EchoMode.Password)
        hook.setFixedWidth(340)
        group(self, "Notifications", [
            setting("Sound when downloads finish", "", sound),
            setting("Windows notifications", "When downloads finish or new episodes are found.", Switch(True)),
            setting("Discord webhook", "Posts new episodes and finished downloads to your channel.", hook),
            setting("Cloud notifications", "Checks your Watchlist even when this PC is off.", Switch(False)),
        ])

        profiles = button("Manage website profiles", icon_name="edit")
        profiles.clicked.connect(self.profiles_requested.emit)
        group(self, "Websites", [
            setting("Website profiles",
                    "How the app gets episodes from each site. Search makes them; edit only when a site changes.",
                    profiles),
            setting("App browser", "For logins and extensions.", button("Open browser", icon_name="globe")),
        ])
        self.finish()


class PlayerScreen(Page):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay.addLayout(page_header("Video Player", "Episodes play in mpv.net, with the app's shaders and scripts."))
        player = Row(margins=(18, 14, 14, 14), spacing=16)
        player.lay.addLayout(text_column(f"mpv.net {data.MPV_VERSION}",
                                         r"Installed · C:\Program Files\mpv.net"), 1)
        player.lay.addWidget(status("Up to date", "success", width=110))
        player.lay.addWidget(button("Open mpv.net", icon_name="play"))
        self.lay.addWidget(player)
        group(self, "Playback", [
            setting("Play downloads in mpv.net", "Off: Windows' default player opens them.", Switch(True)),
            setting("Default player in Windows", "Video files open in mpv.net from anywhere.",
                    button("Make default player")),
            setting("Arabic subtitles first", "Picks the Arabic track when a file has one.", Switch(True)),
            setting("Skip opening", "Offers to skip the opening, found from your episodes.", Switch(True)),
        ])
        group(self, "Picture", [
            setting("Shaders", "Sharper anime upscaling (Anime4K). Uses the graphics card.",
                    combo(["Anime4K · balanced", "Anime4K · quality", "Off"], 240)),
            setting("Config folder", "", button("Open config folder", icon_name="folder")),
        ])
        self.finish()


class ProfilesScreen(Page):
    back_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        back = button("‹  Back to Settings", "ghost")
        back.clicked.connect(self.back_requested.emit)
        self.lay.addLayout(page_header("Website profiles", "How the app finds and downloads each anime's episodes.",
                                       [back]))
        pick = QHBoxLayout()
        pick.setSpacing(10)
        pick.addWidget(combo(data.PROFILES, 360))
        pick.addStretch(1)
        for text, ic in (("New", "plus"), ("Duplicate", None), ("Import", None), ("Export", None)):
            pick.addWidget(button(text, icon_name=ic))
        self.lay.addLayout(pick)
        name = QLineEdit("Black Clover 2nd Season")
        name.setFixedWidth(420)
        url = QLineEdit("https://witanime.site/watch/black-clover-2nd-season/{x}")
        url.setFixedWidth(420)
        nxt = QLineEdit("الحلقة التالية")
        nxt.setFixedWidth(420)
        cool = QSpinBox()
        cool.setValue(3)
        cool.setFixedWidth(64)
        cool.setAlignment(Qt.AlignmentFlag.AlignCenter)
        group(self, "Profile", [
            setting("Name", "Also the anime's folder name.", name),
            setting("Episode address", "{x} stands for the episode number.", url),
            setting("Next episode button", "Its text, or an XPath.", nxt),
            setting("Cooldown", "Seconds between episodes.", cool),
        ])
        self.lay.addWidget(heading("Download paths", 18, 600))
        self.lay.addWidget(label("Tried in this order until one works.", SIZE["small"], "text2"))
        paths = QVBoxLayout()
        paths.setSpacing(8)
        self.lay.addLayout(paths)
        for i, path in enumerate(data.PROFILE_PATHS, 1):
            row = Row(margins=(0, 8, 10, 8), spacing=12)
            n = heading(str(i), 20, 700, "text3")
            n.setFixedWidth(56)
            n.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.lay.addWidget(n)
            row.lay.addLayout(text_column(path, "3 steps"), 1)
            row.lay.addWidget(button("Edit steps", icon_name="edit"))
            row.lay.addWidget(icon_button("trash", "Delete path"))
            paths.addWidget(row)
        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addWidget(button("Add path", icon_name="plus"))
        actions.addStretch(1)
        actions.addWidget(button("Delete profile", "danger", "trash", "error"))
        actions.addWidget(button("Discard changes"))
        actions.addWidget(button("Save profile", "primary", "check"))
        self.lay.addLayout(actions)
        self.finish()
