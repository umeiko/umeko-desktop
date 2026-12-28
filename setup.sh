#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
command -v python3 >/dev/null || { echo 'Python 3.10+ is required.' >&2; exit 1; }
command -v node >/dev/null || { echo 'Node.js 22.19+ is required.' >&2; exit 1; }
command -v npm >/dev/null || { echo 'npm is required to install the Pi kernel.' >&2; exit 1; }
[[ -x .venv/bin/python ]] || python3 -m venv .venv
# An empty PIP_PROXY environment value does not override pip.conf.
preview_pip() {
    if [[ "${UMEKO_PREVIEW_DIRECT:-}" == "1" ]]; then
        .venv/bin/python -m pip "$@" --proxy=
    else
        .venv/bin/python -m pip "$@"
    fi
}
if [[ "$(uname -s)" == Darwin && "$(uname -m)" == x86_64 ]]; then
    # Intel builds cryptography from source. Its Homebrew OpenSSL can differ
    # from Python's same-named dylibs, which PyInstaller puts in Frameworks.
    (
        export OPENSSL_STATIC=1
        if [[ -z "${OPENSSL_DIR:-}" ]] && command -v brew >/dev/null; then
            OPENSSL_DIR="$(brew --prefix openssl@3)"
            export OPENSSL_DIR
        fi
        preview_pip install -r requirements.txt
        crypto_links() {
            otool -L .venv/lib/python*/site-packages/cryptography/hazmat/bindings/_rust*.so
        }
        links="$(crypto_links)"
        if [[ "$links" =~ lib(ssl|crypto)[.].*dylib ]]; then
            # A cached wheel or an existing venv can predate static linking.
            version="$(.venv/bin/python -c 'from importlib.metadata import version; print(version("cryptography"))')"
            preview_pip install --no-cache-dir --force-reinstall --no-deps --no-binary=cryptography "cryptography==$version"
            links="$(crypto_links)"
            if [[ "$links" =~ lib(ssl|crypto)[.].*dylib ]]; then
                echo "Intel macOS requires cryptography with statically linked OpenSSL" >&2
                exit 1
            fi
        fi
    )
else
    preview_pip install -r requirements.txt
fi
.venv/bin/python scripts/build-provider-resources.py
.venv/bin/python scripts/build-desktop-plugin-resources.py
npm ci --prefix runtime --ignore-scripts --no-audit --no-fund
.venv/bin/python prepare_runtime.py
.venv/bin/python scripts/fetch-search-tools.py
.venv/bin/python scripts/build-local-capabilities.py --optional
.venv/bin/python scripts/build-pet-speech.py --optional
.venv/bin/python scripts/build-pet-soul.py --optional
.venv/bin/python scripts/build-umeko-core.py --optional

# Build the Linux input context with the exact Qt version used by PySide.
if [[ "$(uname -s)" == "Linux" ]]; then
    preview_pip install cmake==3.31.6 aqtinstall==3.3.0
    .venv/bin/python scripts/build-input-method.py
fi

echo 'Ready. Run ./Start-Umeko.sh (or double-click Start-Umeko.command on macOS).'
