"""Verify Umeko Desktop's unified icon system, geometry contracts, tint variants, and Qt rendering."""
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
TINT_ICONS = ICONS / "tint"
PLUGINS = ROOT / "umeko-plugins"

SVG_NS = "{http://www.w3.org/2000/svg}"
DRAWN_TAGS = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon"}
BANNED_TAGS = {
    "style", "script", "filter", "mask", "clipPath", "linearGradient",
    "radialGradient", "defs", "text", "image", "use", "pattern", "foreignObject",
}

# Explicit asset classifications (zero unclassified built-in SVGs allowed).
# The browser pointer doubles as a branded tab mark and keeps its original 52px artwork.
BRAND_PRESERVED = {"logo", "mark", "pi", "providers-stack", "YanamiCursor"}
SOLID_ALLOWLIST = {"audio-play", "audio-pause", "stop", "stop-bold", "pin-solid", "more"}
OPTICAL_BOLD = {"check-bold", "x-bold"}
MICRO_16 = {
    "link-bold", "control-check",
    "tool-badge-chat", "tool-badge-create", "tool-badge-delete",
    "tool-badge-list", "tool-badge-reply", "tool-badge-requests", "tool-badge-set-model",
}
WINDOW_CONTROL = {"window-close"}
SELECTED_TINT_12 = {"folder", "sidebar-folder", "sidebar-remote-folder"}

PLUGIN_BRAND_PRESERVED = {
    "umeko-plugins/im-bot/assets/weixin.svg",
    "umeko-plugins/pi-manager/qml/assets/pi.svg",
}
PLUGIN_SOLID_ALLOWLIST = {
    "umeko-plugins/pi-manager/qml/assets/ui/more.svg",
}


def canonical_element(el):
    tag = el.tag.replace(SVG_NS, "")
    attrs = tuple(sorted(el.attrib.items()))
    return (tag, attrs)


def functional_root_paths():
    return sorted(p for p in ICONS.glob("*.svg") if p.stem not in BRAND_PRESERVED)


def functional_plugin_paths():
    paths = []
    for p in sorted(PLUGINS.rglob("*.svg")):
        if "node_modules" in p.parts or "/tint/" in p.as_posix():
            continue
        rel = p.relative_to(ROOT).as_posix()
        if rel in PLUGIN_BRAND_PRESERVED:
            continue
        paths.append(p)
    paths.append(ROOT / "app/qml/skill.svg")
    return paths


def all_tint_paths():
    paths = sorted(TINT_ICONS.glob("*.svg")) if TINT_ICONS.is_dir() else []
    for p in sorted(PLUGINS.rglob("tint/*.svg")):
        if "node_modules" not in p.parts:
            paths.append(p)
    return paths


