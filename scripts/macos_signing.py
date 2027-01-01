"""Developer ID signing and notarization for Umeko's direct macOS distribution."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile


def run(*args):
    subprocess.run([str(arg) for arg in args], check=True)


def developer_id(selector):
    identities = subprocess.check_output(
        ['/usr/bin/security', 'find-identity', '-v', '-p', 'codesigning'], text=True)
    matches = re.findall(r'\b([A-Fa-f0-9]{40})\s+"(Developer ID Application: [^"]+)"', identities)
    if selector != 'auto':
        matches = [(digest, name) for digest, name in matches
                   if digest.lower() == selector.lower() or name == selector]
    if len(matches) != 1:
        raise RuntimeError('Expected exactly one matching Developer ID Application identity with '
                           'a private key. Check security find-identity -v -p codesigning and set '
                           'UMEKO_MAC_SIGN_IDENTITY to the certificate fingerprint.')
    return matches[0]


def is_macho(path):
    # Include extensionless helpers and native Node modules, not just dylibs.
    with path.open('rb') as stream:
        magic = stream.read(4)
    if magic in (b'\xfe\xed\xfa\xce', b'\xfe\xed\xfa\xcf', b'\xce\xfa\xed\xfe', b'\xcf\xfa\xed\xfe'):
        return True
    if magic in (b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf', b'\xbe\xba\xfe\xca', b'\xbf\xba\xfe\xca'):
        # Universal binaries and Java class files can share the same magic.
        return 'Mach-O' in subprocess.check_output(['/usr/bin/file', '-b', path], text=True)
    return False


def signing_order(app):
    """Sign physical files once, then their enclosing Qt/Python bundles, inside out."""
    for folder, _, names in os.walk(app, topdown=False, followlinks=False):
        directory = Path(folder)
        for name in sorted(names):
            path = directory / name
            if not path.is_symlink() and path.is_file() and is_macho(path):
                # codesign seals the main executable along with its enclosing bundle.
                if path != app / 'Contents/MacOS/Umeko':
                    yield path
        # Versioned frameworks contain symlinks to Versions/Current. Seal the
        # actual versions; signing just the framework root can miss older ones.
        if directory.parent.name == 'Versions' and directory.parent.parent.suffix == '.framework':
            yield directory
        elif directory.suffix == '.framework' and not (directory / 'Versions').is_dir():
            yield directory
        elif directory == app or (directory.suffix in {'.app', '.appex', '.xpc', '.plugin', '.bundle'}
                                  and (directory / 'Contents/MacOS').is_dir()):
            yield directory


class DeveloperID:
    def __init__(self, selector, profile):
        if sys.platform != 'darwin':
            raise RuntimeError('Developer ID signing requires macOS')
        self.fingerprint, self.authority = developer_id(selector)
        if not profile:
            raise RuntimeError('Set UMEKO_MAC_NOTARY_PROFILE to the notarytool Keychain profile name.')
        self.profile = profile

    def sign_app(self, app):
        if app.is_symlink() or not (app / 'Contents/MacOS/Umeko').is_file():
            raise ValueError('Expected an Umeko.app bundle')
        app = app.resolve()
        # PyInstaller can expose runtime/ through a Frameworks -> Resources link.
        node = (app / 'Contents/Frameworks/runtime/node/bin/node').resolve(strict=True)
        if not node.is_relative_to(app) or not is_macho(node):
            raise ValueError('Expected a bundled macOS Node executable')
        with tempfile.TemporaryDirectory(prefix='umeko-sign-') as temp:
            # Entitlements apply to the process. Do not grant helper libraries
            # microphone access or disable library validation for the bundle.
            jit = {'com.apple.security.cs.allow-jit': True}
            main = {**jit, 'com.apple.security.device.audio-input': True}
            entitlements = {
                app: Path(temp) / 'app.plist',
                node: Path(temp) / 'node.plist',
            }
            for path, plist in entitlements.items():
                plist.write_bytes(plistlib.dumps(main if path == app else jit))
            for path in signing_order(app):
                flags = ['--entitlements', entitlements[path]] if path in entitlements else []
                run('/usr/bin/codesign', '--force', '--sign', self.fingerprint,
                    '--options', 'runtime', '--timestamp', *flags, path)
        self.verify_app(app)

    def verify_app(self, app):
        run('/usr/bin/codesign', '--verify', '--deep', '--strict', app)
        info = subprocess.check_output(['/usr/bin/codesign', '-dv', '--verbose=4', app],
                                       stderr=subprocess.STDOUT, text=True)
        if ('Authority=' + self.authority not in info.splitlines()
                or not re.search(r'flags=.*\bruntime\b', info) or 'Timestamp=' not in info):
            raise RuntimeError('Missing expected Developer ID, hardened runtime or secure timestamp.')

    def notarize(self, upload, target):
        response = subprocess.check_output([
            '/usr/bin/xcrun', 'notarytool', 'submit', upload, '--keychain-profile', self.profile,
            '--wait', '--output-format', 'json'], text=True)
        result = json.loads(response)
        if result.get('status') != 'Accepted':
            raise RuntimeError(f"Apple notarization not accepted: {result.get('status')} "
                               f"(submission {result.get('id')}). Inspect with xcrun notarytool log.")
        run('/usr/bin/xcrun', 'stapler', 'staple', target)
        run('/usr/bin/xcrun', 'stapler', 'validate', target)

    def prepare_archive(self, app):
        self.verify_app(app)
        # A ZIP cannot carry a stapled ticket. Submit a temporary archive,
        # staple its app, and only then let package-release create the final ZIP.
        with tempfile.TemporaryDirectory(prefix='umeko-notary-') as temp:
            upload = Path(temp) / 'Umeko.zip'
            run('/usr/bin/ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', app, upload)
            self.notarize(upload, app)
        self.verify_app(app)
        run('/usr/sbin/spctl', '--assess', '--type', 'execute', '--verbose=4', app)

    def prepare_dmg(self, image):
        run('/usr/bin/codesign', '--force', '--sign', self.fingerprint, '--timestamp', image)
        self.notarize(image, image)
        run('/usr/bin/codesign', '--verify', '--strict', image)
        run('/usr/sbin/spctl', '--assess', '--type', 'open', '--context',
            'context:primary-signature', '--verbose=4', image)


def configured_signing(*, required=False):
    selector = os.environ.get('UMEKO_MAC_SIGN_IDENTITY', '').strip()
    profile = os.environ.get('UMEKO_MAC_NOTARY_PROFILE', '').strip()
    if not required and 'UMEKO_MAC_SIGN_IDENTITY' not in os.environ and 'UMEKO_MAC_NOTARY_PROFILE' not in os.environ:
        return None
    return DeveloperID(selector or 'auto', profile)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('check', 'sign'))
    parser.add_argument('app', type=Path, nargs='?', default=Path('dist/Umeko.app'))
    args = parser.parse_args()
    try:
        signing = configured_signing(required=True)
        if args.operation == 'check':
            for tool in ('notarytool', 'stapler'):
                run('/usr/bin/xcrun', '--find', tool)
            print('Developer ID Application available. Notary credentials are verified on submission.')
        else:
            signing.sign_app(args.app)
    except RuntimeError as error:
        raise SystemExit(str(error))
