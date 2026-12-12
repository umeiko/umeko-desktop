#!/usr/bin/env bash
# Run a command inside an isolated D-Bus session with a verified unlocked keyring.
set -euo pipefail

if (( $# == 0 )); then
  echo 'Usage: bash scripts/ci-with-keyring.bash COMMAND [ARG...]' >&2
  exit 2
fi

dbus-run-session -- bash -ec '
  profile=$(mktemp -d "${RUNNER_TEMP:-/tmp}/umeko-ci.XXXXXX")
  trap '\''rm -rf -- "$profile"'\'' EXIT
  export XDG_DATA_HOME="$profile/data"
  export XDG_CONFIG_HOME="$profile/config"
  export XDG_CACHE_HOME="$profile/cache"
  export XDG_RUNTIME_DIR="$profile/run"
  mkdir -p "$XDG_DATA_HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_RUNTIME_DIR"
  chmod 700 "$XDG_RUNTIME_DIR"

  start_keyring() {
    local output line
    output=$(printf "ci-ephemeral-password" | gnome-keyring-daemon --unlock --components=secrets 2>/dev/null || true)
    while IFS= read -r line; do
      if [[ $line =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then
        export "$line"
      fi
    done <<< "$output"
  }

  start_keyring

  if [[ "${DBUS_SESSION_BUS_ADDRESS:-}" != fixture:* && -x .venv/bin/python ]]; then
    if ! .venv/bin/python - <<'\''PY'\''
import time
try:
    import secretstorage
except Exception:
    raise SystemExit(0)

deadline = time.monotonic() + 5.0
last_error = None
while time.monotonic() < deadline:
    try:
        conn = secretstorage.dbus_init()
        try:
            col = secretstorage.get_default_collection(conn)
            if col.is_locked():
                col.unlock()
            if not col.is_locked():
                raise SystemExit(0)
        finally:
            conn.close()
    except Exception as exc:
        last_error = exc
    time.sleep(0.05)
raise SystemExit(f"gnome-keyring readiness check failed: {last_error}")
PY
    then
      start_keyring
      .venv/bin/python - <<'\''PY'\''
import time
try:
    import secretstorage
except Exception:
    raise SystemExit(0)

deadline = time.monotonic() + 5.0
last_error = None
while time.monotonic() < deadline:
    try:
        conn = secretstorage.dbus_init()
        try:
            col = secretstorage.get_default_collection(conn)
            if col.is_locked():
                col.unlock()
            if not col.is_locked():
                raise SystemExit(0)
        finally:
            conn.close()
    except Exception as exc:
        last_error = exc
    time.sleep(0.05)
raise SystemExit(f"gnome-keyring readiness check failed after retry: {last_error}")
PY
    fi
  fi

  started=$SECONDS
  status=0
  "$@" || status=$?
  echo "Command completed in $((SECONDS - started)) seconds (exit=$status)"
  exit "$status"
' _ "$@"