def svg_problems(path: Path, is_tint: bool = False):
    problems = []
    text = path.read_text(encoding="utf-8")
    if "var(" in text:
        problems.append("uses CSS var()")
    root = ET.fromstring(text)
    rel = path.relative_to(ROOT).as_posix()
    stem = path.stem

    for element in root.iter():
        tag = element.tag.replace(SVG_NS, "")
        if tag in BANNED_TAGS:
            problems.append(f"<{tag}>")

    if not is_tint and (stem in SOLID_ALLOWLIST or rel in PLUGIN_SOLID_ALLOWLIST):
        if root.get("viewBox") != "0 0 24 24":
            problems.append(f"viewBox {root.get('viewBox')!r}")
        if root.get("fill") != "#7c877d" or root.get("stroke") != "none":
            problems.append(f"solid fill/stroke {root.get('fill')!r}/{root.get('stroke')!r}")
        drawn = sum(1 for el in root if el.tag.replace(SVG_NS, "") in DRAWN_TAGS)
        if not drawn:
            problems.append("nothing drawn")
        return problems

    if not is_tint and stem in WINDOW_CONTROL:
        if root.get("viewBox") != "0 0 12 12" or root.get("stroke-width") != "1.15":
            problems.append(f"window-close spec mismatch: {root.attrib}")
        return problems

    if not is_tint and stem in MICRO_16:
        if root.get("viewBox") != "0 0 16 16" or root.get("stroke-width") != "2":
            problems.append(f"micro-16 spec mismatch: {root.get('viewBox')}/{root.get('stroke-width')}")
    elif not is_tint and stem in OPTICAL_BOLD:
        if root.get("viewBox") != "0 0 24 24" or root.get("stroke-width") != "2.4":
            problems.append(f"bold spec mismatch: {root.get('viewBox')}/{root.get('stroke-width')}")
    else:
        if root.get("viewBox") != "0 0 24 24" or root.get("stroke-width") != "1.75":
            problems.append(f"standard spec mismatch: {root.get('viewBox')}/{root.get('stroke-width')}")

    if root.get("fill") != "none" or root.get("stroke") != "#7c877d":
        problems.append(f"root fill/stroke {root.get('fill')!r}/{root.get('stroke')!r}")
    if (root.get("stroke-linecap"), root.get("stroke-linejoin")) != ("round", "round"):
        problems.append("linecap/linejoin")

    drawn = 0
    seen_stroke_child = False
    fill_children = 0
    expected_alpha = "0.12" if stem in SELECTED_TINT_12 else "0.16"
    for child in list(root):
        tag = child.tag.replace(SVG_NS, "")
        if tag in DRAWN_TAGS:
            drawn += 1
        child_fill = child.get("fill")
        if is_tint and child_fill == "#7c877d":
            if seen_stroke_child:
                problems.append("tint fill child must appear before stroke children")
            if child.get("stroke") != "none":
                problems.append("tint fill child must set stroke='none'")
            if child.get("fill-opacity") != expected_alpha:
                problems.append(f"tint fill-opacity {child.get('fill-opacity')!r} != {expected_alpha!r}")
            fill_children += 1
            continue
        seen_stroke_child = True
        if child_fill not in (None, "none"):
            problems.append(f"unexpected fill {child_fill!r}")
        for attr in ("stroke", "stroke-width", "opacity", "stroke-opacity", "fill-opacity", "style"):
            if child.get(attr) is not None:
                problems.append(f"{attr} on <{tag}>")

    if not drawn:
        problems.append("nothing drawn")
    if is_tint and fill_children == 0:
        problems.append("missing hierarchical fill layer")
    return problems


def qml_sources():
    files = sorted((ROOT / "app/qml").glob("*.qml")) + sorted((ROOT / "app/qml").glob("*.js"))
    return files + [p for p in sorted(PLUGINS.glob("*/qml/**/*.qml")) if "node_modules" not in p.parts]


