#!/usr/bin/env bash
set -euo pipefail

result=0
fixture="$(cat "$RUNNER_TEMP/ssh-login/fixture-path")"
cleanup() {
  for pid in "$fixture"/*.pid; do
    if [ -f "$pid" ]; then sudo kill "$(cat "$pid")"; fi
  done
  cp "$fixture/"*.log "$RUNNER_TEMP/ssh-login/"
}
trap cleanup EXIT

open_tunnel() {
  local host="$1" bind_port="$2" target_port="$3"
  local log="$fixture/$host-forward.log" pid rc=0
  ssh -v -n -N -o ExitOnForwardFailure=yes -L "127.0.0.1:$bind_port:127.0.0.1:$target_port" "$host" 2>"$log" &
  pid=$!
  if timeout 10 bash -c 'until grep -q "Local forwarding listening" "$1"; do sleep .1; done' _ "$log"; then
    kill -0 "$pid"
    echo "$host: -L bind succeeded and SSH process is still running"
    timeout 5 bash -c 'printf probe >/dev/tcp/127.0.0.1/"$1"' _ "$bind_port" || true
    sleep .3
    if [ "$host" = ci-bash ]; then
      grep 'connect failed: Connection refused' "$log" || rc=1
    else
      grep 'administratively prohibited' "$log" || rc=1
    fi
  else
    rc=1
  fi
  kill "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  return "$rc"
}

open_tunnel ci-bash 30481 30981 || result=1
open_tunnel ci-no-forward 30482 30981 || result=1
open_tunnel ci-remote-forward 30483 30981 || result=1
open_tunnel ci-key-restricted 30484 30981 || result=1

assets="$PWD/runtime/releases/coding-1.5.2/remote-exec-assets"
getconf ARG_MAX
for test_case in 'ci-bash umekobash' 'ci-zsh umekozsh' 'ci-timeout umekotimeout' 'ci-noise-success umekosuccess'; do
  read -r host user <<<"$test_case"
  node tests/remote_login_probe.mjs "$assets" "$host" "/home/$user" |
    tee "$RUNNER_TEMP/ssh-login/$host-capture.log" || result=1
done
for policy in ci-bash ci-no-forward; do
  node tests/remote_ssh_recovery_real.mjs "$policy" /home/umekobash "$RUNNER_TEMP/recovery-$policy" "$assets" |
    tee "$RUNNER_TEMP/ssh-login/recovery-$policy.log" || result=1
done
for failure in ci-auth-reject ci-hostkey-reject ci-network-reject; do
  case "$failure" in
    ci-auth-reject) reason='permission denied' ;;
    ci-hostkey-reject) reason='identification has changed|host key verification failed' ;;
    ci-network-reject) reason='connection refused' ;;
  esac
  node tests/remote_ssh_recovery_real.mjs "$failure" "$reason" "$RUNNER_TEMP/$failure" "$assets" negative |
    tee "$RUNNER_TEMP/ssh-login/$failure.log" || result=1
done

run_case() {
  local host="$1" user="$2"
  export UMEKO_CI_LOGIN_CASE="$3"
  .venv/bin/python tests/remote_workdir_real.py --source --host "$host" --platform linux \
    --remote-parent "/home/$user/work" --run-dir "$RUNNER_TEMP/$host" \
    --bootstrap-timeout 25 --outage-seconds 30 || result=1
}

run_case ci-bash umekobash bash
run_case ci-zsh umekozsh zsh
run_case ci-sh umekosh sh
run_case ci-noise umekonoise noise
run_case ci-no-forward umekobash ''
run_case ci-remote-forward umekobash ''
run_case ci-key-restricted umekobash ''
.venv/bin/python tests/remote_environments_real.py --source --host ci-noise --platform linux \
  --run-dir "$RUNNER_TEMP/ci-noise-files" --remote-root /home/umekonoise/work \
  --payload-mib 50 --long-seconds 45 --outage-seconds 30 || result=1

for host in ci-no-forward ci-remote-forward ci-key-restricted; do
  .venv/bin/python tests/remote_environments_real.py --source --host "$host" --platform linux \
    --run-dir "$RUNNER_TEMP/$host-files" --remote-root /home/umekobash/work \
    --payload-mib 50 --long-seconds 45 --outage-seconds 30 || result=1
done

# Install into the independent test account after its other login scenarios.
installer="$fixture/nvm-install.sh"
curl --fail --location --silent --show-error \
  https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.4/install.sh --output "$installer"
chmod a+r "$installer"
version="$(node --version)"
node_root="$(dirname "$(dirname "$(readlink -f "$(command -v node)")")")"
sudo -H -u umekobash mkdir -p /home/umekobash/.nvm
sudo -H -u umekobash env METHOD=script PROFILE=/home/umekobash/.bashrc NVM_DIR=/home/umekobash/.nvm bash "$installer"
versions=/home/umekobash/.nvm/versions/node
sudo -H -u umekobash mkdir -p "$versions"
sudo -H -u umekobash ln -s "$node_root" "$versions/$version"
ssh -o BatchMode=yes ci-bash "exec /bin/bash -lic 'nvm use --silent $version && node --version'" </dev/null
node tests/remote_login_probe.mjs "$assets" ci-bash /home/umekobash "$version" |
  tee "$RUNNER_TEMP/ssh-login/nvm-functions.log" || result=1
exit "$result"
