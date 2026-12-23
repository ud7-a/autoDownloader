"""The download servers of a website, as the Website downloads page shows them.

Every show keeps its own copy of its site's servers (a profile's "step_paths"),
because the engine reads one profile. They are the website's all the same: a
change belongs to every show on it. This works out, from the profiles as they
are, which shows share one list and which has a list of its own, what the app
still keeps up to date, and what each step says in words. Qt-free.
"""
import collections
import copy
import re

from core.site_flows import DEFAULT_SITE_FLOWS, flow_fingerprint
from core.site_health import host_of, lookup, site_key

APP, EDITED, ADDED = "app", "edited", "added"     # whose version of a server it is


def _paths(profile):
    paths = profile.get("step_paths") if isinstance(profile, dict) else None
    return paths if isinstance(paths, dict) else {}


def same(a, b):
    """The same servers, in the same order, with the same steps."""
    try:
        return flow_fingerprint(a or {}) == flow_fingerprint(b or {})
    except (TypeError, ValueError, AttributeError):
        return a == b


def built_in(url):
    """A copy of the servers the app ships for `url`'s website, or {}."""
    flow = lookup(DEFAULT_SITE_FLOWS, url)
    return copy.deepcopy(flow["step_paths"]) if flow else {}


def listed(profiles):
    """The profiles that are the user's, without a running download's own."""
    return {n: p for n, p in profiles.items() if isinstance(p, dict) and not p.get("_transient")}


def groups(profiles):
    """[(site key, host, [show names])], in the order the sites first appear.
    Shows with no website (torrents only) come last, under the key ""."""
    found = {}
    for name, profile in listed(profiles).items():
        url = profile.get("url") or ""
        key = site_key(url)
        found.setdefault(key, (collections.Counter(), []))
        found[key][0][host_of(url)] += 1
        found[key][1].append(name)
    out = [(key, hosts.most_common(1)[0][0], names) for key, (hosts, names) in found.items() if key]
    if "" in found:
        out.append(("", "", found[""][1]))
    return out


def on_site(profiles, key):
    return [n for n, p in listed(profiles).items() if site_key(p.get("url") or "") == key]


def shared(profiles, url):
    """A copy of the servers `url`'s website uses: the list most of its shows
    have; between equals the app's own, then the first. A site with no show yet
    has the app's, or none ({})."""
    key, own = site_key(url), built_in(url)
    if not key:
        return {}
    count, lists = collections.Counter(), {}
    for name in on_site(profiles, key):
        paths = _paths(profiles[name])
        if not paths:
            continue
        try:
            mark = flow_fingerprint(paths)
        except (TypeError, ValueError, AttributeError):
            continue
        count[mark] += 1
        lists.setdefault(mark, paths)
    if not count:
        return own
    most = max(count.values())
    best = [m for m in lists if count[m] == most]
    mine = flow_fingerprint(own) if own else None
    return copy.deepcopy(lists[mine if mine in best else best[0]])


def has_own(profiles, name):
    """Show `name` has other servers than its website's other shows."""
    profile = profiles.get(name) or {}
    paths = _paths(profile)
    return bool(paths) and bool(site_key(profile.get("url") or "")) \
        and not same(paths, shared(profiles, profile["url"]))


def sharing(profiles, url):
    """The shows on `url`'s website that use its shared servers."""
    return [n for n in on_site(profiles, site_key(url)) if not has_own(profiles, n)]


def whose(name, steps, url):
    """APP while a server is as the app ships it (updates reach it), EDITED once
    its steps differ, ADDED for one the app doesn't ship. None on a website the
    app has no servers for: they are all the user's there."""
    flow = built_in(url)
    if not flow:
        return None
    theirs = {str(n).strip(): s for n, s in flow.items()}.get(name.strip())
    if theirs is None:
        return ADDED
    return APP if same({"": steps}, {"": theirs}) else EDITED


def problem_with(profile):
    """Why a show's file can't be imported, or ""."""
    if not isinstance(profile, dict) or not (profile.get("url") or profile.get("step_paths")):
        return "This file is not a show exported from this page."
    url = profile.get("url") or ""
    if not isinstance(url, str) or (url and not re.match(r"https?://", url, re.I)):
        return "Its address is not a website's."
    paths = profile.get("step_paths") or {}
    if not isinstance(paths, dict) or not all(
            isinstance(steps, list) and all(isinstance(step, dict) for step in steps) for steps in paths.values()):
        return "Its list of servers can't be read."
    return ""


def foreign_scripts(profile):
    """The servers of `profile` that run a page script the app doesn't ship. A
    script can do anything on the page it runs in, also where the user is signed in."""
    ours = {step["script"].strip() for flow in DEFAULT_SITE_FLOWS.values()
            for steps in flow["step_paths"].values() for step in steps if step.get("script")}
    return [name.strip() for name, steps in _paths(profile).items()
            if any(step.get("script") and str(step["script"]).strip() not in ours for step in steps)]


# --- in words -------------------------------------------------------------------

_NAMES = {"google": "Google Drive", "google drive": "Google Drive", "mediafire": "Mediafire"}
_GROUP = re.compile(r"^FHD\s*-\s*(?=\S)")


def display_name(name):
    """A server's name as shown: "FHD - Google" is Google Drive. All of the app's
    are for the FHD version, so the prefix tells nothing."""
    short = _GROUP.sub("", name.strip())
    return _NAMES.get(short.lower(), short)


_LITERAL = r"(?:'([^']+)'|\"([^\"]+)\")"
_TEXT = r"(?:\.|text\(\)|normalize-space\((?:\.|text\(\))?\))"
# ...[contains(., 'FHD')], ...[contains(translate(., 'ABC', 'abc'), 'google')])[last()], ...[text()='Go']
_SAYS = re.compile(r"(?:contains\((?:translate\(" + _TEXT + r",[^)]*\)|" + _TEXT + r"),\s*" + _LITERAL
                   + r"\)|" + _TEXT + r"\s*=\s*" + _LITERAL + r")\]\)?(?:\[last\(\)\])?$")
_LINK = re.compile(r"contains\(@data-src,\s*'([\w.-]+)'\)")
_DOWNLOAD = re.compile(r"""(?:@id|@data-action)\s*=\s*['"]download\w*['"]\]$""", re.I)
_KNOWN = {'//*[@id="file"]/div[3]/div/a': "Press the download button"}       # Workupload's
_HOSTS = {"google": "Google", "mediafire": "Mediafire", "workupload": "Workupload"}


def say(step):
    """One step as a sentence. An address in the page nothing is known about says
    so instead of guessing."""
    if step.get("script"):
        return "Run a page script"
    x = (step.get("xpath") or "").strip()
    if not x:
        return "Nothing chosen yet"
    if x in _KNOWN:
        return _KNOWN[x]
    if x[0] not in "/(":                       # button text, as typed: "Download", "Go#last", "Go#2"
        text, _, which = x.partition("#")
        text, which = text.strip(), which.strip().lower()
        if which == "last":
            return f"Press the last “{text}”"
        return f"Press “{text}”, number {which} on the page" if which else f"Press “{text}”"
    found = _SAYS.search(x)
    if found:
        text = next(g for g in found.groups() if g)
        return f"Press “{_HOSTS.get(text, text)}”"
    if _DOWNLOAD.search(x):
        return "Press the download button"
    found = _LINK.search(x)
    if found:
        return f"Press the {found.group(1)} link"
    return "Press an element of the page"


def wait_words(step):
    try:
        return f"then wait {float(step.get('delay', 5.0)):g} s"
    except (TypeError, ValueError):
        return ""
