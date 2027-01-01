"""Build the desktop's standalone native asset manager."""
from argparse import ArgumentParser
from pathlib import Path
import os
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
output = root / 'build/local-capabilities'
parser = ArgumentParser()
parser.add_argument('--target-dir', type=Path, default=output / 'target')
parser.add_argument('--optional', action='store_true')
parser.add_argument('--with-cua', action='store_true', help='Build the pinned CUA helper for this platform')
parser.add_argument('--cua-bundle', type=Path, default=os.environ.get('UMEKO_CUA_BUNDLE') or None,
                    help='Include a verified offline native Umeko CUA package')
args = parser.parse_args()
if args.optional and not shutil.which('cargo'):
    print('Rust Cargo unavailable. Local capability management requires Cargo.', file=sys.stderr)
    sys.exit(0)
target = args.target_dir.resolve()
manifest = root / 'native/local-capabilities/Cargo.toml'
binary = 'umeko-local-capabilities' + ('.exe' if sys.platform == 'win32' else '')
environment = os.environ.copy()
environment.pop("UMEKO_CUA_CATALOG_ENTRY", None)
if args.cua_bundle or args.with_cua:
    from cua_bundle import bundle_name, catalog_entry, build_engine, host_target
    import json
    platform = host_target()
    bundle = output / bundle_name(platform)
    if not args.cua_bundle:
        build_engine(bundle)
    entry = catalog_entry(args.cua_bundle or bundle, bundle, platform)
    if sys.platform == "darwin":
        from macos_signing import configured_signing
        signing = configured_signing()
        if signing:
            from cua_bundle import sign_macos_helper
            sign_macos_helper(bundle, entry["variants"][platform], signing.fingerprint)
            entry = catalog_entry(bundle, bundle, platform)
    environment["UMEKO_CUA_CATALOG_ENTRY"] = json.dumps(entry)
else:
    for bundle in output.glob("umeko-cua-*.zip"):
        bundle.unlink(missing_ok=True)

subprocess.run(['cargo', 'build', '--release', '--locked', '--manifest-path', str(manifest),
                '--target-dir', str(target)], check=True, cwd=root, env=environment)
output.mkdir(parents=True, exist_ok=True)
shutil.copy2(target / 'release' / binary, output / binary)

if sys.platform == "win32":
    shutil.copy2(target / "release/umeko-data-launcher.exe", output / "umeko-data-launcher.exe")
