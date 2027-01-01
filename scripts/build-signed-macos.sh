#!/usr/bin/env bash
# Run deliberately on a trusted release Mac. Uploads only to Apple's notary service.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
[[ "$(uname -s)" == Darwin ]] || { echo 'A macOS build host is required.' >&2; exit 1; }
export UMEKO_MAC_SIGN_IDENTITY="${UMEKO_MAC_SIGN_IDENTITY:-auto}"
export UMEKO_MAC_NOTARY_PROFILE="${UMEKO_MAC_NOTARY_PROFILE:-umeko-notary}"
python=.venv/bin/python
"$python" scripts/macos_signing.py check
# Check the Keychain profile before running the build. Do not print submission history.
xcrun notarytool history --keychain-profile "$UMEKO_MAC_NOTARY_PROFILE" >/dev/null
"$python" -m pip install ds-store==1.3.1 mac-alias==2.2.3
bash build.sh
"$python" scripts/ci-smoke.py
arch=$("$python" -c 'import platform; print("arm64" if platform.machine() == "arm64" else "x64")')
"$python" scripts/package-release.py --platform "macos-$arch"
