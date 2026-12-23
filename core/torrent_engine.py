"""The Downloader's "Torrent" source: episodes from Nyaa over BitTorrent.

For each episode: find the release (core/torrent.py), fetch its .torrent,
download it with the bundled aria2c (BitTorrent built in), move the video into
the anime's folder under the usual name ("<profile> Ep<n>.mkv"), then make sure
it has Arabic subtitles (utils/arabic_subs.py).

Seeding stops the moment a file is complete (--seed-time=0). While it
downloads, BitTorrent shares pieces with the other peers -- that is how the
protocol works.

It uses the site engine's run controls (core/selenium_engine.py): the progress
screen's Pause, Resume, Cancel and per-episode buttons, the active-download
rows and the same finish (history, Library, skip times, sound, Discord) -- so
the rest of the app can't tell the two sources apart.
"""

import os
import re
import shutil
import subprocess
import threading
import time

from core import episode_check, film, release_names
from core import selenium_engine as se
from core import torrent
from core.run_outcome import UNEXPECTED, UNKNOWN, outcome
from core.signals import signals
from utils import sparse
from utils.config import ARIA2C_PATH, app_settings, config_lock
from utils.naming import safe_folder_name
from utils.app_log import get as _get_log

_log = _get_log(__name__)          # app.log (utils/app_log.py)

CREATE_NO_WINDOW = 0x08000000
STALL_SECONDS = 60           # no progress at all for this long: give up on the release
RESTARTS = 3                 # times a torrent that went quiet partway is started again, for new peers
RELEASE_TRIES = 3            # releases tried per episode before it counts as failed
TEMP_DIR = ".aed-torrents"   # inside the download folder: the move is a rename
# A crawling download (an old torrent with a seeder or two) gives way to a
# release with at least twice the seeders, when one is waiting: checked once,
# SLOW_AFTER seconds in, while it is under half done and would take SLOW_ETA more.
SLOW_AFTER = 180
SLOW_ETA = 40 * 60
# note_speed: finished torrents remembered, and the least one must have moved.
SPEEDS_KEPT = 8
SPEED_MIN_BYTES = 50 * 1024 ** 2
SPEED_MIN_SECONDS = 10
# Public trackers asked for peers on top of the torrent's own: an old torrent's
# few seeders are often only known to some of them. (Nyaa's own tracker first.)
EXTRA_TRACKERS = (
    "http://nyaa.tracker.wf:7777/announce",
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://explodie.org:6969/announce",
    "udp://open.demonii.com:1337/announce",
)


def aria2_command(torrent_file, temp_dir, file_index=None):
    """aria2c's arguments for a .torrent file or a magnet link (Torrentio's).
    file_index: the episode's file in a season pack (0-based, as Torrentio
    counts); only that file is downloaded."""
    cmd = [ARIA2C_PATH, torrent_file, f"--dir={temp_dir}", "--seed-time=0",
           "--bt-stop-timeout=" + str(STALL_SECONDS), "--summary-interval=1",
           "--bt-tracker=" + ",".join(EXTRA_TRACKERS),
           # Local peer discovery off: it announces the torrent to every device on
           # the home network and adds nothing for public anime torrents.
           "--file-allocation=none", "--enable-dht=true", "--bt-enable-lpd=false",
           "--follow-torrent=true", "--auto-file-renaming=false", "--allow-overwrite=true",
           "--console-log-level=warn", "--disable-ipv6=true"]
    if file_index is not None:
        cmd.append(f"--select-file={file_index + 1}")
    return cmd


def video_in(folder, name=None):
    """The video aria2c left in `folder`: the file called `name` when there is
    one (the episode's file of a season pack), else the biggest; or None."""
    from utils.naming import VIDEO_EXTENSIONS
    best = None
    for root, _dirs, files in os.walk(folder):
        for file in files:
            if file.lower().endswith(VIDEO_EXTENSIONS):
                path = os.path.join(root, file)
                if name and file == os.path.basename(name):
                    return path
                if best is None or os.path.getsize(path) > os.path.getsize(best):
                    best = path
    return best


