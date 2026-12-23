"""Which episodes of a torrent run download when: several at the same time.

Each episode is looked up (find), downloaded (download) and finished (finish: the
check, the move into the show's folder, its subtitles). Lookups go one at a time, so
Nyaa isn't flooded, and so do finishes, whose translation and picture check are slow
and rationed; up to `limit` episodes download meanwhile.

One torrent never runs twice: most people sharing it refuse a second connection from
the same address. Episodes from the same season pack are downloaded together as one
torrent (core/torrent_pack.py), and the pack's next ones wait for it.

No network, no Qt and no aria2 here: core/torrent_engine.py passes the functions.
"""

import threading
from collections import deque

from core.run_outcome import UNEXPECTED
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

LOOK, START, WAIT, OVER = "look", "start", "wait", "over"
TICK = 0.3                   # seconds between looks at Pause and Cancel while nothing changes


class Job:
    """One episode of the run. `key`: the torrent it comes from; `pack`: others may
    come from the same one; `why`: why it failed, should it."""

    def __init__(self, ep, place):
        self.ep, self.place = ep, place
        self.tried, self.wrong = [], []
        self.release, self.key, self.pack = None, None, False
        self.wanted = None           # the release the user changed it to, until find() takes it
        self.left = []               # the releases they changed it from: only when nothing else is left
        self.tries = 0               # releases tried since the last one chosen by hand
        self.by_hand = False         # is `release` one they changed it to?
        # Leaving a slow release (core/torrent_switch.py): the one to try next, or back
        # to the one before; settled: this one stays, slow or not.
        self.next, self.back, self.settled = None, False, False
        self.why = "no torrent was found"
        self.shown = False


