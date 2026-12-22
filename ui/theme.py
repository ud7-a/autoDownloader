"""Design A ("This week"): the app's colours, type and the few painted controls
the rebuilt screens share.

The values are the ones in the approved web preview (.taste-skill/redesign,
design A), so a Qt screen and its preview can be compared side by side. Screens
are moved over one at a time; until a screen is rebuilt it keeps the old look.
"""

import os
import sys

from PyQt6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QPainter
from PyQt6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QPushButton,
                             QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

# --- colours -------------------------------------------------------------------
ACCENT = "#f7a1c4"
ACCENT_HOVER = "#f8b0cd"          # 84% accent, 16% white (the preview's --accent-hover)
ON_ACCENT = "#3b2933"             # text on the accent: 20% accent over near-black
ACCENT_SOFT = "rgba(247, 161, 196, 41)"   # 16% accent, for fills behind text

DEFAULT_GROUND = "#141414"
GROUND = "#141414"                # the page (the user can pick it: set_background)
SHEET = "#1b1b1b"                 # a panel on the page
RAISED = "#242424"                # a control on a panel
RAISED2 = "#2f2f2f"
RAISED3 = "#3b3b3b"

# Each surface is the background lifted toward white by this much, so any colour
# picked keeps the same steps between page, panel and control (the greys above
# are surfaces(DEFAULT_GROUND)).
_LADDER = (("SHEET", .03), ("RAISED", .07), ("RAISED2", .115), ("RAISED3", .165))

# Two levels of text: TEXT, and MUTED for everything secondary (6.5:1 on RAISED).
# FAINT is not for text: 3.2:1 on RAISED. It is for disabled controls and
# decoration only (icons, dots) -- a third text level that passes 4.5:1 would be
# hardly different from MUTED.
TEXT = "#eceef2"
MUTED = "#a3a8b3"
FAINT = "#6d727d"
MINT = "#86d5ae"                  # downloaded, ready to watch
AMBER = "#f0c76a"                 # waiting
CORAL = "#ff7b6e"                 # failed

# --- the background colour -------------------------------------------------------
_styled = {}                      # id -> (widget, stylesheet maker), restyled on a change
_fluent = {}                      # the same, for qfluentwidgets controls (fluent())
_listeners = []                   # callables run after a change


def lift(color, amount):
    """`color` moved `amount` (0-1) of the way to white, as #rrggbb."""
    c = QColor(color)
    return "#{:02x}{:02x}{:02x}".format(*(round(v + (255 - v) * amount)
                                          for v in (c.red(), c.green(), c.blue())))


def is_light(color):
    """True when the design's light text would be hard to read on `color`."""
    c = QColor(color)
    return (0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()) > 0.4


def surfaces(ground):
    """{token: colour} for a page background: the page and the surfaces on it."""
    out = {"GROUND": QColor(ground).name()}
    out.update({name: lift(ground, amount) for name, amount in _LADDER})
    return out


DEFAULT_ACCENT = "#f7a1c4"
_NEAR_BLACK = "#0c0b0f"           # what ON_ACCENT mixes the accent into


def blend(color, base, amount):
    """`amount` (0-1) of `color` over `base`, as #rrggbb."""
    a, b = QColor(color), QColor(base)
    return "#{:02x}{:02x}{:02x}".format(*(round(x * amount + y * (1 - amount)) for x, y in
                                          ((a.red(), b.red()), (a.green(), b.green()), (a.blue(), b.blue()))))


def accents(color):
    """{token: colour} for an accent: the accent, its hover, the text on it and a
    soft fill (the default gives the preview's #f7a1c4 / #f8b0cd / #3b2933)."""
    c = QColor(color)
    return {"ACCENT": c.name(), "ACCENT_HOVER": lift(color, .16), "ON_ACCENT": blend(color, _NEAR_BLACK, .2),
            "ACCENT_SOFT": f"rgba({c.red()}, {c.green()}, {c.blue()}, 41)"}


def is_dim_accent(color):
    """True when the dark text drawn on the accent would be hard to read."""
    c = QColor(color)
    return (0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()) < 0.45


def set_accent(color, restyle_now=True):
    """Use `color` as the accent (an invalid one means the default): buttons,
    switches, the chosen tab, qfluentwidgets' own controls. Returns it."""
    if not color or not QColor(color).isValid():
        color = DEFAULT_ACCENT
    values = accents(color)
    globals().update(values)
    try:
        from qfluentwidgets import setThemeColor
        setThemeColor(values["ACCENT"], lazy=not restyle_now)
    except Exception:             # qfluentwidgets missing in a tool: the tokens still change
        pass
    if restyle_now:
        restyle()
    return values["ACCENT"]


def set_background(color, restyle_now=True):
    """Use `color` as the page background (an invalid one means the default).
    Panels and controls follow it; every widget styled through styled() and
    every listener is updated at once."""
    if not color or not QColor(color).isValid():
        color = DEFAULT_GROUND
    values = surfaces(color)
    globals().update(values)
    if restyle_now:
        restyle()
    return values["GROUND"]


def styled(widget, make):
    """Give `widget` the stylesheet `make()` returns, now and after every
    background change. Returns the widget."""
    widget.setStyleSheet(make())
    if len(_styled) > 300:
        _purge()
    _styled[id(widget)] = (widget, make)
    return widget


def on_change(callback):
    _listeners.append(callback)


def _purge():
    from PyQt6 import sip
    for registry in (_styled, _fluent):
        for key, (widget, _make) in list(registry.items()):
            if sip.isdeleted(widget):
                del registry[key]


def restyle():
    from PyQt6.QtWidgets import QApplication
    _purge()
    for widget, make in list(_styled.values()):
        widget.setStyleSheet(make())
    for widget, make in list(_fluent.values()):
        _apply_fluent(widget, make())
    for callback in list(_listeners):
        try:
            callback()
        except RuntimeError:          # its widget is gone
            _listeners.remove(callback)
    app = QApplication.instance()
    if app is not None:
        for w in app.allWidgets():    # painted controls read the colours as they paint
            w.update()


CROSSFADE_MS = 220


def crossfade(window, change):
    """Run `change()` (a colour change) under a picture of `window` as it was,
    then fade the picture out: the whole window goes from the old colours to
    the new ones in one smooth step, never a part at a time."""
    from PyQt6.QtCore import QEasingCurve, QPropertyAnimation
    from PyQt6.QtWidgets import QGraphicsOpacityEffect
    if window is None or not window.isVisible() or window.width() < 2:
        return change()
    before = window.grab()
    # Nothing paints while change() runs, so the picture goes up after it: the
    # change itself reads the window's new colours (smooth_scroll.FastPages
    # samples them), not this picture.
    result = change()
    shot = QLabel(window)
    shot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    shot.setPixmap(before)
    shot.setGeometry(window.rect())
    shot.show()
    shot.raise_()
    effect = QGraphicsOpacityEffect(shot)
    shot.setGraphicsEffect(effect)
    fade = QPropertyAnimation(effect, b"opacity", shot)
    fade.setDuration(CROSSFADE_MS)
    fade.setStartValue(1.0)
    fade.setEndValue(0.0)
    fade.setEasingCurve(QEasingCurve.Type.OutCubic)
    fade.finished.connect(shot.deleteLater)
    fade.start()
    return result


# --- type ----------------------------------------------------------------------
FALLBACK_FAMILY = "Segoe UI Variable"
_family = None

