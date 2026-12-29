"""Keep Essentials QML plus the one Addons QML module used by the app."""

from importlib.metadata import distribution
from pathlib import Path

from PyInstaller.utils.hooks.qt import add_qt6_dependencies, pyside6_library_info


hiddenimports, binaries, datas = add_qt6_dependencies(__file__)
qml_binaries, qml_datas = pyside6_library_info.collect_qtqml_files()

# Filter before PyInstaller follows the plugins' native library dependencies.
# QtWebView is staged separately. Python imports (including QtPdf) are unaffected.
addons = distribution("PySide6-Addons")
addon_modules = {
    Path(addons.locate_file(entry)).parent.resolve()
    for entry in addons.files
    if entry.name == "qmldir"
    and (entry.parts[:2] == ("PySide6", "qml") or entry.parts[:3] == ("PySide6", "Qt", "qml"))
    and "QtMultimedia" not in entry.parts
}


def supported_qml(entries):
    return [
        (source, destination)
        for source, destination in entries
        if addon_modules.isdisjoint(Path(source).parents)
    ]


binaries += supported_qml(qml_binaries)
datas += supported_qml(qml_datas)
