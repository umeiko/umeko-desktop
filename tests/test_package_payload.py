import importlib.util
import json
import os
import random
import runpy
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageSequence

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('package_payload', ROOT/'scripts/package_payload.py')
payload = importlib.util.module_from_spec(spec)
spec.loader.exec_module(payload)


class PackagePayloadTest(unittest.TestCase):
    def test_preview_rejects_webengine_before_running_the_frozen_app(self):
        smoke = runpy.run_path(str(ROOT / 'scripts/ci-smoke.py'))
        layouts = {
            'win32': ('Umeko/Umeko.exe', 'Umeko/_internal', 'PySide6/Qt6WebEngineCore.dll'),
            'linux': ('Umeko/Umeko', 'Umeko/_internal', 'PySide6/Qt/lib/libQt6WebEngineCore.so.6'),
            'darwin': ('Umeko.app/Contents/MacOS/Umeko', 'Umeko.app/Contents/Frameworks',
                       'PySide6/Qt/lib/QtWebEngineCore.framework/Versions/A/QtWebEngineCore'),
        }
        for platform, (binary, folder, leak) in layouts.items():
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / binary).parent.mkdir(parents=True)
                (root / binary).touch()
                resources = root / folder
                with patch.object(sys, 'platform', platform), \
                        patch.object(sys, 'argv', ['ci-smoke.py', '--preview', '--dist', temporary]):
                    with self.assertRaisesRegex(RuntimeError, 'Missing Qt runtime file'):
                        smoke['verify_qt_payload'](resources)
                    frontend = {
                        'win32': ['PySide6/QtMultimedia.pyd', 'PySide6/Qt6Multimedia.dll',
                                  'webview-support/bin/Qt6WebView.dll',
                                  'webview-support/plugins/webview/qtwebview_webview2.dll'],
                        'linux': ['PySide6/Qt/lib/libQt6Multimedia.so.6', 'runtime/webview-component.json',
                                  'webview-support/lib/libQt6WebView.so.6',
                                  'webview-support/lib/libQt6WebViewQuick.so.6'],
                        'darwin': ['PySide6/Qt/lib/QtMultimedia.framework/Versions/A/QtMultimedia',
                                   'webview-support/lib/QtWebView.framework/Versions/A/QtWebView',
                                   'webview-support/plugins/webview/libqtwebview_darwin.dylib'],
                    }
                    qml = 'PySide6/qml' if platform == 'win32' else 'PySide6/Qt/qml'
                    for name in ['webview-support/qml/QtWebView/qmldir', qml + '/QtMultimedia/qmldir',
                                 *frontend[platform]]:
                        file = resources / name
                        file.parent.mkdir(parents=True, exist_ok=True)
                        file.touch()
                    smoke['verify_qt_payload'](resources)
                    paths = [resources / 'webview-support/plugins/webview/libqtwebview_webengine.so']
                    if platform == 'darwin':
                        paths.append(resources.with_name('Resources') / 'PySide6/Qt/resources/qtwebengine_resources.pak')
                    if platform == 'linux':
                        paths.append(resources / 'libQt6WebEngineQuick.so.6')
                    for path in [*paths, resources / leak]:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.touch()
                        with self.assertRaisesRegex(RuntimeError, 'unexpectedly contains Qt WebEngine'):
                            smoke['main']()
                        path.unlink()

    def test_staged_cache_loads_projected_qml_and_js_after_relocation(self):
        if not payload.qmlcachegen():
            self.skipTest('Requires the PySide6 build tools')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'Contents/Resources'
            qml = root / 'app/qml'
            qml.mkdir(parents=True)
            portraits = root / 'app/icons/portraits'
            portraits.mkdir(parents=True)
            (portraits / 'manifest.json').write_text('{"count": 1}')
            Image.new('RGB', (16, 16), 'red').save(portraits / '01.png')
            source = qml / 'WelcomeMascot.qml'
            source.write_text('''import QtQml
import "index.js" as Index
QtObject {
    id: root
    property int portraitIndex: Index.value
    property string fallbackSource: "../icons/portraits/" + (root.portraitIndex + 1).toString().padStart(2, "0") + ".png"
}
''')
            (qml / 'index.js').write_text('var value = 0')
            plugin = root / 'umeko-plugins/example/Main.qml'
            plugin.parent.mkdir(parents=True)
            plugin.write_text('import QtQml\nQtObject {}')
            plugin.with_suffix('.qmlc').write_bytes(b'stale')
            sdk = root / 'plugin-runtime/examples/style.jsc'
            sdk.parent.mkdir(parents=True)
            sdk.write_bytes(b'stale')

            report = payload.optimize_payload(root)
            self.assertEqual(report['qmlCache']['files'], 2, report)
            self.assertTrue(source.is_file())
            self.assertTrue((qml / 'WelcomeMascot.qmlc').is_file())
            self.assertTrue((qml / 'index.jsc').is_file())
            self.assertFalse(plugin.with_suffix('.qmlc').exists())
            self.assertFalse(sdk.exists())

            # A fresh engine must use the sidecars without writing a runtime copy.
            archive = shutil.make_archive(str(Path(temporary) / 'release'), 'zip', root)
            dest = Path(temporary) / 'installed'
            shutil.unpack_archive(archive, dest)
            # A fresh install may assign new mtimes independently of the cache.
            for name in ('WelcomeMascot.qml', 'index.js'):
                installed = dest / 'app/qml' / name
                changed = installed.stat().st_mtime + 3600
                os.utime(installed, (changed, changed))
            cache = dest / 'cold'
            env = dict(os.environ, QML_DISK_CACHE_PATH=str(cache), QT_QPA_PLATFORM='offscreen',
                       QT_QUICK_BACKEND='software', UMEKO_PET_TEST_MUTE='1')
            for key in ('QML_DISABLE_DISK_CACHE', 'QML_FORCE_DISK_CACHE', 'QML_DISK_CACHE'):
                env.pop(key, None)
            probe = '''
from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from pathlib import Path
app = QCoreApplication([])
engine = QQmlEngine()
url = QUrl.fromLocalFile(str(Path('app/qml/WelcomeMascot.qml').resolve()))
component = QQmlComponent(engine, url)
assert component.isReady(), component.errorString()
obj = component.create()
assert obj.property('fallbackSource') == '../icons/portraits/01.webp'
'''
            result = subprocess.run([sys.executable, '-c', probe], cwd=dest, env=env,
                                    capture_output=True, timeout=30,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, b'')
            self.assertEqual(list(cache.rglob('*.*c')), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows extended paths')
    def test_deep_windows_staging_replaces_inherited_cache(self):
        if not payload.qmlcachegen():
            self.skipTest('Requires the PySide6 build tools')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            qml = payload.staged_path(root) / 'app/qml' / ('a' * 150) / ('b' * 100)
            qml.mkdir(parents=True)
            try:
                (qml / 'Main.qml').write_text('import QtQml\nQtObject {}')
                (qml / 'Main.qmlc').write_bytes(b'stale')
                report = payload.optimize_payload(root)['qmlCache']
                self.assertEqual(report['files'], 1, report)
                self.assertGreater((qml / 'Main.qmlc').stat().st_size, 5)
            finally:
                shutil.rmtree(payload.staged_path(root) / 'app')

    def test_missing_compiler_removes_stale_sidecars(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(payload, 'qmlcachegen', return_value=None):
            root = Path(temporary)
            qml = root / 'app/qml'
            qml.mkdir(parents=True)
            (qml / 'Main.qml').write_text('import QtQml\nQtObject {}')
            for name in ('Main.qmlc', 'old.jsc', 'old.mjsc'):
                (qml / name).write_bytes(b'stale')
            self.assertIn('skipped', payload.optimize_payload(root)['qmlCache'])
            self.assertEqual(list(qml.iterdir()), [qml / 'Main.qml'])

    def test_compiler_failure_discards_partial_outputs(self):
        def fail(command, *, cwd, **kwargs):
            (cwd / command[2]).write_bytes(b'partial')
            raise subprocess.CalledProcessError(1, command)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            qml = root / 'app/qml'
            qml.mkdir(parents=True)
            (qml / 'Main.qml').write_text('import QtQml\nQtObject {}')
            with patch.object(payload, 'qmlcachegen', return_value='qmlcachegen'), \
                    patch.object(payload.subprocess, 'run', side_effect=fail):
                self.assertIn('skipped', payload.optimize_payload(root)['qmlCache'])
            self.assertEqual(list(qml.iterdir()), [qml / 'Main.qml'])

    def test_welcome_portrait_projection_keeps_precompressed_webp(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / 'app/icons/portraits'
            folder.mkdir(parents=True)
            (folder / 'manifest.json').write_text('{"count": 1}', encoding='utf-8')
            qml = root / 'app/qml/WelcomeMascot.qml'
            qml.parent.mkdir()
            qml.write_text('fallbackSource: "../icons/portraits/" + (root.portraitIndex + 1).toString().padStart(2, "0") + ".webp"',
                           encoding='utf-8')
            source = folder / '01.webp'
            Image.new('RGBA', (512, 512), (80, 144, 217, 184)).save(source, quality=56)
            original = source.read_bytes()

            report = payload.optimize_payload(root)

            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(len(report['categories']['portraits']), 1)
            receipt = json.loads((root / payload.RECEIPT).read_text(encoding='utf-8'))
            self.assertIn('app/icons/portraits/01.webp', receipt['files'])

    def test_character_projection_keeps_pixels_and_shared_slots(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root/'app/icons/characters/fixture'
            folder.mkdir(parents=True)
            image = Image.new('RGBA', (128, 128), (60, 120, 200, 192))
            source = folder/'welcome.png'
            image.save(source, compress_level=0)
            manifest = folder/'manifest.json'
            manifest.write_text(json.dumps({'assets': {'welcome': 'welcome.png', 'background': 'welcome.png'}, 'name': '保留人设'}))
            report = payload.optimize_payload(root)
            data = json.loads(manifest.read_text())
            self.assertEqual(data['assets'], {'welcome': 'welcome.webp', 'background': 'welcome.webp'})
            self.assertEqual(data['name'], '保留人设')
            self.assertFalse(source.exists())
            with Image.open(folder/'welcome.webp') as encoded:
                self.assertEqual(encoded.convert('RGBA').tobytes(), image.tobytes())
            self.assertGreater(report['savedBytes'], 0)
            self.assertEqual(payload.optimize_payload(root)['savedBytes'], 0)

    def test_pet_projection_preserves_loop_durations_and_dialogue(self):
        for loop in (0, 1, 3):
            with self.subTest(loop=loop), tempfile.TemporaryDirectory() as temporary:
                folder = Path(temporary)
                frames = [Image.new('RGBA', (128,128), color) for color in ('red','blue','green')]
                source = folder/'idle.gif'
                frames[0].save(source, save_all=True, append_images=frames[1:], duration=[70,130,240], loop=loop)
                with Image.open(source) as original:
                    expected_durations = [frame.info['duration'] for frame in ImageSequence.Iterator(original)]
                (folder/'pet.json').write_text(json.dumps({'states': {'idle': 'idle.gif'}, 'rareIdle': {'image':'idle.gif', 'line':'你好'}, 'persona':'保持性格', 'images':{'idle.gif':{'contentTop':0.1, 'frames':3}}}))
                changes = payload.optimize_pet(folder)
                self.assertEqual(len(changes), 1)
                data = json.loads((folder/'pet.json').read_text())
                self.assertEqual(data['persona'], '保持性格')
                self.assertEqual(data['rareIdle'], {'image':'idle.webp', 'line':'你好'})
                self.assertEqual(data['images']['idle.webp']['contentTop'], 0.1)
                with Image.open(folder/'idle.webp') as encoded:
                    self.assertEqual(encoded.info['loop'], 0 if loop == 0 else loop + 1)
                    actual_durations = []
                    for frame in ImageSequence.Iterator(encoded):
                        frame.load()
                        actual_durations.append(frame.info['duration'])
                    self.assertEqual(actual_durations, expected_durations)
                self.assertEqual(data['images']['idle.webp']['width'], 128)
                self.assertEqual(data['images']['idle.webp']['height'], 128)
                self.assertFalse(source.exists())

    def test_scaled_art_is_bounded_and_receipt_prevents_recompression(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root/'app/icons/characters/fixture'
            folder.mkdir(parents=True)
            image = Image.new('RGBA', (1024, 768), (60, 120, 200, 192))
            image.save(folder/'welcome.png', compress_level=0)
            (folder/'manifest.json').write_text(json.dumps({'assets':{'welcome':'welcome.png','background':'welcome.png'}}))
            payload.optimize_payload(root)
            encoded = folder/'welcome.webp'
            with Image.open(encoded) as image:
                self.assertEqual(image.size, (768,576))
            before = encoded.read_bytes()
            self.assertTrue(payload.optimize_payload(root)['alreadyOptimized'])
            self.assertEqual(encoded.read_bytes(), before)
            encoded.write_bytes(before + b'changed')
            with self.assertRaisesRegex(ValueError, 'fresh staging'):
                payload.optimize_payload(root)

    def test_existing_webp_animation_is_resized_without_losing_alpha(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            frames = []
            for alpha in (128,192):
                frame = Image.frombytes('RGB',(512,256),random.Random(alpha).randbytes(512*256*3)).convert('RGBA')
                frame.putalpha(alpha)
                frames.append(frame)
            source = folder/'idle.webp'
            frames[0].save(source,'WEBP',save_all=True,append_images=frames[1:],lossless=True,duration=[70,130],loop=2)
            (folder/'pet.json').write_text(json.dumps({'states':{'idle':'idle.webp'},'images':{'idle.webp':{'contentTop':0.1}}}))
            payload.optimize_pet(folder)
            data = json.loads((folder/'pet.json').read_text())
            self.assertEqual(data['images']['idle.webp']['width'],320)
            self.assertEqual(data['images']['idle.webp']['height'],160)
            with Image.open(source) as encoded:
                self.assertEqual(encoded.info['loop'],2)
                for index, frame in enumerate(ImageSequence.Iterator(encoded)):
                    self.assertEqual(frame.convert('RGBA').getchannel('A').getextrema(),(128,128) if index==0 else (192,192))

    def test_saturated_fine_lines_fall_back_to_lossless_after_scaling(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)/'lines.png'
            image = Image.new('RGBA',(512,512))
            image.putdata([(255,0,0,255) if (x+y)%2 else (0,0,255,255) for y in range(512) for x in range(512)])
            image.save(source)
            row = payload.encode_static(source,512,webp=True)
            self.assertEqual(row['quality'],'lossless')
            self.assertEqual(row['colorRms'],0)
            with Image.open(Path(temporary)/'lines.webp') as encoded:
                self.assertEqual(encoded.convert('RGBA').tobytes(),image.tobytes())

    def test_only_standard_source_maps_are_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root/'runtime/releases/coding-test/node_modules/sdk'
            folder.mkdir(parents=True)
            for name, raw in {'code.js.map':'{"version":3,"mappings":"","sources":[]}', 'data.map':'{"user":"keep"}', 'types.d.ts':'export const x: number;', 'LICENSE':'retain', 'code.js':'export const x=1;'}.items():
                (folder/name).write_text(raw)
            rows = payload.prune_source_maps(root)
            self.assertEqual(len(rows), 1)
            self.assertEqual({p.name for p in folder.iterdir()}, {'data.map','types.d.ts','LICENSE','code.js'})

    def test_macos_framework_data_links_are_pruned_inside_the_bundle(self):
        with tempfile.TemporaryDirectory() as temporary:
            contents = Path(temporary)/'Umeko.app/Contents'
            frameworks = contents/'Frameworks'
            runtime = contents/'Resources/runtime'
            frameworks.mkdir(parents=True)
            runtime.mkdir(parents=True)
            try:
                (frameworks/'runtime').symlink_to(Path('../Resources/runtime'),target_is_directory=True)
            except OSError:
                self.skipTest('Creating a directory link is unavailable on this host')
            (runtime/'code.js.map').write_text('{"version":3,"mappings":""}')
            (runtime/'LICENSE').write_text('retain')
            self.assertEqual(len(payload.prune_source_maps(frameworks)),1)
            self.assertTrue((runtime/'LICENSE').is_file())

    def test_source_checkout_is_never_optimized(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'.git').write_text('gitdir: shared')
            with self.assertRaises(ValueError):
                payload.optimize_payload(root)

    def test_qt_reads_projected_animation(self):
        try:
            from PySide6.QtGui import QImageReader
        except ImportError:
            self.skipTest('Qt validation runs in the native application/package checks')
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            frames = [Image.new('RGBA',(128,128),color) for color in ('red','blue','green')]
            source = folder/'idle.gif'
            frames[0].save(source,save_all=True,append_images=frames[1:],duration=[70,130,240],loop=0)
            (folder/'pet.json').write_text(json.dumps({'states':{'idle':'idle.gif'}}))
            payload.optimize_pet(folder)
            reader = QImageReader(str(folder/'idle.webp'))
            self.assertTrue(reader.supportsAnimation())
            self.assertEqual(reader.imageCount(), 3)
            self.assertEqual(reader.loopCount(), -1)
            for duration in (70,130,240):
                self.assertFalse(reader.read().isNull())
                self.assertEqual(reader.nextImageDelay(), duration)
            del reader  # Release the WebP file before Windows removes the temporary directory.


if __name__ == '__main__':
    unittest.main()
