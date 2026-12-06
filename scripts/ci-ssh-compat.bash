#!/usr/bin/env bash
set -euo pipefail

fixture="$(mktemp -d "$RUNNER_TEMP/ssh-compat.XXXXXX")"
chmod 755 "$fixture"
mkdir -p "$fixture/netcat" "$HOME/.ssh"
cleanup() {
  if [ -f "$fixture/sshd.pid" ]; then sudo kill "$(cat "$fixture/sshd.pid")"; fi
}
trap cleanup EXIT

version="$(ssh -V 2>&1)"
printf '%s\n' "$version"
[[ "$version" == OpenSSH_8.* ]]
curl --fail --silent --show-error --location https://ftp.gnu.org/gnu/bash/bash-4.2.tar.gz --output "$fixture/bash.tar.gz"
tar -xzf "$fixture/bash.tar.gz" -C "$fixture"
(
  cd "$fixture/bash-4.2"
  ./configure --without-bash-malloc --disable-nls && make -j2 bash
) >"$fixture/build.log" 2>&1 || { tail -n 60 "$fixture/build.log"; exit 1; }
legacy="$fixture/bash-4.2"
"$legacy/bash" --version | sed -n '1p'
ln -s "$(command -v nc)" "$fixture/netcat/nc"
ln -s "$(command -v cat)" "$fixture/netcat/cat"
ln -s /bin/sh "$fixture/netcat/sh"

port=30489
ssh-keygen -q -t ed25519 -N '' -f "$fixture/host"
ssh-keygen -q -t ed25519 -N '' -f "$fixture/client"
cat >"$fixture/sshd.conf" <<EOF
Port $port
ListenAddress 127.0.0.1
HostKey $fixture/host
PidFile $fixture/sshd.pid
AuthorizedKeysFile $fixture/client.pub
StrictModes no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
UsePAM yes
PermitRootLogin no
AllowUsers $USER
AllowTcpForwarding no
SetEnv PATH=$legacy:/usr/bin:/bin
Subsystem sftp internal-sftp
EOF
sudo mkdir -p /run/sshd
touch "$fixture/sshd.log"
sudo /usr/sbin/sshd -f "$fixture/sshd.conf" -E "$fixture/sshd.log"
printf '[127.0.0.1]:%s %s\n' "$port" "$(cut -d ' ' -f 1,2 "$fixture/host.pub")" >"$fixture/known-hosts"
cat >>"$HOME/.ssh/config" <<EOF
Host ci-ssh-compat
  HostName 127.0.0.1
  Port $port
  User $USER
  IdentityFile $fixture/client
  IdentitiesOnly yes
  StrictHostKeyChecking yes
  UserKnownHostsFile $fixture/known-hosts
EOF
ssh -o BatchMode=yes ci-ssh-compat 'bash --version' | sed -n '1p' | tee "$fixture/remote-bash-version"
grep -F 'version 4.2.' "$fixture/remote-bash-version"

export UMEKO_TEST_BASH42_PATH="$legacy:/usr/bin:/bin"
export UMEKO_TEST_NC_PATH="$fixture/netcat"
export UMEKO_TEST_LEGACY_SSH_HOST=ci-ssh-compat
export UMEKO_TEST_REMOTE_ASSETS="$RUNNER_TEMP/ssh-compat-assets"
python3 scripts/fetch-remote-exec.py --platform linux --arch x64 --output "$UMEKO_TEST_REMOTE_ASSETS"
node --test tests/remote_ssh_compat_real.mjs
