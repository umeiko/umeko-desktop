"""Resolve application UI fonts without changing the stored preference."""
import sys

from PySide6.QtCore import QLocale
from PySide6.QtGui import QFont, QFontDatabase


def default_ui_font():
    font = QFontDatabase.systemFont(QFontDatabase.GeneralFont)
    installed = set(QFontDatabase.families())
    if sys.platform == "win32":
        primary = ["Segoe UI", "Arial"]
    elif sys.platform == "darwin":
        primary = [font.family(), "Helvetica Neue"]
    else:
        primary = ["Noto Sans", "DejaVu Sans", "Liberation Sans"]
    locale = QLocale.system()
    traditional = locale.script() == QLocale.TraditionalHanScript
    cjk = (["Microsoft JhengHei UI", "PingFang TC", "Noto Sans CJK TC"] if traditional else
           ["Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC"])
    if locale.language() == QLocale.Japanese:
        cjk = ["Yu Gothic UI", "Hiragino Sans", "Noto Sans CJK JP"] + cjk
    elif locale.language() == QLocale.Korean:
        cjk = ["Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans CJK KR"] + cjk
    primary_family = next((name for name in primary if name in installed), "sans-serif")
    fallbacks = [name for name in cjk if name in installed and name != primary_family]
    # QML font.family accepts one family; register the same script fallbacks
    # used by the application's QFont for controls that bind just its name.
    QFont.insertSubstitutions(primary_family, fallbacks)
    families = [primary_family, *fallbacks]
    font.setFamilies(families)
    font.setStyleHint(QFont.SansSerif)
    font.setWeight(QFont.Normal)
    return font
