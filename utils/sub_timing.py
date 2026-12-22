"""Are a subtitle's lines where people speak? Finds how early or late it is from
the episode's audio alone, and moves its lines into place.

For the Arabic subtitles made for another release of the episode: its intro may
be longer, or a sponsor card cut out halfway, and not every release has an
English track to compare with (utils/arabic_subs.py does that first).

How:
  * speech: every 0.02 s, how fast the sound changes across five bands of the
    voice's range. Speech changes several times a second, music and noise much
    less. Levelled over 15 s, so a loud scene counts no more than a quiet one;
  * fit: the lines laid over it at every shift at once (cross-correlation), then
    each line takes the shift that suits it and its neighbours; changing it
    between two lines has a price. Two passes: a high price, to tell whether the
    subtitle is this episode's at all (SURE), then a low one, to place the cuts.

Measured 2026-12-23 on 16 episodes of 3 shows whose subtitles are right:
  * nothing to move: found within 0.1 s in all 31 subtitles, no cut invented;
  * moved by up to 80 s: 32 of 32 found;
  * a cut of 1 to 30 s put in at a random place: 186 of 192 with nearly every
    line within 0.35 s (the rest: cuts in the first or last few lines);
  * another episode's subtitle: 240 pairs scored 5.2 at most, the right ones 7.5
    at least.
Decoding takes 2 to 4 s an episode and the fit under 1 s. numpy only: the
packaged app has no scipy.
"""

import os

import numpy as np

from utils import arabic_subs
from utils.app_log import get as _get_log
from utils.intro_detect import RATE, DecodeError, decode

_log = _get_log(__name__)

HOP = 220                    # samples a step: a whole number, or the time drifts
STEP = HOP / RATE            # s
WINDOW = 512                 # samples per spectrum (0.046 s)
LEVEL = 15.0                 # s the measure is levelled over
LONGEST = 3 * 3600.0         # s of audio read at most (a film)
MAX_SHIFT = 90.0             # s: further off than this isn't looked for
PIECE, PIECE_STEP = 240.0, 60.0      # s: stretches looked at for a shift of their own
SAME = 0.25                  # s: shifts this close are one, and one this small isn't noticed
SURE = 6.3                   # the fit needed to touch a subtitle (see above)
STRICT, LIGHT = 2.0, 1.0     # what a change of shift costs in the two passes
MIN_LINES = 40               # fewer say too little
MIN_PIECE = 4                # lines: a shorter stretch keeps its neighbour's shift
_BANDS = ((250, 500), (500, 900), (900, 1500), (1500, 2400), (2400, 3500))
_NOT_SPOKEN = ("sign", "title", "song", "karaoke", "opening", "ending", "credit", "note", "lyric")


