"""A torrent release's name in plain words, for the release picker
(ui/release_picker.py) and the Downloader's status line (core/torrent_engine.py).

A release's name is the group's shorthand ("[Flugel] Kaguya-sama wa
Kokurasetai - S01E05v2 (BD 1080p HEVC) [28A996D7].mkv"). Every release is the
same episode of the same show, so the plain name says what differs: where the
video comes from and who made it ("Blu-ray by Flugel, fixed version").
"""

import re

_SERVICES = (("CR", "Crunchyroll"), ("Crunchyroll", "Crunchyroll"), ("AMZN", "Amazon"),
             ("NF", "Netflix"), ("DSNP", "Disney+"), ("HIDIVE", "HIDIVE"), ("HIDI", "HIDIVE"),
             ("B-Global", "Bilibili"), ("Bilibili", "Bilibili"), ("BILIBILI", "Bilibili"),
             ("BILI", "Bilibili"), ("IQIYI", "iQIYI"), ("ADN", "ADN"), ("ABEMA", "Abema"),
             ("BAHA", "Bahamut"))
# Groups that only release the streaming services' video, whatever their names say.
WEB_GROUPS = ("SubsPlease", "Erai-raws", "HorribleSubs", "ToonsHub", "VARYG", "Tsundere-Raws",
              "ASW", "Yameii")
# Underscores separate words in some names ("_BD1080p_"), so no \b here.
_BLURAY = re.compile(r"(?<![A-Za-z0-9])(?:BDRip|BluRay|Blu-ray|BDMV|BD)(?![A-Za-z])", re.IGNORECASE)
_WEB = re.compile(r"(?<![A-Za-z0-9])WEB(?:[ .-]?(?:DL|Rip))?(?![A-Za-z])", re.IGNORECASE)
_TV = re.compile(r"(?<![A-Za-z0-9])(?:HDTV|TVRip)(?![A-Za-z])", re.IGNORECASE)


def source_words(text, group=""):
    """Where the video comes from, in words: "Blu-ray", "Untouched Blu-ray",
    "Crunchyroll stream", "Streaming copy", "TV recording", or "" when the name
    doesn't say."""
    if _BLURAY.search(text):
        return "Untouched Blu-ray" if re.search(r"\bremux\b", text, re.IGNORECASE) else "Blu-ray"
    service = next((name for tag, name in _SERVICES
                    if re.search(rf"(?<![A-Za-z]){re.escape(tag)}(?![A-Za-z])", text)), "")
    if service:
        return f"{service} stream"
    if _WEB.search(text) or group in WEB_GROUPS:
        return "Streaming copy"
    if _TV.search(text):
        return "TV recording"
    return ""


def readable_title(r):
    """'Blu-ray by Flugel, fixed version', 'Crunchyroll stream by Erai-raws',
    'Release by Judas'. The season pack's name counts for its source."""
    title, group = r.get("title") or "", (r.get("group") or "").strip()
    source = source_words(f"{title} {r.get('pack') or ''}", group)
    if source and group:
        head = f"{source} by {group}"
    else:
        head = source or (f"Release by {group}" if group else "Unnamed release")
    extras = []
    if re.search(r"(?<=\d)v[2-9]\b", title, re.IGNORECASE):
        extras.append("fixed version")
    if re.search(r"\buncensored\b", title, re.IGNORECASE):
        extras.append("uncensored")
    return head + "".join(f", {e}" for e in extras)


def speed_words(seeders):
    """How fast a torrent will come, from how many people share it."""
    if seeders >= 50:
        return "Fast download"
    if seeders >= 10:
        return "Good speed"
    if seeders >= 3:
        return "Slow download"
    return "Very slow download"


def usual_speed(speeds):
    """The middle one of the last torrents' speeds (bytes per second), or 0."""
    good = sorted(s for s in speeds or () if isinstance(s, (int, float)) and s > 0)
    return good[len(good) // 2] if good else 0


def time_words(size, seeders, speed):
    """'About 25 min': an episode of `size` bytes at `speed`, the usual one here
    (usual_speed). In words (speed_words) before any torrent has been measured,
    and for one few people share, whose speed is theirs and not this PC's."""
    if not size or not speed or seeders < 10:
        return speed_words(seeders)
    minutes = size / speed / 60
    if minutes < 1:
        return "Under a minute"
    if minutes < 10:
        return f"About {round(minutes)} min"
    minutes = 5 * round(minutes / 5) if minutes < 57.5 else 10 * round(minutes / 10)
    if minutes < 60:
        return f"About {minutes} min"
    return f"About {minutes // 60} h" + (f" {minutes % 60} min" if minutes % 60 else "")


def status_words(r):
    """The Downloader's status line for a release being downloaded:
    'Blu-ray by Flugel, fixed version, 1080p'."""
    return ", ".join(p for p in (readable_title(r), r.get("res")) if p)


_AUDIO_TAG = re.compile(r"[\[\(][^\]\)]*\b(?:dual|multi)[ ._-]?audio\b[^\]\)]*[\]\)]|"
                        r"\b(?:dual|multi)[ ._-]?audio\b", re.IGNORECASE)


def without_audio(title):
    """A release or pack title without its audio-track tags ("[Dual Audio]", "(Dual
    Audio 10bit BD1080p)"): the player starts on Japanese, so they're noise."""
    text = re.sub(r"([._-])[._-]+", r"\1", _AUDIO_TAG.sub("", title or ""))   # Show.10-Bit..FLAC
    return re.sub(r"\s{2,}", " ", text).strip()
