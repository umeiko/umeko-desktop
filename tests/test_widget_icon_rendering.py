"""Render icons with empty, valid and broken custom image URLs."""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def check_rendering():
    from PySide6.QtCore import QObject, Property, QUrl, Signal
    from PySide6.QtGui import QImage, QColor
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    import shiboken6

    class Display(QObject):
        styleChanged = Signal()
        style = 'line'
        @Property(str, notify=styleChanged)
        def iconStyle(self):return self.style
        @Property(float,constant=True)
        def fontScale(self):return 1.0
        @Property('QVariantMap',constant=True)
        def themeStyle(self):return {'base':'light','colors':{}}
        @Property('QVariantMap',constant=True)
        def config(self):return {'theme':'light'}

    app=QApplication.instance() or QApplication([])
    display=Display();engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',display)
    with tempfile.TemporaryDirectory() as directory:
        fixture=Path(directory)/'custom.png';image=QImage(16,16,QImage.Format_ARGB32);image.fill(QColor('#2764cc'));assert image.save(str(fixture))
        icons=[{'iconGlyph':name,'iconSource':''} for name in ('folder','branch','terminal')]
        icons[0].update(id='file-tree', builtin=False)  # Third-party glyphs stay monochrome.
        icons.extend([{}, {'iconGlyph':'terminal','iconSource':QUrl.fromLocalFile(str(fixture)).toString()},
                      {'iconGlyph':'terminal','iconSource':QUrl.fromLocalFile(str(Path(directory)/'missing.png')).toString()}])
        icons.append({'id':'file-tree', 'builtin':True, 'iconGlyph':'folder'})
        icons.append({'id':'database', 'builtin':True, 'iconGlyph':'database'})
        files = [
            (r'C:\project\index.HTML', 'code', 'file-html'),
            ('src/theme.css', 'code', 'file-css'),
            ('bundle.tar.gz', 'file', 'file-archive'),
            ('/dir.with.dots/notes', 'markdown', 'file-markdown'),
            ('data.json', 'folder', 'sidebar-folder'),
            ('https://example.test/test.pdf', 'web', 'settings-network'),
            ('budget.xlsx', 'file', 'file-spreadsheet'),
            ('settings.json', 'code', 'file-json'),
            ('unknown.xyz123', 'file', ''),
        ]
        source='''import QtQuick
import QtQuick.Controls
import "QML_DIRECTORY" as Umeko
ApplicationWindow {
    width:360;height:96;visible:true;color:"white"
    Row {
        y: 48
        Repeater {
            model: FILE_FIXTURES
            Item {
                required property var modelData
                required property int index
                width: 40; height: 48
                Umeko.FileArtwork {
                    objectName: "fixtureFile_" + parent.index
                    x: 8; y: 8; width: 24; height: 24
                    fileName: parent.modelData[0]; kind: parent.modelData[1]
                }
            }
        }
    }
    Row {
        Repeater {
            model:ICON_FIXTURES
            Item {
                required property int index
                required property var modelData
                width:40;height:48
                Umeko.WidgetIcon {objectName:"fixtureIcon_"+parent.index;x:8;y:8;width:24;height:24;plugin:parent.modelData;color:"#202020"}
            }
        }
    }
}'''.replace('QML_DIRECTORY',QUrl.fromLocalFile(str(ROOT/'app/qml')).toString()).replace('ICON_FIXTURES',json.dumps(icons)).replace('FILE_FIXTURES', json.dumps(files))
        engine.loadData(source.encode('utf-8'));assert engine.rootObjects(),'Icon QML failed to load'
        window=engine.rootObjects()[0]
        try:
            # No mouse/keyboard input: check the actual painted output rather
            # than relying on a successful QML compile or a truthy URL object.
            QTest.qWait(180)
            screenshot=window.grabWindow();assert not screenshot.isNull()
            ratio=screenshot.width()/window.width()
            def assert_painted(index, top):
                painted=0
                for x in range(round((index*40+8)*ratio),round((index*40+32)*ratio)):
                    for y in range(round((top+8)*ratio),round((top+32)*ratio)):
                        pixel=screenshot.pixelColor(x,y)
                        painted+=min(pixel.red(),pixel.green(),pixel.blue())<220
                assert painted>12,f'Icon at ({index}, {top}) was blank (painted={painted})'
            for index in range(len(icons)):
                assert_painted(index, 0)
            artwork, widgets = {}, {}
            stack = [window.contentItem()]
            while stack:
                item = stack.pop()
                if item.objectName() == 'fixtureIcon_0':
                    assert not item.property('customSource'), 'Overrode a third-party icon'
                if item.objectName() == 'widgetCustomImage':
                    widgets[item.parentItem().objectName()] = item
                if item.objectName().startswith('fixtureFile_'):
                    artwork[item.objectName()] = item.property('artwork')
                stack.extend(item.childItems())
            for index, (name, _, expected) in enumerate(files):
                assert artwork[f'fixtureFile_{index}'] == expected, name
                assert_painted(index, 48)
            # Change the preference without reloading the window. Chrome stays
            # monochrome in both modes; content-category built-in icons switch
            # between outline and hierarchical soft tint; third-party custom
            # icons remain untouched.
            chrome_builtin = widgets['fixtureIcon_6']
            content_builtin = widgets['fixtureIcon_7']
            custom = widgets['fixtureIcon_4']
            for style in ('line', 'color', 'line'):
                display.style = style
                display.styleChanged.emit()
                QTest.qWait(50)
                assert Path(chrome_builtin.property('source').toLocalFile()) == ROOT/'app/icons/sidebar-folder.svg'
                assert chrome_builtin.property('color').alpha() == 255
                expected_content = ROOT/'app/icons'/('tint/file-database.svg' if style == 'color' else 'file-database.svg')
                assert Path(content_builtin.property('source').toLocalFile()) == expected_content
                assert content_builtin.property('color').alpha() == 255
                assert Path(custom.property('source').toLocalFile()) == fixture
                assert custom.property('color').alpha() == 0
                screenshot = window.grabWindow()
                assert_painted(6, 0)
                assert_painted(7, 0)
                assert_painted(6, 48)
                assert_painted(8, 48)  # Unknown extension falls back cleanly to unified file.svg.
            print('WIDGET_ICONS_RENDERED',flush=True)
        finally:
            window.hide();shiboken6.delete(engine)


class WidgetIconRenderingTests(unittest.TestCase):
    def test_builtin_and_custom_icon_fallbacks_are_visible(self):
        result=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--render-check'],
            env=dict(os.environ,QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software'),
            capture_output=True,text=True,encoding='utf-8',timeout=30,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('WIDGET_ICONS_RENDERED',result.stdout)


if __name__=='__main__':
    if sys.argv[1:]==['--render-check']:check_rendering()
    else:unittest.main()