def note_speed(moved, seconds):
    """Remember how fast a finished torrent came (the last SPEEDS_KEPT), for the
    release picker's times. A small or very short one says nothing."""
    if moved < SPEED_MIN_BYTES or seconds < SPEED_MIN_SECONDS:
        return
    from utils.config import save_config
    with config_lock:
        kept = [*(app_settings.get("torrent_speeds") or []), round(moved / seconds)]
        app_settings["torrent_speeds"] = kept[-SPEEDS_KEPT:]
        save_config()


def learn_speeds():
    """With no torrent measured yet: the speeds of the ones downloaded before
    note_speed, so the release picker has times from the start. An episode's
    file is made when its download begins and last written when it ends (the
    move into the show's folder keeps both, subtitles are files of their own)."""
    with config_lock:
        if app_settings.get("torrent_speeds"):
            return
        folder = app_settings.get("download_dir") or ""
    from utils.config import save_config
    from utils.database import recent_torrents
    speeds = []
    try:
        for profile, episodes, finished in recent_torrents():
            spans = re.findall(r"(\d+)(?:-(\d+))?", episodes or "")             # "1-3, 5"
            for ep in [n for a, b in spans for n in range(int(a), int(b or a) + 1)]:
                for ext in (".mkv", ".mp4"):
                    path = os.path.join(folder, safe_folder_name(profile), se.episode_filename(profile, ep, ext))
                    try:
                        st = os.stat(path)
                    except OSError:
                        continue
                    seconds = st.st_mtime - getattr(st, "st_birthtime", st.st_mtime)
                    # Only the file that download left: not one replaced or copied since.
                    if (abs(finished.timestamp() - st.st_mtime) < 12 * 3600
                            and st.st_size >= SPEED_MIN_BYTES and seconds >= SPEED_MIN_SECONDS):
                        speeds.append(round(st.st_size / seconds))
    except Exception:
        _log.exception("Couldn't work out the past torrents' speed")
    if speeds:
        with config_lock:
            if not app_settings.get("torrent_speeds"):
                app_settings["torrent_speeds"] = speeds[:SPEEDS_KEPT][::-1]      # oldest first, as note_speed
                save_config()


NO_ARABIC = "the torrent has no Arabic subtitles yet"


def _by_value(d):
    out = {}
    for k, v in sorted(d.items()):
        out.setdefault(v, []).append(k)
    return out


# {episode: percent}: how far its last torrent got, or None with nobody sending
# it. For the reason kept in the history (_unfinished_words).
_reached = {}


# aria2's codes for a file or folder it couldn't make: a path over Windows' 260
# characters, a full drive, a folder it may not write to.
_CANT_WRITE = re.compile(r"errorCode=1[5-8]\b")
_unwritten = set()           # episodes whose last torrent ended that way


def _unfinished_words(ep):
    if ep in _unwritten:
        return ("its files couldn't be created in the download folder. Their names may be too long for it: "
                "a folder with a shorter path helps")
    pct = _reached.get(ep)
    return ("nobody was sharing it (no seeders)" if pct is None
            else f"the torrent stopped at {pct}%, nobody was sending the rest")


def _stopped(task_id, ep):
    return (se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id
            or (se.ep_cancel_events.get(ep) and se.ep_cancel_events[ep].is_set()))


def too_slow(done, total, pct, elapsed):
    """Is a download this far in crawling? (SLOW_AFTER seconds or more in,
    under half done, and at its average speed more than SLOW_ETA to go.)"""
    if elapsed < SLOW_AFTER or pct >= 50 or total <= 0:
        return False
    speed = done / elapsed if elapsed > 0 else 0
    return speed <= 0 or (total - done) / speed > SLOW_ETA


