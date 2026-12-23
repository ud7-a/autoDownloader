"""The keys the app saves (Discord webhook, cloud token, API keys), encrypted.

Windows' own protection (DPAPI) encrypts them for this Windows account on this PC:
another account, another PC or a copied settings file can't read them. A program
running as the same user still can, as with any app that signs in by itself.

Before, they were base64 written backwards, which anyone could undo. open_secret()
still reads that, so an older settings file or backup keeps its keys.

Only the standard library here: the background watcher uses it too.
"""
import base64
import ctypes
import sys

PREFIX = "dpapi:"


class Unreadable(Exception):
    """Encrypted by another Windows account or PC."""


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(name, raw):
    if sys.platform != "win32":
        raise OSError("DPAPI is part of Windows")
    from ctypes import wintypes
    call = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
    call.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    call.restype = wintypes.BOOL
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    buffer = ctypes.create_string_buffer(raw, len(raw))
    given, got = _Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), _Blob()
    # 1: CRYPTPROTECT_UI_FORBIDDEN, never a window.
    if not call(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(got)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(got.data, got.size)
    finally:
        free(ctypes.cast(got.data, ctypes.c_void_p))


def _disguise(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")[::-1]


def is_sealed(stored):
    return isinstance(stored, str) and stored.startswith(PREFIX)


def seal(text):
    """`text` as it is saved. Where Windows can't encrypt it, the old disguise:
    losing the key would be worse."""
    if not text:
        return ""
    try:
        return PREFIX + base64.b64encode(_dpapi("CryptProtectData", text.encode("utf-8"))).decode("ascii")
    except OSError:
        return _disguise(text)


def open_secret(stored):
    """The text behind a saved value, whichever version of the app saved it.
    Raises Unreadable for one encrypted elsewhere."""
    # Twice at most: an older version that found an encrypted value took it for the
    # key itself, and disguised it when it saved.
    for _ in range(3):
        if not stored:
            return ""
        if is_sealed(stored):
            try:
                raw = base64.b64decode(stored[len(PREFIX):], validate=True)
                return _dpapi("CryptUnprotectData", raw).decode("utf-8")
            except (OSError, ValueError) as e:
                raise Unreadable(str(e)) from e
        try:
            text = base64.b64decode(stored[::-1].encode("utf-8"), validate=True).decode("utf-8")
        except ValueError:
            return stored                     # typed into the file by hand
        if not is_sealed(text):
            return text
        stored = text
    return ""


# The settings that are secrets, and the one that used to be saved as it was typed.
SETTINGS = ("discord_webhook", "cloud_token", "subdl_api_key", "deepl_api_key",
            "gemini_api_key", "captcha_api_key")
_PLAIN_BEFORE = ("captcha_api_key",)


def open_setting(key, stored):
    """open_secret() for the setting `key`."""
    if key in _PLAIN_BEFORE and not is_sealed(stored):
        return stored or ""
    return open_secret(stored)


def seal_settings(settings):
    """Encrypt what is still disguised or plain in saved settings (a backup's), in
    place. True when something changed."""
    changed = False
    for key in SETTINGS:
        stored = settings.get(key)
        if not stored or not isinstance(stored, str) or is_sealed(stored):
            continue
        try:
            new = seal(open_setting(key, stored))
        except Unreadable:
            continue
        if is_sealed(new):
            settings[key], changed = new, True
    return changed
