import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'scripts' / 'umeko-windows.manifest'
ASM_V1 = '{urn:schemas-microsoft-com:asm.v1}'
ASM_V3 = '{urn:schemas-microsoft-com:asm.v3}'
COMPATIBILITY = '{urn:schemas-microsoft-com:compatibility.v1}'
SETTINGS_2016 = '{http://schemas.microsoft.com/SMI/2016/WindowsSettings}'
SETTINGS_2020 = '{http://schemas.microsoft.com/SMI/2020/WindowsSettings}'
# The five operating system identifiers in PyInstaller 6.19.0's default manifest (Vista to Windows 10/11).
SUPPORTED_OS = {
    '{e2011457-1546-43c5-a5fe-008deee3d3f0}', '{35138b9a-5d96-4fbd-8e2d-a2440225f93a}',
    '{4a2f28e3-53b9-4441-ba9c-d69d4a4a6e38}', '{1f676c76-80e1-4239-95bb-83d0f6d0da78}',
    '{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}',
}


class WindowsManifestTests(unittest.TestCase):
    """A custom EXE manifest replaces PyInstaller's default one, so every default setting is kept here."""

    def setUp(self):
        self.root = ET.parse(MANIFEST).getroot()

    def test_keeps_the_default_pyinstaller_settings(self):
        level = self.root.find(f'{ASM_V3}trustInfo/{ASM_V3}security/{ASM_V3}requestedPrivileges/'
                               f'{ASM_V3}requestedExecutionLevel')
        self.assertEqual(('asInvoker', 'false'), (level.get('level'), level.get('uiAccess')))
        systems = {node.get('Id') for node in self.root.iter(f'{COMPATIBILITY}supportedOS')}
        self.assertEqual(SUPPORTED_OS, systems)
        settings = self.root.find(f'{ASM_V3}application/{ASM_V3}windowsSettings')
        self.assertEqual('true', settings.find(f'{SETTINGS_2016}longPathAware').text)
        controls = self.root.find(f'{ASM_V1}dependency/{ASM_V1}dependentAssembly/{ASM_V1}assemblyIdentity')
        self.assertEqual(('Microsoft.Windows.Common-Controls', '6.0.0.0'),
                         (controls.get('name'), controls.get('version')))

    def test_selects_the_segment_heap_without_other_window_settings(self):
        settings = self.root.find(f'{ASM_V3}application/{ASM_V3}windowsSettings')
        self.assertEqual('SegmentHeap', settings.find(f'{SETTINGS_2020}heapType').text)
        self.assertEqual([f'{SETTINGS_2016}longPathAware', f'{SETTINGS_2020}heapType'],
                         [child.tag for child in settings])

    def test_only_the_desktop_executable_uses_the_manifest(self):
        spec = (ROOT / 'scripts' / 'umeko-windows.spec').read_text(encoding='utf-8')
        desktop = spec[spec.index('desktop = EXE('):spec.index('cli = EXE(')]
        cli = spec[spec.index('cli = EXE('):spec.index('bundle = COLLECT(')]
        self.assertIn('scripts/umeko-windows.manifest', desktop)
        self.assertNotIn('manifest', cli)


if __name__ == '__main__':
    unittest.main()