def download_torrent(ep, torrent_file, temp_dir, task_id, file_index=None, give_up=None):
    """Run aria2c until the file is complete (`torrent_file`: a .torrent path or
    a magnet link). True when it is; False on a cancel or a failure. Pause (all
    or this episode) stops aria2c; it picks up where it left off on Resume (its
    .aria2 control file). give_up: asked once when the download crawls
    (too_slow()); True stops it (False returned) for a better-seeded release.
    One that stalls after it got something is started again, up to RESTARTS times:
    that asks the trackers for new peers, and keeps what is there."""
    slow_checked = False
    restarts = 0
    _reached[ep] = None
    _unwritten.discard(ep)
    while not _stopped(task_id, ep):
        if se.pause_event.is_set() or se.ep_pause_events[ep].is_set():
            signals.update_active_download.emit(ep, "⏸ Paused")
            time.sleep(0.5)
            continue
        proc = subprocess.Popen(aria2_command(torrent_file, temp_dir, file_index), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=CREATE_NO_WINDOW)
        se.active_aria2_processes.append(proc)
        se.ep_aria2_processes[ep] = proc
        marker = sparse.Marker(temp_dir).start()
        interrupted = slow = False
        started = time.monotonic()
        first = last = None                 # (total, bytes done, when): this run's share of the file
        try:
            for line in proc.stdout:
                if _stopped(task_id, ep) or se.pause_event.is_set() or se.ep_pause_events[ep].is_set():
                    interrupted = True
                    break
                if _CANT_WRITE.search(line):
                    _unwritten.add(ep)
                m = se._ARIA_PROGRESS_RE.search(line)
                if m:
                    pct = int(m.group(3))
                    last = (m.group(2), se._aria_to_bytes(m.group(1)), time.monotonic())
                    if last[1]:
                        _reached[ep] = pct
                    # A magnet's description comes first, with a size of its own.
                    if first is None or first[0] != last[0]:
                        first = last
                    if (give_up and not slow_checked
                            and too_slow(se._aria_to_bytes(m.group(1)), se._aria_to_bytes(m.group(2)),
                                         pct, time.monotonic() - started)):
                        slow_checked = True
                        if give_up():
                            signals.update_active_download.emit(
                                ep, "🐢 Too slow. Switching to a better-seeded release...")
                            interrupted = slow = True
                            break
                    peers = ""
                    if "SD:" in line:             # of the seeders the release list counts
                        peers = "   •   connected to " + line.split("SD:")[1].split()[0].rstrip("]")
                    signals.update_active_bar.emit(ep, pct)
                    signals.update_active_download.emit(
                        ep, f"🧲 {se._aria_convert_unit(m.group(4))}/s   •   {pct}% of "
                            f"{se._aria_convert_unit(m.group(2))}{peers}")
                elif "Metadata" in line or "magnet" in line.lower():
                    signals.update_active_download.emit(ep, "🧲 Finding peers...")
        finally:
            if interrupted:
                try:
                    proc.kill()
                except OSError:
                    pass
            code = proc.wait()
            marker.stop()
            if proc in se.active_aria2_processes:
                se.active_aria2_processes.remove(proc)
        if slow:
            return False
        if interrupted:
            continue                        # paused (loop waits) or cancelled (loop ends)
        if code == 0 and first:
            note_speed(last[1] - first[1], last[2] - first[2])
        if code != 0 and first and last[1] > first[1] and restarts < RESTARTS and ep not in _unwritten:
            restarts += 1
            _log.info("Ep %s: the torrent went quiet at %s%%, starting it again", ep, _reached[ep])
            signals.update_active_download.emit(ep, "🧲 It went quiet. Finding other peers...")
            continue
        return code == 0
    return False


