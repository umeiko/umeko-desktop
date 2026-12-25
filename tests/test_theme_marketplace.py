"""Comprehensive tests for Issue #536: Frontend Interface Skin Marketplace,
multi-repo Git sources, export/import round-trip, extended pure-data tokens,
and strict pure-data security boundaries.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from PySide6.QtCore import QUrl
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import git_install
from app.storage import Store
from app.theme_catalog import (
    BUILTIN_STORE_THEMES,
    OFFICIAL_THEME_REPO_ID,
    ThemeCatalogStore,
    normalize_theme_repository_spec,
    validate_theme_catalog,
)
from app.theme_packages import (
    MAX_ZIP_BYTES,
    export_theme_package,
    unpack_theme_package,
)
from app.themes import (
    contrast_ratio,
    normalize_theme,
    read_theme,
    resolve_theme_palette,
)


def _git(*args):
    return subprocess.run(
        ['git', *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    ).stdout.decode('utf-8', 'replace')


def _make_png(path: Path, width: int = 80, height: int = 60, color: int = 0xFF336699) -> Path:
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(color)
    assert image.save(str(path), 'PNG')
    return path


def _zip_bytes(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with ZipFile(buf, 'w') as archive:
        for name, payload in entries.items():
            archive.writestr(name, payload.encode('utf-8') if isinstance(payload, str) else payload)
    return buf.getvalue()


class PureDataThemeSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='umeko-theme-sec-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.base_theme = {
            'format': 'umeko-theme',
            'version': 1,
            'id': 'safe-skin',
            'name': 'Safe Skin',
            'base': 'dark',
            'colors': {'bg': '#151922', 'ink': '#EEF2F8'},
        }
        self.png_path = _make_png(self.root / 'sample.png')
        self.png_bytes = self.png_path.read_bytes()

    def test_builtin_curated_skins_pass_schema_and_wcag_contrast(self):
        self.assertGreaterEqual(len(BUILTIN_STORE_THEMES), 6)
        seen_ids = set()
        for raw in BUILTIN_STORE_THEMES:
            item = normalize_theme(raw)
            self.assertNotIn(item['id'], seen_ids)
            seen_ids.add(item['id'])
            for variant in [None, *list(item.get('variants', {}).keys())]:
                pal = resolve_theme_palette(item['base'], item['colors'], item.get('variants'), variant or '')
                for fg, bg in (
                    ('ink', 'bg'), ('ink', 'surface'), ('ink', 'userBubble'),
                    ('muted', 'bg'), ('buttonText', 'button'),
                    ('selectionText', 'selectionBg'), ('accent', 'surface'),
                ):
                    ratio = contrast_ratio(pal[fg], pal[bg])
                    self.assertGreaterEqual(ratio, 4.5, f"{item['id']} ({variant}): {fg}/{bg} = {ratio:.2f}")

    def test_legacy_flat_theme_roundtrips_without_extra_fields(self):
        legacy = {
            'format': 'umeko-theme',
            'version': 1,
            'id': 'legacy-15',
            'name': 'Legacy Flat',
            'base': 'white',
            'colors': {
                'bg': '#FFFFFF', 'sidebar': '#F5F7FA', 'surface': '#FFFFFF',
                'userBubble': '#EEF3FF', 'hover': '#E7EEFF', 'line': '#DCE4F0',
                'ink': '#162033', 'muted': '#5E6B80', 'accent': '#2458D6',
                'accentBg': '#EAF0FF', 'selectionBg': '#2458D6',
                'selectionText': '#FFFFFF', 'button': '#2458D6',
                'buttonText': '#FFFFFF', 'danger': '#C62828',
            },
        }
        normalized = normalize_theme(legacy)
        self.assertEqual(normalized, legacy)
        self.assertNotIn('tokens', normalized)
        self.assertNotIn('variants', normalized)

    def test_extended_tokens_and_metadata_validation_and_bounds(self):
        extended = {
            **self.base_theme,
            'version': 2,
            'englishName': 'Safe Skin',
            'author': 'Design Team',
            'meta': {'version': '1.2.3', 'description': 'Pure data skin', 'tags': ['dark', 'compact']},
            'preview': 'preview.png',
            'tokens': {
                'radiusScale': 1.25,
                'cardRadius': 16,
                'controlRadius': 10,
                'sidebarOpacity': 0.92,
                'surfaceStyle': 'tinted',
                'density': 'compact',
                'fontFamily': 'Segoe UI',
            },
            'variants': {
                'light': {'bg': '#F8FAFC', 'ink': '#0F172A'},
                'dark': {'bg': '#0F172A', 'ink': '#F8FAFC'},
            },
        }
        norm = normalize_theme(extended)
        self.assertEqual(norm['skinVersion'], '1.2.3')
        self.assertEqual(norm['author'], 'Design Team')
        self.assertEqual(norm['preview'], 'preview.png')
        self.assertEqual(norm['tokens']['radiusScale'], 1.25)
        self.assertEqual(norm['tokens']['surfaceStyle'], 'tinted')
        self.assertEqual(norm['tokens']['density'], 'compact')
        self.assertEqual(norm['tokens']['fontFamily'], 'Segoe UI')
        self.assertEqual(set(norm['variants'].keys()), {'light', 'dark'})
        # Idempotent
        self.assertEqual(normalize_theme(norm), norm)

        # Out-of-range / invalid tokens & dangerous fields must be rejected
        bad_cases = [
            {'tokens': {'radiusScale': 0.49}},
            {'tokens': {'radiusScale': 1.61}},
            {'tokens': {'radiusScale': float('nan')}},
            {'tokens': {'radiusScale': float('inf')}},
            {'tokens': {'radiusScale': True}},
            {'tokens': {'cardRadius': 3}},
            {'tokens': {'cardRadius': 25}},
            {'tokens': {'controlRadius': 2}},
            {'tokens': {'controlRadius': 21}},
            {'tokens': {'sidebarOpacity': 0.5}},
            {'tokens': {'sidebarOpacity': 1.05}},
            {'tokens': {'surfaceStyle': 'glass-shader'}},
            {'tokens': {'density': 'ultra-tiny'}},
            {'tokens': {'fontFamily': 'http://evil.invalid/font.ttf'}},
            {'tokens': {'fontFamily': 'Arial; import QtQuick'}},
            {'tokens': {'unknownToken': 1}},
            {'preview': '../escape.png'},
            {'preview': 'https://evil.invalid/p.png'},
            {'preview': 'evil.qml'},
            {'variants': {'neon': {'bg': '#000000'}}},
            {'variants': {'dark': {'bg': 'red'}}},
            {'qml': 'Item {}'},
            {'script': 'alert(1)'},
            {'author': '<script>x</script>'},
        ]
        for patch_data in bad_cases:
            with self.subTest(patch=patch_data), self.assertRaises(ValueError):
                normalize_theme({**self.base_theme, **patch_data})

    def test_zip_rejects_scripts_executables_symlinks_traversal_and_zip_bombs(self):
        # 1. Forbidden script/executable file extensions
        for bad_name in ('inject.qml', 'hook.js', 'evil.py', 'run.sh', 'payload.exe', 'index.html', 'vec.svg'):
            bundle = self.root / f'bad-{bad_name}.zip'
            bundle.write_bytes(_zip_bytes({
                'skin.umeko-theme.json': json.dumps(self.base_theme),
                bad_name: 'console.log("nope")',
            }))
            with self.subTest(bad_name=bad_name), self.assertRaises(ValueError):
                unpack_theme_package(bundle, self.root / 'stage')

        # 2. Path traversal and nested folders
        for bad_path in ('../evil.png', 'sub/preview.png', 'a\\b.png', 'C:evil.png'):
            bundle = self.root / 'traversal.zip'
            bundle.write_bytes(_zip_bytes({
                'skin.umeko-theme.json': json.dumps(self.base_theme),
                bad_path: self.png_bytes,
            }))
            with self.subTest(bad_path=bad_path), self.assertRaises(ValueError):
                unpack_theme_package(bundle, self.root / 'stage')

        # 3. Symlink entry inside ZIP
        sym_bundle = self.root / 'symlink.zip'
        with ZipFile(sym_bundle, 'w') as archive:
            archive.writestr('skin.umeko-theme.json', json.dumps(self.base_theme))
            info = ZipInfo('preview.png')
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, '/etc/passwd')
        with self.assertRaises(ValueError):
            unpack_theme_package(sym_bundle, self.root / 'stage')

        # 4. Member count > 6
        many_bundle = self.root / 'many.zip'
        with ZipFile(many_bundle, 'w') as archive:
            archive.writestr('skin.umeko-theme.json', json.dumps(self.base_theme))
            for idx in range(6):
                archive.writestr(f'img{idx}.png', self.png_bytes)
        with self.assertRaises(ValueError):
            unpack_theme_package(many_bundle, self.root / 'stage')

        # 5. Oversized declared uncompressed archive (zip bomb protection)
        bomb_bundle = self.root / 'bomb.zip'
        with ZipFile(bomb_bundle, 'w') as archive:
            archive.writestr('skin.umeko-theme.json', json.dumps(self.base_theme))
            archive.writestr('preview.png', self.png_bytes)
        with patch('app.theme_packages.MAX_ZIP_BYTES', 50):
            with self.assertRaises(ValueError):
                unpack_theme_package(bomb_bundle, self.root / 'stage')

        # 6. Oversized preview dimensions (> 2048px)
        big_png = _make_png(self.root / 'big.png', 2049, 10)
        big_bundle = self.root / 'big-preview.zip'
        big_bundle.write_bytes(_zip_bytes({
            'skin.umeko-theme.json': json.dumps({**self.base_theme, 'preview': 'preview.png'}),
            'preview.png': big_png.read_bytes(),
        }))
        with self.assertRaises(ValueError):
            unpack_theme_package(big_bundle, self.root / 'stage')

        # 7. Theme JSON > 64 KiB rejected
        huge_json = self.root / 'huge.umeko-theme.json'
        huge_json.write_bytes(b' ' * 65537)
        with self.assertRaises(ValueError):
            read_theme(huge_json)

    def test_unsafe_git_and_ssrf_repository_urls_rejected(self):
        bad_urls = (
            '',
            'http://example.com/themes.git',
            'http://example.com/themes/',
            'file:///etc/passwd',
            'file:///C:/repo',
            'C:\\local\\repo',
            'ext::sh -c evil',
            'javascript:alert(1)',
            'git@-oProxyCommand=calc:org/repo.git',
            'ssh://-oProxyCommand=calc@host/org/repo.git',
            'https://example.com/org/repo.git#main:../escape',
            'https://example.com/org/repo.git#main:.git',
            'https://localhost/themes/',
            'https://127.0.0.1/themes/',
            'https://169.254.169.254/latest/meta-data/',
            'https://[::1]/themes/',
            'https://0.0.0.0/themes/',
            'https://user:pass@example.com/themes/',
            'https://example.com/themes/?token=1',
        )
        for bad in bad_urls:
            with self.subTest(url=bad), self.assertRaises(ValueError):
                normalize_theme_repository_spec(bad)

        # Valid Git & HTTPS URLs accepted & redacted cleanly
        git_spec = normalize_theme_repository_spec('https://user:secret@git.example.com/team/themes.git#main:skins')
        self.assertEqual(git_spec['transport'], 'git')
        self.assertNotIn('secret', git_spec['displayUrl'])
        https_spec = normalize_theme_repository_spec('https://themes.example.com/catalog/')
        self.assertEqual(https_spec['transport'], 'https-raw')

    def test_catalog_rejects_script_packages_and_builtin_collisions(self):
        for bad_pkg in ('themes/evil.qml', 'dist/run.js', 'themes/x.py', '../themes/a.json', 'other/a.json'):
            bad_cat = {
                'format': 'umeko-theme-catalog',
                'version': 1,
                'themes': [{
                    'id': 'custom-one', 'name': 'One', 'base': 'dark', 'version': '1.0.0',
                    'colors': {'bg': '#111111'}, 'package': bad_pkg,
                }],
            }
            with self.subTest(bad_pkg=bad_pkg), self.assertRaises(ValueError):
                validate_theme_catalog(bad_cat)

        # Built-in base ID collision rejected
        with self.assertRaises(ValueError):
            validate_theme_catalog({
                'format': 'umeko-theme-catalog', 'version': 1,
                'themes': [{'id': 'white', 'name': 'Override', 'base': 'white', 'version': '1.0.0', 'colors': {'bg': '#FFFFFF'}}],
            })


class RealBareGitThemeRepoTests(unittest.TestCase):
    """End-to-end multi-repo Git theme catalog tests using a real local bare Git repository."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='umeko-theme-git-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.profile_dir = self.base / 'profile'
        self.store = Store(self.profile_dir)
        self.catalog = ThemeCatalogStore(self.store)

        self.bare = self.base / 'theme-repo.git'
        self.work = self.base / 'work'
        _git('init', '--bare', str(self.bare))
        _git('-C', str(self.bare), 'config', 'uploadpack.allowFilter', 'true')
        _git('init', str(self.work))
        for k, v in (('user.email', 'tests@example.invalid'), ('user.name', 'Theme Tests')):
            _git('-C', str(self.work), 'config', k, v)

        self.preview_src = _make_png(self.base / 'preview.png', 160, 100, 0xFF1E3A5F)
        self.wallpaper_src = _make_png(self.base / 'wallpaper.png', 200, 120, 0xFF0E2238)

        self._commit_repo_version('1.0.0', bg='#102030', accent='#38BDF8', radius=1.2)
        _git('-C', str(self.work), 'branch', '-M', 'main')
        _git('-C', str(self.work), 'remote', 'add', 'origin', str(self.bare))
        _git('-C', str(self.work), 'push', '-q', 'origin', 'main')

        self.ssh_shim = self.base / 'git-ssh-shim.py'
        self.ssh_shim.write_text(
            'import os, subprocess, sys\n'
            'path = os.environ["UMEKO_TEST_GIT_SOURCE"]\n'
            'sys.exit(subprocess.call(["git", "upload-pack", path]))\n',
            encoding='utf-8',
        )

    def _commit_repo_version(self, version: str, *, bg: str, accent: str, radius: float):
        (self.work / 'preview').mkdir(exist_ok=True)
        (self.work / 'themes').mkdir(exist_ok=True)
        (self.work / 'preview' / 'ocean-glass.png').write_bytes(self.preview_src.read_bytes())

        ocean_theme = {
            'format': 'umeko-theme',
            'version': 2,
            'id': 'ocean-glass',
            'name': '深海晴蓝',
            'englishName': 'Ocean Glass',
            'author': 'Community Designer',
            'skinVersion': version,
            'description': 'Real Git bare repo skin package',
            'tags': ['dark', 'ocean'],
            'base': 'dark',
            'preview': 'preview.png',
            'colors': {
                'bg': bg, 'sidebar': '#0B1622', 'surface': '#16283B',
                'ink': '#EEF6FF', 'muted': '#9BB5CE', 'accent': accent,
                'button': accent, 'buttonText': '#061522',
            },
            'tokens': {
                'radiusScale': radius, 'surfaceStyle': 'soft', 'density': 'compact', 'sidebarOpacity': 0.95,
            },
            'variants': {
                'dark': {'bg': bg, 'ink': '#EEF6FF'},
                'light': {'bg': '#F1F7FC', 'ink': '#0F2238'},
            },
        }
        ocean_zip = _zip_bytes({
            'ocean-glass.umeko-theme.json': json.dumps(ocean_theme, ensure_ascii=False),
            'preview.png': self.preview_src.read_bytes(),
            'wallpaper.png': self.wallpaper_src.read_bytes(),
            'wallpaper.json': json.dumps({'mode': 'fit', 'opacity': 22}),
        })
        (self.work / 'themes' / 'ocean-glass.zip').write_bytes(ocean_zip)

        solar_theme = {
            'format': 'umeko-theme',
            'version': 1,
            'id': 'solar-paper',
            'name': '日光暖纸',
            'englishName': 'Solar Paper',
            'author': 'Community Designer',
            'skinVersion': version,
            'base': 'light',
            'colors': {'bg': '#FDF6E3', 'ink': '#2B2B2B', 'accent': '#B58900'},
        }
        solar_bytes = json.dumps(solar_theme, ensure_ascii=False).encode('utf-8')
        (self.work / 'themes' / 'solar-paper.umeko-theme.json').write_bytes(solar_bytes)

        # Also plant an ignored script in the repo to verify sparse checkout NEVER touches it!
        (self.work / 'evil.qml').write_text('import QtQuick; Item {}', encoding='utf-8')

        catalog_data = {
            'format': 'umeko-theme-catalog',
            'version': 1,
            'repository': {'name': 'Community Skin Lab', 'description': 'Pure-data UI themes'},
            'themes': [
                {
                    'id': 'ocean-glass',
                    'name': '深海晴蓝',
                    'englishName': 'Ocean Glass',
                    'author': 'Community Designer',
                    'version': version,
                    'description': 'Real Git bare repo skin package',
                    'base': 'dark',
                    'tags': ['dark', 'ocean'],
                    'colors': ocean_theme['colors'],
                    'tokens': ocean_theme['tokens'],
                    'variants': ocean_theme['variants'],
                    'preview': 'preview/ocean-glass.png',
                    'package': 'themes/ocean-glass.zip',
                    'bytes': len(ocean_zip),
                    'sha256': hashlib.sha256(ocean_zip).hexdigest(),
                },
                {
                    'id': 'solar-paper',
                    'name': '日光暖纸',
                    'englishName': 'Solar Paper',
                    'author': 'Community Designer',
                    'version': version,
                    'description': 'Standalone JSON skin in Git repo',
                    'base': 'light',
                    'tags': ['light', 'warm'],
                    'colors': solar_theme['colors'],
                    'package': 'themes/solar-paper.umeko-theme.json',
                    'bytes': len(solar_bytes),
                    'sha256': hashlib.sha256(solar_bytes).hexdigest(),
                },
            ],
        }
        (self.work / 'catalog.json').write_text(json.dumps(catalog_data, ensure_ascii=False, indent=2), encoding='utf-8')
        _git('-C', str(self.work), 'add', '.')
        _git('-C', str(self.work), 'commit', '-qm', f'release {version}')

    def _local_git_transport(self):
        real_env = git_install._environment

        def test_env(url, global_config, template_dir):
            env = real_env(url, global_config, template_dir)
            env['GIT_SSH_COMMAND'] = f'"{Path(sys.executable).as_posix()}" "{self.ssh_shim.as_posix()}"'
            env['GIT_SSH_VARIANT'] = 'ssh'
            env['UMEKO_TEST_GIT_SOURCE'] = str(self.bare)
            return env

        return patch.object(git_install, '_environment', side_effect=test_env)

    def test_add_toggle_browse_install_update_and_remove_real_git_repo(self):
        cancel = Event()
        repo_url = 'ssh://git@themes.example.invalid/team/umeko-themes.git#main'
        with self._local_git_transport():
            spec, parsed = self.catalog.add_repository(repo_url, '', cancel=cancel)
            self.assertEqual(spec['transport'], 'git')
            self.assertEqual(spec['name'], 'Community Skin Lab')
            self.assertEqual(len(parsed['themes']), 2)

            # Persisted in settings.json and survives fresh reload
            reloaded_store = Store(self.profile_dir)
            reloaded = ThemeCatalogStore(reloaded_store)
            repos = reloaded.repositories()
            self.assertEqual(len(repos), 2)
            self.assertTrue(any(r['id'] == spec['id'] and r['enabled'] for r in repos))

            # Merged items include official + custom repo, with cached local preview
            items = reloaded.list_catalog_items([], 'white')
            ocean = next(item for item in items if item['id'] == 'ocean-glass')
            self.assertEqual(ocean['repoId'], spec['id'])
            self.assertTrue(ocean['previewUrl'].startswith('file:///'))
            self.assertTrue(ocean['hasVariants'])

            # Toggle custom repo off -> hidden from merged list; toggle back on -> visible
            reloaded.toggle_repository(spec['id'], False)
            self.assertFalse(any(i['id'] == 'ocean-glass' for i in reloaded.list_catalog_items([], 'white')))
            reloaded.toggle_repository(spec['id'], True)
            self.assertTrue(any(i['id'] == 'ocean-glass' for i in reloaded.list_catalog_items([], 'white')))

            # Prepare install v1.0.0 ZIP from real bare Git repo
            staged = reloaded.prepare_install(spec['id'], 'ocean-glass', cancel=cancel)
            try:
                self.assertEqual(staged['theme']['id'], 'ocean-glass')
                self.assertEqual(staged['theme']['colors']['bg'], '#102030')
                self.assertEqual(staged['theme']['tokens']['radiusScale'], 1.2)
                self.assertIsNotNone(staged['preview'])
                self.assertIsNotNone(staged['wallpaper'])
                self.assertEqual(staged['wallpaper_config']['opacity'], 22)
                reloaded.save_theme_assets(
                    'ocean-glass',
                    preview_source=staged['preview'][1],
                    wallpaper_source=staged['wallpaper'][1],
                    wallpaper_config=staged['wallpaper_config'],
                )
                reloaded.record_installed('ocean-glass', repo_id=spec['id'], version='1.0.0', sha256=staged['sha256'])
                installed_list = [dict(staged['theme'], id='custom:ocean-glass')]
            finally:
                if staged['preview']:
                    staged['preview'][0].cleanup()
                if staged['wallpaper']:
                    staged['wallpaper'][0].cleanup()

            # Also verify standalone JSON package install from the same Git repo
            staged_json = reloaded.prepare_install(spec['id'], 'solar-paper', cancel=cancel)
            self.assertEqual(staged_json['theme']['id'], 'solar-paper')
            self.assertIsNone(staged_json['wallpaper'])

            # Push v1.1.0 to the bare Git repo -> refresh -> updateAvailable becomes True!
            self._commit_repo_version('1.1.0', bg='#0D2B3E', accent='#67E8F9', radius=1.35)
            _git('-C', str(self.work), 'push', '-q', 'origin', 'main')
            reloaded.refresh_repository(spec['id'], cancel=cancel)
            updated_items = reloaded.list_catalog_items(installed_list, 'custom:ocean-glass')
            ocean_after = next(i for i in updated_items if i['id'] == 'ocean-glass')
            self.assertTrue(ocean_after['installed'])
            self.assertTrue(ocean_after['active'])
            self.assertTrue(ocean_after['updateAvailable'])
            self.assertEqual(ocean_after['version'], '1.1.0')

            staged_v2 = reloaded.prepare_install(spec['id'], 'ocean-glass', cancel=cancel)
            try:
                self.assertEqual(staged_v2['theme']['colors']['bg'], '#0D2B3E')
                self.assertEqual(staged_v2['theme']['tokens']['radiusScale'], 1.35)
                reloaded.record_installed('ocean-glass', repo_id=spec['id'], version='1.1.0', sha256=staged_v2['sha256'])
            finally:
                if staged_v2['preview']:
                    staged_v2['preview'][0].cleanup()
                if staged_v2['wallpaper']:
                    staged_v2['wallpaper'][0].cleanup()

            ocean_synced = next(i for i in reloaded.list_catalog_items(installed_list, 'custom:ocean-glass') if i['id'] == 'ocean-glass')
            self.assertFalse(ocean_synced['updateAvailable'])

            # Remove custom repo cleanly (cannot remove official)
            with self.assertRaises(ValueError):
                reloaded.remove_repository(OFFICIAL_THEME_REPO_ID)
            reloaded.remove_repository(spec['id'])
            self.assertEqual(len(reloaded.repositories()), 1)

    def test_fetch_theme_repo_files_blocks_script_paths_on_real_repo(self):
        with self._local_git_transport():
            with self.assertRaises(ValueError):
                git_install.fetch_theme_repo_files(
                    'ssh://git@themes.example.invalid/team/umeko-themes.git#main',
                    {'evil.qml': (self.base / 'out.qml', 1024)},
                    parent=self.base,
                )


