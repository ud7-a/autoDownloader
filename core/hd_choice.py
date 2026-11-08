"""A new episode that isn't out in FHD yet: download the HD one now, or wait for FHD.

witanime puts a new episode up in HD first and FHD a few minutes later. The engine
always falls back to HD when an episode has no FHD group (selenium_engine's HD
twins); for downloads the user didn't start by hand -- the Watchlist's and the
ones sent from Discord -- it asks first which they want, unless they ticked "Do
this every time" (the "hd_fallback_choice" setting, also in the Downloader tab).

    RunChoice     one answer per download run, asked by the first episode that
                  needs it; the run's other episodes use the same answer
    Request       what the window is sent (signals.hd_choice_needed) and answers
    settle        the engine's one call after looking at an episode page; for
                  "wait", when to come back to the episode (it never sleeps)

Qt-free, and nothing here blocks: the window answers a Request (a threading
Event) and the engine looks for the answer when it comes back to the episode.
"""
import threading
import time

SETTING = "hd_fallback_choice"
ASK, HD, WAIT = "ask", "hd", "wait"
CHOICES = (ASK, HD, WAIT)

WAIT_SECONDS = 10 * 60        # how long "wait for FHD" waits before taking HD
RECHECK_SECONDS = 2 * 60      # how often the page is looked at meanwhile
ANSWER_SECONDS = 10 * 60      # an unanswered question (nobody at the PC) gives up then
QUESTION_RECHECK_SECONDS = 5  # how often a set-aside episode sees if it was answered


def saved(settings):
    """The choice to apply every time, or ASK."""
    value = (settings or {}).get(SETTING)
    return value if value in CHOICES else ASK


def fhd_missing(found, hd_twins):
    """The episode page shows an HD group but no FHD one: no FHD path's button was
    found on it, and at least one HD twin's was. `found` is available_paths'
    map ({path: True / False / None}); an inconclusive look (nothing True) is not
    "missing" -- the page may not have loaded."""
    fhd = [v for name, v in found.items() if name not in hd_twins]
    hd = [v for name, v in found.items() if name in hd_twins]
    return any(v is True for v in hd) and not any(v is True for v in fhd)


class Request:
    """A question for the window: `profile` Ep `episode` is only out in HD."""

    def __init__(self, profile, episode):
        self.profile = profile
        self.episode = episode
        self.answer = None            # HD or WAIT; None until answered (or given up)
        self.remember = False         # "Do this every time" was ticked
        self._done = threading.Event()

    def reply(self, answer, remember=False):
        if answer in (HD, WAIT):
            self.answer = answer
            self.remember = bool(remember)
        self._done.set()

    @property
    def answered(self):
        return self._done.is_set()


class RunChoice:
    """HD now or wait for FHD, decided once per run.

    `ask` is False for downloads started by hand: they take HD without a word, as
    before. Otherwise the saved setting answers, or the user: the first episode
    that needs it hands a Request to the window (`ask_user(request)`; the engine
    emits a signal), and every episode of the run uses that one reply.

    poll() never waits: (choice, deadline) once known -- HD, or WAIT with the
    time.time() until which to wait -- and None while the question is open, when
    the engine sets the episode aside and carries on with the others. No reply
    within ANSWER_SECONDS -- nobody at the PC, likely for a Discord download --
    counts as having waited: the deadline is now, so the page is looked at once
    more and FHD is taken if it came out meanwhile, else HD.
    """

    def __init__(self, ask, setting=ASK, ask_user=None, answer_seconds=ANSWER_SECONDS,
                 wait_seconds=WAIT_SECONDS, now=time.time):
        self.ask = bool(ask)
        self.setting = setting if setting in CHOICES else ASK
        self._ask_user = ask_user
        self._answer_seconds = answer_seconds
        self._wait_seconds = wait_seconds
        self._now = now
        self._lock = threading.Lock()
        self._request = None
        self._asked_at = 0.0
        self._decision = None         # (choice, deadline), once known

    def poll(self, profile, episode):
        if not self.ask:
            return HD, 0.0
        with self._lock:
            if self._decision is not None:
                return self._decision
            if self.setting in (HD, WAIT):
                self._decision = self._made(self.setting)
                return self._decision
            first = self._request is None
            if first:
                self._request, self._asked_at = Request(profile, episode), self._now()
            request = self._request
        if first and self._ask_user is not None:
            self._ask_user(request)
        with self._lock:
            if self._decision is None:
                if request.answered:
                    # A reply that isn't HD or WAIT (the dialog gave up): waited already.
                    self._decision = self._made(request.answer) if request.answer else (WAIT, self._now())
                elif self._now() - self._asked_at >= self._answer_seconds:
                    self._decision = (WAIT, self._now())      # unanswered: waited already
            return self._decision

    def pending(self):
        """The question is out and not answered yet (or given up on)."""
        with self._lock:
            if self._decision is not None or self._request is None:
                return False
        return self.poll(self._request.profile, self._request.episode) is None

    def _made(self, choice):
        return (WAIT, self._now() + self._wait_seconds) if choice == WAIT else (HD, 0.0)


def settle(run_choice, profile, episode, to_try, found, hd_twins,
           stop=lambda: False, status=lambda text, color: None, now=time.time,
           recheck_seconds=RECHECK_SECONDS):
    """The engine's step after looking at an episode page: (paths to try, found
    map, retry_at). Unchanged, retry_at None, unless this run asks and the page has
    only HD; then decided (run_choice). "Wait" never blocks: while FHD isn't out
    and the wait isn't over, retry_at is when to look at this episode again, and
    the engine sets it aside and goes on with the others. It used to sleep here,
    in the one loop that finds every episode's link: with one download at a
    time, the whole run stood still for up to 10 minutes. Each visit loads the
    episode's page afresh, so `found` is always current. `status(text, color)`
    reports."""
    if not run_choice.ask or not fhd_missing(found, hd_twins):
        return to_try, found, None
    decision = run_choice.poll(profile, episode)
    if decision is None:
        # The question is open: back to this episode once it's answered (the
        # engine doesn't reload the page meanwhile, see run_choice.pending()).
        status(f"Ep {episode} is only out in HD so far: waiting for your answer. "
               "The other episodes carry on.", "#f39c12")
        return to_try, found, now() + QUESTION_RECHECK_SECONDS
    choice, deadline = decision
    if choice != WAIT or stop():
        return to_try, found, None
    if not fhd_missing(found, hd_twins):
        status(f"Ep {episode}: FHD is out, downloading it.", "#ffffff")
        return to_try, found, None
    left = deadline - now()
    if left > 0:
        retry_at = now() + min(recheck_seconds, left)
        status(f"Ep {episode} isn't out in FHD yet: looking again in "
               f"{_minutes(retry_at - now())} (waiting {_minutes(left)} more at most). "
               "The other episodes carry on.", "#f39c12")
        return to_try, found, retry_at
    status(f"Ep {episode}: still no FHD, downloading HD.", "#ffffff")
    return to_try, found, None


def _minutes(seconds):
    m = max(1, int(round(seconds / 60)))
    return f"{m} min"