def _better_waiting(names, season, ep, quality, get, prefer, release, tried, wrong=()):
    """download_torrent's give_up for this release: True when another release
    of the episode has at least twice its seeders (and a try is left for it).
    None on the last try: that one is never abandoned for being slow.
    wrong: releases found to be another episode, never worth waiting for."""
    if len(tried) >= RELEASE_TRIES:
        return None

    def better():
        try:
            other = torrent.find_release(names, season, ep, quality, get, prefer=prefer, skip=[*tried, *wrong])
        except torrent.TorrentError:
            return False
        return bool(other) and other.get("seeders", 0) >= 2 * max(1, release.get("seeders", 0))
    return better


def saved_preference(settings):
    """The release to look for when nobody picks one (Watchlist, Discord, or the
    episodes after the first): the release picked last time in the Downloader
    (group, resolution, codec), else 1080p. (A torrent_quality saved by older
    versions, when it had its own setting, is ignored.)"""
    pick = settings.get("torrent_pick")
    if isinstance(pick, dict) and pick.get("res"):
        return pick, pick["res"]
    return None, "1080p"


def _check_file(plan, video, names, season, ep, release, get, site_key, folder):
    """episode_check.Found for a finished download, before it joins the Library.
    A failing check never costs the episode."""
    looked = plan.wants(ep, release)
    try:
        found = episode_check.check(video, names, season, ep, get, picture=looked,
                                    reserve=episode_check.RESERVE if plan.big else 0)
    except Exception:
        _log.exception("Ep %s: checking that it's the right episode failed", ep)
        return episode_check.Found(episode_check.UNKNOWN)
    for skipped in plan.note(ep, release, looked, found.verdict):
        # Its pack holds a wrong file: the episodes let through unchecked are looked at too.
        path = os.path.join(folder, se.episode_filename(site_key, skipped, os.path.splitext(video)[1]))
        if os.path.isfile(path):
            episode_check.wait_for(site_key, skipped, path, dict(release, sure=False))
    return found


