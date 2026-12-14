"""Collect the Windows QML runtime and the Addons modules the app uses."""

from importlib.metadata import distribution
from pathlib import Path

from PyInstaller.utils.hooks.qt import add_qt6_dependencies, pyside6_library_info


hiddenimports, binaries, datas = add_qt6_dependencies(__file__)
qml_binaries, qml_datas = pyside6_library_info.collect_qtqml_files()

# Study Buddy's video preview uses the QtMultimedia QML plugin. The WebView2
# frontend is staged separately from PySide6 Addons.
addons = distribution("PySide6-Addons")
addon_modules = [
    Path(addons.locate_file(entry)).parent.resolve()
    for entry in addons.files
    if entry.parts[:2] == ("PySide6", "qml") and entry.name == "qmldir"
    and entry.parts[2] != "QtMultimedia"
]


def supported_qml(entries):
    return [
        (source, destination)
        for source, destination in entries
        if not any(Path(source).is_relative_to(module) for module in addon_modules)
    ]


binaries += supported_qml(qml_binaries)
datas += supported_qml(qml_datas)