def _smooth(x, n):
    """Moving average over n steps (shorter at the two ends), along the last axis."""
    n = max(1, int(n)) | 1
    total = np.concatenate([np.zeros(x.shape[:-1] + (1,)), np.cumsum(x, axis=-1, dtype=np.float64)], axis=-1)
    i = np.arange(x.shape[-1])
    a, b = np.maximum(0, i - n // 2), np.minimum(x.shape[-1], i + n // 2 + 1)
    return (total[..., b] - total[..., a]) / (b - a)


def speech(samples):
    """The measure of speech in 16-bit samples at RATE, one value per STEP."""
    x = np.asarray(samples, np.float32) / 32768
    if len(x) < WINDOW:
        return np.zeros(0)
    frames = np.lib.stride_tricks.sliding_window_view(x, WINDOW)[::HOP]
    window = np.hanning(WINDOW + 1)[:-1].astype(np.float32)
    window /= window.sum()
    f = np.fft.rfftfreq(WINDOW, 1 / RATE)
    pick = np.array([(f >= lo) & (f < hi) for lo, hi in _BANDS], np.float32)
    bands = np.empty((len(_BANDS), len(frames)))
    for i in range(0, len(frames), 8192):                    # a piece at a time: little memory
        z = np.fft.rfft(frames[i:i + 8192] * window, axis=1)
        bands[:, i:i + 8192] = np.log(pick @ (z.real ** 2 + z.imag ** 2).T + 1e-7)
    n = round(0.3 / STEP)
    change = np.abs(bands - _smooth(bands, n)).mean(0)
    out = np.log(_smooth(change, n) + 1e-3)
    out = np.clip(out - _smooth(out, round(LEVEL / STEP)), -3, 3)
    return (out - out.mean()) / (out.std() + 1e-9)


def spoken(text):
    """[(start, end)] of the lines someone says, sorted: no signs or songs, and
    nothing on screen too briefly or too long to be a line."""
    lines = arabic_subs.timed_lines(text)
    said = [ln for ln in lines if not any(w in ln[2].lower() for w in _NOT_SPOKEN)]
    if len(said) < MIN_LINES:
        said = lines
    out = []
    for a, b in sorted({(a, b) for a, b, _style in said if 0.25 <= b - a <= 9}):
        # Karaoke drawn letter by letter is hundreds of lines at one moment: one counts.
        if not out or a >= out[-1][1] - 0.5 * min(b - a, out[-1][1] - out[-1][0]):
            out.append((a, b))
    return out


def _steps(seconds):
    """The measure's index for a time (each value stands for its window's middle)."""
    return np.round((np.asarray(seconds) - WINDOW / 2 / RATE) / STEP).astype(int)


def _correlation(measure, lines, reach):
    """The fit at every shift from -reach to +reach steps."""
    n = len(measure)
    mask = np.zeros(n)
    for a, b in np.clip(_steps(lines), 0, n):
        mask[a:b] = 1
    mask -= mask.mean()
    size = 1 << int(np.ceil(np.log2(2 * n)))
    c = np.fft.irfft(np.fft.rfft(measure, size) * np.conj(np.fft.rfft(mask, size)), size)
    return np.concatenate([c[-reach:], c[:reach + 1]])


def _path(scores, cost):
    """(the shift each line takes, their total) for `scores` lines x shifts."""
    n, k = scores.shape
    best, back = scores[0].copy(), np.zeros((n, k), int)
    for i in range(1, n):
        top = int(best.argmax())
        change = best[top] - cost > best
        back[i] = np.where(change, top, np.arange(k))
        best = np.where(change, best[top] - cost, best) + scores[i]
    path = [int(best.argmax())]
    for i in range(n - 1, 0, -1):
        path.append(int(back[i][path[-1]]))
    return path[::-1], float(best.max())


def _whole_pieces(path):
    """`path` with stretches of under MIN_PIECE lines given to a neighbour."""
    runs = []
    for k in path:
        if runs and runs[-1][0] == k:
            runs[-1][1] += 1
        else:
            runs.append([k, 1])
    while len(runs) > 1:
        i = min(range(len(runs)), key=lambda j: runs[j][1])
        if runs[i][1] >= MIN_PIECE:
            break
        near = [j for j in (i - 1, i + 1) if 0 <= j < len(runs)]
        runs[max(near, key=lambda j: runs[j][1])][1] += runs[i][1]
        del runs[i]
        joined = []
        for k, n in runs:
            if joined and joined[-1][0] == k:
                joined[-1][1] += n
            else:
                joined.append([k, n])
        runs = joined
    return [k for k, n in runs for _ in range(n)]


def fit(measure, lines):
    """([(from, shift)], score): every line from `from` (s, the subtitle's own
    time) on belongs `shift` s later. Trust it when score >= SURE."""
    if len(lines) < MIN_LINES or len(measure) < 60 / STEP:
        return [], 0.0
    reach = round(MAX_SHIFT / STEP)
    if len(measure) <= reach:
        return [], 0.0
    whole = _correlation(measure, lines, reach)
    noise = float(whole.std()) + 1e-9
    shifts = [(int(whole.argmax()) - reach) * STEP]
    at = 0.0
    while at < lines[-1][1]:
        some = [ln for ln in lines if at <= ln[0] < at + PIECE]
        lo = max(0, round((at - MAX_SHIFT) / STEP))
        part = measure[lo:round((at + PIECE + MAX_SHIFT) / STEP)]
        if len(some) >= 15 and len(part) > reach:
            c = _correlation(part, [(a - lo * STEP, b - lo * STEP) for a, b in some], reach)
            shift = (int(c.argmax()) - reach) * STEP
            if all(abs(shift - s) > SAME for s in shifts):
                shifts.append(shift)
        at += PIECE_STEP
    total = np.concatenate([[0.0], np.cumsum(measure)])
    ends = np.asarray(lines)
    scores = np.stack([total[np.clip(_steps(ends[:, 1] + s), 0, len(measure))]
                       - total[np.clip(_steps(ends[:, 0] + s), 0, len(measure))] for s in shifts], axis=1)
    score = _path(scores, STRICT * noise)[1] / noise
    path = _whole_pieces(_path(scores, LIGHT * noise)[0])
    pieces = [(0.0 if i == 0 else lines[i][0], round(shifts[k], 2)) for i, k in enumerate(path)
              if i == 0 or k != path[i - 1]]
    return pieces, score


def listen(video):
    """speech() of an episode, or None: no mpv.net to decode it, or no audio."""
    if os.environ.get("AED_NO_LISTENING"):               # tests/__init__.py
        return None
    for last in (False, True):                           # once in about 100 it failed for no lasting reason
        try:
            return speech(decode(video, 0, LONGEST))
        except (DecodeError, OSError, ValueError) as e:
            _log.warning("Couldn't listen to %s%s: %s", os.path.basename(video), "" if last else ", trying again", e)
    return None


RIGHT, MOVED, UNSURE = "right", "moved", "unsure"


def corrected(measure, text):
    """(RIGHT | MOVED | UNSURE, the text with its lines in place, the pieces).
    UNSURE: it fits nowhere well enough, so it is left as it is."""
    pieces, score = fit(measure, spoken(text))
    if score < SURE:
        return UNSURE, text, []
    if all(abs(shift) <= SAME for _at, shift in pieces):
        return RIGHT, text, pieces
    return MOVED, arabic_subs.move(text, pieces), pieces


# ------------------------------------------------- files already beside a video

def _before(path):
    """Where a file is kept as it was: a name mpv.net doesn't load."""
    root, ext = os.path.splitext(path)
    return root + ".before" + ext


def fix_file(video, listen=listen):
    """Check the Arabic file of `video` and put it right: (RIGHT | MOVED | UNSURE,
    pieces), or (None, []) when there is no file, or nothing to hear. The file as
    it was is kept beside it (undo_file)."""
    path = arabic_subs.existing_sidecar(video)
    if not path:
        return None, []
    measure = listen(video)
    if measure is None:
        return None, []
    with open(path, "rb") as f:
        raw = f.read()
    state, text, pieces = corrected(measure, arabic_subs.decode_text(raw))
    if state == MOVED:
        with open(_before(path), "wb") as f:
            f.write(raw)
        arabic_subs._write(path, text)
    return state, pieces


def undo_file(video):
    """Bring back the file as it was before fix_file."""
    path = arabic_subs.existing_sidecar(video)
    if path and os.path.isfile(_before(path)):
        os.replace(_before(path), path)
        return True
    return False