# How text is drawn. Qt's default Windows engine (DirectWrite) draws ClearType:
# red and blue fringes on every stroke (#458ed3 / #eccf90 beside #eceef2 white
# text), which on the dark page makes small type look jagged and pixelated.
# FreeType draws plain grey anti-aliasing, the way Windows 11's own apps and
# the browser preview do, with colour emoji and Arabic unchanged.
FONT_ENGINE = "windows:fontengine=freetype"


def qt_args(argv, environ=os.environ, platform=sys.platform):
    """argv for QApplication, with the FreeType engine on Windows unless a
    platform was already chosen (QT_QPA_PLATFORM, e.g. offscreen in the tests,
    or -platform on the command line)."""
    argv = list(argv)
    if platform == "win32" and not environ.get("QT_QPA_PLATFORM") and "-platform" not in argv:
        argv += ["-platform", FONT_ENGINE]
    return argv


def smooth_text(app):
    """Unhinted glyphs at their exact positions: letters keep the font's own
    shapes and spacing instead of being snapped to whole pixels (at 125 %
    scaling the snapping showed as uneven, blocky letters). Every font the app
    resolves inherits this, stylesheet fonts included."""
    f = app.font()
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(f)


def _font_path():
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", "fonts", "SchibstedGrotesk-Variable.ttf")


def load_fonts():
    """Register the bundled Schibsted Grotesk once; its family name, or the
    Windows font when the file is missing or unreadable."""
    global _family
    if _family is None:
        _family = FALLBACK_FAMILY
        path = _font_path()
        if os.path.isfile(path):
            ident = QFontDatabase.addApplicationFont(path)
            families = QFontDatabase.applicationFontFamilies(ident) if ident >= 0 else []
            if families:
                _family = families[0]
    return _family


def family():
    return _family or load_fonts()


def css_family():
    """The font-family value for a stylesheet, with the Windows font behind it."""
    return f"'{family()}', '{FALLBACK_FAMILY}', 'Segoe UI'"


def font(px, weight=400):
    f = QFont(family())
    f.setPixelSize(px)
    f.setWeight(QFont.Weight(weight))
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)    # as smooth_text()
    return ink_tuned(f)


# --- text weight on screen ------------------------------------------------------
# FreeType's grey anti-aliasing blends without gamma correction, so light text
# on the dark page comes out thinner than the same text in the browser: 80 % of
# its ink at 13-14 px, 89 % at 17-18 px, 93 % at 36 px (measured, #eceef2 on
# #141414). The font is variable, so each weight is drawn a little further
# along its wght axis instead: the amount that matches the browser's ink was
# +149/+142 at 400, +128 at 500, +114 at 600, +89..93 at 700, +84 at 800, at
# every size from 13 to 36 px -- it goes by weight, not size.
_WGHT = QFont.Tag("wght")


def screen_weight(weight):
    """The wght axis value that draws `weight` as heavy as the browser does."""
    w = max(100, min(900, int(weight)))
    return float(min(900, round(w + 140 - 0.14 * (w - 400))))


def ink_tuned(f):
    """`f`, drawn at its screen weight when it is the design's font. Other fonts
    (subtitle font samples, emoji) are left alone. main.py puts the app's
    default font, the old stylesheet and qfluentwidgets' own text (title bar,
    tooltips, its labels) in the design's font, so all of it is tuned."""
    if f.family() == family():
        target = screen_weight(f.weight())
        if not f.isVariableAxisSet(_WGHT) or f.variableAxisValue(_WGHT) != target:
            f = QFont(f)
            f.setVariableAxis(_WGHT, target)
    return f


class _InkTuner(QObject):
    """Every widget's font, at its screen weight. Most text gets its font from a
    stylesheet (font-weight: 600), which only picks the font's named instances;
    this re-sets it with the axis value once the stylesheet has applied it
    (Polish) and whenever it changes (FontChange: a new stylesheet, a restyle).
    The weight stays what the stylesheet said, so a later stylesheet weight is
    tuned afresh. The widget being set is skipped until setFont returns: a
    stylesheet re-applies its font inside setFont and sends FontChange again."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = set()

    def eventFilter(self, obj, event):
        if (event.type() in (QEvent.Type.Polish, QEvent.Type.FontChange)
                and isinstance(obj, QWidget) and id(obj) not in self._busy):
            f = obj.font()
            tuned = ink_tuned(f)
            if tuned is not f:
                self._busy.add(id(obj))
                try:
                    obj.setFont(tuned)
                finally:
                    self._busy.discard(id(obj))
        return False


_tuner = None


def tune_text(app):
    """Install the screen-weight tuning for every widget (main.py, at start),
    with qfluentwidgets' own text (its labels, tooltips, the title bar: Segoe UI
    by default) in the design's font so it is tuned too."""
    global _tuner
    if _tuner is None:
        load_fonts()
        from qfluentwidgets import setFontFamilies
        setFontFamilies([family(), FALLBACK_FAMILY, "Segoe UI", "Microsoft YaHei"])
        _tuner = _InkTuner(app)
        app.installEventFilter(_tuner)
    return _tuner


def label(text="", px=14, weight=400, color=TEXT, wrap=False):
    """A plain-text label in the design's type."""
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.TextFormat.PlainText)
    lbl.setWordWrap(wrap)
    lbl.setStyleSheet(f"background: transparent; color: {color}; font-family: {css_family()};"
                      f" font-size: {px}px; font-weight: {weight};")
    return lbl


def set_shown(widget, on):
    """setVisible() that is safe before the widget is in a layout. Showing a
    widget with no parent yet makes it a window of its own: an empty "python"
    window flashes until the layout takes it in. A loose widget is only marked
    to show with its parent; hiding is always safe. A real window (a dialog,
    one with a title) still shows at once."""
    from ui.stray_windows import is_stray
    if on and widget.parent() is None and is_stray(widget):
        widget.setAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide, False)
        return
    widget.setVisible(on)


# --- buttons -------------------------------------------------------------------

def button_style(kind="normal"):
    """QPushButton stylesheet for the preview's .w-btn variants."""
    f = css_family()
    if kind == "primary":       # .w-btn.pri: the page's one action
        return (f"QPushButton {{ background: {ACCENT}; color: {ON_ACCENT}; border: none;"
                f" border-radius: 16px; padding: 0 28px; min-height: 54px;"
                f" font-family: {f}; font-size: 16px; font-weight: 700; }}"
                f"QPushButton:hover {{ background: {ACCENT_HOVER}; }}"
                f"QPushButton:pressed {{ background: {ACCENT}; }}"
                f"QPushButton:disabled {{ background: {RAISED2}; color: {FAINT}; }}")
    # Every other button: a filled, rounded control on the panel, so anything
    # clickable reads as a button at rest, not only on hover.
    return (f"QPushButton {{ background: {RAISED}; color: {TEXT}; border: none;"
            f" border-radius: 12px; padding: 0 16px; min-height: 40px;"
            f" font-family: {f}; font-size: 14px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {RAISED2}; }}"
            f"QPushButton:disabled {{ color: {FAINT}; }}")


class Button(QPushButton):
    """A QPushButton whose icon keeps a gap from its text. Qt draws them almost
    touching; the gap is drawn as leading spaces, which text() leaves out, so
    code and tests see the plain label."""

    GAP = "  "

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._text = ""
        self.setText(text)

    def setText(self, text):
        self._text = text or ""
        super().setText(self.GAP + self._text if self._text and not self.icon().isNull() else self._text)

    def text(self):
        return self._text

    def setIcon(self, icon):
        super().setIcon(icon)
        self.setText(self._text)