def run_torrent_task(site_key, episodes_list, download_dir, webhook_url, selected_sound, volume,
                     get=None, prefer=None, site_fallback=None):
    """Download `episodes_list` of profile `site_key` from Nyaa. Same signals and
    finish as core.selenium_engine.run_selenium_task.

    prefer: preference() of the release picked by hand, followed for every episode.
    site_fallback: run_selenium_task's remaining arguments (headless, concurrency,
    step_paths_override, ask_hd) -- episodes Nyaa doesn't have, or whose torrent
    fails, are then fetched from the profile's site in the same run (Watchlist and
    Discord downloads)."""
    from utils import arabic_subs
    from utils.database import log_history, note_started
    from utils.watch_later import end_download
    se.CURRENT_TASK_ID += 1
    task_id = se.CURRENT_TASK_ID
    episodes_list = list(episodes_list)
    se.cancel_event.clear()
    se.pause_event.clear()
    se.ep_pause_events.clear()
    se.ep_cancel_events.clear()
    se.ep_aria2_processes.clear()
    failed, done = [], []
    reasons = {}             # why each failed one did, for the history (core/run_outcome.py)
    awaiting = []            # downloaded, no Arabic subtitles yet: the site's episode instead
    folder = os.path.join(download_dir, safe_folder_name(site_key))
    temp_root = os.path.join(download_dir, TEMP_DIR)
    get = get or torrent._get
    with config_lock:
        saved, quality = saved_preference(app_settings)
        subdl_key = app_settings.get("subdl_api_key", "")
        deepl_key = app_settings.get("deepl_api_key", "")
        gemini_key, machine = arabic_subs.translation_choice(app_settings)
    prefer = prefer or saved
    if prefer and prefer.get("res"):
        quality = prefer["res"]
    names, season = torrent.show_names(site_key)
    plan, aside, unchecked = episode_check.Plan(episodes_list), [], []
    subs_from = {}
    is_film = film.length(site_key) is not None
    status = lambda text, color="#ffffff": signals.update_status.emit(f"Status: {text}", color)  # noqa: E731
    try:
        if not os.path.exists(ARIA2C_PATH):
            from utils.tools_manager import ensure_aria2c
            status("Preparing the downloader...", "#f39c12")
            ensure_aria2c()
        os.makedirs(folder, exist_ok=True)
        note_started(site_key)
        signals.update_progress.emit(0, len(episodes_list))
        signals.run_source.emit({"source": "torrent"})
        for ep in episodes_list:
            if se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id:
                break
            named, what = ("The film", "film") if is_film else (f"Ep {ep}", "episode")
            se.ep_pause_events.setdefault(ep, threading.Event())
            se.ep_cancel_events.setdefault(ep, threading.Event())
            signals.add_active_download.emit(ep)
            signals.update_active_download.emit(ep, "🔎 Looking on Nyaa and Torrentio...")
            status(f"Looking for {'the film' if is_film else named} on Nyaa and Torrentio...")
            tried, release, video, temp_dir = [], None, None, None
            wrong, found = episode_check.known_wrong(site_key, ep), None
            _unwritten.discard(ep)
            why = "no torrent was found"
            # A dead torrent (no peers, never gets its metadata) gives way to the
            # next-best release, up to RELEASE_TRIES of them.
            while len(tried) < RELEASE_TRIES and not _stopped(task_id, ep):
                try:
                    release = torrent.find_release(names, season, ep, quality, get, prefer=prefer,
                                                   skip=[*tried, *wrong])
                except torrent.TorrentError as e:
                    release = None
                    why = str(e)
                    status(f"❌ {e}", "#e74c3c")
                if not release:
                    break
                tried.append(release.get("hash") or release.get("title"))
                # No Arabic in the release and none on SubDL yet: the episode's
                # English subtitles are machine-translated after the download
                # (ensure_arabic), so the torrent is taken either way.
                status(f"{named}: {release_names.status_words(release)}", "#2ecc71")
                # Eight characters of the hash: all forty, and a pack's folder and
                # file names after them, passed Windows' 260 (Violet Evergarden's
                # film: aria2 stopped at once, "no seeders").
                temp_dir = os.path.join(temp_root, (release["hash"] or f"ep{ep}")[:8])
                os.makedirs(temp_dir, exist_ok=True)
                try:
                    file_index = release.get("file_index")
                    if release.get("torrent"):
                        source = os.path.join(temp_dir, "release.torrent")
                        data = get(release["torrent"])
                        with open(source, "wb") as f:
                            f.write(data)
                        if release.get("source") == "seadex":
                            # A season pack: this episode's file, found by name.
                            from core import seadex
                            file_index = seadex.file_index(data, release["filename"])
                            if file_index is None:
                                raise torrent.TorrentError("its file isn't in the season's torrent")
                    else:
                        source = release["magnet"]          # Torrentio: no .torrent file
                    ok = download_torrent(ep, source, temp_dir, task_id, file_index=file_index,
                                          give_up=_better_waiting(names, season, ep, quality, get, prefer,
                                                                  release, tried, wrong))
                    if not ok:
                        why = _unfinished_words(ep)
                except (torrent.TorrentError, OSError, KeyError) as e:
                    status(f"❌ {named}: {e}", "#e74c3c")
                    why = str(e) or UNKNOWN
                    ok = False
                video = video_in(temp_dir, release.get("filename")) if ok else None
                if video:
                    signals.update_active_download.emit(ep, f"🔎 Checking that it's the right {what}...")
                    found = _check_file(plan, video, names, season, ep, release, get, site_key, folder)
                    if found.verdict != episode_check.WRONG:
                        break
                    episode_check.mark_wrong(site_key, ep, release.get("hash"))
                    try:
                        kept = episode_check.set_aside(download_dir, site_key, video)
                    except OSError as e:
                        # It can't be moved: it stays where it is (nothing found wrong is deleted).
                        _log.warning("Ep %s: a wrong file couldn't be set aside (%s): %s", ep, e, video)
                        kept, temp_dir = video, None
                    video = None
                    why = "the releases found were another episode"
                    aside.append(ep)
                    status(f"{named}: not the right {what}, {found.why}. Trying another release.", "#f39c12")
                    signals.episode_doubted.emit({"profile": site_key, "ep": ep, "why": found.why,
                                                  "path": kept, "aside": True})
                    if temp_dir:
                        shutil.rmtree(temp_dir, ignore_errors=True)
                    if not _stopped(task_id, ep):
                        signals.update_active_download.emit(ep, "❌ That was another episode. Trying another release...")
                    continue
                shutil.rmtree(temp_dir, ignore_errors=True)
                if not _stopped(task_id, ep):
                    signals.update_active_download.emit(ep, "❌ That torrent didn't finish. Trying another...")
            if not video:
                if not _stopped(task_id, ep):
                    failed.append(ep)
                    reasons[ep] = why
                    _log.warning("%s Ep %s failed: %s (releases tried: %d)", site_key, ep, why, len(tried))
                    signals.update_active_download.emit(
                        ep, f"❌ No torrent found for this {what}." if not tried
                        else "❌ The releases found were another episode." if ep in aside
                        else "❌ The torrent didn't finish.")
                signals.remove_active_download.emit(ep)
                continue
            ext = os.path.splitext(video)[1]
            target = os.path.join(folder, se.episode_filename(site_key, ep, ext))
            try:
                os.replace(video, target)
            except OSError as e:
                # The old file open in mpv (re-downloading what's being watched),
                # or the drive gone: this episode fails, not the whole run (2026-12-09).
                shutil.rmtree(temp_dir, ignore_errors=True)
                status(f"❌ {named}: couldn't save it ({e.strerror or e})", "#e74c3c")
                failed.append(ep)
                reasons[ep] = f"it couldn't be saved ({e.strerror or e})"
                _log.warning("%s Ep %s couldn't be saved: %s", site_key, ep, e)
                signals.update_active_download.emit(ep, "❌ Couldn't save the episode. Is it open in the player?")
                signals.remove_active_download.emit(ep)
                continue
            shutil.rmtree(temp_dir, ignore_errors=True)
            signals.update_active_bar.emit(ep, 100)
            signals.update_active_download.emit(ep, "💬 Arabic subtitles...")
            try:
                from core import animetosho
                subs_from[ep] = arabic_subs.ensure_arabic(
                    target, names, season, ep, subdl_key, deepl_key, release["group"],
                    status=lambda text: status(f"{named}: {text}"), gemini_key=gemini_key, machine=machine,
                    # The releases seen with Arabic beside this one first (one
                    # picked by hand without it, say), by hash; then the show's.
                    borrow=lambda: animetosho.arabic_subtitles(names, season, ep, get,
                                                               donors=torrent.arabic_donors(release)))
            except Exception:
                _log.exception("Ep %s: getting Arabic subtitles failed", ep)
                subs_from[ep] = None
            if subs_from[ep] is None and site_fallback is not None and _set_aside(download_dir, site_key, ep,
                                                                                  target, release):
                # No Arabic anywhere yet: the site's episode (Arabic burned in) for
                # now; this file takes its place once subtitles turn up.
                del subs_from[ep]
                awaiting.append(ep)
                signals.update_active_download.emit(
                    ep, "💬 No Arabic subtitles yet. Getting the website's episode for now...")
                signals.remove_active_download.emit(ep)
                continue
            if found is not None and found.later is not None:
                episode_check.wait_for(site_key, ep, target, release, wait=found.later)
                unchecked.append(ep)
            else:
                episode_check.forget(site_key, ep)
            done.append(ep)
            # Done: it must not come back as "continue downloading?" at the next
            # launch (the site engine drops its finished episodes the same way).
            se._drop_from_session([ep])
            signals.remove_active_download.emit(ep)
            signals.update_progress.emit(len(done), len(episodes_list))
        cancelled = se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id
        to_site = failed + awaiting
        if not cancelled and not (to_site and site_fallback is not None):   # else the site takes over
            if not done:
                status("❌ No episode could be downloaded.", "#e74c3c")
            else:
                said = f"🎉 Done. {subtitle_summary(subs_from)} {check_summary(aside, unchecked)}".rstrip()
                status(said.replace("Ep 1", "the film") if is_film else said, "#2ecc71")
                _finish_alerts(site_key, failed, webhook_url, selected_sound, volume)
    except Exception:
        status("❌ The download stopped on an unexpected error. What happened is in app.log (Settings > Help).", "#e74c3c")
        _log.exception("The torrent download run stopped on an unexpected error")
        # The episodes it never got to failed too: the website's turn, or a retry.
        if not (se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id):
            for ep in episodes_list:
                if ep not in done and ep not in failed and ep not in awaiting \
                        and ep not in se.cancelled_episodes(episodes_list):
                    failed.append(ep)
                    reasons[ep] = UNEXPECTED
                    signals.remove_active_download.emit(ep)
    finally:
        end_download(site_key)
        try:
            if os.path.isdir(temp_root) and not os.listdir(temp_root):
                os.rmdir(temp_root)
        except OSError:
            pass
        cancelled = se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id
        to_site = sorted(failed + awaiting)
        if to_site and site_fallback is not None and not cancelled:
            # Not on Nyaa (or the torrent failed, or it has no Arabic subtitles
            # yet): the profile's site, same run. Its finish (history, success
            # screen, sound) covers those episodes.
            if done:
                log_history(site_key, se.compact_spec(done), "Success",
                            "Completed successfully. (torrent, Nyaa)")
                _after_download(site_key, done, folder)
            status(f"From the website: Ep {se.compact_spec(to_site)}...", "#f39c12")
            why = {ep: reasons.get(ep) or UNKNOWN for ep in failed}
            why.update({ep: NO_ARABIC for ep in awaiting})
            for reason, eps in _by_value(why).items():
                _log.info("%s Ep %s from the website: %s", site_key, se.compact_spec(eps), reason)
            signals.run_source.emit({"source": "website", "why": why, "done": len(done),
                                     "total": len(done) + len(to_site)})
            try:
                se.run_selenium_task(site_key, to_site, download_dir, site_fallback.get("headless", True),
                                     webhook_url, selected_sound, volume, site_fallback.get("concurrency", 3),
                                     site_fallback.get("step_paths_override"), bool(site_fallback.get("ask_hd")))
            finally:
                if awaiting:
                    _restore_missing(download_dir, site_key, awaiting)
        else:
            if awaiting:                    # cancelled before the site's turn: keep the torrent files
                _restore_missing(download_dir, site_key, awaiting)
            _finish(site_key, episodes_list, done, failed, folder, task_id, log_history, reasons)