def render_check():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow  # noqa: F401
    from PySide6.QtTest import QTest

    app = QGuiApplication.instance() or QGuiApplication([])
    paths = functional_root_paths() + functional_plugin_paths()
    tints = ["#202020", "#e03030"]
    batch_size = 48
    failures = []

    for start in range(0, len(paths), batch_size):
        batch = paths[start:start + batch_size]
        n = len(batch)
        source = """import QtQuick
import QtQuick.Controls.impl
Window {
    width: 32 * %d; height: 64; visible: true; color: "white"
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
}""" % (n, json.dumps([QUrl.fromLocalFile(str(p)).toString() for p in batch] * 2), n, n, json.dumps(tints), n)
        engine = QQmlApplicationEngine()
        engine.loadData(source.encode("utf-8"))
        assert engine.rootObjects(), "icon render batch failed to load"
        window = engine.rootObjects()[0]
        QTest.qWait(120)
        shot = window.grabWindow()
        ratio = shot.width() / window.width()
        for col, path in enumerate(batch):
            rows = []
            for row in range(2):
                painted, red = 0, 0
                for x in range(round((col * 32 + 4) * ratio), round((col * 32 + 28) * ratio)):
                    for y in range(round((row * 32 + 4) * ratio), round((row * 32 + 28) * ratio)):
                        px = shot.pixelColor(x, y)
                        if min(px.red(), px.green(), px.blue()) < 220:
                            painted += 1
                            red += px.red() - px.green()
                rows.append((painted, red / max(painted, 1)))
            if rows[0][0] < 6 or rows[1][0] < 6:
                failures.append(f"{path.name} blank {rows!r}")
            elif not rows[1][1] - rows[0][1] > 35:
                failures.append(f"{path.name} ignores tint {rows!r}")
        window.hide()

    # Dedicated Qt alpha-preservation verification on hierarchical 12% and 16% tint assets.
    alpha_samples = [
        ("folder_12", TINT_ICONS / "folder.svg", "#2864f0", (12, 13)),
        ("agent_16", TINT_ICONS / "tool-agent.svg", "#6D598B", (12, 16)),
        ("doc_16", TINT_ICONS / "file-pdf.svg", "#50668A", (10, 8)),
    ]
    alpha_qml = """import QtQuick
import QtQuick.Controls.impl
Window {
    width: 120; height: 40; visible: true; color: "#ffffff"
    Repeater {
        model: %s
        Item {
            required property int index
            required property var modelData
            x: index * 40; y: 0; width: 40; height: 40
            IconImage { x: 8; y: 8; width: 24; height: 24; source: parent.modelData.url
                        sourceSize: Qt.size(24, 24); color: parent.modelData.tint }
        }
    }
}""" % json.dumps([{"url": QUrl.fromLocalFile(str(p)).toString(), "tint": tint} for _, p, tint, _ in alpha_samples])
    engine = QQmlApplicationEngine()
    engine.loadData(alpha_qml.encode("utf-8"))
    assert engine.rootObjects(), "alpha verification sheet failed to load"
    window = engine.rootObjects()[0]
    QTest.qWait(120)
    shot = window.grabWindow()
    ratio = shot.width() / window.width()
    alpha_failures = []
    for idx, (label, _, _, (sx, sy)) in enumerate(alpha_samples):
        # Corner must remain white background (no opaque square backdrop)
        corner = shot.pixelColor(round((idx * 40 + 8) * ratio), round(8 * ratio))
        if min(corner.red(), corner.green(), corner.blue()) < 245:
            alpha_failures.append(f"{label} corner not transparent: {corner.name()}")
        # Interior wash pixel must be tinted softly (neither pure white nor solid dark)
        mid = shot.pixelColor(round((idx * 40 + 8 + sx) * ratio), round((8 + sy) * ratio))
        luma = (mid.red() + mid.green() + mid.blue()) / 3
        if not (195 <= luma <= 248):
            alpha_failures.append(f"{label} interior wash out of translucent range: {mid.name()} (luma={luma:.1f})")
    window.hide()
    print(json.dumps({"checked": len(paths), "failures": failures, "alpha_failures": alpha_failures}), flush=True)


