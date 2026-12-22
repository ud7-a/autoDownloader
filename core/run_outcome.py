"""How a download run ended, for the history: its status and a line that says why.

Both engines (core/torrent_engine.py, core/selenium_engine.py) end here, so the
same run reads the same from either. Before, a run whose every episode was
cancelled one by one was kept as "Failed: 0 out of 3", and a real failure said
how many episodes failed but never why (2026-12-23).
"""

SUCCESS, PARTIAL, FAILED, CANCELLED = "Success", "Partial", "Failed", "Cancelled"

UNEXPECTED = "the app hit an unexpected error (details in app.log)"
UNKNOWN = "it couldn't be downloaded"


def outcome(episodes, failed, cancelled, reasons=None, stopped=False):
    """(status, note) of a run over `episodes`. failed / cancelled: the episodes
    that did, `cancelled` one by one; stopped: the whole run was. reasons:
    {episode: why it failed}, in words that follow a colon."""
    if stopped:
        return CANCELLED, "Stopped by user."
    episodes = sorted(set(episodes))
    failed = [e for e in episodes if e in set(failed)]
    cancelled = [e for e in episodes if e in set(cancelled) and e not in failed]
    total, got = len(episodes), len(episodes) - len(failed) - len(cancelled)
    if not failed:
        if not got:
            return CANCELLED, ("Every episode was skipped." if not total else "You cancelled it."
                               if total == 1 else f"You cancelled all {total} episodes.")
        if not cancelled:
            return SUCCESS, "Completed successfully."
        return PARTIAL, f"{got} of {total} downloaded, {len(cancelled)} cancelled."
    status = PARTIAL if got else FAILED
    why = _by_reason(failed, reasons or {})
    if total == 1:
        return status, _sentence(why[0][0])
    if len(failed) == total and len(why) == 1:
        return status, f"All {total} failed: {why[0][0]}."
    head = [f"{got} of {total} downloaded", f"{len(failed)} failed"]
    if cancelled:
        head.append(f"{len(cancelled)} cancelled")
    from core.selenium_engine import compact_spec
    return status, " ".join([", ".join(head) + ".", *(f"Ep {compact_spec(eps)}: {reason}."
                                                       for reason, eps in why)])


def _by_reason(failed, reasons):
    """[(reason, [episodes])], in the order the episodes come."""
    out = {}
    for ep in failed:
        out.setdefault((str(reasons.get(ep) or "").strip().rstrip(".") or UNKNOWN), []).append(ep)
    return list(out.items())


def _sentence(text):
    return text[:1].upper() + text[1:] + "."


def corrected(status, notes):
    """(status, notes) of a line in the history as it should have been written:
    one kept as "Failed" before 2026-12-23 although no episode had failed. The
    website engine counted the cancelled ones ("Failed/Cancelled: 0/2 out of
    2."); a torrent's line only says none failed, not what ended it."""
    notes = str(notes or "")
    if status != FAILED:
        return status, notes
    if notes.startswith("Failed/Cancelled: 0/"):
        return CANCELLED, "Cancelled before it finished."
    if notes.startswith("Failed: 0 out of"):
        return CANCELLED, "Ended early, no episode failed." + (" (torrent, Nyaa)" if "(torrent" in notes else "")
    return status, notes