def _set_aside(download_dir, site_key, ep, video, release):
    """Park `video` until it has Arabic subtitles (utils/awaiting_subs.py).
    False when it can't be moved: it is kept as it is then."""
    from utils import awaiting_subs
    try:
        awaiting_subs.park(download_dir, site_key, ep, video, (release or {}).get("group", ""),
                           donors=torrent.arabic_donors(release or {}))
    except OSError:
        _log.exception("Ep %s: couldn't set the episode aside until its Arabic subtitles come", ep)
        return False
    return True


def _restore_missing(download_dir, site_key, eps):
    """The episodes the site couldn't give either keep their torrent file."""
    from utils import awaiting_subs
    try:
        back = awaiting_subs.restore_missing(download_dir, site_key, eps)
    except Exception:
        _log.exception("Couldn't bring back episodes waiting for Arabic subtitles")
        return
    if back:
        try:
            from utils.watch_later import note_downloaded
            note_downloaded(site_key, back)
        except Exception:
            _log.exception("Couldn't mark the episodes downloaded in the Library")


def check_summary(aside, unchecked):
    """'Not checked yet: Ep 4.' and the wrong files set aside, or ""."""
    from utils.storage import episode_spec
    parts = []
    if aside:
        parts.append(f"A wrong file was set aside for Ep {episode_spec(sorted(set(aside)))}.")
    if unchecked:
        parts.append(f"Not checked yet: Ep {episode_spec(unchecked)}, the app will look again later.")
    return " ".join(parts)


