"""Covers for Downloader profiles that are neither in the Library nor followed.

The Downloader's carousel took covers only from the Library and the Watchlist,
so a profile made from Search and never followed (One Piece, Tensei Shitara Ken
Deshita here) showed the empty tile. Those get their cover from AniList (no
key), looked up by the profile's name, kept in APP_DIR/profile_covers. A lookup
that finds nothing is tried again after a day, not on every visit.
"""

import hashlib
import json
import os
import time

from utils.config import APP_DIR

FOLDER = os.path.join(APP_DIR, "profile_covers")
ANILIST_URL = "https://graphql.anilist.co"
RETRY_SECONDS = 24 * 3600
_QUERY = "query ($s: String) { Media(search: $s, type: ANIME) { coverImage { extraLarge large } } }"


def _stem(profile):
    return os.path.join(FOLDER, hashlib.md5(profile.encode("utf-8", "replace")).hexdigest()[:16])


def cached(profile):
    """The profile's saved cover, or ""."""
    path = _stem(profile) + ".img"
    return path if os.path.exists(path) else ""


def wanted(profile, now=None):
    """True when `profile` has no saved cover and wasn't looked up in the last day."""
    if not profile or cached(profile):
        return False
    try:
        tried = os.path.getmtime(_stem(profile) + ".none")
    except OSError:
        return True
    return (now or time.time()) - tried >= RETRY_SECONDS


def cover_url(names, request):
    """AniList's cover for the first of `names` it knows (each as it is, then
    without its season words), or ""."""
    from utils.arabic_subs import SubsError, subdl_names
    for name in subdl_names(names):
        body = json.dumps({"query": _QUERY, "variables": {"s": name}}).encode("utf-8")
        try:
            raw = request(ANILIST_URL, data=body, headers={"Content-Type": "application/json",
                                                           "Accept": "application/json"})
            image = json.loads(raw.decode("utf-8"))["data"]["Media"]["coverImage"]
        except (SubsError, ValueError, KeyError, TypeError, AttributeError):
            continue
        url = (image or {}).get("extraLarge") or (image or {}).get("large")
        if url:
            return url
    return ""


def fetch(profile, names=None, request=None):
    """Look `profile`'s cover up and save it. Returns its path, or "" (then it
    isn't asked for again until RETRY_SECONDS have passed)."""
    from utils.arabic_subs import SubsError, _request
    request = request or _request
    stem = _stem(profile)
    os.makedirs(FOLDER, exist_ok=True)
    url = cover_url(names or [profile], request)
    data = b""
    if url:
        try:
            data = request(url)
        except SubsError:
            data = b""
    if len(data) < 512:                         # nothing, or not an image
        with open(stem + ".none", "w", encoding="utf-8") as f:
            f.write(url)
        return ""
    tmp = stem + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, stem + ".img")
    try:
        os.remove(stem + ".none")
    except OSError:
        pass
    return stem + ".img"
