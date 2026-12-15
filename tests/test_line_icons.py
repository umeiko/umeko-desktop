"""Interface icons outside Cowork are monochrome line icons tinted by the theme."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "app/icons"
PLUGINS = ROOT / "umeko-plugins"

LINE_ICONS = sorted("""
sidebar-add sidebar-archive sidebar-folder sidebar-group sidebar-settings
search-conversation search-user search-assistant
settings-image settings-local settings-model-group settings-multimodal settings-network settings-provider
settings-speech settings-transcription settings-video settings-vision
tool-agent tool-bell tool-code tool-desktop tool-done tool-edit tool-extension tool-find tool-gallery tool-grep
tool-job tool-mcp tool-ocr tool-patch tool-pdf-download tool-pdf-scan tool-pi tool-powershell tool-read
tool-remote-command tool-remote-files tool-reply tool-resources tool-result tool-search tool-send tool-slide-check
tool-steer tool-subagent tool-tell tool-web-config tool-web-search tool-write
widget-alarm widget-branch widget-browser widget-chat widget-manager widget-market widget-pet widget-tools
file-archive file-audio file-config file-css file-database file-font file-html file-image file-javascript file-json
file-markdown file-pdf file-presentation file-python file-shell file-spreadsheet file-table file-text file-typescript
file-vector file-video file-word
scheduled-clock
""".split())
BADGES = ["tool-badge-" + name for name in ("chat", "create", "delete", "list", "reply", "requests", "set-model")]
PLUGIN_ICONS = [
    "change-review/assets/review.svg",
    "skill-manager/assets/skill-package.svg",
    "system-prompt/assets/system-prompt.svg",
    "im-bot/assets/bot.svg",
    *("pi-manager/qml/assets/extensions/%s.svg" % name for name in (
        "background-jobs", "chatbox", "codemode", "mcp", "package", "subagents", "tool-search", "umeko-control")),
]
# Cowork, Study Buddy, provider and brand artwork keeps its own colours.
KEPT = ["cowork-data", "cowork-knowledge", "cowork-media", "cowork-mode", "cowork-ocr", "cowork-office",
        "cowork-papers", "cowork-study", "cowork-workspace", "umeko-mode", "study-excel", "study-html", "study-map",
        "study-powerpoint", "study-quiz", "study-report", "study-research", "study-slides", "study-translate",
        "study-video", "study-word", "pi", "alert-triangle"]
SVG = "{http://www.w3.org/2000/svg}"
DRAWN = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon"}
BANNED = {"style", "filter", "mask", "clipPath", "linearGradient", "radialGradient", "defs", "text", "image", "use",
          "pattern"}


def icon_paths():
    paths = [ICONS / (name + ".svg") for name in LINE_ICONS + BADGES]
    return paths + [PLUGINS / path for path in PLUGIN_ICONS]


def svg_problems(path):
    problems = []
    root = ET.parse(path).getroot()
    badge = path.stem.startswith("tool-badge-")
    if root.get("viewBox") != ("0 0 16 16" if badge else "0 0 24 24"):
        problems.append("viewBox %r" % root.get("viewBox"))
    if root.get("fill") != "none" or root.get("stroke") != "#7c877d":
        problems.append("root fill/stroke %r/%r" % (root.get("fill"), root.get("stroke")))
    width = root.get("stroke-width") or ""
    if badge and not (re.fullmatch(r"[0-9.]+", width) and 1.8 <= float(width) <= 2.0) or not badge and width != "1.65":
        problems.append("stroke-width %r" % width)
    if (root.get("stroke-linecap"), root.get("stroke-linejoin")) != ("round", "round"):
        problems.append("linecap/linejoin")
    drawn = 0
    for element in root.iter():
        tag = element.tag.replace(SVG, "")
        if tag in BANNED:
            problems.append("<%s>" % tag)
        if element is root:
            continue
        drawn += tag in DRAWN
        if element.get("fill") not in (None, "none"):
            problems.append("fill %r" % element.get("fill"))
        for name in ("stroke", "stroke-width", "opacity", "stroke-opacity", "style"):
            if element.get(name) is not None:
                problems.append("%s on <%s>" % (name, tag))
    if not drawn:
        problems.append("nothing drawn")
    return problems


def qml_sources():
    files = sorted((ROOT / "app/qml").glob("*.qml")) + sorted((ROOT / "app/qml").glob("*.js"))
    return files + sorted(PLUGINS.glob("*/qml/**/*.qml"))


def enclosing_element(text, offset):
    """Return (type, direct property text) of the QML object containing offset."""
    depth = 0
    index = offset
    while index > 0:
        index -= 1
        if text[index] == "}":
            depth += 1
        elif text[index] == "{":
            if depth == 0:
                break
            depth -= 1
    header = re.search(r"([A-Za-z_][\w.]*)\s*(?::\s*)?$", text[:index].rstrip())
    end, depth, body = index + 1, 0, []
    for char in text[index + 1:]:
        if char == "{":
            depth += 1
        elif char == "}":
            if depth == 0:
                break
            depth -= 1
        if depth == 0:
            body.append(char)
        end += 1
    return (header.group(1) if header else ""), "".join(body)


def render_check(paths):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow  # noqa: F401  Register the window type.
    from PySide6.QtTest import QTest

    app = QGuiApplication.instance() or QGuiApplication([])
    tints = ["#202020", "#e03030"]
    source = """import QtQuick