def subtitle_summary(subs_from):
    """'Arabic subtitles: in the file for Ep 1-2; translated by DeepL for Ep 3.'"""
    from utils.storage import episode_spec
    words = {"track": "in the video", "file": "already beside it",
             "release": "from another release of the episode", "subdl": "from SubDL",
             "deepl": "translated by DeepL", "gemini": "machine-translated by Gemini (SubDL had none yet)",
             None: "none found"}
    parts = []
    for key, word in words.items():
        eps = [ep for ep, v in subs_from.items() if v == key]
        if eps:
            parts.append(f"{word} for Ep {episode_spec(eps)}")
    return ("Arabic subtitles: " + "; ".join(parts) + ".") if parts else ""


def _finish_alerts(site_key, failed, webhook_url, selected_sound, volume):
    import ctypes
    import json
    import urllib.request
    if webhook_url:
        def send():
            text = f"🎉Successfully finished downloading episodes for {site_key}🎉"
            if failed:
                text += f"\n⚠️ Note: {len(failed)} episode{'s' if len(failed) > 1 else ''} failed to download."
            req = urllib.request.Request(webhook_url, data=json.dumps({"content": text}).encode(),
                                         headers={"Content-Type": "application/json",
                                                  "User-Agent": "Mozilla/5.0"})
            try:
                urllib.request.urlopen(req, timeout=5)
            except Exception as e:
                _log.warning("The Discord message wasn't sent: %s", e)
        threading.Thread(target=send, daemon=True).start()
    try:
        if selected_sound and os.path.exists(selected_sound):
            path = selected_sound.replace("\\", "/")
            mci = ctypes.windll.winmm.mciSendStringW
            mci("close custom_audio", None, 0, None)
            mci(f'open "{path}" type mpegvideo alias custom_audio', None, 0, None)
            mci(f"setaudio custom_audio volume to {volume * 10}", None, 0, None)
            mci("play custom_audio", None, 0, None)
    except Exception:
        pass


