"""Arabic subtitles for a torrent episode (core/torrent_engine.py).

In order:
  1. the file already has an Arabic track (Erai-raws' MultiSub releases carry
     Crunchyroll's): nothing to do -- mpv.net picks it (slang in mpv.conf);
  2. SubDL (a human translation, needs a free SubDL API key): its subtitle is
     lined up with the release's own English track -- same lines at the same
     moments, shifted by one offset -- and used only when most lines agree. The
     episode's sound then checks it, and stands in for an English track the
     release doesn't have (utils/sub_timing.py);
  3. DeepL (machine translation, needs a DeepL API key): the release's English
     track translated line by line, so it is always in sync.
The result is saved in a "Subtitles" folder inside the anime's folder, as
"<video name>.ar.ass" / ".ar.srt"; mpv.net loads it from there through the
app's aed-subs.lua.

Matroska is read here directly (tracks and subtitle blocks only; video and audio
blocks are skipped over), so nothing needs installing.
"""

import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from utils.config import APP_VERSION

TIMEOUT = 30
SUBDL_URL = "https://api.subdl.com/api/v1/subtitles"
SUBDL_DOWNLOAD = "https://dl.subdl.com"
SUBDL_TRIES = 3              # SubDL subtitles tried per episode
ALIGN_TOLERANCE = 0.4        # s: a line "agrees" when it starts this close to an English one
ALIGN_NEEDED = 0.6           # share of lines that must agree after the shift
# A SubDL subtitle that doesn't fit with one shift (made for a release with a
# different cut, frame rate, or so many sign/karaoke lines that the shift vote
# goes wrong) is re-timed by alass against the English track, then kept only
# if it covers this share of the English lines. Measured 2026-11-28 on the
# library's episodes: right subtitles 0.85-1.00 after alass (a real Black
# Clover fansub, a +6 s cut, a 25 fps release), wrong episode / show 0.21-0.26.
ALASS_NEEDED = 0.7
ALASS_MIN_LINES = 20         # fewer English lines: too few to tell a fit from luck
ALASS_TIMEOUT = 60
DEEPL_BATCH = 50             # lines per DeepL request

ARABIC_CODES = ("ar", "ara", "arb")


class SubsError(Exception):
    """SubDL or DeepL couldn't be reached, refused the key, or ran out of quota."""


# ------------------------------------------------------------------ Matroska

_SEGMENT, _INFO, _SCALE = 0x18538067, 0x1549A966, 0x2AD7B1
_TRACKS, _ENTRY, _NUMBER, _TYPE, _CODEC = 0x1654AE6B, 0xAE, 0xD7, 0x83, 0x86
_LANG, _LANG_BCP, _NAME, _PRIVATE = 0x22B59C, 0x22B59D, 0x536E, 0x63A2
_CLUSTER, _TIMESTAMP, _SIMPLE, _GROUP, _BLOCK, _DURATION = 0x1F43B675, 0xE7, 0xA3, 0xA0, 0xA1, 0x9B
_TOP = {0x114D9B74, _INFO, _TRACKS, 0x1C53BB6B, _CLUSTER, 0x1941A469, 0x1043A770, 0x1254C367}
_SUBTITLE_TYPE = 17


def _vint(f, is_id):
    from utils.library_scan import _ebml_vint
    return _ebml_vint(f, is_id)


def _children(f, start, end):
    """(id, body start, size, unknown) of each element between start and end."""
    pos = start
    while pos < end:
        f.seek(pos)
        try:
            eid, _ = _vint(f, True)
            size, unknown = _vint(f, False)
        except (EOFError, ValueError):
            return
        body = f.tell()
        yield eid, body, size, unknown
        if unknown:
            return
        pos = body + size


def _uint(raw):
    return int.from_bytes(raw, "big") if raw else 0


def _segment(f):
    """(body start, end) of the file's Segment, or None for a non-Matroska file."""
    size = os.fstat(f.fileno()).st_size
    if _vint(f, True)[0] != 0x1A45DFA3:
        return None
    head, _ = _vint(f, False)
    f.seek(head, 1)
    if _vint(f, True)[0] != _SEGMENT:
        return None
    seg, unknown = _vint(f, False)
    body = f.tell()
    return body, size if unknown else min(size, body + seg)


def _read_tracks(f, body, size):
    tracks = []
    for eid, b, s, _u in _children(f, body, body + size):
        if eid != _ENTRY:
            continue
        t = {"number": 0, "type": 0, "codec": "", "lang": "eng", "name": "", "private": b""}
        for cid, cb, cs, _cu in _children(f, b, b + s):
            f.seek(cb)
            raw = f.read(min(cs, 1 << 20))
            if cid == _NUMBER:
                t["number"] = _uint(raw)
            elif cid == _TYPE:
                t["type"] = _uint(raw)
            elif cid == _CODEC:
                t["codec"] = raw.decode("ascii", "replace").rstrip("\0")
            elif cid == _LANG:
                t["lang"] = raw.decode("ascii", "replace").rstrip("\0")
            elif cid == _LANG_BCP:
                t["lang"] = raw.decode("ascii", "replace").rstrip("\0").split("-")[0]
            elif cid == _NAME:
                t["name"] = raw.decode("utf-8", "replace").rstrip("\0")
            elif cid == _PRIVATE:
                t["private"] = raw
        tracks.append(t)
    return tracks


def subtitle_tracks(path):
    """[{"number", "codec", "lang", "name", "private"}] for a Matroska file's
    subtitle tracks ([] for anything else)."""
    try:
        with open(path, "rb") as f:
            seg = _segment(f)
            if not seg:
                return []
            for eid, body, size, unknown in _children(f, *seg):
                if eid == _TRACKS and not unknown:
                    return [t for t in _read_tracks(f, body, size) if t["type"] == _SUBTITLE_TYPE]
                if eid == _CLUSTER:
                    break
    except (OSError, EOFError, ValueError):
        pass
    return []


def is_arabic(track):
    return (track.get("lang") or "").lower() in ARABIC_CODES or "arab" in (track.get("name") or "").lower()


def _block(f, body, size, wanted):
    """(track, relative timestamp, data) of a (Simple)Block, data only for `wanted`."""
    f.seek(body)
    number, _ = _vint(f, False)
    if number != wanted:
        return number, 0, None
    head = f.read(3)
    rel = int.from_bytes(head[:2], "big", signed=True)
    data = f.read(size - (f.tell() - body))
    return number, rel, data