def make_button(text, kind="normal", icon=None, icon_color=None, extra=""):
    """A design A button; `extra` is more stylesheet, after the kind's own."""
    btn = Button(text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    styled(btn, lambda: button_style(kind) + extra)
    if icon is not None:
        color = icon_color or (ON_ACCENT if kind == "primary" else TEXT)
        btn.setIcon(icon.icon(color=QColor(color)))
        btn.setIconSize(QSize(18, 18) if kind == "primary" else QSize(16, 16))
    return btn


# --- painted controls -----------------------------------------------------------

class SwitchRow(QAbstractButton):
    """The preview's switch with its label beside it: a checkable button, so it
    has toggled, isChecked and setChecked like the checkbox it replaces."""

    TRACK_W, TRACK_H, GAP = 40, 24, 12

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(font(14, 500))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def sizeHint(self):
        # 44 high, like the number boxes it sits beside. No label: the track alone.
        if not self.text():
            return QSize(self.TRACK_W + 2, 44)
        w = self.TRACK_W + self.GAP + self.fontMetrics().horizontalAdvance(self.text()) + 4
        return QSize(w, 44)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on, enabled = self.isChecked(), self.isEnabled()
        top = (self.height() - self.TRACK_H) / 2
        track = QRectF(1, top, self.TRACK_W, self.TRACK_H)
        if not enabled:
            p.setOpacity(0.45)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ACCENT if on else RAISED3))
        p.drawRoundedRect(track, self.TRACK_H / 2, self.TRACK_H / 2)
        knob = 18
        x = track.left() + (self.TRACK_W - knob - 3 if on else 3)
        p.setBrush(QColor(ON_ACCENT if on else TEXT))
        p.drawEllipse(QRectF(x, top + 3, knob, knob))
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QColor(ACCENT))
            p.drawRoundedRect(track.adjusted(-3, -3, 3, 3), self.TRACK_H / 2 + 3, self.TRACK_H / 2 + 3)
        p.setPen(QColor(TEXT))
        p.setFont(self.font())
        text_rect = QRectF(track.right() + self.GAP, 0, self.width(), self.height())
        p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())
        p.end()


class Stepper(QWidget):
    """The preview's − 9 + number box. Typing works too; the value is held by a
    QSpinBox, so ranges clamp exactly as the old spin boxes did."""

    valueChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AStepper")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        styled(self, lambda: f"#AStepper {{ background: {RAISED}; border-radius: 14px; }}")
        self.setFixedHeight(44)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(0)
        self.spin = QSpinBox()
        self.spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spin.setMinimumWidth(46)
        self.spin.setStyleSheet(
            f"QSpinBox {{ background: transparent; border: none; color: {TEXT}; padding: 0;"
            f" font-family: {css_family()}; font-size: 17px; font-weight: 800;"
            f" selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}")
        self.spin.wheelEvent = lambda e: e.ignore()       # don't change value on scroll
        self.spin.valueChanged.connect(self.valueChanged.emit)
        self.btn_down = self._step_button("−", -1)
        self.btn_up = self._step_button("+", 1)
        row.addWidget(self.btn_down)
        row.addWidget(self.spin, 1)
        row.addWidget(self.btn_up)

    def _step_button(self, glyph, delta):
        btn = QPushButton(glyph)
        btn.setFixedSize(36, 36)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setAutoRepeat(True)
        styled(btn, lambda: (
            f"QPushButton {{ background: transparent; border: none; border-radius: 10px;"
            f" color: {MUTED}; font-family: {css_family()}; font-size: 18px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {RAISED2}; color: {TEXT}; }}"
            f"QPushButton:disabled {{ color: {FAINT}; }}"))
        btn.clicked.connect(lambda: self.spin.setValue(self.spin.value() + delta))
        return btn

    # The QSpinBox API the episode picker uses.
    def value(self):
        return self.spin.value()

    def setValue(self, v):
        self.spin.setValue(v)

    def setRange(self, lo, hi):
        self.spin.setRange(lo, hi)

    def minimum(self):
        return self.spin.minimum()

    def maximum(self):
        return self.spin.maximum()

    def setToolTip(self, text):
        super().setToolTip(text)
        self.spin.setToolTip(text)


def rounded_panel(widget, token="SHEET", radius=24):
    """Paint `widget` as one of the preview's rounded sheets, in the surface
    colour named `token` (it follows the background colour)."""
    name = widget.objectName() or f"APanel{id(widget)}"
    widget.setObjectName(name)
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    styled(widget, lambda: f"#{name} {{ background: {globals()[token]}; border-radius: {radius}px; }}")
    return widget


def page_ground(widget):
    """A tab on the page's own ground colour, as the Downloader is."""
    cls = type(widget).__name__
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    styled(widget, lambda: f"{cls} {{ background: {GROUND}; }}")
    return widget


# --- qfluentwidgets controls in design A -------------------------------------------
# Tabs whose code and tests rely on qfluentwidgets' own classes (PushButton,
# PrimaryPushButton, ToolButton, LineEdit) keep them, dressed as the preview's
# controls: their stylesheet goes on top of qfluentwidgets' (setCustomStyleSheet).

def _apply_fluent(widget, qss):
    from qfluentwidgets import setCustomStyleSheet
    setCustomStyleSheet(widget, qss, qss)


def fluent(widget, make):
    """Give a qfluentwidgets control the stylesheet `make()` returns, now and
    after every background change. Returns the widget."""
    _apply_fluent(widget, make())
    if len(_fluent) > 300:
        _purge()
    _fluent[id(widget)] = (widget, make)
    return widget


def _levels(level):
    """A control's colour and its hover colour: ghost, bare until hovered (0,
    the preview's .ghost / .w-ico); on the page or a panel (1); on a list row
    that is itself raised under the pointer (2); ghost on such a row (3); or on
    a RAISED2 box (4)."""
    return {0: ("transparent", RAISED), 1: (RAISED, RAISED2),
            3: ("transparent", RAISED2), 4: (RAISED3, RAISED3)}.get(level, (RAISED2, RAISED3))


def fluent_button_qss(kind="normal", level=1, height=40, weight=None):
    """The .w-btn look for a qfluentwidgets PushButton / PrimaryPushButton: 40
    high, 12 round, filled. qfluentwidgets draws the icon 12 px in. `height`
    42 with weight 800 is the Continue sheet's button (.w-ct .w-btn.pri)."""
    f = css_family()
    if kind == "primary":
        sel, fg, weight = "PrimaryPushButton", ON_ACCENT, weight or 700
        bg, hover, off = ACCENT, ACCENT_HOVER, RAISED2
    else:
        sel, fg, weight = "PushButton", TEXT, weight or 600
        bg, hover = _levels(level)
        off = bg
    pad = 18 if height > 40 else 16
    radius = 10 if height <= COMPACT_H else 12      # a compact button: 10 round
    return (f"{sel} {{ background: {bg}; color: {fg}; border: none; border-radius: {radius}px;"
            f" padding: 0 {pad}px; min-height: {height}px; max-height: {height}px;"
            f" font-family: {f}; font-size: 14px; font-weight: {weight}; }}"
            # Fluent's own [hasIcon=false] padding (5 px over, 6 under) outranks the
            # rule above and made a button without an icon 51 high: both states here.
            f"{sel}[hasIcon=false] {{ padding: 0 {pad}px; }}"
            f"{sel}[hasIcon=true] {{ padding: 0 {pad}px 0 38px; }}"
            f"{sel}:hover {{ background: {hover}; color: {fg}; border: none; }}"
            f"{sel}:pressed {{ background: {bg}; color: {fg}; border: none; }}"
            f"{sel}:disabled {{ background: {off}; color: {FAINT}; border: none; }}")


