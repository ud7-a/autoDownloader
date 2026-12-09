"""Design A (ui/theme.py) for what qfluentwidgets draws on top of the screens:
the notifications that slide in (InfoBar), every ⋯ menu and dropdown list
(RoundMenu, ComboBox's menu) and the dialogs (MessageBoxBase, MessageBox).

Their own look is Fluent's: olive, amber and red notification fills, a 9 px
menu on #2b2b2b, a dialog with a darker footer strip and 5 px buttons. Here
each one gets the design's surfaces, radii and type on top of that (the same
setCustomStyleSheet the rebuilt screens use, so a new background colour from
Settings reaches them too), and a dialog's own controls -- fields, dropdowns,
buttons, headings -- are dressed as the screens' when it first opens. A control
that already has a look of its own (a red Delete) keeps it.

install() once, after the QApplication and the theme (main.py).
"""

from ui import theme as t

_MARK = "_design_a"


def menu_qss():
    return (f"MenuActionListWidget {{ border: 1px solid rgba(255, 255, 255, 0.07); border-radius: 14px;"
            f" background-color: {t.RAISED}; outline: none; font-family: {t.css_family()};"
            f" font-size: 14px; }}"
            f"MenuActionListWidget::item {{ padding-left: 12px; padding-right: 12px; border-radius: 10px;"
            f" margin-left: 6px; margin-right: 6px; border: none; color: {t.TEXT}; }}"
            f"MenuActionListWidget::item:disabled {{ color: {t.FAINT}; }}"
            f"MenuActionListWidget::item:hover {{ background-color: {t.RAISED2}; }}"
            f"MenuActionListWidget::item:selected {{ background-color: {t.RAISED2}; color: {t.TEXT}; }}"
            f"MenuActionListWidget::item:selected:active {{ background-color: {t.RAISED2}; color: {t.MUTED}; }}")


def info_bar_qss():
    bars = ", ".join(["InfoBar"] + [f'InfoBar[type="{k}"]' for k in ("Info", "Success", "Warning", "Error")])
    return (f"{bars} {{ background-color: {t.RAISED2}; border: 1px solid rgba(255, 255, 255, 0.06);"
            f" border-radius: 14px; }}"
            f"#titleLabel {{ font-family: {t.css_family()}; font-size: 14px; font-weight: 700;"
            f" color: {t.TEXT}; background-color: transparent; }}"
            f"#contentLabel {{ font-family: {t.css_family()}; font-size: 14px; color: {t.MUTED};"
            f" background-color: transparent; }}"
            f"InfoBarCloseButton {{ background-color: transparent; border-radius: 8px; }}"
            f"InfoBarCloseButton:hover {{ background-color: {t.RAISED3}; }}"
            f"InfoBarCloseButton:pressed {{ background-color: {t.RAISED2}; }}")


def dialog_qss():
    f = t.css_family()
    return (f"#centerWidget {{ border: 1px solid rgba(255, 255, 255, 0.07); border-radius: 20px;"
            f" background-color: {t.SHEET}; }}"
            f"#buttonGroup {{ background-color: transparent; border: none; }}"
            f"MessageBoxBase #buttonGroup, MessageBox #buttonGroup {{ border-bottom-left-radius: 20px;"
            f" border-bottom-right-radius: 20px; }}"
            f"QLabel {{ color: {t.TEXT}; }}"
            f"QLabel#titleLabel {{ font-family: {f}; font-size: 22px; font-weight: 800; padding: 0; }}"
            f"#cancelButton {{ background: {t.RAISED}; border: none; border-radius: 12px; color: {t.TEXT};"
            f" font-family: {f}; font-size: 14px; font-weight: 600; padding: 0 16px; min-height: 40px;"
            f" max-height: 40px; outline: none; }}"
            f"#cancelButton:hover {{ background: {t.RAISED2}; }}"
            f"#cancelButton:pressed {{ background: {t.RAISED}; color: {t.MUTED}; }}"
            f"#cancelButton:disabled {{ background: {t.RAISED}; color: {t.FAINT}; }}")


def has_own_look(widget):
    """True when code already gave `widget` a custom stylesheet (a red Delete,
    a design A control): dressing it would undo that."""
    from qfluentwidgets.common.style_sheet import CustomStyleSheet
    qss = (widget.property(CustomStyleSheet.DARK_QSS_KEY) or "").replace(" ", "").lower()
    # Every qfluentwidgets label starts with its default text colour as one.
    return bool(qss) and qss != "fluentlabelbase{color:#ffffffff}"