def extract_track(path, number):
    """[(start s, end s, payload text)] of one subtitle track, in file order."""
    cues = []
    with open(path, "rb") as f:
        seg = _segment(f)
        if not seg:
            return cues
        scale = 1_000_000
        for eid, body, size, unknown in _children(f, *seg):
            if eid == _INFO and not unknown:
                for cid, cb, cs, _u in _children(f, body, body + size):
                    if cid == _SCALE:
                        f.seek(cb)
                        scale = _uint(f.read(cs)) or scale
            if eid != _CLUSTER:
                continue
            end = seg[1] if unknown else body + size
            cluster_ts = 0
            for cid, cb, cs, cu in _children(f, body, end):
                if cid in _TOP:
                    break                       # an unknown-size cluster ended
                if cid == _TIMESTAMP:
                    f.seek(cb)
                    cluster_ts = _uint(f.read(cs))
                elif cid == _SIMPLE:
                    _n, rel, data = _block(f, cb, cs, number)
                    if data is not None:
                        cues.append([(cluster_ts + rel) * scale / 1e9, None, data])
                elif cid == _GROUP:
                    data, rel, duration = None, 0, None
                    for gid, gb, gs, _gu in _children(f, cb, cb + cs):
                        if gid == _BLOCK:
                            _n, rel, data = _block(f, gb, gs, number)
                        elif gid == _DURATION:
                            f.seek(gb)
                            duration = _uint(f.read(gs))
                    if data is not None:
                        start = (cluster_ts + rel) * scale / 1e9
                        end_s = start + duration * scale / 1e9 if duration is not None else None
                        cues.append([start, end_s, data])
                if cu:
                    break
    for c in cues:
        if c[1] is None:
            c[1] = c[0] + 3.0
    return [(s, e, d.decode("utf-8", "replace")) for s, e, d in cues]


# ------------------------------------------------------------------ ASS / SRT text

def _ass_time(t):
    t = max(0.0, t)
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _srt_time(t):
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def track_to_ass(track, cues):
    """A whole .ass file from a Matroska ASS track (header in CodecPrivate; each
    block is "ReadOrder,Layer,Style,Name,MarginL,MarginR,MarginV,Effect,Text")."""
    header = track["private"].decode("utf-8", "replace").rstrip()
    if "[Events]" not in header:
        header += "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
    rows = []
    for start, end, payload in cues:
        parts = payload.split(",", 8)
        if len(parts) < 9:
            continue
        try:
            order = int(parts[0])
        except ValueError:
            order = len(rows)
        rows.append((order, "Dialogue: " + ",".join(
            [parts[1], _ass_time(start), _ass_time(end)] + parts[2:])))
    rows.sort()
    return header + "\n" + "\n".join(r for _o, r in rows) + "\n"


# A plain-text (SRT-style) track has no styles of its own: the ones the
# releases' own English ASS tracks use (Roboto Medium on a 640 x 360 canvas),
# so a translation from either kind looks the same in the player.
TEXT_TRACK_HEADER = (
    "[Script Info]\nScriptType: v4.00+\nPlayResX: 640\nPlayResY: 360\nScaledBorderAndShadow: yes\n"
    "WrapStyle: 0\n\n[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
    "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
    "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
    "Style: Default,Roboto Medium,28,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,"
    "0,0,1,1.3,0,2,20,20,23,1\n\n[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
_HTML_TAG = re.compile(r"</?([a-zA-Z]+)[^>]*>")


def _text_cue(payload):
    """One SRT-style cue as ASS text: line breaks as \\N, <i>/<b>/<u> as ASS
    tags, any other markup (<font ...>) dropped."""
    def tag(m):
        name = m.group(1).lower()
        if name not in ("i", "b", "u"):
            return ""
        return "{\\%s%d}" % (name, 0 if m.group(0).startswith("</") else 1)
    text = _HTML_TAG.sub(tag, payload.replace("\r\n", "\n").replace("\r", "\n").strip())
    return text.replace("\n", "\\N")


def text_track_to_ass(cues):
    """A whole .ass file from a Matroska plain-text track (S_TEXT/UTF8: each
    block is the cue's text, as in an .srt)."""
    rows = [f"Dialogue: 0,{_ass_time(s)},{_ass_time(e)},Default,,0,0,0,,{_text_cue(p)}"
            for s, e, p in sorted(cues, key=lambda c: c[0]) if p.strip()]
    return TEXT_TRACK_HEADER + "\n".join(rows) + "\n"


_ASS_LINE = re.compile(r"^Dialogue:\s*([^,]*),(\d+:\d\d:\d\d[.:]\d\d),(\d+:\d\d:\d\d[.:]\d\d),(.*)$")
_SRT_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})")


def _parse_ass_time(s):
    h, m, rest = s.split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest.replace(":", "."))


def starts(text):
    """Every line's start time (s) in an .ass or .srt text, sorted."""
    out = []
    for line in text.splitlines():
        m = _ASS_LINE.match(line.strip())
        if m:
            out.append(_parse_ass_time(m.group(2)))
            continue
        m = _SRT_TIME.search(line)
        if m:
            h, mi, s, ms = m.group(1, 2, 3, 4)
            out.append(int(h) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000)
    return sorted(out)


def _srt_span(m):
    """(start, end) s of a _SRT_TIME match. The digits are kept as text until
    here: ",070" is 70 ms, and as the number 70 it was once read as 700."""
    h, mi, s, ms, h2, mi2, s2, ms2 = m.groups()
    return (int(h) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000,
            int(h2) * 3600 + int(mi2) * 60 + int(s2) + int(ms2.ljust(3, "0")) / 1000)


def timed_lines(text):
    """[(start, end, style)] of an .ass or .srt text's lines ("" for .srt), as they come."""
    out = []
    for line in text.splitlines():
        m = _ASS_LINE.match(line.strip())
        if m:
            out.append((_parse_ass_time(m.group(2)), _parse_ass_time(m.group(3)), m.group(4).split(",")[0]))
            continue
        m = _SRT_TIME.search(line)
        if m:
            out.append((*_srt_span(m), ""))
    return out


def shift(text, offset):
    """The same .ass / .srt text with every time moved by `offset` seconds."""
    return move(text, [(0.0, offset)])


