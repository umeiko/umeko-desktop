"""Exercise direct-distribution signing without a real private key or Apple uploads."""
import os
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import macos_signing as signing


AUTHORITY = 'Developer ID Application: Example (ABCDE12345)'
IDENTITY = 'A' * 40
IDENTITIES = f'  1) {IDENTITY} "{AUTHORITY}"\n  2) {"B" * 40} "Apple Development: Example"\n'


class SigningTests(unittest.TestCase):
    def setUp(self):
        with patch.object(signing.sys, 'platform', 'darwin'), \
                patch.object(signing.subprocess, 'check_output', return_value=IDENTITIES):
            self.signer = signing.DeveloperID('auto', 'umeko-test')

    def test_only_unambiguous_developer_id_application(self):
        with patch.object(signing.subprocess, 'check_output', return_value=IDENTITIES) as output:
            self.assertEqual(signing.developer_id('auto'), (IDENTITY, AUTHORITY))
            with self.assertRaises(RuntimeError):
                signing.developer_id('B' * 40)
            output.return_value += f'3) {"C" * 40} "{AUTHORITY}"\n'
            with self.assertRaises(RuntimeError):
                signing.developer_id('auto')
            self.assertEqual(signing.developer_id(IDENTITY), (IDENTITY, AUTHORITY))

    def test_configuration_never_silently_falls_back(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(signing.sys, 'platform', 'darwin'), \
                patch.object(signing.subprocess, 'check_output', return_value=IDENTITIES):
            self.assertIsNone(signing.configured_signing())
            os.environ['UMEKO_MAC_SIGN_IDENTITY'] = 'auto'
            with self.assertRaisesRegex(RuntimeError, 'PROFILE'):
                signing.configured_signing()
            os.environ['UMEKO_MAC_NOTARY_PROFILE'] = 'umeko-test'
            self.assertEqual(signing.configured_signing().fingerprint, IDENTITY)

    @unittest.skipIf(os.name == 'nt', 'macOS symlink structure')
    def test_nested_code_first_and_process_specific_entitlements(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder).resolve() / 'Umeko.app'
            version = app / 'Contents/Frameworks/QtCore.framework/Versions/A'
            node = app / 'Contents/Resources/runtime/node/bin/node'
            main = app / 'Contents/MacOS/Umeko'
            library = version / 'QtCore'
            module = node.parent / 'native.node'
            for path in (node, main, library, module):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'\xcf\xfa\xed\xfe')
            (version.parent / 'Current').symlink_to('A')
            (app / 'Contents/Frameworks/runtime').symlink_to('../Resources/runtime')
            (node.parent / 'npm').write_text('#!/bin/sh')
            targets = []
            rights = {}

            def record(*args):
                self.assertIn('--timestamp', args)
                self.assertIn('runtime', args)
                self.assertNotIn('--deep', args)
                targets.append(args[-1])
                if '--entitlements' in args:
                    rights[args[-1]] = plistlib.loads(args[args.index('--entitlements') + 1].read_bytes())

            with patch.object(signing, 'run', side_effect=record), patch.object(self.signer, 'verify_app') as verify:
                self.signer.sign_app(app)
                verify.assert_called_once_with(app)
            self.assertCountEqual(targets, [library, version, node, module, app])
            self.assertLess(targets.index(library), targets.index(version))
            self.assertEqual(targets[-1], app)
            self.assertEqual(rights[node], {'com.apple.security.cs.allow-jit': True})
            self.assertTrue(rights[app]['com.apple.security.device.audio-input'])
            self.assertEqual(set(rights), {node, app})

    def test_rejected_or_pending_upload_is_never_stapled(self):
        for status in ('Invalid', 'In Progress', 'Rejected'):
            with self.subTest(status=status), patch.object(signing, 'run') as run, \
                    patch.object(signing.subprocess, 'check_output', return_value='{"status":"'+status+'"}'):
                with self.assertRaisesRegex(RuntimeError, 'not accepted'):
                    self.signer.notarize('test.zip', 'Umeko.app')
                run.assert_not_called()

    def test_unsigned_or_wrong_app_is_not_submitted(self):
        with patch.object(signing, 'run'), patch.object(signing.subprocess, 'check_output', return_value='Signature=adhoc'), \
                patch.object(self.signer, 'notarize') as notarize:
            with self.assertRaises(RuntimeError):
                self.signer.prepare_archive('Umeko.app')
            notarize.assert_not_called()

    def test_staples_app_not_zip_and_validates_disk_image(self):
        with patch.object(signing, 'run') as run, patch.object(self.signer, 'verify_app'), \
                patch.object(signing.subprocess, 'check_output', return_value='{"status":"Accepted"}') as upload:
            self.signer.prepare_archive('Umeko.app')
            self.signer.prepare_dmg('Umeko.dmg')
            for submission in upload.call_args_list:
                args = submission.args[0]
                self.assertIn('--wait', args)
                self.assertEqual(args[args.index('--keychain-profile') + 1], 'umeko-test')
            targets = [c.args[-1] for c in run.call_args_list if 'staple' in c.args]
            self.assertEqual(targets, ['Umeko.app', 'Umeko.dmg'])
            self.assertEqual([c.args[-1] for c in run.call_args_list if 'validate' in c.args], targets)
            self.assertEqual([c.args[-1] for c in run.call_args_list if '--assess' in c.args], targets)


class SignedPublicationTests(unittest.TestCase):
    def test_signed_build_must_match_ci(self):
        import signed_release
        report = dict(platform='macos-arm64', archive='app.zip', diskImage=dict(name='app.dmg'),
                      build=dict(commit='abc', version='0.10.4', architecture='arm64', dirty=False,
                                 node=dict(version='24')), gui='passed', pi='passed', terminal='passed')
        signed_release.verify_metadata(report, report)
        for changed in (dict(commit='def'), dict(dirty=True), dict(version='0.10.3'), dict(architecture='x64')):
            with self.assertRaises(ValueError):
                signed_release.verify_metadata(dict(report, build={**report['build'], **changed}), report)
        with self.assertRaises(ValueError):
            signed_release.verify_metadata(dict(report, terminal='failed'), report)

    def test_missing_or_published_draft_cannot_fall_back_to_ci(self):
        import signed_release
        for draft in ([], [dict(tag_name='v0.10.4', draft=False)], [
                dict(tag_name='v0.10.4', draft=True, target_commitish='other')]):
            with self.assertRaisesRegex(ValueError, 'Missing signed'):
                signed_release.use_signed_packages('repo', 'v0.10.4', dict(build=dict(commit='abc')), Path(), draft)
