"""🔍 Soft zoom — បង្រួម UI ដោយមិនប្រើ devicePixelRatio < 1

Qt5 គូរខុស (ប៊ូតុងដាច់ · អក្សរកាត់ · ផ្ទាំងទទេ) ពេល devicePixelRatio សរុបទាបជាង 1.0 — ឧ. អេក្រង់ 1366×768 នៅ Windows
Scale 100% ហើយ UI scale 74%។ ដូច្នេះលើអេក្រង់បែបនោះ យើងទុក devicePixelRatio = 1 ហើយបង្រួមដោយខ្លួនឯង:
font · px/pt ក្នុង stylesheet · ទំហំថេរ (setFixed… / setMinimum… / setMaximum…) · margin និង spacing របស់ layout។

install(z) ត្រូវហៅមុនបង្កើត widget ណាមួយ (z < 1 = បង្រួម · z >= 1 = មិនធ្វើអ្វី)។
"""
import re

from PyQt5.QtCore import QSize
from PyQt5.QtWidgets import QApplication, QBoxLayout, QGridLayout, QLayout, QWidget

Z = 1.0
_BIG = 16777215  # QWIDGETSIZE_MAX
_UNIT = re.compile(r"(?<![\w#.])(\d+(?:\.\d+)?)(px|pt)\b")


def active():
    return Z < 0.999


class raw(int):
    """ទំហំដែលគណនាពី widget ពិតរួចហើយ (ឧ. កម្ពស់ទំព័រ · heightForWidth) → កុំបង្រួមម្តងទៀត"""


def px(v):
    """ទំហំ px ដែលបានបង្រួម (0 និង QWIDGETSIZE_MAX នៅដដែល · អប្បបរមា 1)"""
    if isinstance(v, raw):
        return int(v)
    if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0 or v >= _BIG:
        return v
    return max(1, int(round(v * Z)))


def css(text):
    """បង្រួមគ្រប់ Npx / Npt ក្នុង stylesheet (បន្ទាត់ 1px នៅ 1px)"""
    if not text or not active():
        return text

    def one(m):
        n = float(m.group(1))
        if m.group(2) == "pt":
            return f"{max(n * Z, 5.5):.1f}pt"
        return f"{max(1, round(n * Z)) if n >= 1 else n}px"
    return _UNIT.sub(one, text)


def _wrap(cls, name, conv):
    orig = getattr(cls, name)

    def patched(self, *args):
        return orig(self, *conv(args))
    patched.__name__ = name
    setattr(cls, name, patched)


def _nums(args):
    out = []
    for a in args:
        if isinstance(a, QSize):
            a = QSize(px(a.width()), px(a.height()))
        out.append(px(a))
    return tuple(out)


def install(z):
    """ដំឡើងម្តងគត់ មុនបង្កើត QApplication widgets"""
    global Z
    Z = float(z)
    if not active():
        Z = 1.0
        return False
    for name in ("setFixedWidth", "setFixedHeight", "setFixedSize", "setMinimumWidth", "setMinimumHeight", "setMinimumSize",
                 "setMaximumWidth", "setMaximumHeight", "setMaximumSize"):
        _wrap(QWidget, name, _nums)
    _wrap(QWidget, "setStyleSheet", lambda a: (css(a[0]),) + tuple(a[1:]) if a else a)
    _wrap(QApplication, "setStyleSheet", lambda a: (css(a[0]),) + tuple(a[1:]) if a else a)
    for cls, names in ((QLayout, ("setContentsMargins", "setSpacing")), (QBoxLayout, ("setSpacing", "addSpacing")),
                       (QGridLayout, ("setSpacing", "setHorizontalSpacing", "setVerticalSpacing"))):
        for name in names:
            _wrap(cls, name, _nums)
    return True


def font(f):
    """font កម្មវិធី → ទំហំដែលបានបង្រួម"""
    if active():
        f.setPointSizeF(max(f.pointSizeF() * Z, 5.5))
    return f
