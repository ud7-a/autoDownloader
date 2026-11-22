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
import shutil
import subprocess
import threading
import time
import traceback

from core import selenium_engine as se
from core import torrent
from core.signals import signals
from utils.config import ARIA2C_PATH, app_settings, config_lock
from utils.naming import safe_folder_name

CREATE_NO_WINDOW = 0x08000000
STALL_SECONDS = 240          # no progress at all for this long: give up on the release
RELEASE_TRIES = 3            # releases tried per episode before it counts as failed
TEMP_DIR = ".aed-torrents"   # inside the download folder: the move is a rename


def aria2_command(torrent_file, temp_dir, file_index=None):
    """aria2c's arguments for a .torrent file or a magnet link (Torrentio's).
    file_index: the episode's file in a season pack (0-based, as Torrentio
    counts); only that file is downloaded."""
    cmd = [ARIA2C_PATH, torrent_file, f"--dir={temp_dir}", "--seed-time=0",
           "--bt-stop-timeout=" + str(STALL_SECONDS), "--summary-interval=1",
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


def _stopped(task_id, ep):
    return (se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id
            or (se.ep_cancel_events.get(ep) and se.ep_cancel_events[ep].is_set()))


def download_torrent(ep, torrent_file, temp_dir, task_id, file_index=None):
    """Run aria2c until the file is complete (`torrent_file`: a .torrent path or
    a magnet link). True when it is; False on a cancel or a failure. Pause (all
    or this episode) stops aria2c; it picks up where it left off on Resume (its
    .aria2 control file)."""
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
        interrupted = False
        try:
            for line in proc.stdout:
                if _stopped(task_id, ep) or se.pause_event.is_set() or se.ep_pause_events[ep].is_set():
                    interrupted = True
                    break
                m = se._ARIA_PROGRESS_RE.search(line)
                if m:
                    pct = int(m.group(3))
                    peers = ""
                    if "SD:" in line:
                        peers = "   •   " + line.split("SD:")[1].split()[0].rstrip("]") + " seeders"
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
            if proc in se.active_aria2_processes:
                se.active_aria2_processes.remove(proc)
        if interrupted:
            continue                        # paused (loop waits) or cancelled (loop ends)
        return code == 0
    return False




def saved_preference(settings):
    """The release to look for when nobody picks one (Watchlist, Discord, or the
    episodes after the first): the release picked last time in the Downloader
    (group, resolution, codec), else 1080p. (A torrent_quality saved by older
    versions, when it had its own setting, is ignored.)"""
    pick = settings.get("torrent_pick")
    if isinstance(pick, dict) and pick.get("res"):
        return pick, pick["res"]
    return None, "1080p"


def site_lists(site_key, ep):
    """Whether profile `site_key`'s website listed Ep `ep` at its last check
    (Search, or the Watchlist's half-hourly one). Unknown counts as yes.
    Torrents often have an airing show's new episode first: Black Clover S2 Ep 9
    was on Nyaa and Torrentio while the website still ended at Ep 8."""
    from utils.config import sites_data
    with config_lock:
        bounds = (sites_data.get(site_key) or {}).get("episode_bounds")
    try:
        return int(ep) <= int(bounds[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return True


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
    from utils.database import log_history
    se.CURRENT_TASK_ID += 1
    task_id = se.CURRENT_TASK_ID
    episodes_list = list(episodes_list)
    se.cancel_event.clear()
    se.pause_event.clear()
    se.ep_pause_events.clear()
    se.ep_cancel_events.clear()
    se.ep_aria2_processes.clear()
    failed, done = [], []
    folder = os.path.join(download_dir, safe_folder_name(site_key))
    temp_root = os.path.join(download_dir, TEMP_DIR)
    get = get or torrent._get
    with config_lock:
        saved, quality = saved_preference(app_settings)
        subdl_key = app_settings.get("subdl_api_key", "")
        deepl_key = app_settings.get("deepl_api_key", "")
    prefer = prefer or saved
    if prefer and prefer.get("res"):
        quality = prefer["res"]
    names, season = torrent.show_names(site_key)
    subs_from = {}
    status = lambda text, color="#ffffff": signals.update_status.emit(f"Status: {text}", color)  # noqa: E731
    try:
        if not os.path.exists(ARIA2C_PATH):
            from utils.tools_manager import ensure_aria2c
            status("Preparing the downloader...", "#f39c12")
            ensure_aria2c()
        os.makedirs(folder, exist_ok=True)
        signals.update_progress.emit(0, len(episodes_list))
        for ep in episodes_list:
            if se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id:
                break
            se.ep_pause_events.setdefault(ep, threading.Event())
            se.ep_cancel_events.setdefault(ep, threading.Event())
            signals.add_active_download.emit(ep)
            signals.update_active_download.emit(ep, "🔎 Looking on Nyaa and Torrentio...")
            status(f"Looking for Ep {ep} on Nyaa and Torrentio...")
            tried, release, video, temp_dir = [], None, None, None
            no_arabic = False
            # A dead torrent (no peers, never gets its metadata) gives way to the
            # next-best release, up to RELEASE_TRIES of them.
            while len(tried) < RELEASE_TRIES and not _stopped(task_id, ep):
                try:
                    release = torrent.find_release(names, season, ep, quality, get, prefer=prefer,
                                                   skip=tried)
                except torrent.TorrentError as e:
                    release = None
                    status(f"❌ {e}", "#e74c3c")
                if not release:
                    break
                tried.append(release.get("hash") or release.get("title"))
                # Watchlist / Discord: a torrent is only worth it if the episode
                # will have Arabic subtitles -- a track in the release, or SubDL
                # already listing it. Otherwise the website (Arabic in the video),
                # if it has the episode yet -- if not, the torrent is all there is.
                if (site_fallback is not None and len(tried) == 1 and not release.get("arabic")
                        and site_lists(site_key, ep)
                        and not arabic_subs.subdl_has(subdl_key, names, season, ep)):
                    no_arabic = True
                    break
                via = " (Torrentio)" if release.get("source") == "torrentio" else ""
                status(f"Ep {ep}: {release['title']}{via}", "#2ecc71")
                temp_dir = os.path.join(temp_root, release["hash"] or f"ep{ep}")
                os.makedirs(temp_dir, exist_ok=True)
                try:
                    if release.get("torrent"):
                        source = os.path.join(temp_dir, "release.torrent")
                        with open(source, "wb") as f:
                            f.write(get(release["torrent"]))
                    else:
                        source = release["magnet"]          # Torrentio: no .torrent file
                    ok = download_torrent(ep, source, temp_dir, task_id, file_index=release.get("file_index"))
                except (torrent.TorrentError, OSError, KeyError) as e:
                    status(f"❌ Ep {ep}: {e}", "#e74c3c")
                    ok = False
                video = video_in(temp_dir, release.get("filename")) if ok else None
                if video:
                    break
                shutil.rmtree(temp_dir, ignore_errors=True)
                if not _stopped(task_id, ep):
                    signals.update_active_download.emit(ep, "❌ That torrent didn't finish. Trying another...")
            if not video:
                if not _stopped(task_id, ep):
                    failed.append(ep)
                    signals.update_active_download.emit(
                        ep, "💬 No Arabic subtitles for the torrent yet: the website instead." if no_arabic
                        else "❌ No torrent found for this episode." if not tried
                        else "❌ The torrent didn't finish.")
                    if no_arabic:
                        status(f"Ep {ep}: no Arabic subtitles for its torrent yet; the website has them "
                               "in the video.", "#f39c12")
                signals.remove_active_download.emit(ep)
                continue
            ext = os.path.splitext(video)[1]
            target = os.path.join(folder, se.episode_filename(site_key, ep, ext))
            os.replace(video, target)
            shutil.rmtree(temp_dir, ignore_errors=True)
            signals.update_active_bar.emit(ep, 100)
            signals.update_active_download.emit(ep, "💬 Arabic subtitles...")
            try:
                subs_from[ep] = arabic_subs.ensure_arabic(
                    target, names, season, ep, subdl_key, deepl_key, release["group"],
                    status=lambda text: status(f"Ep {ep}: {text}"))
            except Exception:
                traceback.print_exc()
                subs_from[ep] = None
            done.append(ep)
            signals.remove_active_download.emit(ep)
            signals.update_progress.emit(len(done), len(episodes_list))
        cancelled = se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id
        if not cancelled and not (failed and site_fallback is not None):   # else the site takes over
            if not done:
                status("❌ No episode could be downloaded.", "#e74c3c")
            else:
                status(f"🎉 Done. {subtitle_summary(subs_from)}", "#2ecc71")
                _finish_alerts(site_key, failed, webhook_url, selected_sound, volume)
    except Exception:
        status("❌ Critical Error Occurred. Check console.", "#e74c3c")
        traceback.print_exc()
    finally:
        try:
            if os.path.isdir(temp_root) and not os.listdir(temp_root):
                os.rmdir(temp_root)
        except OSError:
            pass
        cancelled = se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id
        if failed and site_fallback is not None and not cancelled:
            # Not on Nyaa (or the torrent failed): the profile's site, same run.
            # Its finish (history, success screen, sound) covers those episodes.
            if done:
                log_history(site_key, se.compact_spec(done), "Success",
                            "Completed successfully. (torrent, Nyaa)")
                _after_download(site_key, done, folder)
            status(f"From the website: Ep {se.compact_spec(failed)}...", "#f39c12")
            se.run_selenium_task(site_key, sorted(failed), download_dir, site_fallback.get("headless", True),
                                 webhook_url, selected_sound, volume, site_fallback.get("concurrency", 3),
                                 site_fallback.get("step_paths_override"), bool(site_fallback.get("ask_hd")))
        else:
            _finish(site_key, episodes_list, done, failed, folder, task_id, log_history)


def subtitle_summary(subs_from):
    """'Arabic subtitles: in the file for Ep 1-2; translated by DeepL for Ep 3.'"""
    from utils.storage import episode_spec
    words = {"track": "in the video", "file": "already beside it", "subdl": "from SubDL",
             "deepl": "translated by DeepL", None: "none found"}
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
            except Exception:
                pass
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
        traceback.print_exc()
    try:
        from utils.skip_times import queue_folder
        queue_folder(folder)
    except Exception:
        traceback.print_exc()


def _finish(site_key, episodes_list, done, failed, folder, task_id, log_history):
    cancelled = se.cancel_event.is_set() or se.CURRENT_TASK_ID != task_id
    if cancelled:
        state, notes = "Cancelled", "Stopped by user."
    elif not done:
        state, notes = "Failed", f"Failed: {len(failed)} out of {len(episodes_list)}."
    elif failed:
        state, notes = "Partial", f"Failed: {len(failed)}"
    else:
        state, notes = "Success", "Completed successfully."
    log_history(site_key, se.compact_spec(episodes_list) if episodes_list else "", state,
                notes + " (torrent, Nyaa)")
    if done:
        _after_download(site_key, done, folder)
    if cancelled:
        signals.update_status.emit("Status: ❌ Download Cancelled.", "#e74c3c")
    signals.update_buttons.emit(True, False, True)
    se.finish_event.clear()
    if not cancelled:
        signals.run_report.emit({"profile": site_key, "episodes": list(episodes_list),
                                 "failed": sorted(set(failed))})
    if not cancelled and done:
        signals.task_finished.emit(failed)
    else:
        time.sleep(2)
        if se.CURRENT_TASK_ID == task_id:
            signals.task_cancelled.emit()