def fluent_button(btn, kind="normal", level=1, height=40, weight=None):
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return fluent(btn, lambda: fluent_button_qss(kind, level, height, weight))


# Button kinds (the consistency spec, .taste-skill/consistency_spec.md): one
# accent-filled primary per page state at most (40, or 48 large), secondary
# filled RAISED (40, or COMPACT_H on cards and rows), tertiary bare.
COMPACT_H = 34


def accent_icon(icon):
    """`icon` (a FluentIcon or ui.icons Glyph) drawn in the accent as it is when
    painted, so it follows Settings > Appearance like the rest: a compact
    secondary button's sign that it is the item's main action, without a second
    filled button."""
    from ui import icons
    if isinstance(icon, icons.Glyph):
        return icon.colored_as(icons.ACCENT)
    from qfluentwidgets.common.icon import ColoredFluentIcon

    class _AccentIcon(ColoredFluentIcon):
        def render(self, painter, rect, *args, **kwargs):
            self.lightColor = self.darkColor = QColor(ACCENT)
            return super().render(painter, rect, *args, **kwargs)
    return _AccentIcon(icon, ACCENT, ACCENT)


def fluent_tool(btn, level=1, size=40):
    """An icon-only qfluentwidgets ToolButton as the preview's .w-ico / .w-play."""
    btn.setFixedSize(size, size)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)

    def qss():
        bg, hover = _levels(level)
        return (f"ToolButton {{ background: {bg}; border: none; border-radius: 12px; }}"
                f"ToolButton:hover {{ background: {hover}; border: none; }}"
                f"ToolButton:pressed {{ background: {bg}; border: none; }}"
                f"ToolButton:disabled {{ background: {bg}; border: none; }}")
    return fluent(btn, qss)


def fluent_field(edit, weight=400):
    """A qfluentwidgets LineEdit as the preview's .w-field: 40 high, filled.
    Its text is drawn at the screen weight like all the app's text (tune_text)."""
    edit.setFixedHeight(40)

    def qss():
        return (f"LineEdit {{ background: {RAISED}; color: {TEXT}; border: none;"
                f" border-radius: 12px; padding: 0 14px; font-family: {css_family()};"
                f" font-size: 14px; font-weight: {weight}; selection-background-color: {ACCENT};"
                f" selection-color: {ON_ACCENT}; }}"
                f"LineEdit:hover {{ background: {RAISED2}; border: none; }}"
                f"LineEdit:focus {{ background: {RAISED}; border: none; }}")
    return fluent(edit, qss)


def fluent_combo(combo, weight=400):
    """A qfluentwidgets ComboBox as the preview's .select: 40 high, filled,
    12 round, its arrow where qfluentwidgets draws it."""
    combo.setFixedHeight(40)
    combo.setCursor(Qt.CursorShape.PointingHandCursor)

    def qss():
        return (f"ComboBox {{ background: {RAISED}; border: none; border-radius: 12px;"
                f" padding: 0 34px 0 14px; min-height: 40px; max-height: 40px; color: {TEXT};"
                f" font-family: {css_family()}; font-size: 14px; font-weight: {weight};"
                f" text-align: left; }}"
                f"ComboBox:hover {{ background: {RAISED2}; border: none; }}"
                f"ComboBox:pressed {{ background: {RAISED2}; border: none; }}"
                f"ComboBox:disabled {{ color: {FAINT}; border: none; }}")
    return fluent(combo, qss)


def search_glass(edit):
    """The magnifier inside a search field, as the preview's .w-field: 16 px at
    its padding, the text 10 px after it. Drawn, not a button."""
    from ui import icons
    glass = IconView(tinted(icons.Regular.SEARCH, FAINT), 18, edit)
    glass.move(13, (edit.height() - 18) // 2)
    m = edit.textMargins()
    edit.setTextMargins(26, m.top(), m.right(), m.bottom())
    return glass


def tinted(icon, color=MUTED):
    """A FluentIcon or ui.icons Glyph in one colour, as a QIcon for an
    IconView or a drawn area: a Glyph fills exactly the box it's given there."""
    from ui import icons
    if isinstance(icon, icons.Glyph):
        icon = icon.at(1)
    return icon.icon(color=QColor(color))


class IconView(QWidget):
    """An icon, drawn when painted at the scale of the screen it is on.

    Not a QLabel pixmap: QIcon.pixmap() makes the picture once, at the app's
    highest scale (1.25 on the main screen), and a 100 % screen shrinks it --
    thin lines went soft (a 20 px plus kept 57 % of its ink, measured against
    the browser; drawn here it keeps 100 %). `px` is the icon's size; the
    widget is that size unless `box` makes it bigger, the icon centred."""

    def __init__(self, icon=None, px=16, parent=None, box=None):
        super().__init__(parent)
        self._icon = icon if icon is not None else _null_icon()
        self._px = px
        side = box or px
        self.setFixedSize(side, side)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def icon(self):
        return self._icon

    def set_icon(self, icon):
        self._icon = icon if icon is not None else _null_icon()
        self.update()

    def paintEvent(self, _event):
        if self._icon.isNull():
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        side = self._px
        self._icon.paint(p, (self.width() - side) // 2, (self.height() - side) // 2, side, side)
        p.end()


def _null_icon():
    from PyQt6.QtGui import QIcon
    return QIcon()


def paint_icon(p, icon, x, y, side):
    """`icon` drawn into a picture `p` paints (QPixmap with its scale set):
    at that picture's own scale, not the app's."""
    icon.paint(p, round(x), round(y), side, side)


# --- lists, filters and small painted parts ------------------------------------------

class Elided(QLabel):
    """One plain-text line that ends in "…" when it doesn't fit, with the whole
    text as its tooltip then."""

    def __init__(self, text, px=14, weight=400, color=TEXT, parent=None,
                 mode=Qt.TextElideMode.ElideRight):
        super().__init__(parent)
        self.mode = mode
        self.full_text = text or ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setStyleSheet(f"background: transparent; color: {color}; font-family: {css_family()};"
                           f" font-size: {px}px; font-weight: {weight};")
        self.setFont(font(px, weight))
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(self.full_text)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.full_text) + 2,
                     super().sizeHint().height())

    def set_full_text(self, text):
        self.full_text = text or ""
        self._elide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        shown = self.fontMetrics().elidedText(self.full_text, self.mode, max(0, self.width()))
        self.setText(shown if self.width() > 0 else self.full_text)
        self.setToolTip(self.full_text if shown != self.full_text else "")


class DotLabel(QLabel):
    """A state in words with its coloured dot before it (the preview's .kind):
    "● Airing". text() is the word alone."""

    DOT, GAP = 8, 7

    def __init__(self, text, dot, color=None, px=13, weight=600, parent=None):
        super().__init__(text, parent)
        self.dot = dot
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setStyleSheet(f"background: transparent; color: {color or dot};"
                           f" font-family: {css_family()}; font-size: {px}px;"
                           f" font-weight: {weight}; padding-left: {self.DOT + self.GAP}px;")

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.dot))
        p.drawEllipse(QRectF(0, (self.height() - self.DOT) / 2, self.DOT, self.DOT))
        p.end()