def move(text, pieces):
    """The same .ass / .srt text with each line moved by its piece's seconds:
    [(from, offset)], a piece holding for the lines starting at `from` or later."""
    if not any(offset for _at, offset in pieces):
        return text

    def offset_at(start):
        return [offset for at, offset in pieces if at <= start + 0.005 or at <= 0][-1]

    def ass(m):
        offset = offset_at(_parse_ass_time(m.group(2)))
        return (f"Dialogue: {m.group(1)},{_ass_time(_parse_ass_time(m.group(2)) + offset)},"
                f"{_ass_time(_parse_ass_time(m.group(3)) + offset)},{m.group(4)}")

    def srt(m):
        a, b = _srt_span(m)
        offset = offset_at(a)
        return f"{_srt_time(a + offset)} --> {_srt_time(b + offset)}"
    lines = []
    for line in text.splitlines():
        if _ASS_LINE.match(line.strip()):
            line = _ASS_LINE.sub(ass, line.strip())
        else:
            line = _SRT_TIME.sub(srt, line)
        lines.append(line)
    return "\n".join(lines) + "\n"


def best_offset(reference, candidate):
    """(offset s, share of candidate lines that then start within ALIGN_TOLERANCE
    of a reference line). The offset is the most common gap between the two
    timelines, so a subtitle made for a release with a different intro still fits."""
    if not reference or not candidate:
        return 0.0, 0.0
    votes = {}
    for c in candidate:
        for r in reference:
            d = r - c
            if -600 <= d <= 600:
                k = round(d * 5) / 5            # 0.2 s bins
                votes[k] = votes.get(k, 0) + 1
    if not votes:
        return 0.0, 0.0
    offset = max(votes, key=lambda k: (votes[k], -abs(k)))
    import bisect
    from statistics import median

    def gaps(offset):
        """From each line, moved by `offset`, to the reference line it starts with."""
        out = []
        for c in candidate:
            t = c + offset
            i = bisect.bisect_left(reference, t)
            near = min((reference[j] - t for j in (i - 1, i) if 0 <= j < len(reference)), key=abs)
            if abs(near) <= ALIGN_TOLERANCE:
                out.append(near)
        return out
    # The bins are 0.2 s wide: the lines that agree say where in it.
    offset = round(offset + median(gaps(offset) or [0.0]), 2)
    return offset, len(gaps(offset)) / len(candidate)


def coverage(reference, candidate):
    """Share of the `reference` (English) lines that have a `candidate` line
    starting within ALIGN_TOLERANCE. Extra lines in the candidate -- signs,
    karaoke -- don't lower it, as they do best_offset()'s share."""
    if not reference:
        return 0.0
    import bisect
    cand = sorted(candidate)
    hit = 0
    for r in reference:
        i = bisect.bisect_left(cand, r - ALIGN_TOLERANCE)
        if i < len(cand) and abs(cand[i] - r) <= ALIGN_TOLERANCE:
            hit += 1
    return hit / len(reference)


def _times_srt(ass_text):
    """An .srt of just the timings of `ass_text`'s lines, for alass's reference
    (it only reads times; our track_to_ass output can put an [Aegisub Extradata]
    section where alass's parser stops)."""
    cues = []
    for line in ass_text.splitlines():
        m = _ASS_LINE.match(line.strip())
        if m:
            cues.append((_parse_ass_time(m.group(2)), _parse_ass_time(m.group(3))))
    return "\n".join(f"{n}\n{_srt_time(a)} --> {_srt_time(b)}\nx\n"
                     for n, (a, b) in enumerate(sorted(cues), 1))