class UnifiedIconSystemTests(unittest.TestCase):
    def test_all_builtin_icons_are_classified_and_valid(self):
        problems = {}
        for path in functional_root_paths() + functional_plugin_paths():
            if found := svg_problems(path, is_tint=False):
                problems[path.relative_to(ROOT).as_posix()] = found
        self.assertEqual(problems, {})
        # Verify brand assets stay intact.
        for name in BRAND_PRESERVED:
            self.assertTrue((ICONS / f"{name}.svg").is_file(), name)
        for rel in PLUGIN_BRAND_PRESERVED:
            self.assertTrue((ROOT / rel).is_file(), rel)

    def test_hierarchical_tint_variants_match_outline_strokes(self):
        problems = {}
        js_text = (ROOT / "app/qml/iconArtwork.js").read_text(encoding="utf-8")
        block = js_text.split("const tintedVariants = {")[1].split("}")[0]
        registered = set(re.findall(r'"([^"]+)":\s*true', block))
        actual_root_tints = {p.stem for p in TINT_ICONS.glob("*.svg")}
        self.assertEqual(registered, actual_root_tints, "iconArtwork.js tintedVariants out of sync with app/icons/tint/")

        for tint_path in all_tint_paths():
            rel = tint_path.relative_to(ROOT).as_posix()
            if found := svg_problems(tint_path, is_tint=True):
                problems[rel] = found
                continue
            outline_path = tint_path.parent.parent / tint_path.name
            if not outline_path.is_file():
                problems[rel] = ["missing outline twin"]
                continue
            outline_root = ET.parse(outline_path).getroot()
            tint_root = ET.parse(tint_path).getroot()
            outline_strokes = [canonical_element(el) for el in outline_root]
            tint_strokes = [canonical_element(el) for el in tint_root if el.get("fill") != "#7c877d"]
            if outline_strokes != tint_strokes:
                problems[rel] = ["stroke geometry diverged from outline twin"]
        self.assertEqual(problems, {})

    def test_full_color_is_separate_from_outline_and_tint_directories(self):
        # The opt-in Full Color pack lives centrally in app/icons/full. Never
        # let old per-widget color paths leak into Outline or Soft Tint.
        self.assertTrue((ICONS / 'full/sidebar-folder.svg').is_file())
        legacy_dirs = [
            ICONS / "color",
            PLUGINS / "change-review/assets/color",
            PLUGINS / "im-bot/assets/color",
            PLUGINS / "skill-manager/assets/color",
            PLUGINS / "system-prompt/assets/color",
            PLUGINS / "pi-manager/qml/assets/extensions/color",
        ]
        for folder in legacy_dirs:
            self.assertFalse(folder.exists(), f"Legacy color directory still exists: {folder}")
        for path in qml_sources():
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("icons/color/", text, path.relative_to(ROOT).as_posix())
            self.assertNotIn("assets/color/", text, path.relative_to(ROOT).as_posix())
            self.assertNotIn("extensions/color/", text, path.relative_to(ROOT).as_posix())

    def test_cowork_and_study_icons_are_themeable(self):
        cs_names = sorted(
            p.stem for p in ICONS.glob("*.svg")
            if p.stem.startswith(("cowork-", "study-")) or p.stem == "umeko-mode"
        )
        self.assertGreaterEqual(len(cs_names), 22)
        for name in cs_names:
            self.assertEqual(svg_problems(ICONS / f"{name}.svg"), [], name)
        # Ensure Cowork/Study/Alert call sites no longer bypass tinting via raw Image or transparent icon tint.
        for rel in ("app/qml/CoworkIcon.qml", "app/qml/CoworkOverview.qml", "app/qml/CoworkLauncher.qml",
                    "app/qml/CoworkActionSetup.qml", "app/qml/StudySetup.qml", "app/qml/StudyBuddyPane.qml",
                    "app/qml/SettingsIcon.qml", "app/qml/AboutPage.qml"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotRegex(text, r'source:\s*"\.\./icons/(?:cowork-|study-|umeko-mode|alert-triangle)', rel)
            self.assertNotRegex(text, r'(?:glyphColor|tint):\s*"transparent"', rel)
            for m in re.finditer(r'\b(?:Glyph|StyledIcon)\s*\{[^}]*\}', text, re.S):
                self.assertNotRegex(m.group(0), r'\bcolor\s*:\s*"transparent"', rel)

    def test_no_hardcoded_header_tints_or_style_size_jumps(self):
        for path in qml_sources():
            text = path.read_text(encoding="utf-8")
            rel = path.relative_to(ROOT).as_posix()
            for match in re.finditer(r'(?m)^\s*tint\s*:\s*"#[0-9A-Fa-f]{3,8}"', text):
                self.fail(f"{rel} hard-codes a tint hex: {match.group(0)}")
            self.assertNotIn("Theme.lineIcons ? 17 : 22", text, rel)
            self.assertNotIn("Theme.lineIcons ? 20 : 22", text, rel)
            self.assertNotIn("useColor ? 28 : 24", text, rel)
            self.assertNotIn("parent.lineIcons ? Math.round(parent.width*.58)", text, rel)
        # build_icons.py must not overwrite UI SVGs.
        build_icons = (ROOT / "build_icons.py").read_text(encoding="utf-8")
        self.assertNotIn('"sliders":', build_icons)
        self.assertNotIn('"download":', build_icons)

    def test_icons_follow_tint_and_preserve_alpha(self):
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--render-check"],
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software"),
            capture_output=True, text=True, encoding="utf-8", timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(report["failures"], [])
        self.assertEqual(report["alpha_failures"], [])
        self.assertEqual(report["checked"], len(functional_root_paths() + functional_plugin_paths()))


if __name__ == "__main__":
    if sys.argv[1:] == ["--render-check"]:
        render_check()
    else:
        unittest.main()