class HoverRow(QFrame):
    """A row of a list on a sheet: plain at rest, the raised colour under the
    pointer (the preview's .w-lr / .w-nr). `clicked` when the row itself (not
    one of its buttons) is clicked."""

    clicked = pyqtSignal()
    RADIUS = 14

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setStyleSheet("HoverRow { background: transparent; }")

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, event):
        if self.underMouse() or self.hasFocus():       # a row reached with Tab, too
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(RAISED))
            p.drawRoundedRect(QRectF(self.rect()), self.RADIUS, self.RADIUS)
            p.end()
        super().paintEvent(event)


class EpisodeStrip(QWidget):
    """A show's episodes as one thin bar (the preview's .w-mini): watched in
    the text colour, downloaded and not watched yet in mint, the rest empty.
    `states`: one of "w", "r" or "" per episode, in order. Up to SEGMENTS
    episodes each get a segment; a longer show is drawn as runs."""

    SEGMENTS, GAP, HEIGHT = 52, 2, 8

    def __init__(self, states, parent=None):
        super().__init__(parent)
        self.states = list(states)
        self.setFixedHeight(self.HEIGHT)
        self.setMinimumWidth(80)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def _color(self, state):
        return QColor({"w": TEXT, "r": MINT}.get(state, RAISED2))

    def paintEvent(self, _event):
        n = len(self.states)
        if not n:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        w, h = float(self.width()), float(self.height())
        if n <= self.SEGMENTS:
            seg = (w - self.GAP * (n - 1)) / n
            for i, state in enumerate(self.states):
                x = i * (seg + self.GAP)
                # The ends round off more, as the preview's first and last segments.
                r = 4 if i in (0, n - 1) else 2
                p.setBrush(self._color(state))
                p.drawRoundedRect(QRectF(x, 0, seg, h), min(r, seg / 2), min(r, h / 2))
        else:
            from PyQt6.QtGui import QPainterPath
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(0, 0, w, h), 4, 4)
            p.setClipPath(clip)
            start = 0
            for i in range(1, n + 1):
                if i == n or self.states[i] != self.states[start]:
                    p.setBrush(self._color(self.states[start]))
                    p.drawRect(QRectF(w * start / n, 0, w * (i - start) / n + 0.5, h))
                    start = i
        p.end()


class ProgressLine(QWidget):
    """How far into an episode: the preview's .w-bar, 6 high, accent on raised."""

    def __init__(self, percent=0, parent=None):
        super().__init__(parent)
        self.percent = max(0.0, min(100.0, float(percent or 0)))
        self.setFixedHeight(6)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(RAISED2))
        p.drawRoundedRect(QRectF(self.rect()), 3, 3)
        if self.percent > 0:
            p.setBrush(QColor(ACCENT))
            p.drawRoundedRect(QRectF(0, 0, max(6.0, self.width() * self.percent / 100), 6), 3, 3)
        p.end()


class SegmentItem(QAbstractButton):
    """One choice of a Segments strip. Its text is "Label  count" (two spaces),
    drawn as the label with the count fainter beside it."""

    PAD, GAP, HEIGHT = 14, 6, 34

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.selected = False
        self.setText(text)
        self.setFont(font(14, 600))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def parts(self):
        label, _sep, count = self.text().partition("  ")
        return label, count.strip()

    def sizeHint(self):
        label, count = self.parts()
        fm = self.fontMetrics()
        w = fm.horizontalAdvance(label) + (self.GAP + fm.horizontalAdvance(count) if count else 0)
        return QSize(w + 2 * self.PAD, self.HEIGHT)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        if self.selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(RAISED2))
            p.drawRoundedRect(rect, 10, 10)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QColor(ACCENT))
            p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 9, 9)
        label, count = self.parts()
        # The chosen filter at 600, the rest at 400 (sized for 600: nothing shifts).
        p.setFont(self.font() if self.selected else font(self.font().pixelSize(), 400))
        fm = p.fontMetrics()
        x = self.PAD
        p.setPen(QColor(TEXT if self.selected or self.underMouse() else MUTED))
        p.drawText(QRectF(x, 0, rect.width(), rect.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        if count:
            x += fm.horizontalAdvance(label) + self.GAP
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(x, 0, rect.width(), rect.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, count)
        p.end()


class Segments(QFrame):
    """The preview's segmented filter (.w-segc): choices on a sheet, the chosen
    one raised. It answers the part of qfluentwidgets' SegmentedWidget the tabs
    use: addItem, setCurrentItem, currentRouteKey, widget, items, setItemText."""

    currentItemChanged = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName(f"ASegments{id(self)}")
        rounded_panel(self, "SHEET", 14)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(4, 4, 4, 4)
        self.row.setSpacing(2)
        self.items = {}
        self._current = None

    def addItem(self, routeKey, text, onClick=None, icon=None):
        item = SegmentItem(text, self)
        item.clicked.connect(lambda _c=False, k=routeKey: self.setCurrentItem(k))
        if onClick is not None:
            item.clicked.connect(onClick)
        self.items[routeKey] = item
        self.row.addWidget(item)
        if self._current is None:
            self.setCurrentItem(routeKey)
        return item

    def setCurrentItem(self, routeKey):
        if routeKey not in self.items:
            return
        changed = routeKey != self._current
        self._current = routeKey
        for key, item in self.items.items():
            item.selected = key == routeKey
            item.update()
        if changed:
            self.currentItemChanged.emit(routeKey)

    def currentRouteKey(self):
        return self._current

    def widget(self, routeKey):
        return self.items[routeKey]

    def setItemText(self, routeKey, text):
        self.items[routeKey].setText(text)
        self.items[routeKey].updateGeometry()


class TabStrip(QWidget):
    """A settings page's sections as tabs (design C of .taste-skill/settings_compare):
    the names in a row, the chosen one in full white with an accent bar under it
    that slides to the next one picked. An amber dot beside a name says that
    section needs you (a key missing: attention, not an error). Click, or
    Left/Right once it has the keyboard focus. changed(key) says which section
    to show; a tab's tip (what its section is for) shows on hover."""

    changed = pyqtSignal(str)
    PAD, HEIGHT, BAR, DOT, SLIDE_MS = 14, 44, 3, 7, 220

    def __init__(self, parent=None):
        from PyQt6.QtCore import QElapsedTimer, QTimer
        super().__init__(parent)
        self.setFont(font(15, 600))
        self.tips = {}
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.keys, self.names, self.attention = [], {}, set()
        self.current = None
        self._hover = None
        self._bar = None                    # (x, width) drawn now
        self._slide = None                  # (from, to, started ms) while sliding
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    # ---- tabs
    def add(self, key, name):
        self.keys.append(key)
        self.names[key] = name
        self.updateGeometry()
        if self.current is None:
            self.set_current(key, animate=False)
        self.update()

    def set_attention(self, key, on):
        """A dot beside `key`'s name while that section needs you."""
        if on == (key in self.attention):
            return
        (self.attention.add if on else self.attention.discard)(key)
        if self.current is not None and self._slide is None:
            self._bar = self._bar_of(self.current)      # the names after it moved
        self.updateGeometry()
        self.update()

    def set_current(self, key, animate=True):
        if key not in self.names or key == self.current:
            return
        self.current = key
        target = self._bar_of(key)
        if animate and self._bar is not None and self.isVisible():
            self._slide = (self._bar, target, self._clock.elapsed())
            if not self._timer.isActive():
                from ui.smooth_scroll import refresh_rate
                self._timer.start(max(1, int(1000 / refresh_rate())))
        else:
            self._slide = None
            self._bar = target
        self.update()
        self.changed.emit(key)

    def step(self, by):
        if self.keys:
            i = self.keys.index(self.current) if self.current in self.keys else 0
            self.set_current(self.keys[(i + by) % len(self.keys)])

    # ---- geometry
    def _width_of(self, key):
        w = self.fontMetrics().horizontalAdvance(self.names[key]) + 2 * self.PAD
        return w + (self.DOT + 8 if key in self.attention else 0)

    def _rects(self):
        out, x = {}, 0
        for key in self.keys:
            w = self._width_of(key)
            out[key] = QRectF(x, 0, w, self.HEIGHT)
            x += w + 4
        return out

    def _bar_of(self, key):
        r = self._rects()[key]
        return (r.x() + self.PAD, r.width() - 2 * self.PAD - (self.DOT + 8 if key in self.attention else 0))

    def sizeHint(self):
        rects = self._rects()
        return QSize(int(max((r.right() for r in rects.values()), default=0)) + 2, self.HEIGHT)

    def minimumSizeHint(self):
        return self.sizeHint()

    def _tick(self):
        from PyQt6.QtCore import QEasingCurve
        if self._slide is None:
            self._timer.stop()
            return
        (x0, w0), (x1, w1), began = self._slide
        p = min(1.0, (self._clock.elapsed() - began) / self.SLIDE_MS)
        e = QEasingCurve(QEasingCurve.Type.OutCubic).valueForProgress(p)
        self._bar = (x0 + (x1 - x0) * e, w0 + (w1 - w0) * e)
        if p >= 1.0:
            self._slide = None
            self._timer.stop()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.current is not None and self._slide is None:
            self._bar = self._bar_of(self.current)

    # ---- input
    def _key_at(self, pos):
        return next((k for k, r in self._rects().items() if r.contains(pos)), None)

    def mousePressEvent(self, event):
        key = self._key_at(event.position())
        if key is not None and event.button() == Qt.MouseButton.LeftButton:
            self.set_current(key)

    def mouseMoveEvent(self, event):
        key = self._key_at(event.position())
        if key != self._hover:
            self._hover = key
            self.setCursor(Qt.CursorShape.PointingHandCursor if key else Qt.CursorShape.ArrowCursor)
            self.setToolTip(self.tips.get(key, "") if key else "")
            self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.step(-1 if event.key() == Qt.Key.Key_Left else 1)
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.update()
        super().focusOutEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # The chosen tab at the strip's weight, the others lighter: every name
        # at 650 asked for the same attention. Widths stay those of the heavier
        # face, so nothing moves when another tab is picked.
        light = font(self.font().pixelSize(), 400)
        fm = self.fontMetrics()
        for key, r in self._rects().items():
            on = key == self.current
            p.setFont(self.font() if on else light)
            p.setPen(QColor(TEXT if on or key == self._hover else MUTED))
            text_rect = QRectF(r.x() + self.PAD, 0, r.width(), self.HEIGHT - 6)
            p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.names[key])
            if key in self.attention:
                x = r.x() + self.PAD + fm.horizontalAdvance(self.names[key]) + 8
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(AMBER))
                p.drawEllipse(QRectF(x, (self.HEIGHT - 6) / 2 - self.DOT / 2, self.DOT, self.DOT))
                p.setBrush(Qt.BrushStyle.NoBrush)
            if on and self.hasFocus():
                p.setPen(QColor(ACCENT))
                p.drawRoundedRect(r.adjusted(1, 4, -1, -4), 10, 10)
        if self._bar is not None:
            x, w = self._bar
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ACCENT))
            p.drawRoundedRect(QRectF(x, self.HEIGHT - self.BAR, max(0.0, w), self.BAR), 1.5, 1.5)
        p.end()