def alass_align(english, text, ext, exe=None):
    """`text` (an .ass / .srt subtitle) re-timed by alass to fit `english` (the
    release's own .ass track), or None when alass isn't there or fails. alass
    finds the cuts where one release differs from the other, and a different
    frame rate, instead of a single shift."""
    import subprocess
    import tempfile
    if exe is None:
        from utils import tools_manager
        from utils.config import ALASS_PATH
        exe = ALASS_PATH if tools_manager.ensure_alass() else None
    if not exe:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        ref, inc, out = (os.path.join(tmp, name) for name in ("ref.srt", "in" + ext, "out" + ext))
        with open(ref, "w", encoding="utf-8") as f:
            f.write(_times_srt(english))
        with open(inc, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            done = subprocess.run([exe, "--encoding-ref", "utf-8", "--encoding-inc", "utf-8", ref, inc, out],
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=ALASS_TIMEOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode != 0 or not os.path.isfile(out):
            return None
        try:
            with open(out, "rb") as f:
                return decode_text(f.read())
        except OSError:
            return None


def decode_text(raw):
    for enc in ("utf-8-sig", "utf-16"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1256", "replace")          # Arabic Windows


# ------------------------------------------------------------------ network

def _request(url, data=None, headers=None, timeout=TIMEOUT):
    req = urllib.request.Request(url, data=data, headers=dict(
        {"User-Agent": f"AutoEpisodesDownloader/{APP_VERSION}"}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        raise SubsError(f"HTTP {e.code}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise SubsError(type(e).__name__) from e


def subdl_search(key, name, season, ep, request=_request, film=False):
    """SubDL's Arabic subtitles for one episode, or a film: [{"release", "url"}]."""
    which = {"type": "movie"} if film else {"type": "tv", "season_number": season, "episode_number": ep}
    q = urllib.parse.urlencode({"api_key": key, "film_name": name, **which,
                                "languages": "AR", "subs_per_page": 30})
    try:
        data = json.loads(request(f"{SUBDL_URL}?{q}").decode("utf-8"))
    except ValueError as e:
        raise SubsError("SubDL answered with something unreadable") from e
    out = []
    for s in data.get("subtitles") or []:
        if not isinstance(s, dict) or not s.get("url"):
            continue
        if s.get("episode") not in (None, ep) and not s.get("full_season"):
            continue
        out.append({"release": s.get("release_name") or s.get("name") or "",
                    "url": SUBDL_DOWNLOAD + s["url"] if s["url"].startswith("/") else s["url"]})
    return out


_EP_IN_NAME = r"(?:\bE|\bEP?\s*|\s-\s|\[|\s)0*{ep}(?!\d)"


ZIP_MAX = 20 * 1024 * 1024           # a subtitle zip is a few KB; anything this big is not one
SUBTITLE_MAX = 10 * 1024 * 1024      # one subtitle file, unpacked


def subtitle_from_zip(raw, ep):
    """(text, ".ass" | ".srt") of the subtitle for episode `ep` in SubDL's zip.
    None for a zip or a file inside it too big to be a subtitle (a "zip bomb"
    unpacks to gigabytes), so it is never unpacked into memory."""
    if len(raw) > ZIP_MAX:
        return None
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        return None
    files = [n for n in z.namelist() if n.lower().endswith((".ass", ".ssa", ".srt"))
             and z.getinfo(n).file_size <= SUBTITLE_MAX]
    if len(files) > 1:
        files = [n for n in files if re.search(_EP_IN_NAME.format(ep=ep), os.path.basename(n),
                                               re.IGNORECASE)] or []
    if not files:
        return None
    name = files[0]
    ext = ".srt" if name.lower().endswith(".srt") else ".ass"
    return decode_text(z.read(name)), ext


def deepl_translate(key, lines, request=_request):
    """The lines in Arabic. DeepL Free keys end in ":fx"."""
    host = "api-free.deepl.com" if key.strip().endswith(":fx") else "api.deepl.com"
    out = []
    for i in range(0, len(lines), DEEPL_BATCH):
        body = json.dumps({"text": lines[i:i + DEEPL_BATCH], "source_lang": "EN",
                           "target_lang": "AR"}).encode("utf-8")
        raw = request(f"https://{host}/v2/translate", data=body, headers={
            "Authorization": f"DeepL-Auth-Key {key.strip()}", "Content-Type": "application/json"})
        try:
            got = [t["text"] for t in json.loads(raw.decode("utf-8"))["translations"]]
        except (ValueError, KeyError, TypeError) as e:
            raise SubsError("DeepL answered with something unreadable") from e
        if len(got) != len(lines[i:i + DEEPL_BATCH]):
            raise SubsError("DeepL returned a different number of lines")
        out.extend(got)
    return out


MACHINE_MARK = "; Machine translation ("
MACHINE_NOTE = MACHINE_MARK + "Gemini): replaced when SubDL has a human one."
# Files from before Google Translate was removed carry "(Google Translate)":
# machine_engine() still calls them "google", so Gemini redoes them.

# Gemini (a free AI Studio key): the whole episode in one request, so a line is
# translated knowing the scene, not word for word.
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# Tried in order; the next when one is busy (503, a timeout) or out of free quota (429).
# Each with a small thinking budget: enough to keep track of who is speaking
# (Fran's lines in the feminine) without open-ended thinking, which under load
# took 73 s or didn't answer within 5 min (2026-11-26).
# Exact model names, never "-latest" or a retired one: by 2026-12-16 Google
# answered "gemini-2.5-flash" and "gemini-flash-lite-latest" with 3.5 Flash-Lite,
# overloaded all day, and "gemini-flash-latest" with a model that never answered
# within 120 s -- every episode failed. Tensei Shitara Ken Deshita II Ep12 that
# day: 3.8 Flash 54 s, 3.5 Flash 32 s, 3.7 Flash 89 s, every line translated.
# Numbered lines keep a dropped line from shifting the rest.
GEMINI_THINKING = 1024       # tokens; 0 measured ~35 s an episode but lost speakers' gender
GEMINI_MODELS = (("gemini-3.8-flash", {"thinkingBudget": GEMINI_THINKING}),
                 ("gemini-3.5-flash", {"thinkingBudget": GEMINI_THINKING}),
                 ("gemini-3.7-flash", {"thinkingBudget": GEMINI_THINKING}))
GEMINI_BUSY = ("HTTP 429", "HTTP 500", "HTTP 503", "HTTP 504", "TimeoutError", "URLError")
# Every model busy (503 "high demand", 500/504, too slow): asked again after
# each of these waits, in seconds. Not for 429 (the day's free quota is used up)
# nor URLError (offline): waiting doesn't change those. A busy spike passes in a
# minute or two: Ep 11 failed on all three models, then went through 90 s later
# (2026-12-09). No retry starts past GEMINI_RETRY_BUDGET since the first try --
# three models timing out already took six minutes.
GEMINI_RETRY_WAITS = (30, 60)
GEMINI_OVERLOADED = ("HTTP 500", "HTTP 503", "HTTP 504", "TimeoutError")
GEMINI_RETRY_BUDGET = 240
GEMINI_BATCH = 600           # lines per request; an episode is 300-450
# Per model: a stuck one gives way instead of holding the run. An episode with
# speaker labels measured 45-60 s (2026-11-27).
GEMINI_TIMEOUT = 120
GEMINI_MISSING_MAX = 0.25    # more lines missing than this: the answer is not trusted at all
GEMINI_PROMPT = (
    "You translate English anime subtitles into Arabic for Arabic-speaking viewers, the way a "
    "good fansub team would. Write natural, fluent Modern Standard Arabic, not a word-for-word "
    "translation: keep each line's meaning, tone and emotion, and use the surrounding lines to "
    "understand who is speaking and what is happening. Keep names of characters, places, skills "
    "and ranks consistent, written in Arabic letters. Idioms, jokes and slang get an Arabic "
    "equivalent. Keep lines short enough to read on screen.\n"
    "You get a JSON array of numbered lines, each \"number: English\". Return a JSON array with "
    "one \"number: speaker > listener | Arabic\" for every input line, starting with the same "
    "number in Western digits -- never merge, split or skip lines. A line may contain \\n line "
    "breaks; keep a break where the Arabic line needs one. Song lyrics and signs are translated "
    "too.\n"
    "Arabic marks gender where English doesn't, and English subtitles don't say who is talking. "
    "So before each Arabic line write who says it and who it is said to, in English: names from "
    "the character list when there is one, else a short description (\"Ray > Stella\", \"Nate > "
    "teacher (f)\", \"Lydia > students\", \"Olivia > self\"). This label is removed afterwards; "
    "it decides the Arabic: a girl speaking of herself uses feminine adjectives and participles "
    "(أنا سعيدة، لستُ جيدةً، سأكون موجزةً); a girl spoken to gets feminine forms (ماذا ستفعلين؟ "
    "اخرسي! أنتِ محقة); one person spoken to is singular, not plural. A singular \"they\" about "
    "one unknown person stays singular in Arabic (طوله، يمشي); a group of only girls takes the "
    "feminine plural.")
_CAST_MAX = 40               # characters named to Gemini
ANILIST_URL = "https://graphql.anilist.co"
_ANILIST_QUERY = (
    "query ($s: String) { Media(search: $s, type: ANIME) { characters(sort: [ROLE, RELEVANCE], "
    "perPage: 50) { edges { node { name { full alternative } gender } } } } }")
_NUMBERED = re.compile(r"^\s*([0-9\u0660-\u0669\u06f0-\u06f9]+)\s*[:.\-]\s?(.*)$", re.DOTALL)
_DIGITS = str.maketrans("\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"
                        "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9", "01234567890123456789")


def anime_cast(names, request=_request):
    """["Ray White: male (also Lily White)", ...] for the show, from AniList (no
    key), so Gemini knows each character's gender -- English subtitles rarely
    name the speaker. Tries each name, then without its season words (AniList
    finds "Tensei Shitara Ken Deshita" but not "... II"). [] when AniList can't
    be reached or doesn't know the show: the translation goes on without it."""
    for name in subdl_names(names):
        body = json.dumps({"query": _ANILIST_QUERY, "variables": {"s": name}}).encode("utf-8")
        try:
            raw = request(ANILIST_URL, data=body, headers={
                "Content-Type": "application/json", "Accept": "application/json"})
            edges = json.loads(raw.decode("utf-8"))["data"]["Media"]["characters"]["edges"]
        except (SubsError, ValueError, KeyError, TypeError, AttributeError):
            continue
        cast = []
        for edge in edges:
            try:
                node = edge["node"]
                gender = (node.get("gender") or "").lower()
                full = node["name"]["full"]
            except (KeyError, TypeError, AttributeError):
                continue
            if gender not in ("male", "female") or not full:
                continue
            alt = [a for a in (node["name"].get("alternative") or []) if a and a != full][:2]
            cast.append(f"{full}: {gender}" + (f" (also {', '.join(alt)})" if alt else ""))
        if cast:
            return cast[:_CAST_MAX]
    return []


def gemini_translate(key, lines, title="", request=_request, models=GEMINI_MODELS,
                     fill=None, cast=(), status=lambda text: None, wait=None):
    """The lines in Arabic from Gemini, GEMINI_BATCH lines per request. Lines go
    out numbered and come back by number, so one Gemini skips is put back in
    its place by `fill` ([str] -> [str]; by default Gemini asked again for just
    those lines, see _gemini_fill) instead of shifting every line after it. A
    model that is busy, too slow or out of free quota gives way to the next
    one. `cast` (anime_cast()) tells it who is male and who is female; Gemini
    names each line's speaker and listener before translating it, so the
    Arabic gets their gender right (a girl told "اخرسي", not "اخرس"), and the
    label is dropped. Every model overloaded: asked again a little later
    (_gemini_ask; `status` says so, `wait`: tests)."""
    out = []
    for i in range(0, len(lines), GEMINI_BATCH):
        batch = lines[i:i + GEMINI_BATCH]
        context = f"These are the subtitles of {title}.\n" if title else ""
        if cast:
            context += "Characters and their gender:\n" + "\n".join(cast) + "\n"
        numbered = [f"{n}: {line}" for n, line in enumerate(batch, 1)]
        got = _gemini_ask(key, GEMINI_PROMPT, context + json.dumps(numbered, ensure_ascii=False),
                          request, models, size=len(batch), status=status, wait=wait)
        missing = [n for n in range(1, len(batch) + 1) if not got.get(n, "").strip()]
        if len(missing) > GEMINI_MISSING_MAX * len(batch):
            raise SubsError(f"Gemini left out {len(missing)} of {len(batch)} lines")
        if missing:
            lines_missing = [batch[n - 1] for n in missing]
            filled = (fill(lines_missing) if fill else
                      _gemini_fill(key, lines_missing, context, request, models, status, wait))
            for n, ar in zip(missing, filled):
                got[n] = ar
        out.extend(got[n] for n in range(1, len(batch) + 1))
    return out


def _gemini_fill(key, lines, context, request, models, status=lambda text: None, wait=None):
    """The lines Gemini left out of its answer, asked for again on their own.
    A line it leaves out a second time (or every line, when Gemini can't be
    reached now) stays in English: better than a gap or a shifted line."""
    numbered = [f"{n}: {line}" for n, line in enumerate(lines, 1)]
    try:
        got = _gemini_ask(key, GEMINI_PROMPT, context + json.dumps(numbered, ensure_ascii=False),
                          request, models, size=len(lines), status=status, wait=wait)
    except SubsError:
        got = {}
    return [got.get(n, "").strip() or line for n, line in enumerate(lines, 1)]


_LABEL = re.compile(r"\|?[ \t]*\b[A-Za-z][^|\n>]{0,59}>[^|\n]{1,60}\|")


def _speaker_label(text):
    """A translated line without its "speaker > listener |" labels. A line two
    people speak gets one label per part -- on its own line ("- A > B | ...\\n-
    B > A | ...") or run together ("A > B | ... | B > A | ...") -- and comes
    back as the usual "- ...\\n- ..."."""
    labels = list(_LABEL.finditer(text))
    if not labels:
        return text
    pieces, last = [], 0
    for m in labels:
        pieces.append(text[last:m.start()])
        last = m.end()
    pieces.append(text[last:])
    head = pieces[0].strip()
    if len(labels) == 1 and head in ("", "-"):     # one speaker: just drop the label
        rest = pieces[1].strip(" \t")
        return rest if head == "" or rest.startswith("-") else "- " + rest
    parts = [re.sub(r"^-[ \t]*", "", p.strip(" \t\n|")) for p in pieces]
    return "\n".join("- " + p for p in parts if p)


def _gemini_ask(key, prompt, text, request, models, size, status=lambda text: None,
                wait=None, clock=time.monotonic):
    """{number: Arabic} from Gemini's JSON array of "number: speaker > listener
    | Arabic" for `size` lines. A model that is busy, too slow or out of free
    quota gives way to the next one, and so does an answer out of step: one
    whose last lines are missing has usually skipped a line somewhere and
    numbered every line after it one too low, so it can't be trusted. Every
    model overloaded: asked again after each of GEMINI_RETRY_WAITS (`status`
    says so; `wait`: tests). SubsError when no model answers."""
    wait = wait or time.sleep
    start = clock()
    waits = list(GEMINI_RETRY_WAITS)
    while True:
        try:
            return _gemini_round(key, prompt, text, request, models, size)
        except _AllBusy as busy:
            if not (busy.overloaded and waits and clock() - start + waits[0] <= GEMINI_RETRY_BUDGET):
                raise busy.error from None
            pause = waits.pop(0)
            # Not "Gemini: ..." -- check_subdl takes that for the final error.
            status(f"Gemini is busy right now; trying again in {pause} seconds...")
            wait(pause)
            status("Translating the English subtitles to Arabic (Gemini)...")


class _AllBusy(Exception):
    """No model answered, each busy, too slow or out of quota: `error` is what
    to report; `overloaded` when none of them was out of quota."""
    def __init__(self, error, overloaded):
        super().__init__(str(error))
        self.error, self.overloaded = error, overloaded


def _gemini_round(key, prompt, text, request, models, size):
    """One try of every model in turn (_gemini_ask)."""
    error = None
    overloaded = True
    for model, thinking in models:
        config = {"responseMimeType": "application/json",
                  "responseSchema": {"type": "ARRAY", "items": {"type": "STRING"}}}
        if thinking:
            config["thinkingConfig"] = thinking
        body = json.dumps({
            "system_instruction": {"parts": [{"text": prompt}]},
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": config,
        }, ensure_ascii=False).encode("utf-8")
        try:
            raw = request(GEMINI_URL.format(model=model), data=body, timeout=GEMINI_TIMEOUT,
                          headers={"x-goog-api-key": key.strip(), "Content-Type": "application/json"})
        except SubsError as e:
            error = e
            if str(e) in GEMINI_BUSY:
                overloaded = overloaded and str(e) in GEMINI_OVERLOADED
                continue                        # quota used up, overloaded or too slow: the next model
            raise
        try:
            data = json.loads(raw.decode("utf-8"))
            answer = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"]
                             if not p.get("thought"))
            got = {}
            for item in json.loads(answer):
                m = _NUMBERED.match(item) if isinstance(item, str) else None
                if m:
                    got.setdefault(int(m.group(1).translate(_DIGITS)), _speaker_label(m.group(2)))
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise SubsError("Gemini answered with something unreadable") from e
        if got and not got.get(size, "").strip():
            error = SubsError("Gemini's answer was out of step")
            continue
        return got
    if error and str(error) not in GEMINI_BUSY:
        raise error
    why = ("its free daily limit is used up" if str(error) == "HTTP 429"
           else "it is busy or too slow, try again later")
    raise _AllBusy(SubsError(f"{error}: {why}" if error else "no Gemini model"),
                   overloaded and error is not None)


def is_machine(path):
    """Is this Arabic file one of the app's machine translations?"""
    return machine_engine(path) is not None


def machine_engine(path):
    """"gemini" for the app's machine translations, "google" for one made
    before Google Translate was removed (Gemini redoes those), else None."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096).decode("utf-8", "ignore")
    except OSError:
        return None
    if MACHINE_MARK not in head:
        return None
    return "gemini" if MACHINE_MARK + "Gemini" in head else "google"


TEXT_CODECS = ("S_TEXT/UTF8", "S_TEXT/ASCII")


def english_ass(video):
    """The video's English subtitles as a whole .ass text, or None: its English
    ASS track, else its English plain-text (SRT) track, else an ASS track of
    undetermined language. Never another language's track: a release whose
    English track was SRT once had its Chinese ASS track translated instead
    (Hyouken no Majutsushi II Ep9, 2026-12-03) -- half the lines left in
    Chinese, the rest nonsense."""
    tracks = subtitle_tracks(video)

    def lang(t):
        return (t["lang"] or "").lower()

    def is_ass(t):
        return "ASS" in t["codec"].upper() or "SSA" in t["codec"].upper()

    for wanted in (lambda t: lang(t) in ("eng", "en") and is_ass(t),
                   lambda t: lang(t) in ("eng", "en") and t["codec"].upper() in TEXT_CODECS,
                   lambda t: lang(t) in ("und", "") and is_ass(t)):
        track = next((t for t in tracks if wanted(t)), None)
        if track:
            cues = extract_track(video, track["number"])
            return track_to_ass(track, cues) if is_ass(track) else text_track_to_ass(cues)
    return None


def machine_translate(video, request=_request, gemini_key="", title="", status=lambda text: None):
    """Translate `video`'s English subtitles to Arabic with Gemini and save them
    as its Arabic file, marked as a machine translation so SubDL's human one
    replaces it later. Returns (path, "gemini"), or None when there is no
    Gemini key or the video has no English subtitles. Raises SubsError when
    Gemini fails (nothing is written then)."""
    if not gemini_key:
        return None
    source = english_ass(video)
    if not source:
        return None
    cast = anime_cast([title], request) if title else []
    status("Translating the English subtitles to Arabic (Gemini)...")
    out = translate_ass(source, lambda lines: gemini_translate(gemini_key, lines, title, request,
                                                               cast=cast, status=status))
    if not out:
        return None
    note = MACHINE_NOTE
    out = re.sub(r"^\[Script Info\][^\n]*\n", lambda m: m.group(0) + note + "\n", out,
                 count=1, flags=re.MULTILINE)
    if note not in out:
        out = f"[Script Info]\n{note}\n\n" + out
    path = sidecar(video, ".ass")
    _write(path, fix_direction(out))
    return path, "gemini"


def _retire_machine(video):
    """A human subtitle is about to be saved: keep the machine translation as
    "<name>.ar.machine.ass", where mpv.net doesn't load it."""
    path = existing_sidecar(video)
    if path and is_machine(path):
        root, ext = os.path.splitext(path)
        try:
            os.replace(path, root + ".machine" + ext)
        except OSError:
            pass


_LEAD_TAGS = re.compile(r"^((?:\{[^}]*\})*)(.*)$", re.DOTALL)


def translate_ass(ass_text, translate):
    """The .ass with each line's text translated (positioning tags at its start
    kept; drawings and empty lines left alone). `translate`: [str] -> [str]."""
    lines = ass_text.splitlines()
    todo = []                                   # (line index, fields before text, lead tags)
    texts = []
    for i, line in enumerate(lines):
        if not line.startswith("Dialogue:"):
            continue
        fields = line.split(",", 9)
        if len(fields) < 10:
            continue
        lead, body = _LEAD_TAGS.match(fields[9]).groups()
        if re.search(r"\\p[1-9]", lead):
            continue                            # a drawing, not words
        plain = re.sub(r"\{[^}]*\}", "", body).replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
        if not plain.strip():
            continue
        todo.append((i, ",".join(fields[:9]), lead))
        texts.append(plain.strip())
    if not texts:
        return None
    done = translate(texts)
    for (i, head, lead), text in zip(todo, done):
        lines[i] = f"{head},{lead}{text.replace(chr(10), chr(92) + 'N')}"
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ direction
#
# mpv's subtitle renderer (libass) lays a line out left to right unless told
# otherwise, so an Arabic line with an English word or a number in it comes out
# scrambled: the words in the wrong order, the full stop on the wrong side.
# Each Arabic line is wrapped in a right-to-left embedding (RLE ... PDF), which
# libass honours and doesn't draw.

RLE, PDF = "‫", "‬"
_ARABIC = re.compile("[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_SRT_TIMING = re.compile(r"^\d+:\d+:\d+[,.]\d+\s*-->")


def _rtl(segment):
    """One line of text (after any leading {tags}) wrapped right to left, when
    it has Arabic letters and isn't wrapped already."""
    lead, body = _LEAD_TAGS.match(segment).groups()
    if not _ARABIC.search(body) or body.startswith(RLE):
        return segment
    return f"{lead}{RLE}{body}{PDF}"


def fix_direction(text):
    """Subtitle text (.srt or .ass) with each Arabic line made right to left.
    Lines already done are left alone, so it can run on a file again."""
    ass = bool(re.search(r"^\[(Script Info|Events)\]", text, re.MULTILINE))
    out = []
    for line in text.split("\n"):
        end = "\r" if line.endswith("\r") else ""
        line = line[:-1] if end else line
        if ass:
            if line.startswith("Dialogue:"):
                fields = line.split(",", 9)
                if len(fields) == 10:
                    parts = re.split(r"(\\N|\\n)", fields[9])
                    fields[9] = "".join(p if p in ("\\N", "\\n") else _rtl(p) for p in parts)
                    line = ",".join(fields)
        elif line.strip() and not line.strip().lstrip("﻿").isdigit() and not _SRT_TIMING.match(line):
            line = _rtl(line)                     # an .srt cue's text line
        out.append(line + end)
    return "\n".join(out)


def fix_sidecar(video):
    """Make the Arabic file of `video` (if any) right to left, in place, and
    move one saved beside the video into the Subtitles folder. True when it
    changed. For files saved before these fixes (played from the Library:
    utils/mpvnet.open_videos)."""
    path = existing_sidecar(video)
    if not path:
        return False
    moved = False
    if os.path.dirname(path) != os.path.dirname(sidecar(video, ".ass")):
        target = sidecar(video, os.path.splitext(path)[1])
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.replace(path, target)
            path, moved = target, True
        except OSError:
            pass
    try:
        with open(path, "rb") as f:
            text = decode_text(f.read())
        fixed = fix_direction(text)
        if fixed == text:
            return moved
        _write(path, fixed)
        return True
    except OSError:
        return moved


# ------------------------------------------------------------------ the whole thing

SUBS_FOLDER = "Subtitles"     # inside the anime's folder; aed-subs.lua loads from it


def sidecar(video, ext):
    """Where `video`'s Arabic subtitle file goes: "<anime folder>/Subtitles/
    <video name>.ar.ass"."""
    folder, name = os.path.split(video)
    return os.path.join(folder, SUBS_FOLDER, os.path.splitext(name)[0] + ".ar" + ext)


def _beside(video, ext):
    """Where files were saved before the Subtitles folder: next to the video."""
    return os.path.splitext(video)[0] + ".ar" + ext


def existing_sidecar(video):
    for place in (sidecar, _beside):
        for ext in (".ass", ".srt"):
            if os.path.exists(place(video, ext)):
                return place(video, ext)
    return None


def subdl_has(key, names, season, ep, request=_request):
    """Does SubDL list an Arabic subtitle for this episode yet? False without a
    key, or when SubDL can't be reached (the caller then plays safe)."""
    if not key:
        return False
    try:
        return any(subdl_search(key, name, season, ep, request, **_film(names)) for name in subdl_names(names))
    except SubsError:
        return False


def _film(names):
    """subdl_search's `film`, given only for one: SubDL lists films apart."""
    from core import film
    return {"film": True} if film.is_one(names) else {}


def subdl_names(names):
    """The names to search SubDL for: each as it is, then without its season
    words. SubDL can hold a show twice -- "Tensei Shitara Ken Deshita II" is a
    stub with one episode, while season 2 of "Reincarnated as a Sword" (found
    as "Tensei Shitara Ken Deshita") has them all."""
    from core.schedule import _SEASON_NOISE
    out = []
    for name in list(names) + [re.sub(r"\s+", " ", _SEASON_NOISE.sub(" ", n or "")).strip(" -:")
                               for n in names]:
        if name and name.lower() not in (o.lower() for o in out):
            out.append(name)
    return out


class _Ear:
    """The episode's sound (utils/sub_timing.py), read at most once, and only
    when a subtitle is about to be saved: 2 to 4 seconds."""

    def __init__(self, video, status=lambda text: None):
        self.video, self.status, self._measure = video, status, False

    def corrected(self, text):
        """(sub_timing's verdict, the text in place), or (None, text) with nothing to hear."""
        from utils import sub_timing
        if self._measure is False:
            self.status("Comparing the subtitles with the episode's sound...")
            self._measure = sub_timing.listen(self.video)
        if self._measure is None:
            return None, text
        state, text, _pieces = sub_timing.corrected(self._measure, text)
        return state, text

    def placed(self, text):
        """The text in place when the sound says it is this episode's, else None:
        for an episode with no English lines to compare with."""
        from utils import sub_timing
        state, text = self.corrected(text)
        return text if state in (sub_timing.RIGHT, sub_timing.MOVED) else None


def _save_human(video, text, ext):
    _retire_machine(video)
    _write(sidecar(video, ext), fix_direction(text))


def fit_borrowed(video, found, english, reference, align=alass_align, ear=None):
    """Save the first of `found` ([(text, ext)]: Arabic subtitles of another
    release of the episode) that can be timed to this release -- one shift,
    else alass against the English track; without English lines, by the
    episode's sound. True when one was saved. One shift fits most lines of a
    release cut differently halfway: the sound puts the rest in place."""
    ear = ear or _Ear(video)
    misfits = []
    for text, ext in found:
        if not reference:
            placed = ear.placed(text)
            if placed:
                _save_human(video, placed, ext)
                return True
            continue
        offset, share = best_offset(reference, starts(text))
        if share >= ALIGN_NEEDED:
            _save_human(video, ear.corrected(shift(text, offset))[1], ext)
            return True
        misfits.append((text, ext))
    if len(reference) >= ALASS_MIN_LINES:
        for text, ext in misfits:
            aligned = align(english, text, ext)
            if aligned and coverage(reference, starts(aligned)) >= ALASS_NEEDED:
                _save_human(video, aligned, ext)
                return True
    return False


def ensure_arabic(video, names, season, ep, subdl_key="", deepl_key="", group="",
                  request=_request, status=lambda text: None, gemini_key="", machine=True,
                  align=alass_align, borrow=None):
    """Make sure `video` plays with Arabic subtitles. Returns where they come
    from: "track", "file" (already beside it), "release" (another release's
    Arabic track, re-timed; `borrow` () -> [(text, ext)] gives them, see
    core/animetosho.py), "subdl", "deepl", "gemini" (machine translation, when
    SubDL has none yet; needs `gemini_key`), or None.

    An episode that already has a machine translation keeps it when SubDL still
    has nothing -- except an old Google Translate one, which Gemini (with a key)
    translates again; if Gemini fails then, the old one stays."""
    tracks = subtitle_tracks(video)
    if any(is_arabic(t) for t in tracks):
        return "track"
    existing = existing_sidecar(video)
    engine = machine_engine(existing) if existing else None
    if existing and not engine:                     # a machine translation: SubDL may beat it
        fix_sidecar(video)
        return "file"
    upgrade = engine == "google" and bool(gemini_key)
    if (engine and not upgrade) or not gemini_key:
        machine = False                             # Gemini's already, or no key: only SubDL improves it
    english = english_ass(video) if tracks else None
    reference = starts(english) if english else []
    ear = _Ear(video, status)
    if borrow:
        status("Looking for Arabic subtitles in other releases of the episode...")
        try:
            found = borrow()
        except Exception:
            found = []
        if found and fit_borrowed(video, found, english, reference, align, ear):
            return "release"
    if subdl_key:
        status("Looking for Arabic subtitles on SubDL...")
        misfits = []                                # (text, ext): for alass, if nothing fits
        try:
            seen = set()
            for name in subdl_names(names):
                found = [s for s in subdl_search(subdl_key, name, season, ep, request, **_film(names))
                         if s["url"] not in seen]
                seen.update(s["url"] for s in found)
                # A subtitle made for this very release first.
                found.sort(key=lambda s: group.lower() not in s["release"].lower() if group else 0)
                for s in found[:SUBDL_TRIES]:
                    got = subtitle_from_zip(request(s["url"]), ep)
                    if not got:
                        continue
                    text, ext = got
                    offset, share = best_offset(reference, starts(text))
                    if reference and share >= ALIGN_NEEDED:
                        _save_human(video, ear.corrected(shift(text, offset))[1], ext)
                        return "subdl"
                    if not reference:
                        placed = ear.placed(text)
                        # Made for this release: as it is when there's nothing to hear.
                        if placed or (group and group.lower() in s["release"].lower()):
                            _save_human(video, placed or text, ext)
                            return "subdl"
                    misfits.append((text, ext))
        except SubsError as e:
            status(f"SubDL: {e}")
        # None fits with one shift: alass re-times them against the English track.
        if misfits and len(reference) >= ALASS_MIN_LINES:
            status("Re-timing SubDL's Arabic subtitle to this release...")
            for text, ext in misfits:
                aligned = align(english, text, ext)
                if aligned and coverage(reference, starts(aligned)) >= ALASS_NEEDED:
                    _save_human(video, aligned, ext)
                    return "subdl"
    if deepl_key and english:
        status("Translating the English subtitles to Arabic (DeepL)...")
        try:
            out = translate_ass(english, lambda lines: deepl_translate(deepl_key, lines, request))
        except SubsError as e:
            status(f"DeepL: {e}")
            return None
        if out:
            _write(sidecar(video, ".ass"), fix_direction(out))
            return "deepl"
    if machine and english:
        try:
            made = machine_translate(video, request, gemini_key, title=names[0] if names else "",
                                     status=status)
        except SubsError as e:
            status(f"Gemini: {e}")
            return None
        if made:
            return made[1]
    return None


def translation_choice(settings):
    """(Gemini key to use, translate at all) from Settings > Subtitles' "When
    SubDL has no Arabic subtitles yet": "auto" (translate with Gemini) or "off"
    (wait for SubDL). No Gemini key means nothing translates. "google", saved
    before Google Translate was removed, counts as "auto"."""
    if settings.get("machine_translation", "auto") == "off":
        return "", False
    key = (settings.get("gemini_api_key", "") or "").strip()
    return key, bool(key)


def needs_arabic(video):
    """True for an episode that has subtitle tracks but none in Arabic, and no
    Arabic file: a torrent episode SubDL can still help. Website episodes have
    their Arabic burned into the picture and no subtitle tracks, so they're out."""
    existing = existing_sidecar(video)
    if existing and not is_machine(existing):      # a machine translation still counts
        return False
    tracks = subtitle_tracks(video)
    return bool(tracks) and not any(is_arabic(t) for t in tracks)


def check_subdl(videos, names, season, subdl_key, request=_request, status=lambda text: None,
                gemini_key="", done=lambda ep, got: None, machine=True, borrow=None):
    """The Library's "Find Arabic subtitles": another release's Arabic track
    (`borrow`: ep -> [(text, ext)], core/animetosho.py), else SubDL, for each
    {ep: path} in `videos` (episodes needs_arabic() picked), else a Gemini
    translation for an episode that has none yet, or only an old Google
    Translate one. Returns {"borrowed": [eps from another release], "added":
    [eps from SubDL], "machine": [eps translated now],
    "kept": {ep: "gemini" | "google"} (an earlier machine translation stays),
    "missing": [eps with no Arabic at all], "error": SubDL's error or None,
    "translate_error": why a translation failed, or None}. After a SubDL
    error SubDL isn't asked again in this run -- a refused key or SubDL being
    down fails every episode the same way -- and the rest are translated."""
    out = {"borrowed": [], "added": [], "machine": [], "kept": {}, "missing": [], "error": None,
           "translate_error": None}
    key = subdl_key
    for ep, path in sorted(videos.items()):
        errors = []

        def note(text):
            if text.startswith("SubDL:"):
                errors.append(text.split(":", 1)[1].strip())
            elif text.startswith("Gemini:"):
                out["translate_error"] = text
            status(f"Ep {ep}: {text}")
        got = ensure_arabic(path, names, season, ep, key, "", request=request, status=note,
                            gemini_key=gemini_key, machine=machine,
                            borrow=(lambda ep=ep: borrow(ep)) if borrow else None)
        if got == "gemini":
            out["machine"].append(ep)
        elif got == "release":
            out["borrowed"].append(ep)
        elif got:
            out["added"].append(ep)
        else:
            engine = machine_engine(existing_sidecar(path) or "")
            if engine:
                out["kept"][ep] = engine
            else:
                out["missing"].append(ep)
        if errors and out["error"] is None:
            out["error"], key = errors[-1], ""
        done(ep, got)
    return out


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="\n") as f:
        f.write(text)