import QtQuick.Controls.impl
Window {
    width: 32 * %d; height: 32 * 2; visible: true; color: "white"
    Repeater {
        model: %s
        Item {
            required property int index
            required property string modelData
            x: 32 * (index %% %d); y: 32 * Math.floor(index / %d); width: 32; height: 32
            IconImage { x: 4; y: 4; width: 24; height: 24; source: parent.modelData; sourceSize: Qt.size(24, 24)
                        color: %s[Math.floor(parent.index / %d)] }
        }
    }
}""" % (len(paths), json.dumps([QUrl.fromLocalFile(str(p)).toString() for p in paths] * 2), len(paths),
        len(paths), json.dumps(tints), len(paths))
    engine = QQmlApplicationEngine()
    engine.loadData(source.encode("utf-8"))
    assert engine.rootObjects(), "icon sheet failed to load"
    window = engine.rootObjects()[0]
    QTest.qWait(200)
    shot = window.grabWindow()
    ratio = shot.width() / window.width()
    failures = []
    for column, path in enumerate(paths):
        rows = []
        for row in range(2):
            painted, red = 0, 0
            for x in range(round((column * 32 + 4) * ratio), round((column * 32 + 28) * ratio)):
                for y in range(round((row * 32 + 4) * ratio), round((row * 32 + 28) * ratio)):
                    pixel = shot.pixelColor(x, y)
                    if min(pixel.red(), pixel.green(), pixel.blue()) < 200:
                        painted += 1
                        red += pixel.red() - pixel.green()
            rows.append((painted, red / max(painted, 1)))
        if rows[0][0] < 12 or rows[1][0] < 12:
            failures.append("%s blank %r" % (path.name, rows))
        elif not rows[1][1] - rows[0][1] > 40:
            failures.append("%s ignores the tint %r" % (path.name, rows))
    print(json.dumps({"checked": len(paths), "failures": failures}), flush=True)


class LineIconTests(unittest.TestCase):
    def test_icons_are_monochrome_line_art(self):
        problems = {}
        for path in icon_paths():
            if not path.is_file():
                problems[str(path.relative_to(ROOT))] = ["missing"]
            elif found := svg_problems(path):
                problems[str(path.relative_to(ROOT))] = found
        self.assertEqual(problems, {})

    def test_icons_follow_the_tint(self):
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--render-check"],
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software"),
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(report["failures"], [])
        self.assertEqual(report["checked"], len(icon_paths()))

    def test_call_sites_tint_line_icons(self):
        plugin_names = [Path(path).stem for path in PLUGIN_ICONS if "/extensions/" not in path]
        names = "|".join(re.escape(name) for name in LINE_ICONS + BADGES + plugin_names)
        pattern = re.compile(r"[\"/](%s)(?:\.svg)?\"" % names)
        # The sidebar row glyph shows Cowork artwork in colour and tints project folders.
        mixed = {("app/qml/Main.qml", "sidebar-folder"):
                 r'color: modelData\.cowork \? \(sourceName \? "transparent" : [^)]*\) : Theme\.muted'}
        problems = []
        for path in qml_sources():
            if path.suffix != ".qml":
                continue
            text = path.read_text(encoding="utf-8")
            relative = path.relative_to(ROOT).as_posix()
            for match in pattern.finditer(text):
                kind, body = enclosing_element(text, match.start())
                where = "%s:%d %s" % (relative, text.count("\n", 0, match.start()) + 1, match.group(1))
                if kind in ("Image", "AnimatedImage"):
                    problems.append(where + " uses a plain Image")
                exception = mixed.get((relative, match.group(1)))
                if exception and re.search(exception, body):
                    continue
                if re.search(r"(?m)(?:^|;)\s*(color|glyphColor)\s*:[^\n;]*\"transparent\"", body):
                    problems.append(where + " is drawn untinted")
        # Components that receive line icons by name must tint them.
        tool = (ROOT / "app/qml/ToolIcon.qml").read_text(encoding="utf-8")
        self.assertRegex(tool, r"(?m)^IconImage \{")
        self.assertEqual(tool.count("IconImage {"), 2, "tool icon and badge are tinted IconImages")
        artwork = (ROOT / "app/qml/FileArtwork.qml").read_text(encoding="utf-8")
        self.assertIn("IconImage {", artwork)
        self.assertIn("color: root.color", artwork)
        settings = (ROOT / "app/qml/SettingsIcon.qml").read_text(encoding="utf-8")
        self.assertIn("IconImage {", settings)
        self.assertIn('color: root.coworkArtwork ? "transparent" : Theme.muted', settings)
        widget = (ROOT / "app/qml/WidgetIcon.qml").read_text(encoding="utf-8")
        self.assertIn('color: root.plugin.builtin ? root.color : "transparent"', widget)
        # The plugin icons that are picked by name at run time are tinted too.
        extension = (PLUGINS / "pi-manager/qml/ExtensionIcon.qml").read_text(encoding="utf-8")
        self.assertRegex(extension, r'IconImage \{[^}]*"assets/extensions/"[^}]*color: parent\.colors\.accent')
        header = (ROOT / "app/qml/FormDialogHeader.qml").read_text(encoding="utf-8")
        self.assertRegex(header, r"IconImage \{[^}]*color: root\.tint")
        self.assertIn("property color tint: Theme.accent", header)
        for path in qml_sources():
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"(?m)^\s*tint\s*:\s*\"#[0-9A-Fa-f]{3,8}\"", text):
                problems.append("%s:%d hard-codes a header tint" % (
                    path.relative_to(ROOT).as_posix(), text.count("\n", 0, match.start()) + 1))
        self.assertEqual(problems, [])

    def test_cowork_artwork_is_not_reused_outside_cowork(self):
        allowed = {
            ("app/qml/DesktopSettings.qml", "cowork-mode"),  # The Cowork settings card.
            ("app/qml/Main.qml", "cowork-workspace"),  # New-chat button while Cowork is active.
            ("app/qml/Main.qml", "umeko-mode"),  # Cowork/coding mode switch shows both modes.
            ("app/qml/Main.qml", "cowork-mode"),
        }
        cowork = re.compile(r"^(Cowork|Study|cowork)")
        reference = re.compile(r"\"(?:\.\./icons/)?((?:study|cowork)-[a-z]+|umeko-mode)(?:\.svg)?\"")
        found = []
        for path in qml_sources():
            if cowork.match(path.name):
                continue
            relative = path.relative_to(ROOT).as_posix()
            for match in reference.finditer(path.read_text(encoding="utf-8")):
                if (relative, match.group(1)) not in allowed and (ICONS / (match.group(1) + ".svg")).is_file():
                    found.append((relative, match.group(1)))
        self.assertEqual(found, [])

    def test_kept_artwork_stays_full_colour(self):
        for name in KEPT:
            text = (ICONS / (name + ".svg")).read_text(encoding="utf-8")
            self.assertRegex(text, r"Gradient|fill=\"#|fill=\"url", name)


if __name__ == "__main__":
    if sys.argv[1:] == ["--render-check"]:
        render_check(icon_paths())
    else:
        unittest.main()