class SectionTabs(QWidget):
    """A settings page in design C: its sections as tabs (TabStrip), one section
    on screen at a time -- a line on what it is for (and its state on the right,
    "Installed 7.1.2.0", "On"), then its rows. A section's name stays with its
    settings; no column of titles beside them."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(16)
        self.strip = TabStrip()
        self.strip.changed.connect(self._show)
        self.box.addWidget(self.strip, 0, Qt.AlignmentFlag.AlignLeft)
        self.pages = {}

    def add(self, key, name, desc, body, status=None):
        """Section `key` under the tab `name`; returns its page. No line on what
        the section is for over its rows (no tab leads, the consistency spec):
        `desc` is the tab's tip instead, and the rows say the rest. A `status`
        ("Checking", "On") sits at the right, over the rows."""
        page = QWidget()
        page.setMaximumWidth(GROUP_MAX_W)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        page.desc = label(desc or "", 15, 400, MUTED, wrap=True)
        page.desc.hide()
        if desc:
            self.strip.tips[key] = desc
        if status is not None:
            lead = QHBoxLayout()
            lead.addStretch(1)
            lead.addWidget(status, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
            lay.addLayout(lead)
        lay.addWidget(body)
        self.pages[key] = page
        # In a row with a stretch: a vertical layout asks a capped page for its
        # height at the full width, so wrapped hints got one line and were cut.
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(page, 1)
        row.addStretch(0)
        self.box.addLayout(row)
        self.strip.add(key, name)
        page.setVisible(key == self.strip.current)
        return page

    def current(self):
        return self.strip.current

    def show_section(self, key, animate=True):
        self.strip.set_current(key, animate)

    def set_attention(self, key, on):
        self.strip.set_attention(key, on)

    def _show(self, key):
        for k, page in self.pages.items():
            page.setVisible(k == key)


# --- settings pages (the preview's .w-sset, .w-group and .w-row) ----------------------
# A section is its title and a line on what it is for in a 250 px column, then
# its rows: each row a sheet of its own, 2 px apart, the group rounded as one.

# 1080 wide (was 800, 2026-12-09: "make the sections bigger"): the most a
# 1200 px settings page holds inside its 28 px margins.
SSET_DESC_W, SSET_GAP, GROUP_MAX_W, GROUP_RADIUS = 250, 44, 1080, 20
# A group's rows: separate tiles this far apart, each this round.
ROW_GAP, TILE_RADIUS = 6, 12


class GroupPart(QFrame):
    """A row or block of a SettingsGroup: the sheet colour, its outer corners
    rounded when it is the group's first or last visible part."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._corners = (0, 0)
        self._fill = None             # a colour maker; None: the sheet colour
        styled(self, self._qss)

    def corners(self):
        return self._corners

    def set_corners(self, top, bottom):
        if (top, bottom) != self._corners:
            self._corners = (top, bottom)
            self.setStyleSheet(self._qss())

    def set_fill(self, make):
        """Paint the part in `make()` instead of the sheet colour (a row inside
        a NamedSheet, one step lighter than the sheet it sits on)."""
        if make is not self._fill:
            self._fill = make
            self.setStyleSheet(self._qss())

    def _qss(self):
        top, bottom = self._corners
        fill = self._fill() if self._fill else SHEET
        return (f"#SRow {{ background: {fill}; border: none;"
                f" border-top-left-radius: {top}px; border-top-right-radius: {top}px;"
                f" border-bottom-left-radius: {bottom}px; border-bottom-right-radius: {bottom}px; }}")


