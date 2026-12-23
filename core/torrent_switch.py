"""Leaving a slow torrent for a faster release of the same episode, and coming back.

One Switcher per run. Each torrent has a Watch, which the download asks on every line
aria2c prints (leave()). A release that is slow for WINDOW seconds
(core/torrent_speed.is_slow) is left when there is another at its resolution that
should be faster. What it had stays on the drive (Job.parked) until the other one
proves faster; when that one is slow too, the faster of the two goes on. A release
the user chose is left only when they say so: they are asked (signals.release_slow).
"""

import os
import shutil
import threading
import time
from collections import deque

from core import release_names, torrent_speed
from core.signals import signals
from utils.app_log import get as _get_log

_log = _get_log(__name__)

WINDOW = 30                  # seconds a release is given, and its speed is taken over
AGAIN = 300                  # seconds until a slow one without a better one is looked at again
FOR_NOTHING = 2              # switches that brought nothing: the connection is slow today, not the releases


def name_of(release):
    return release.get("hash") or release.get("title")


def group_of(release):
    return release.get("group") or name_of(release)


def worth(other, now):
    """Is `other` worth leaving the slow release `now` for?"""
    if not other or name_of(other) == name_of(now) or other.get("res") != now.get("res"):
        return False
    seeders = other.get("seeders", 0)
    return torrent_speed.expect(other) != torrent_speed.SLOW or seeders >= 2 * max(1, now.get("seeders", 0))


class Switcher:
    """find(job, avoid): another release for a job, None for none; BUSY while another
    episode is being looked up. picked(job): did the user choose its release?
    tries: releases tried per episode. slow_without(...): the rule for a connection
    whose usual speed isn't known. running(): the keys of the torrents downloading."""

    BUSY = object()

    def __init__(self, temp_root, find, picked, tries, slow_without, running, sharing):
        self.temp_root, self.find, self.picked, self.tries = temp_root, find, picked, tries
        self.slow_without, self.running, self.sharing = slow_without, running, sharing
        self.avoid = set()           # groups whose releases were slow in this run
        self.declined = set()        # groups the user wants to keep all the same
        self.for_nothing = 0
        self.parked = {}             # {episode: its parked release}
        self.watches = {}            # {episode: Watch}
        self.lock = threading.RLock()

    def calm(self):
        return self.for_nothing >= FOR_NOTHING

    def folder(self, key):
        return os.path.join(self.temp_root, key)

    def is_parked(self, key):
        with self.lock:
            return any(p["key"] == key for p in self.parked.values())

    def _let_go(self, parked):
        """A parked release isn't needed any more: its files, unless another episode's are there."""
        if parked and not self.is_parked(parked["key"]) and parked["key"] not in self.running():
            shutil.rmtree(self.folder(parked["key"]), ignore_errors=True)

    def forget(self, ep, beaten=False):
        """Not coming back to the episode's parked release. beaten: this one is faster."""
        with self.lock:
            parked = self.parked.pop(ep, None)
        if not parked:
            return
        if beaten:
            self.avoid.add(group_of(parked["release"]))
            torrent_speed.remember(parked["release"], True)
        self._let_go(parked)

    def park(self, job, speed):
        """Keep the release the job is leaving, or the one it left before: the faster."""
        now = {"release": job.release, "key": job.key, "pack": job.pack, "speed": speed}
        with self.lock:
            before = self.parked.get(job.ep)
            loser = before
            if before and before["speed"] >= speed:
                now, loser = before, now
            self.parked[job.ep] = now
        self._let_go(loser)

    def resume(self, job):
        """Go back to the parked release, for good. False without one."""
        with self.lock:
            parked = self.parked.pop(job.ep, None)
        if not parked:
            return False
        job.release, job.key, job.pack, job.settled = parked["release"], parked["key"], parked["pack"], True
        return True

    def clean(self):
        for ep in list(self.parked):
            self.forget(ep)

    def watch(self, jobs):
        watch = Watch(self, jobs)
        with self.lock:
            self.watches.update((job.ep, watch) for job in jobs)
        return watch

    def answer(self, eps, yes):
        """The user's answer about the slow release of episodes `eps`."""
        with self.lock:
            for watch in {self.watches[ep] for ep in eps if ep in self.watches}:
                if yes:
                    watch.told = True
                else:
                    self.declined.add(group_of(watch.release))


