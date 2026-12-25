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
preview_pip install -r requirements.txt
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