class Run:
    """find(job): sets job.release, key and pack; False when there is none (left).
    download(jobs, landed): the jobs of one torrent, landed(ep, video) for each that
    arrives, or None for one that left (stopped, or leaving); the others are looked
    up again. discard(video): one that arrived as its release was changed. finish(job, video): False when it was the
    wrong episode, to look again. failed(job), dropped(job): it is out of the run, the
    second because it was cancelled. stopped(ep=None): is the run, or that episode,
    cancelled? paused(): is the whole run?"""

    def __init__(self, episodes, limit, *, find, download, finish, failed, dropped, stopped, paused,
                 discard=lambda video: None):
        self.limit = max(1, limit)
        self.find, self.download, self.finish = find, download, finish
        self.failed, self.dropped, self.stopped, self.paused = failed, dropped, stopped, paused
        self.queue = [Job(ep, i) for i, ep in enumerate(dict.fromkeys(episodes))]     # to look up
        self.ready = []              # looked up, not downloading yet
        self.active = set()          # episodes downloading
        self.discard = discard
        self.leaving = set()         # of those, the ones whose release was changed
        self.looking = None          # the job being looked up
        self.jobs = {}               # {episode: Job} of those downloading
        self.keys = set()            # the torrents they come from
        self.landed = deque()        # (job, video) to finish
        self.finishing = False
        self.closing = False
        self.last_key = None         # the torrent of the episode looked up last
        self.changed = threading.Condition()

    def run(self):
        finisher = threading.Thread(target=self._finish_all, daemon=True, name="torrent-finish")
        finisher.start()
        workers = []
        try:
            while True:
                what, jobs = self._next()
                if what == OVER:
                    break
                if what == LOOK:
                    self._look(jobs[0])
                elif what == START:
                    worker = threading.Thread(target=self._work, args=(jobs,), daemon=True, name="torrent")
                    workers.append(worker)
                    worker.start()
                else:
                    with self.changed:
                        self.changed.wait(TICK)
        finally:
            for worker in workers:
                worker.join()
            with self.changed:
                self.closing = True
                self.changed.notify_all()
            finisher.join()

    def job(self, ep):
        """The episode's Job while its release can still be changed, else None: its
        file is here, or it is out of the run."""
        with self.changed:
            if self.stopped(ep):
                return None
            waiting = [*self.ready, *self.queue, *([self.looking] if self.looking else [])]
            return self.jobs.get(ep) or next((j for j in waiting if j.ep == ep and j.shown), None)

    def change(self, ep, release):
        """Download the episode from `release` instead. False when it is too late."""
        with self.changed:
            job = self.job(ep)
            if job is None:
                return False
            job.wanted = release
            if job in self.ready:
                self.ready.remove(job)
                self.queue.insert(0, job)
            elif ep in self.jobs:
                self.leaving.add(ep)             # its download ends itself
            self.changed.notify_all()
            return True

    def _next(self):
        with self.changed:
            if self.stopped():
                gone, self.ready, self.queue = [*self.ready, *self.queue], [], []
                for job in gone:
                    self.dropped(job)
                return OVER, []
            for job in [j for j in self.ready if self.stopped(j.ep)]:
                self.ready.remove(job)
                self.dropped(job)
            free = self.limit - len(self.active)
            if free > 0 and not self.paused():
                group = self._startable(free)
                if group:
                    self.ready = [j for j in self.ready if j not in group]
                    self.active.update(j.ep for j in group)
                    self.jobs.update((j.ep, j) for j in group)
                    self.keys.add(group[0].key)
                    return START, group
                if self.queue and len(self.ready) < free:
                    self.looking = self.queue.pop(0)
                    return LOOK, [self.looking]
            if not (self.queue or self.ready or self.active or self.landed or self.finishing):
                return OVER, []
            return WAIT, []

    def _startable(self, free):
        """The ready episodes to start now, all from one torrent; [] for none yet."""
        first = next((j for j in self.ready if j.key not in self.keys), None)
        if first is None:
            return []
        if not first.pack:
            return [first]
        group = [j for j in self.ready if j.pack and j.key == first.key][:free]
        # The next episodes are likely in the pack too: they are looked up first.
        if len(group) < free and self.queue and self.last_key == first.key:
            return []
        return group

    def _look(self, job):
        found = False
        if not self.stopped(job.ep):
            try:
                found = self.find(job)
            except Exception:
                _log.exception("Ep %s: looking for its torrent stopped on an unexpected error", job.ep)
                job.why = UNEXPECTED
        with self.changed:
            self.looking = None
            stopped = self.stopped(job.ep)
            if not stopped and job.wanted is not None:       # changed during the search
                self.queue.insert(0, job)
                return
            if not stopped and found:
                self.last_key = job.key
                self.ready.append(job)
                self.ready.sort(key=lambda j: j.place)
        if stopped:
            self.dropped(job)
        elif not found:
            self.failed(job)

    def _work(self, jobs):
        left = {j.ep: j for j in jobs}
        broken = False

        def landed(ep, video):
            job = left.pop(ep)
            with self.changed:
                self._over(ep)
                gone = self.stopped(ep) if video is None else False
                if job.wanted is not None and not self.stopped(ep):
                    self.queue.insert(0, job)
                    unwanted = video
                else:
                    unwanted = None
                    if video is not None:
                        self.landed.append((job, video))
                    elif not gone:
                        self.queue.insert(0, job)
                self.changed.notify_all()
            if gone:
                self.dropped(job)
            if unwanted:
                self.discard(unwanted)
        try:
            self.download(jobs, landed)
        except Exception:
            _log.exception("Ep %s: the torrent stopped on an unexpected error", ", ".join(map(str, left)))
            broken = True
        again = []
        for job in left.values():
            if self.stopped(job.ep):
                self.dropped(job)
            elif broken:
                job.why = UNEXPECTED
                self.failed(job)
            else:
                again.append(job)
        with self.changed:
            for ep in left:
                self._over(ep)
            self.keys.discard(jobs[0].key)
            self.queue[:0] = again
            self.changed.notify_all()

    def _over(self, ep):
        """The episode isn't downloading any more (or not from that torrent)."""
        self.active.discard(ep)
        self.leaving.discard(ep)
        self.jobs.pop(ep, None)

    def _finish_all(self):
        while True:
            with self.changed:
                while not self.landed and not self.closing:
                    self.changed.wait()
                if not self.landed:
                    return
                job, video = self.landed.popleft()
                self.finishing = True
            over = True
            try:
                over = self.finish(job, video)
            except Exception:
                _log.exception("Ep %s: finishing it stopped on an unexpected error", job.ep)
                job.why = UNEXPECTED
                self.failed(job)
            if not over and self.stopped(job.ep):
                self.dropped(job)
                over = True
            with self.changed:
                if not over:
                    self.queue.insert(0, job)
                self.finishing = False
                self.changed.notify_all()