class Watch:
    """One torrent's download, seen by the Switcher."""

    def __init__(self, switcher, jobs):
        self.of, self.jobs, self.release = switcher, list(jobs), jobs[0].release
        self.here = {job.ep for job in jobs}     # still downloading
        self.speed, self.verdict = 0, None       # the last WINDOW's; None: not known yet
        self.told = self.left = self.asked = False
        self.offer = None
        self.quiet_until = 0
        self.words = "🐢 Slow. Switching to a faster release..."
        self.began()

    def began(self):
        """aria2c starts, or starts again (after a pause)."""
        self.samples, self.started = deque(), time.monotonic()

    def ended(self):
        torrent_speed.going(self, None)

    def over(self):
        """The torrent's download is over: nothing to ask about it any more."""
        self._withdraw()
        with self.of.lock:
            for ep in [ep for ep, w in self.of.watches.items() if w is self]:
                del self.of.watches[ep]

    def arrived(self, ep):
        self.here.discard(ep)
        self.of.forget(ep, beaten=True)
        if self.verdict is None or not self.of.calm():
            torrent_speed.remember(self.release, self.verdict == "slow")

    def _withdraw(self):
        if self.asked and not self.told:
            signals.release_slow.emit({"eps": sorted(self.asked_for), "over": True})
        self.asked = False

    def _slow(self, done, total):
        """(is it slow, would another be here sooner?)"""
        share = max(self.of.sharing(), len(self.here))
        normal = torrent_speed.normal()
        if not normal:                           # nothing to compare with on this connection yet
            crawls = self.of.slow_without(done, total, int(100 * done / total) if total else 0,
                                          time.monotonic() - self.started, share)
            return crawls, crawls
        slow = torrent_speed.is_slow(self.speed, normal, self.all, share, len(self.here))
        return slow, slow and torrent_speed.sooner_elsewhere(self.speed, max(0, total - done), total, normal,
                                                             share, len(self.here))

    def leave(self, rate, done, total):
        """A line of aria2c's: `rate` bytes a second, `done` of `total` here. True to stop it."""
        self.all = torrent_speed.going(self, rate)
        if self.told:
            return self._go(self.offer)
        now = time.monotonic()
        if not self.samples and not rate and not done:
            return False                         # nobody found yet
        self.samples.append((now, rate))
        while len(self.samples) > 2 and now - self.samples[1][0] >= WINDOW:
            self.samples.popleft()
        if now - self.samples[0][0] < WINDOW or now < self.quiet_until:
            return False
        self.speed = sum(r for _t, r in self.samples) / len(self.samples)
        torrent_speed.network(look=True)
        slow, sooner = self._slow(done, total)
        if not slow:
            if self.verdict != "fine":
                self.verdict = "fine"
                self._withdraw()
                for ep in self.here:
                    self.of.forget(ep, beaten=True)
            return False
        self.verdict = "slow"
        if not sooner:                           # nearly here: it finishes
            self._withdraw()
            return False
        first = next((job for job in self.jobs if job.ep in self.here), None)
        if first is None or first.settled or self.asked:
            return False
        return self._leave_slow(first, now)

    def _leave_slow(self, first, now):
        picked = self.of.picked(first)
        if picked and group_of(self.release) in self.of.declined:
            return False
        other = None
        if first.tries < self.of.tries and not self.of.calm():
            other = self.of.find(first, self.of.avoid | {group_of(self.release)})
        if other is Switcher.BUSY:
            return False                         # asked again on the next line
        if worth(other, self.release):
            if not picked:
                return self._go(other)
            self.offer, self.asked, self.asked_for = other, True, set(self.here)
            signals.release_slow.emit({"eps": sorted(self.here), "speed": self.speed, "usual": torrent_speed.normal(),
                                       "to": release_names.readable_title(other)})
            return False
        parked = self.of.parked.get(first.ep)
        if parked and parked["speed"] > self.speed:
            self.words = "🐢 This one is slower. Going back..."
            return self._go(None)
        if parked:
            self.of.for_nothing += 1
            for ep in self.here:                 # slow, yet faster than what it left
                self.of.forget(ep, beaten=True)
        self.quiet_until = now + AGAIN
        return False

    def _go(self, other):
        self.left = True
        for job in self.jobs:
            if job.ep in self.here:
                job.next, job.back = None, other is None
        first = next(job for job in self.jobs if job.ep in self.here)
        first.next = other
        _log.info("Ep %s: %s comes at %d KB/s, usually %d here: %s", sorted(self.here), self.release.get("title"),
                  self.speed / 1024, torrent_speed.normal() / 1024,
                  f"trying {other.get('title')}" if other else "going back to the one before")
        return True

    def parked(self, jobs):
        """After leaving: what the jobs had is kept. Did the switch before it help?"""
        if any(job.ep in self.of.parked for job in jobs):
            self.of.for_nothing += 1
        for job in jobs:
            self.of.park(job, self.speed)


def acceptable(switcher, job, release):
    """May a job with a parked release take this one (found by a search of its own)?"""
    parked = switcher.parked.get(job.ep)
    return not parked or worth(release, parked["release"])

