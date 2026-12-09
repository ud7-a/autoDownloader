"""Names shared by the engine, the Downloader and the disk check, so they always
agree on where an anime's episodes live and what counts as a video."""

VIDEO_EXTENSIONS = (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".ts")


def safe_folder_name(name):
    """A profile/anime name as a Windows folder name (characters Windows forbids
    removed). This is the per-anime folder inside the download folder.

    Control characters go too (a tab in a scraped title: WinError 123), and so do
    trailing dots and spaces, which Windows drops by itself: "Gintama." was
    created as "Gintama", another profile's folder (2026-12-09)."""
    kept = "".join(c for c in (name or "") if c not in r'\/:*?"<>|' and ord(c) >= 32)
    # Spaces inside are left as they are: existing folders were named with them.
    return kept.strip().rstrip(". ")