def _after_download(site_key, done, folder):
    try:
        from utils.watch_later import note_downloaded
        note_downloaded(site_key, done)         # the site's notes (template) stay as they are
    except Exception:
        _log.exception("Couldn't mark the episodes downloaded in the Library")
    try:
        from utils.skip_times import queue_folder
        queue_folder(folder)
    except Exception:
        _log.exception("Couldn't queue the folder for opening and ending times")


def _finish(site_key, episodes_list, done, failed, folder, task_id, log_history, reasons=None):
    cancelled = se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id
    state, notes = outcome(episodes_list, failed,
                           [e for e in se.cancelled_episodes(episodes_list) if e not in done],
                           reasons, stopped=cancelled)
    log_history(site_key, se.compact_spec(episodes_list) if episodes_list else "", state,
                notes + " (torrent, Nyaa)")
    if done:
        _after_download(site_key, done, folder)
    # A run another one has replaced says nothing more: the page is that one's.
    if se.CURRENT_TASK_ID == task_id:
        if cancelled:
            signals.update_status.emit("Status: ❌ Download Cancelled.", "#e74c3c")
        signals.update_buttons.emit(True, False, True)
        se.finish_event.clear()
    if not cancelled:
        signals.run_report.emit({"profile": site_key, "episodes": list(episodes_list),
                                 "failed": sorted(set(failed)),
                                 "cancelled": [e for e in se.cancelled_episodes(episodes_list)
                                               if e not in done]})
    if not cancelled and done:
        signals.task_finished.emit(failed)
    else:
        time.sleep(2)
        if se.CURRENT_TASK_ID == task_id:
            signals.task_cancelled.emit()