class ExportImportRoundTripAndControlTests(unittest.TestCase):
    """Export/re-import round-trip into fresh profile + umeko_desktop operations."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='umeko-theme-rt-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()

    def test_export_zip_and_json_roundtrip_into_fresh_profile(self):
        preview_src = _make_png(self.base / 'pv.png', 120, 80, 0xFF335577)
        wallpaper_src = _make_png(self.base / 'wp.png', 160, 100, 0xFF223344)

        theme = normalize_theme({
            'format': 'umeko-theme',
            'version': 2,
            'id': 'atelier-rose',
            'name': '玫瑰画室',
            'englishName': 'Atelier Rose',
            'author': 'Theme Author',
            'skinVersion': '2.1.0',
            'description': 'Exportable pure-data skin with wallpaper and preview',
            'tags': ['light', 'soft'],
            'base': 'light',
            'colors': {
                'bg': '#FFF9FA', 'sidebar': '#F8ECF0', 'surface': '#FFFFFF',
                'ink': '#261820', 'accent': '#A62B5C', 'button': '#A62B5C', 'buttonText': '#FFFFFF',
            },
            'tokens': {
                'radiusScale': 1.3, 'surfaceStyle': 'tinted', 'density': 'comfortable',
                'sidebarOpacity': 0.94, 'fontFamily': 'Segoe UI',
            },
            'variants': {
                'light': {'bg': '#FFF9FA', 'ink': '#261820'},
                'dark': {'bg': '#1E151B', 'ink': '#F9EDF2'},
            },
        })

        # Export as .zip with preview + wallpaper + wallpaper.json
        zip_out = self.base / 'atelier-rose.zip'
        export_theme_package(
            theme, zip_out,
            preview_path=preview_src,
            wallpaper_path=wallpaper_src,
            wallpaper_config={'mode': 'fit', 'opacity': 26},
        )
        self.assertTrue(zip_out.is_file())
        with ZipFile(zip_out) as zf:
            names = sorted(zf.namelist())
            self.assertEqual(names, ['atelier-rose.umeko-theme.json', 'preview.png', 'wallpaper.json', 'wallpaper.png'])
            self.assertTrue(all('/' not in n and '\\' not in n for n in names))

        # Re-import into a brand-new fresh profile via unpack_theme_package
        fresh_stage = self.base / 'fresh-profile' / 'staging'
        unpacked = unpack_theme_package(zip_out, fresh_stage)
        try:
            self.assertEqual(unpacked['theme']['id'], 'atelier-rose')
            self.assertEqual(unpacked['theme']['tokens'], theme['tokens'])
            self.assertEqual(unpacked['theme']['colors'], theme['colors'])
            self.assertEqual(unpacked['theme']['variants'], theme['variants'])
            self.assertEqual(unpacked['theme']['author'], 'Theme Author')
            self.assertEqual(unpacked['theme']['skinVersion'], '2.1.0')
            self.assertIsNotNone(unpacked['preview'])
            self.assertIsNotNone(unpacked['wallpaper'])
            self.assertEqual(unpacked['wallpaper_config']['mode'], 'fit')
            self.assertEqual(unpacked['wallpaper_config']['opacity'], 26)
        finally:
            if unpacked['preview']:
                unpacked['preview'][0].cleanup()
            if unpacked['wallpaper']:
                unpacked['wallpaper'][0].cleanup()

        # Also export as standalone .umeko-theme.json and re-import cleanly
        json_out = self.base / 'atelier-rose.umeko-theme.json'
        export_theme_package(theme, json_out)
        reimported_json = read_theme(json_out)
        self.assertEqual(reimported_json['tokens'], theme['tokens'])
        self.assertEqual(reimported_json['colors'], theme['colors'])
        self.assertEqual(reimported_json['variants'], theme['variants'])
        self.assertNotIn('preview', reimported_json)

    def test_controller_and_umeko_control_live_operations_and_persistence(self):
        from main import create_application
        import shiboken6

        profile = self.base / 'ctrl-profile'
        env_backup = {k: os.environ.get(k) for k in ('UMEKO_DATA_DIR', 'PI_CODING_AGENT_DIR', 'UMEKO_LANGUAGE')}
        os.environ.update(
            UMEKO_DATA_DIR=str(profile),
            PI_CODING_AGENT_DIR=str(profile / 'agent'),
            UMEKO_LANGUAGE='zh',
            QT_QPA_PLATFORM='offscreen',
            QT_QUICK_BACKEND='software',
            UMEKO_PET_TEST_MUTE='1',
        )
        try:
            app, engine, backend = create_application()
            try:
                ctrl = backend._umeko_control
                repos_res = ctrl.execute({'operation': 'themes.repos'})
                self.assertTrue(repos_res['ok'])
                self.assertEqual(repos_res['repositories'][0]['id'], OFFICIAL_THEME_REPO_ID)

                cat_res = ctrl.execute({'operation': 'themes.catalog'})
                self.assertTrue(cat_res['ok'])
                self.assertGreaterEqual(len(cat_res['items']), 8)

                # Install official curated skin via umeko_control
                inst = ctrl.execute({'operation': 'themes.installFromCatalog', 'arguments': {'id': 'midnight-slate', 'repoId': 'official'}})
                self.assertTrue(inst['ok'] and inst['status'] == 'accepted')
                for _ in range(150):
                    QTest.qWait(20)
                    job = ctrl.execute({'operation': 'jobs.get', 'arguments': {'id': inst['jobId']}})['jobs'][0]
                    if job['status'] in ('done', 'failed'):
                        self.assertEqual(job['status'], 'done', job)
                        break
                else:
                    self.fail('themes.installFromCatalog timed out')

                self.assertEqual(backend.config['theme'], 'custom:midnight-slate')
                self.assertTrue(backend.config['dark'])
                # Switch paired light/dark variant and verify persistence
                backend.setThemeVariant('light')
                self.assertFalse(backend.config['dark'])
                self.assertEqual(backend.themeStyle['activeVariant'], 'light')
                self.assertEqual(Store(profile).data['themeVariant'], 'light')

                # Export via umeko_control
                exported_zip = self.base / 'exported-slate.zip'
                exp_res = ctrl.execute({'operation': 'themes.export', 'arguments': {'id': 'custom:midnight-slate', 'path': str(exported_zip)}})
                self.assertTrue(exp_res['ok'], exp_res)
                self.assertTrue(exported_zip.is_file())

                # Uninstall reverts cleanly to base ('dark')
                rm_res = ctrl.execute({'operation': 'themes.remove', 'arguments': {'id': 'custom:midnight-slate'}})
                self.assertTrue(rm_res['ok'])
                self.assertEqual(backend.config['theme'], 'dark')
                self.assertEqual(Store(profile).data['themes'], [])
            finally:
                backend.close()
                shiboken6.delete(engine)
                app.processEvents()
        finally:
            for k, v in env_backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == '__main__':
    unittest.main()
