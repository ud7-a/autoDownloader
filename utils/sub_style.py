"""The subtitle look set in the Video Player tab (font, size, colours, outline,
shadow or box), for English and Arabic subtitles alike.

Stored in <mpv.net config>/script-opts/aed-subs.conf, next to the Arabic
switching option the file already holds; scripts/aed-subs.lua reads it as each
video opens and applies it -- to plain (SRT) subtitles through mpv's sub-*
options, and to ASS subtitles (Crunchyroll's English, the app's Arabic) by
swapping those values inside each style (sub-ass-style-overrides), so lines
keep their positions. mpv.conf is never touched, so "Apply shaders" can't undo it.
"""

import os
import re

SETTINGS_FILE = os.path.join("script-opts", "aed-subs.conf")
LOOKS = ("outline", "shadow", "box")
DEFAULTS = {
    "arabic": True,           # switch to the Arabic subtitle track as a file opens
    "japanese": True,         # switch to the Japanese audio track (dual-audio releases)
    "custom": False,          # off: every subtitle keeps its own look
    "font": "",               # "" keeps each subtitle's own font
    "scale": 100,             # % of the subtitle's own size
    "bold": False,
    "color": "#FFFFFF",
    "opacity": 100,           # % of the text
    "look": "outline",
    "edge_color": "#000000",  # the outline in "outline", the shadow in "shadow"
    "outline": 2.6,           # mpv units: px of a 720-line picture
    "shadow": 2.0,
    "box_color": "#000000",
    "box_opacity": 60,
}
LIMITS = {"scale": (50, 200), "opacity": (10, 100), "outline": (0.0, 8.0), "shadow": (0.0, 8.0),
          "box_opacity": (0, 100)}
# Options earlier versions wrote, dropped when the file is saved again.
REMOVED = ("spacing",)
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
# Characters that would break the conf line or mpv's comma-separated overrides.
_FONT_BAD = re.compile(r"[,=\r\n#]")


def clean(settings):
    """`settings` with every value checked: unknown keys dropped, numbers kept
    in range, bad colours / looks / fonts back to their defaults."""
    out = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        if key not in settings:
            continue
        value = settings[key]
        if isinstance(default, bool):
            out[key] = value if isinstance(value, bool) else str(value).strip().lower() in ("yes", "true", "1")
        elif isinstance(default, (int, float)):
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            low, high = LIMITS[key]
            number = min(max(number, low), high)
            out[key] = int(round(number)) if isinstance(default, int) else round(number, 1)
        elif key.endswith("color"):
            value = str(value).strip()
            if _COLOR.match(value):
                out[key] = value.upper()
        elif key == "look":
            if str(value) in LOOKS:
                out[key] = str(value)
        elif key == "font":
            value = str(value).strip()
            if not _FONT_BAD.search(value) and len(value) <= 100:
                out[key] = value
    return out


def _read_lines(cfg_dir):
    try:
        with open(os.path.join(cfg_dir, SETTINGS_FILE), encoding="utf-8") as f:
            return f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return []


def read_settings(cfg_dir):
    """The saved look (DEFAULTS where the file says nothing)."""
    found = {}
    for line in _read_lines(cfg_dir) if cfg_dir else []:
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#"):
            found[key.strip()] = value.strip()
    return clean(found)


def latest_episode(folder, depth=4):
    """The most recently changed video under `folder` for "Try in mpv.net": a
    .mkv first (torrent episodes, which have subtitle tracks), else an .mp4
    (the sites' episodes have their subtitles in the picture). None if none."""
    best = {".mkv": (0, None), ".mp4": (0, None)}

    def walk(path, level):
        try:
            entries = list(os.scandir(path))
        except OSError:
            return
        for e in entries:
            if e.name.startswith((".", "$")):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if level < depth:
                        walk(e.path, level + 1)
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                if ext in best:
                    mtime = e.stat().st_mtime
                    if mtime > best[ext][0]:
                        best[ext] = (mtime, e.path)
            except OSError:
                continue
    if folder and os.path.isdir(folder):
        walk(folder, 0)
    return best[".mkv"][1] or best[".mp4"][1]


def _conf_value(value):
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def write_settings(cfg_dir, settings):
    """Save the look, keeping the file's other options (arabic=no) as they are.
    Returns False when it can't be written."""
    if not cfg_dir:
        return False
    settings = clean(settings)
    kept = []
    for line in _read_lines(cfg_dir):
        key = line.strip().partition("=")[0].strip()
        if key in DEFAULTS or key in REMOVED or line.startswith("# Written by Auto Episodes Downloader"):
            continue
        kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    lines = ["# Written by Auto Episodes Downloader (Video Player tab): subtitle style."] + \
        [f"{key}={_conf_value(settings[key])}" for key in DEFAULTS]
    path = os.path.join(cfg_dir, SETTINGS_FILE)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(kept + ([""] if kept else []) + lines) + "\n")
    except OSError:
        return False
    return True
