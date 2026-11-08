"""A new episode that isn't out in FHD yet: download the HD one now, or wait for FHD.

witanime puts a new episode up in HD first and FHD a few minutes later. The engine
always falls back to HD when an episode has no FHD group (selenium_engine's HD
twins); for downloads the user didn't start by hand -- the Watchlist's and the
ones sent from Discord -- it asks first which they want, unless they ticked "Do
this every time" (the "hd_fallback_choice" setting, also in the Downloader tab).

    RunChoice     one answer per download run, asked by the first episode that
                  needs it; the run's other episodes use the same answer
    Request       what the window is sent (signals.hd_choice_needed) and answers
    settle        the engine's one call after looking at an episode page
    wait_for_fhd  re-checks the page until FHD is out or the wait is over

Qt-free: the engine thread waits on a threading.Event the window sets.
"""
import threading
import time

SETTING = "hd_fallback_choice"
ASK, HD, WAIT = "ask", "hd", "wait"
CHOICES = (ASK, HD, WAIT)

WAIT_SECONDS = 10 * 60        # how long "wait for FHD" waits before taking HD
RECHECK_SECONDS = 2 * 60      # how often the page is looked at meanwhile
ANSWER_SECONDS = 10 * 60      # an unanswered question (nobody at the PC) gives up then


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

    def wait(self, timeout, stop=lambda: False, step=0.5):
        """Block until answered, `stop()`, or `timeout` seconds; the answer or None."""
        deadline = time.monotonic() + timeout
        while not self._done.wait(step):
            if stop() or time.monotonic() >= deadline:
                break
        return self.answer


class RunChoice:
    """HD now or wait for FHD, decided once per run.

    `ask` is False for downloads started by hand: they take HD without a word, as
    before. Otherwise the saved setting answers, or the user: `ask_user(request)`
    hands the Request to the window (the engine emits a signal) and the first
    episode that needs it waits for the reply; any other episode of the run that
    needs it meanwhile waits for that same reply.

    decide() returns (choice, deadline): HD, or WAIT with the time.time() until
    which to wait. No reply within ANSWER_SECONDS -- nobody at the PC, likely for a
    Discord download -- counts as having waited: the deadline is now, so the page
    is looked at once more and FHD is taken if it came out meanwhile, else HD.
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
        self._decision = None         # (choice, deadline), once known

    def decide(self, profile, episode, stop=lambda: False):
        if not self.ask:
            return HD, 0.0
        with self._lock:
            if self._decision is not None:
                return self._decision
            if self.setting in (HD, WAIT):
                self._decision = self._made(self.setting)
                return self._decision
            request, first = self._request, self._request is None
            if first:
                request = self._request = Request(profile, episode)
        if first and self._ask_user is not None:
            self._ask_user(request)
        answer = request.wait(self._answer_seconds, stop)
        with self._lock:
            if self._decision is None and (answer is not None or not stop()):
                # Unanswered: waited already, so the deadline is now.
                self._decision = self._made(answer) if answer else (WAIT, self._now())
            return self._decision or (HD, 0.0)

    def _made(self, choice):
        return (WAIT, self._now() + self._wait_seconds) if choice == WAIT else (HD, 0.0)


def settle(run_choice, profile, episode, to_try, found, hd_twins, recheck,
           stop=lambda: False, status=lambda text, color: None, now=time.time, **wait_kw):
    """The engine's step after looking at an episode page: (paths to try, found
    map) to go on with. Unchanged unless this run asks and the page has only HD;
    then decided (run_choice) and, for "wait", waited out (wait_for_fhd).
    `recheck()` reloads the page; `status(text, color)` reports."""
    if not run_choice.ask or not fhd_missing(found, hd_twins):
        return to_try, found
    status(f"Ep {episode} is only out in HD so far...", "#f39c12")
    asked_at = now()
    choice, deadline = run_choice.decide(profile, episode, stop)
    if choice != WAIT or stop():
        return to_try, found
    if now() - asked_at > 30:
        to_try, found = recheck()          # the question stayed open a while: look again
    if fhd_missing(found, hd_twins):
        again, found = wait_for_fhd(recheck, found, hd_twins, deadline, stop,
                                    status=lambda text: status(f"Ep {episode} {text}", "#f39c12"),
                                    now=now, **wait_kw)
        to_try = again if again is not None else to_try
    if not stop():
        status(f"Ep {episode}: " + ("still no FHD, downloading HD." if fhd_missing(found, hd_twins)
                                     else "FHD is out, downloading it."), "#ffffff")
    return to_try, found


def wait_for_fhd(recheck, found, hd_twins, deadline, stop=lambda: False, status=None,
                 recheck_seconds=RECHECK_SECONDS, sleep=time.sleep, now=time.time):
    """Look at the episode page every `recheck_seconds` until FHD is out or
    `deadline` (time.time()) passes. `recheck()` reloads the page and returns
    available_paths' (paths to try, found map); the last one is returned, so the
    caller downloads FHD if it came out and HD if not. `status(text)` reports the
    wait. A deadline already passed still looks once (a question left unanswered
    for minutes: FHD may be out by now)."""
    result = None
    looked = False
    while not stop():
        left = deadline - now()
        if left <= 0:
            if not looked:
                result = recheck()
            break
        if status:
            mins = max(1, int(round(left / 60)))
            status(f"isn't out in FHD yet. Looking again in "
                   f"{max(1, int(round(min(recheck_seconds, left) / 60)))} min "
                   f"(waiting {mins} more min at most).")
        end = now() + min(recheck_seconds, left)
        while now() < end and not stop():
            sleep(min(0.5, max(0.0, end - now())))
        if stop():
            break
        result = recheck()
        looked = True
        if not fhd_missing(result[1], hd_twins):
            break
    return result if result is not None else (None, found)