def dress(root):
    """A dialog's controls as the design's, where they have no look of their own."""
    from qfluentwidgets import (BodyLabel, CaptionLabel, ComboBox, LineEdit, PrimaryPushButton,
                                PushButton, StrongBodyLabel, SubtitleLabel, TitleLabel)
    for w in root.findChildren(LineEdit):
        if not has_own_look(w):
            t.fluent(w, _field_qss)
    for w in root.findChildren(ComboBox):
        if not has_own_look(w):
            t.fluent_combo(w)
    for w in root.findChildren(PrimaryPushButton):
        if not has_own_look(w):
            t.fluent(w, lambda: t.fluent_button_qss("primary"))
    for w in root.findChildren(PushButton):
        if not isinstance(w, PrimaryPushButton) and not has_own_look(w):
            t.fluent(w, lambda: t.fluent_button_qss("normal", 1))
    for cls, px, weight, color in ((TitleLabel, 24, 800, t.TEXT), (SubtitleLabel, 22, 800, t.TEXT),
                                   (StrongBodyLabel, 14, 700, t.TEXT), (BodyLabel, 14, 400, t.MUTED),
                                   (CaptionLabel, 13, 400, t.MUTED)):
        for w in root.findChildren(cls):
            if type(w) is cls and not has_own_look(w):
                t.fluent(w, lambda n=cls.__name__, px=px, weight=weight, color=color: (
                    f"{n} {{ font-family: {t.css_family()}; font-size: {px}px;"
                    f" font-weight: {weight}; color: {color}; background: transparent; }}"))


def _field_qss():
    # t.fluent_field's look without its fixed height: a dialog's field may be taller.
    return (f"LineEdit {{ background: {t.RAISED}; color: {t.TEXT}; border: none;"
            f" border-radius: 12px; padding: 0 14px; font-family: {t.css_family()};"
            f" font-size: 14px; min-height: 40px; selection-background-color: {t.ACCENT};"
            f" selection-color: {t.ON_ACCENT}; }}"
            f"LineEdit:hover {{ background: {t.RAISED2}; border: none; }}"
            f"LineEdit:focus {{ background: {t.RAISED}; border: none; }}"
            f"LineEdit:disabled {{ background: {t.RAISED}; color: {t.FAINT}; border: none; }}")


def style_menu(menu):
    t.fluent(menu, menu_qss)


def style_info_bar(bar):
    t.fluent(bar, info_bar_qss)


def style_dialog(dialog):
    t.fluent(dialog, dialog_qss)
    content = getattr(dialog, "contentLabel", None)
    if content is not None:
        t.fluent(content, lambda: f"#contentLabel {{ padding: 0; font-family: {t.css_family()};"
                                  f" font-size: 14px; color: {t.MUTED}; border: none; }}")
    yes = getattr(dialog, "yesButton", None)
    if yes is not None:
        t.fluent(yes, lambda: t.fluent_button_qss("primary"))


def _icon_paint(original):
    """A notification's round icon in the design's mint, amber, coral or accent
    instead of Fluent's saturated green, yellow and red."""
    def paintEvent(self, event):
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QPainter
        from qfluentwidgets.common.icon import drawIcon
        from qfluentwidgets.components.widgets.info_bar import InfoBarIcon
        colors = {InfoBarIcon.INFORMATION: t.ACCENT, InfoBarIcon.SUCCESS: t.MINT,
                  InfoBarIcon.WARNING: t.AMBER, InfoBarIcon.ERROR: t.CORAL}
        if self.icon not in colors:
            return original(self, event)
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        drawIcon(self.icon, p, QRectF(10, 10, 15, 15), indexes=[0], fill=colors[self.icon])
        p.end()
    setattr(paintEvent, _MARK, True)
    return paintEvent


def _after_init(cls, hook):
    original = cls.__init__
    if getattr(original, _MARK, False):
        return

    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        hook(self)
    setattr(__init__, _MARK, True)
    __init__.__wrapped__ = original
    cls.__init__ = __init__


def _dress_on_show(cls):
    original = cls.showEvent
    if getattr(original, _MARK, False):
        return

    def showEvent(self, event):
        if not getattr(self, "_dressed", False):
            self._dressed = True
            dress(self.widget)
        original(self, event)
    setattr(showEvent, _MARK, True)
    cls.showEvent = showEvent


def install():
    """Design A for every InfoBar, menu and dialog created from now on. Safe to
    call more than once."""
    from qfluentwidgets import InfoBar, MessageBox, MessageBoxBase, RoundMenu
    from qfluentwidgets.components.widgets.info_bar import InfoIconWidget
    _after_init(RoundMenu, style_menu)
    _after_init(InfoBar, style_info_bar)
    if not getattr(InfoIconWidget.paintEvent, _MARK, False):
        InfoIconWidget.paintEvent = _icon_paint(InfoIconWidget.paintEvent)
    for cls in (MessageBoxBase, MessageBox):
        _after_init(cls, style_dialog)
        _dress_on_show(cls)