def _add(layout, item, stretch=0):
    if isinstance(item, QWidget):
        layout.addWidget(item, stretch)
    elif item is not None:
        layout.addLayout(item, stretch)


class SettingRow(GroupPart):
    """One setting (the preview's .w-row): its name, with an info icon or a muted
    line on what it does under it, on the left; its controls on the right.
    `hint` is text or a label the caller keeps updating; `grow` gives the
    controls the spare width (a folder path) instead of the name."""

    def __init__(self, text="", hint="", *controls, info=None, grow=False, parent=None):
        super().__init__(parent)
        # 68 for a name alone; a line under it makes it ~80 by its own height.
        self.setMinimumHeight(68)
        row = QHBoxLayout(self)
        row.setContentsMargins(24, 16, 24, 16)
        row.setSpacing(28)
        self.left = QVBoxLayout()
        self.left.setSpacing(4)
        self.left.addStretch(1)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = label(text, 16, 600)
        head.addWidget(self.title)
        if isinstance(hint, QLabel):
            self.hint = hint
        else:
            self.hint = label(hint or "", 14, 400, MUTED, wrap=True)
            set_shown(self.hint, bool(hint))
        # An info icon (section_panel.HintIcon) becomes the muted line itself,
        # kept in step with it: every setting says what it does the same way,
        # in words under its name (the consistency spec), not on hover here and
        # in a line on the Video player.
        if info is not None and hasattr(info, "changed") and not hint:
            def follow(words):
                self.hint.setText(words)
                set_shown(self.hint, bool(words))
            follow(info.text())
            info.changed.connect(follow)
        elif info is not None:
            head.addWidget(info, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        self.left.addLayout(head)
        self.left.addWidget(self.hint)
        self.left.addStretch(1)
        row.addLayout(self.left, 0 if grow else 1)
        self.controls = QHBoxLayout()
        self.controls.setSpacing(10)
        for item in controls:
            self.add(item, 1 if grow and isinstance(item, QWidget) and item is controls[0] else 0)
        row.addLayout(self.controls, 1 if grow else 0)

    def add(self, item, stretch=0):
        """Another control, after the others."""
        _add(self.controls, item, stretch)
        return item

    def add_below(self, widget):
        """A line under the hint (a progress bar, a warning)."""
        self.left.insertWidget(self.left.count() - 1, widget)
        return widget


class SettingBlock(GroupPart):
    """A part of a group holding anything (a list of steps, a font picker),
    on the same sheet as the rows around it."""

    def __init__(self, *items, margins=(24, 18, 24, 20), spacing=12, parent=None):
        super().__init__(parent)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(*margins)
        self.body.setSpacing(spacing)
        for item in items:
            _add(self.body, item)


class SettingsGroup(QFrame):
    """A section's rows (the preview's .w-group): separate tiles, ROW_GAP
    apart, each rounded on its own. A 2 px seam between rows of one sheet read
    as a hairline divider (the consistency spec). Parts may sit deeper inside (a
    widget holding rows of its own): every GroupPart below is counted, top to
    bottom, the hidden ones left out."""

    def __init__(self, *parts, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsSection")
        self.setMaximumWidth(GROUP_MAX_W)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(ROW_GAP)
        self._watched = set()
        self._pending = False
        self.radius = TILE_RADIUS     # every tile's corners
        self.fill = None              # the parts' colour maker (NamedSheet sets it)
        for part in parts:
            self.add(part)

    def sizeHint(self):
        return QSize(GROUP_MAX_W, super().sizeHint().height())

    def add(self, part):
        _add(self.box, part)
        self._watch()
        return part

    def _watch(self):
        for part in self.findChildren(GroupPart):
            if id(part) not in self._watched:
                self._watched.add(id(part))
                part.installEventFilter(self)
            if self.fill is not None:
                part.set_fill(self.fill)
        self.round_corners()

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Move):
            self._schedule()
        return False

    def _schedule(self):
        if not self._pending:
            from PyQt6.QtCore import QTimer
            self._pending = True
            QTimer.singleShot(0, self.round_corners)

    def showEvent(self, event):
        super().showEvent(event)
        self._watch()
        self._schedule()

    def visible_parts(self):
        """The parts shown, top to bottom."""
        from PyQt6.QtCore import QPoint
        parts = [p for p in self.findChildren(GroupPart) if p.isVisibleTo(self)]
        parts.sort(key=lambda p: p.mapTo(self, QPoint(0, 0)).y())     # stable: child order first
        return parts

    def round_corners(self):
        self._pending = False
        for part in self.visible_parts():
            part.set_corners(self.radius, self.radius)


class Column(QWidget):
    """The right-hand column of a section for anything that isn't a group (the
    Save bar): as wide as a group would be."""

    def __init__(self, *items, parent=None):
        super().__init__(parent)
        self.setMaximumWidth(GROUP_MAX_W)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(8)
        for item in items:
            _add(self.box, item)

    def sizeHint(self):
        return QSize(GROUP_MAX_W, super().sizeHint().height())


class SettingSet(QWidget):
    """One section of a settings page (the preview's .w-sset): the title and a
    line on what the section is for, then its group. On a narrow tab the
    description goes above the group."""

    STACK_BELOW = SSET_DESC_W + SSET_GAP + 560

    def __init__(self, title, desc, body, extra=None, parent=None):
        from PyQt6.QtWidgets import QBoxLayout, QVBoxLayout as _V
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self.box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.box.setContentsMargins(0, 14, 0, 26)
        self.box.setSpacing(SSET_GAP)
        self.side = QWidget()
        self.side.setFixedWidth(SSET_DESC_W)
        side = _V(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(6)
        self.title = label(title, 18, 700, wrap=True)
        set_shown(self.title, bool(title))
        side.addWidget(self.title)
        self.desc = label(desc or "", 14, 400, MUTED, wrap=True)
        set_shown(self.desc, bool(desc))
        side.addWidget(self.desc)
        if extra is not None:
            side.addSpacing(4)
            side.addWidget(extra)
        side.addStretch(1)
        self.body = body
        self.box.addWidget(self.side)
        self.box.addWidget(body)
        self.box.addStretch(1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        from PyQt6.QtWidgets import QBoxLayout
        stacked = self.width() < self.STACK_BELOW
        direction = QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        if self.box.direction() != direction:
            self.box.setDirection(direction)
            self.box.setSpacing(14 if stacked else SSET_GAP)
            self.side.setVisible(stacked is False or bool(self.title.text() or self.desc.text()))


SHEET_RADIUS, SHEET_INSET, ROW_RADIUS = 18, 8, 12


def inset_fill():
    """A row on a NamedSheet: one step lighter than the sheet (the preview's
    #212121 on #1b1b1b), following the background colour."""
    return lift(GROUND, .05)


class NamedSheet(QFrame):
    """A section as one panel (design B of .taste-skill/settings_compare): its
    name and what it is for at the top of the sheet, its rows inside it, 8 px
    in, one step lighter. Nothing of the section sits outside its panel.
    `extra`: controls at the head's right (a section's own buttons)."""

    def __init__(self, title, desc, group, extra=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NamedSheet")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMaximumWidth(GROUP_MAX_W + 2 * SHEET_INSET)
        styled(self, lambda: f"#NamedSheet {{ background: {SHEET}; border: none;"
                             f" border-radius: {SHEET_RADIUS}px; }}")
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(22, 20, 22, 16)
        head.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = label(title, 19, 750)
        words.addWidget(self.title)
        self.desc = label(desc or "", 14, 400, MUTED, wrap=True)
        set_shown(self.desc, bool(desc))
        words.addWidget(self.desc)
        head.addLayout(words, 1)
        if extra is not None:
            _add(head, extra)
        box.addLayout(head)
        self.group = group
        if isinstance(group, SettingsGroup):
            group.radius = ROW_RADIUS
            group.fill = inset_fill
            group.setMaximumWidth(16777215)
            group._watch()
        rows = QHBoxLayout()
        rows.setContentsMargins(SHEET_INSET, 0, SHEET_INSET, SHEET_INSET)
        rows.addWidget(group)
        box.addLayout(rows)

    def sizeHint(self):
        return QSize(GROUP_MAX_W + 2 * SHEET_INSET, super().sizeHint().height())


def sheet_row(widget):
    """`widget` (capped in width) as a layout row, left-aligned. In a plain
    QVBoxLayout a capped widget is asked its height for the column's full
    width, and wrapped text in it gets clipped (see SectionTabs.add)."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(widget, 1)
    row.addStretch(0)
    return row


# --- the page template (the consistency spec, .taste-skill/consistency_spec.md) ---
# Every tab: 28 px side margins inside one shared centred column (PAGE_MAX_W, so
# all of them start at the same x at any window width), the title 36/700 with an
# optional muted lead 6 px under it, 20 px to the content, 32 between sections.
# Collections use the column's width; Settings and Video player cap their
# forms at GROUP_MAX_W, left-aligned in it.
PAGE_MAX_W = 2000
PAGE_MARGIN = 28
SCROLL_GUTTER = 14          # what a scroll area keeps for its scrollbar, always
TITLE_PX, TITLE_WEIGHT = 36, 700
LEAD_GAP = 6
HEADER_MARGINS = (0, 16, 0, 20)


def page_title(text):
    """A page's title: 36/700, the same on every tab."""
    return label(text, TITLE_PX, TITLE_WEIGHT)


def page_heading(title, lead=""):
    """A page's heading as on the other design A tabs: the 36 px title and a
    muted lead under it."""
    from PyQt6.QtWidgets import QVBoxLayout as _V
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    lay = _V(box)
    lay.setContentsMargins(*HEADER_MARGINS)
    lay.setSpacing(LEAD_GAP)
    box.title = page_title(title)
    lay.addWidget(box.title)
    box.lead = label(lead, 15, 400, MUTED, wrap=True)
    set_shown(box.lead, bool(lead))
    lay.addWidget(box.lead)
    return box


def section_heading(text, count=None):
    """(row, heading, count label): a section's name 20/600 and, 8 px after,
    how many it holds in muted 14. Actions go at the row's right (addWidget
    after the stretch). The count label is None without a count."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    heading = label(text, 20, 600)
    row.addWidget(heading, 0, Qt.AlignmentFlag.AlignVCenter)
    num = None
    if count is not None:
        num = label(str(count), 14, 400, MUTED)
        row.addWidget(num, 0, Qt.AlignmentFlag.AlignBaseline)
    row.addStretch(1)
    return row, heading, num


class EmptyState(QWidget):
    """What a page or list says when it has nothing to show (Search's pattern,
    used everywhere): a 40 px muted icon, an 18/600 title, a muted hint at most
    360 wide, and an optional action -- centred, on the page's own ground."""

    def __init__(self, icon=None, title="", hint="", action=None, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        col = QVBoxLayout(self)
        col.setContentsMargins(24, 40, 24, 40)
        col.setSpacing(0)
        col.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon = IconView(tinted(icon) if icon is not None else None, 40)
        col.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignHCenter)
        col.addSpacing(12)
        self.title = label(title, 18, 600)
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(self.title, 0, Qt.AlignmentFlag.AlignHCenter)
        col.addSpacing(6)
        self.hint = label(hint, 14, 400, MUTED, wrap=True)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._fit_hint()
        col.addWidget(self.hint, 0, Qt.AlignmentFlag.AlignHCenter)
        self._gap = QWidget()
        self._gap.setFixedHeight(16)
        col.addWidget(self._gap)
        self.action = action
        if action is not None:
            col.addWidget(action, 0, Qt.AlignmentFlag.AlignHCenter)
        self._gap.setVisible(action is not None)

    def set(self, title, hint, icon=None, action_shown=True):
        """New words (and icon); `action_shown` False hides the action."""
        self.title.setText(title)
        set_shown(self.title, bool(title))
        self.hint.setText(hint)
        self._fit_hint()
        if icon is not None:
            self.icon.set_icon(tinted(icon))
        if self.action is not None:
            set_shown(self.action, action_shown)
            set_shown(self._gap, action_shown)


    HINT_W = 360

    def _fit_hint(self):
        """Size the hint from the font it is drawn in (the stylesheet's, which
        the label's own fontMetrics don't know yet): one line when it fits, else
        HINT_W wide and as tall as its lines. A centred wrapped label in a
        centred layout gets no height for its second line otherwise."""
        text = self.hint.text()
        fm = QFontMetrics(font(14))
        width = min(self.HINT_W, fm.horizontalAdvance(text) + 4)
        box = fm.boundingRect(QRect(0, 0, width, 10_000),
                              int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignHCenter), text)
        self.hint.setFixedSize(width, box.height() + 2)
        set_shown(self.hint, bool(text))


def state_label(text="", color=MUTED):
    """A state in words in its colour (the preview's .state): "Set", "Missing"."""
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.TextFormat.PlainText)
    set_state(lbl, color)
    return lbl


def set_state(lbl, color):
    lbl.setStyleSheet(f"background: transparent; color: {color}; font-family: {css_family()};"
                      f" font-size: 14px; font-weight: 600;")


def fluent_spin(spin, width=120):
    """A qfluentwidgets SpinBox filled like the other controls."""
    spin.setFixedSize(width, 40)

    def qss():
        return (f"SpinBox {{ background: {RAISED}; color: {TEXT}; border: none; border-radius: 12px;"
                f" padding: 0 0 0 14px; font-family: {css_family()}; font-size: 14px;"
                f" font-weight: 600; selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}"
                f"SpinBox:hover {{ background: {RAISED2}; border: none; }}"
                f"SpinBox:focus {{ background: {RAISED}; border: none; }}"
                f"SpinBox:disabled {{ color: {FAINT}; background: {RAISED}; border: none; }}")
    return fluent(spin, qss)


def fluent_danger(btn, level=0):
    """A qfluentwidgets PushButton for a destructive action (the preview's
    .ghost.danger): coral text and icon, no fill until hovered."""
    from ui import icons
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    btn.setIcon(icons.Regular.DELETE.colored_as(CORAL))
    return fluent(btn, lambda: fluent_button_qss("normal", level)
                  + f"PushButton, PushButton:hover, PushButton:pressed {{ color: {CORAL}; }}")


def bare_switch(switch):
    """A qfluentwidgets SwitchButton as the preview's switch: the track alone,
    no "On"/"Off" beside it (the row's name says what it turns on)."""
    switch.label.hide()
    switch.setSpacing(0)
    switch.setFixedWidth(switch.indicator.width() + 4)
    switch.setCursor(Qt.CursorShape.PointingHandCursor)
    return switch
