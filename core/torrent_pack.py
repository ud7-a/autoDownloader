"""Several episodes of one season pack, downloaded together as one torrent.

aria2's own output only counts the torrent as a whole, so how far each episode is
comes from its RPC interface: on this PC only (127.0.0.1), a free port and a new
secret each time. An episode that is complete is handed over at once, while the
others go on: as a second name (hard link) of the same file, which aria2 keeps open.
On a drive without hard links it is handed over when the torrent ends.

With RPC on, aria2c waits for more work once its torrent is over: Rpc.close_after
ends it then.
"""

import json
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.request
from collections import deque

from core import selenium_engine as se
from core.signals import signals
from utils import sparse
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

LOOK = 1.0                   # seconds between looks at whether the torrent is over
SPEED_OVER = 10              # seconds an episode's speed is measured over (whole pieces arrive in jumps)


class Rpc:
    """How far each file of the torrent is, asked from the aria2c started with options()."""

    def __init__(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.secret = secrets.token_hex(16)
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        self.result = None                    # aria2's code for the torrent, once it is over (0: all there)

    def options(self):
        return ["--enable-rpc=true", "--rpc-listen-all=false", f"--rpc-listen-port={self.port}",
                f"--rpc-secret={self.secret}"]

    def ask(self, method, *params):
        """aria2's answer, or None."""
        body = {"jsonrpc": "2.0", "id": "1", "method": "aria2." + method,
                "params": [f"token:{self.secret}", *params]}
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/jsonrpc", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
        try:
            with self._open(request, timeout=2) as answer:
                return json.loads(answer.read())["result"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def close_after(self, proc):
        """End `proc` once its torrent is over, complete or not."""
        def watch():
            quiet = 0
            while proc.poll() is None and quiet < 2:      # twice: a magnet's torrent follows its description
                time.sleep(LOOK)
                stat = self.ask("getGlobalStat") or {}
                quiet = quiet + 1 if stat.get("numActive") == stat.get("numWaiting") == "0" else 0
            if proc.poll() is not None:
                return
            over = self.ask("tellStopped", 0, 10, ["errorCode"]) or []
            codes = [str(one.get("errorCode") or "0") for one in over]
            self.result = next((int(c) for c in codes if c != "0"), 0 if codes else 1)
            self.ask("forceShutdown")
        threading.Thread(target=watch, daemon=True, name="torrent-over").start()

    def files(self):
        """{file index (0-based): (bytes done, length, path)}; {} when it can't be told
        (a magnet still without its description)."""
        try:
            for one in self.ask("tellActive", ["files"]) or ():
                files = one.get("files") or []
                if files and not files[0]["path"].startswith("[METADATA]"):
                    return {int(f["index"]) - 1: (int(f["completedLength"]), int(f["length"]), f["path"])
                            for f in files}
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        return {}


def own_folder(temp_dir, ep):
    """Where an episode waits to be finished, out of its torrent's folder."""
    return f"{temp_dir}-{ep}"


def move_out(video, temp_dir, ep, link=False):
    """`video` in the episode's own folder; its new path. link: aria2 still has it
    open, so a second name of the file. Raises OSError when it can't be."""
    folder = own_folder(temp_dir, ep)
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, os.path.basename(video))
    if link:
        if os.path.exists(target):
            os.remove(target)
        os.link(video, target)
        return target
    for last in (False, False, False, True):
        try:
            os.replace(video, target)
            return target
        except OSError:                       # an antivirus looking at the new file
            if last:
                raise
            time.sleep(0.5)


def _named(folder, name):
    """The file called `name` under `folder`, or None."""
    for root, _dirs, files in os.walk(folder):
        if os.path.basename(name) in files:
            return os.path.join(root, os.path.basename(name))
    return None


class _Pace:
    """An episode's speed over the last SPEED_OVER seconds."""

    def __init__(self):
        self.seen = deque()

    def __call__(self, done):
        now = time.monotonic()
        self.seen.append((now, done))
        while len(self.seen) > 2 and now - self.seen[0][0] > SPEED_OVER:
            self.seen.popleft()
        then, before = self.seen[0]
        return max(0, done - before) / (now - then) if now > then else 0


def _size(n):
    """In the units a single torrent's line has (selenium_engine._aria_convert_unit)."""
    return f"{n / 1000 ** 3:.2f} GB" if n >= 1024 ** 3 else f"{n / 1000 ** 2:.2f} MB"


def download(files, source, temp_dir, task_id, landed, give_up=None):
    """Download the episodes `files` ({ep: (file index, file name)}) of one torrent.
    landed(ep, path) for each as it is complete, landed(ep, None) for one that is
    cancelled or changed to another release; the others weren't, the torrent stopped.
    Pause, Cancel, give_up and a torrent that goes quiet work as in
    core.torrent_engine.download_torrent; an episode paused or gone restarts aria2c
    without it, keeping what the others have."""
    from core import torrent_engine as te
    left, paths, linked = dict(files), {}, []
    links, restarts = True, 0
    for ep in files:
        te._reached[ep] = None
        te._unwritten.discard(ep)

    def wanted():
        return [ep for ep in left if not te._gone(task_id, ep)
                and not (se.pause_event.is_set() or se.ep_pause_events[ep].is_set())]

    def changed():
        """Was an episode paused, resumed or cancelled since aria2c began?"""
        return set(wanted()) != {ep for ep in running if ep in left}

    def let_go(eps):
        """Those of `eps` that were cancelled or changed are out of this torrent."""
        for ep in [ep for ep in eps if ep in left and te._gone(task_id, ep)]:
            linked.append(paths.get(ep) or _named(temp_dir, files[ep][1]) or "")
            del left[ep]
            landed(ep, None)

    while True:
        let_go(files)
        if not left:
            return
        running = wanted()
        for ep in left:
            if ep not in running:
                signals.update_active_download.emit(ep, "⏸ Paused")
        if not running:
            time.sleep(0.5)
            continue
        # A handed-over episode is in the Library by now, still the same file as the
        # one here: aria2 must not write a piece it shares with the next one again.
        # What a cancelled or changed one had only takes up room.
        for path in linked:
            try:
                os.remove(path)
            except OSError:
                pass
        linked = []
        rpc = Rpc()
        proc = subprocess.Popen(te.aria2_command(source, temp_dir, [files[ep][0] for ep in running]) + rpc.options(),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=te.CREATE_NO_WINDOW)
        se.active_aria2_processes.append(proc)
        for ep in running:
            se.ep_aria2_processes[ep] = proc
        rpc.close_after(proc)
        marker = sparse.Marker(temp_dir).start()
        interrupted = slow = False
        if give_up:
            give_up.began()
        flow = te.Flow()
        pace = {ep: _Pace() for ep in running}
        try:
            for line in proc.stdout:
                let_go([ep for ep in files if ep not in running])      # paused: aria2c isn't at it
                if changed():
                    interrupted = True
                    break
                if te._CANT_WRITE.search(line):
                    te._unwritten.update(running)
                m = se._ARIA_PROGRESS_RE.search(line)
                if not m:
                    if "Metadata" in line or "magnet" in line.lower():
                        for ep in running:
                            signals.update_active_download.emit(ep, "🧲 Finding peers...")
                    continue
                total, done = se._aria_to_bytes(m.group(2)), se._aria_to_bytes(m.group(1))
                pct = int(m.group(3))
                flow.saw(m.group(2), done)
                if give_up and give_up.leave(se._aria_to_bytes(m.group(4)), done, total):
                    for ep in [e for e in running if e in left]:
                        signals.update_active_download.emit(ep, give_up.words)
                    interrupted = slow = True
                    break
                peers = "   •   connected to " + re.split(r"[\s\]]", line.split("SD:")[1])[0] if "SD:" in line else ""
                each = rpc.files()
                for ep in [e for e in running if e in left]:
                    got, length, path = each.get(files[ep][0], (0, 0, ""))
                    if not length:                       # only the torrent as a whole is known
                        if done:
                            te._reached[ep] = pct
                        signals.update_active_bar.emit(ep, pct)
                        signals.update_active_download.emit(ep, f"🧲 {pct}% of the episodes{peers}")
                        continue
                    paths[ep] = path
                    share = int(100 * got / length)
                    if got:
                        te._reached[ep] = share
                    signals.update_active_bar.emit(ep, share)
                    signals.update_active_download.emit(
                        ep, f"🧲 {_size(pace[ep](got))}/s   •   {share}% of {_size(length)}{peers}")
                    if got >= length and links:
                        try:
                            video = move_out(path, temp_dir, ep, link=True)
                        except OSError as e:
                            links = False
                            _log.info("Ep %s is handed over when its torrent ends: %s", ep, e)
                        else:
                            linked.append(path)
                            del left[ep]
                            landed(ep, video)
                if not any(ep in left for ep in running):     # all handed over
                    flow.note()
                    interrupted = True
                    break
        finally:
            if interrupted:
                try:
                    proc.kill()
                except OSError:
                    pass
            code = proc.wait()
            code = code if rpc.result is None else rpc.result
            marker.stop()
            if give_up:
                give_up.ended()
            if proc in se.active_aria2_processes:
                se.active_aria2_processes.remove(proc)
        if slow:
            for path in linked:              # it may go on later: not into an episode handed over
                try:
                    os.remove(path)
                except OSError:
                    pass
            return
        if interrupted or (code != 0 and changed()):     # the buttons stop aria2c themselves
            continue
        if code == 0:
            flow.note()
            for ep in [e for e in running if e in left]:
                video = paths.get(ep)
                if not video or not os.path.isfile(video):
                    video = _named(temp_dir, files[ep][1])
                del left[ep]
                if video:
                    landed(ep, move_out(video, temp_dir, ep))
            continue                                     # one that was paused meanwhile, or the end
        if flow.moved() and restarts < te.RESTARTS and not te._unwritten.intersection(running):
            restarts += 1
            _log.info("Ep %s: the torrent went quiet, starting it again", se.compact_spec(running))
            for ep in [e for e in running if e in left]:
                signals.update_active_download.emit(ep, "🧲 It went quiet. Finding other peers...")
            continue
        return
