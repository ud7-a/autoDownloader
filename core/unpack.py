"""Take the episode out of an archive a file host sent.

The host decides what is in the archive, so nothing in it is trusted. Only the
biggest video is taken, it is written under a name of ours, and never more bytes
than the archive said it has. Unpacking everything, as before, let a .tar.gz with
a file called "../../x" write outside the episode's folder: Python's own tar
unpacking has no path check before 3.14.
"""
import os
import re
import shutil
import tarfile
import zipfile

from utils.naming import VIDEO_EXTENSIONS

ARCHIVES = (".zip", ".tar", ".gz", ".bz2", ".rar", ".7z")
MAX_BYTES = 60 * 1024 ** 3          # no episode or film is bigger: a "zip bomb" is
KEEP_FREE = 1024 ** 3               # left free on the drive
_CHUNK = 1 << 20


class UnpackError(Exception):
    """The archive holds nothing the app will take. Trying again changes nothing."""


def is_archive(name):
    return name.lower().endswith(ARCHIVES)


def _ext(name):
    """The video extension of a name in the archive, or ""."""
    ext = os.path.splitext(re.split(r"[\\/]", name)[-1])[1].lower()
    return ext if ext in VIDEO_EXTENSIONS else ""


def _pick(files):
    """The biggest video of [(name, size, member)]."""
    videos = [f for f in files if _ext(f[0])]
    if not videos:
        raise UnpackError("the archive has no video in it")
    return max(videos, key=lambda f: f[1])


def _check_size(size, folder):
    if size > MAX_BYTES:
        raise UnpackError(f"the video in the archive says it is {size / 1024 ** 3:.0f} GB")
    if size + KEEP_FREE > shutil.disk_usage(folder).free:
        raise UnpackError("there isn't enough free space to unpack it")


def _copy(src, path, size):
    """Copy at most `size` bytes: what the archive says can be a lie."""
    done = 0
    with open(path, "wb") as out:
        while chunk := src.read(_CHUNK):
            done += len(chunk)
            if done > size:
                raise UnpackError("the archive holds more than it says")
            out.write(chunk)
    if done != size:
        raise OSError(f"the archive is incomplete ({done:,} of {size:,} bytes)")


def _from_7z(path, folder, target):
    """py7zr writes files itself, so it gets a folder of its own to do it in."""
    import py7zr
    with py7zr.SevenZipFile(path, mode="r") as z:
        inside = z.list()
        name, size, _ = _pick([(i.filename, i.uncompressed or 0, None) for i in inside
                               if i.is_file and not i.is_symlink])
        _check_size(size, folder)
        # The files packed before the video are unpacked on the way to it, not written.
        everything = sum(i.uncompressed or 0 for i in inside)
        if everything > MAX_BYTES:
            raise UnpackError(f"the archive says it holds {everything / 1024 ** 3:.0f} GB")
    own = os.path.join(folder, "7z")
    shutil.rmtree(own, ignore_errors=True)
    os.makedirs(own)
    with py7zr.SevenZipFile(path, mode="r", max_extract_size=everything) as z:
        z.extract(path=own, targets=[name])
    found = [os.path.join(root, f) for root, _dirs, files in os.walk(own) for f in files]
    if len(found) != 1 or os.path.islink(found[0]) or os.path.getsize(found[0]) != size:
        raise UnpackError("the archive didn't hold what it says")
    os.replace(found[0], target + _ext(name))
    shutil.rmtree(own, ignore_errors=True)
    return target + _ext(name)


def take_video(path, folder):
    """Put the biggest video of the archive `path` in `folder`; returns its path.
    UnpackError when it holds none, or one the app won't take. Any other error
    can be a file still in use, and may pass."""
    target = os.path.join(folder, "episode")
    low = path.lower()
    if low.endswith(".7z"):
        return _from_7z(path, folder, target)
    if low.endswith(".zip"):
        archive = zipfile.ZipFile(path)
        files = [(i.filename, i.file_size, i) for i in archive.infolist() if not i.is_dir()]
        read = archive.open
    elif low.endswith(".rar"):
        import rarfile
        archive = rarfile.RarFile(path)
        files = [(i.filename, i.file_size or 0, i) for i in archive.infolist() if i.is_file()]
        read = archive.open
    else:                                     # .tar, .tar.gz, .tar.bz2
        archive = tarfile.open(path)
        read = archive.extractfile
        files = None
    with archive:
        if files is None:                     # links and devices are not files
            files = [(m.name, m.size, m) for m in archive if m.isreg()]
        name, size, member = _pick(files)
        _check_size(size, folder)
        out = target + _ext(name)
        with read(member) as src:
            _copy(src, out, size)
    return out
