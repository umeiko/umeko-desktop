#!/usr/bin/env bash
set -euo pipefail

fixture="$(mktemp -d /tmp/umeko-ssh.XXXXXX)"
mkdir -p "$RUNNER_TEMP/ssh-login" "$HOME/.ssh"
printf '%s\n' "$fixture" > "$RUNNER_TEMP/ssh-login/fixture-path"
chmod 755 "$fixture"
ssh-keygen -q -t ed25519 -N '' -f "$fixture/host"
ssh-keygen -q -t ed25519 -N '' -f "$fixture/client"
cp "$fixture/client.pub" "$fixture/key"
sed 's/^/no-port-forwarding /' "$fixture/client.pub" > "$fixture/key-restricted"

curl --fail --location --silent --show-error \
  https://github.com/conda-forge/miniforge/releases/download/26.9.4-2/Miniforge3-26.9.4-2-Linux-x86_64.sh \
  --output "$fixture/miniforge.sh"
bash "$fixture/miniforge.sh" -b -p "$fixture/miniforge"

create_user() {
  local user="$1" shell="$2"
  sudo useradd --create-home --shell "$shell" "$user"
  sudo passwd -d "$user" >/dev/null
  sudo install -d -m 755 -o "$user" -g "$user" \
    "/home/$user/work" "/home/$user/work/sample-sub" "/home/$user/login-bin" "/home/$user/rc-bin"
  sudo install -d -m 700 -o "$user" -g "$user" "/home/$user/tmp"
  sudo -u "$user" test -w "/home/$user/work"
}

as_user() {
  local user="$1"
  shift
  (cd "/home/$user" && sudo -H -u "$user" "$@")
}

install_probe() {
  local dir="$1" name="$2"
  printf '#!/bin/sh\nprintf "%%s\\n" %s\n' "$name" | sudo tee "$dir/$name" >/dev/null
  sudo chmod 755 "$dir/$name"
}

create_user umekobash /bin/bash
create_user umekozsh /usr/bin/zsh
create_user umekosh /bin/sh
create_user umekonoise /bin/bash
create_user umekosuccess /bin/bash
create_user umekotimeout /bin/bash
for user in umekobash umekozsh umekosh umekonoise; do
  install_probe "/home/$user/login-bin" login_probe
done
install_probe /home/umekobash/rc-bin bashrc_probe
install_probe /home/umekozsh/rc-bin zshrc_probe
sudo install -m 644 -o umekobash -g umekobash /etc/skel/.bashrc /home/umekobash/.bashrc
sudo install -m 644 -o umekobash -g umekobash /etc/skel/.profile /home/umekobash/.profile
cat <<'EOF' | as_user umekobash tee /home/umekobash/.bash_profile >/dev/null
export PATH="$HOME/login-bin:/usr/bin:/bin"
. "$HOME/.profile"
EOF
as_user umekobash "$fixture/miniforge/bin/conda" init --user bash
as_user umekobash env CONDA_PKGS_DIRS=/home/umekobash/.conda/pkgs "$fixture/miniforge/bin/conda" create -y --offline --no-default-packages -p /home/umekobash/test-env
cat <<'EOF' | as_user umekobash tee -a /home/umekobash/.bashrc >/dev/null
export PATH="$HOME/rc-bin:$PATH"
. /usr/share/lmod/lmod/init/bash
module use "$HOME/modules"
EOF
as_user umekobash mkdir /home/umekobash/modules
printf '%s\n' 'setenv("UMEKO_MODULE_PROBE", "module_loaded")' | as_user umekobash tee /home/umekobash/modules/probe.lua >/dev/null
sudo -u umekobash tee /home/umekobash/login-bin/rg >/dev/null <<'EOF'
#!/bin/sh
printf 'rg\n' >> "$HOME/used-login-tool"
exec /usr/bin/rg "$@"
EOF
sudo -u umekobash tee /home/umekobash/login-bin/git >/dev/null <<'EOF'
#!/bin/sh
printf '%s\n' "git $*" >> "$HOME/used-login-tool"
exec /usr/bin/git "$@"
EOF
as_user umekobash chmod 755 /home/umekobash/login-bin/{git,rg}
printf '%s\n' 'export PATH="$HOME/login-bin:$PATH"' | as_user umekozsh tee /home/umekozsh/.zprofile >/dev/null
printf '%s\n' 'export PATH="$HOME/rc-bin:$PATH"' | as_user umekozsh tee /home/umekozsh/.zshrc >/dev/null
as_user umekozsh "$fixture/miniforge/bin/conda" init --user zsh
as_user umekozsh env CONDA_PKGS_DIRS=/home/umekozsh/.conda/pkgs "$fixture/miniforge/bin/conda" create -y --offline --no-default-packages -p /home/umekozsh/test-env
printf '%s\n' 'export PATH="$HOME/login-bin:$PATH"' | as_user umekosh tee /home/umekosh/.profile >/dev/null
cat <<'EOF' | as_user umekonoise tee /home/umekonoise/.bash_profile >/dev/null
printf 'first banner line\nsecond banner line\n'
false
read -r reply
cd /
exit 1
EOF
cat <<'EOF' | as_user umekosuccess tee /home/umekosuccess/.bash_profile >/dev/null
printf 'first banner line\nsecond banner line\n'
export UMEKO_LOGIN_NOISE_PROBE=environment_loaded
cd /
false
EOF
printf '%s\n' 'exec sleep 45' | as_user umekotimeout tee /home/umekotimeout/.bash_profile >/dev/null

make_sshd() {
  local port="$1" policy="$2" key="$3" user
  cat > "$fixture/$port.conf" <<EOF
Port $port
ListenAddress 127.0.0.1
HostKey $fixture/host
PidFile $fixture/$port.pid
AuthorizedKeysFile $fixture/$key
StrictModes no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
UsePAM yes
PermitRootLogin no
AllowUsers umekobash umekozsh umekosh umekonoise umekosuccess umekotimeout
AllowTcpForwarding $policy
Subsystem sftp internal-sftp
EOF
  # Keep plugin scratch directories separate for the test accounts.
  for user in umekobash umekozsh umekosh umekonoise umekosuccess umekotimeout; do
    printf 'Match User %s\n  SetEnv TMPDIR=/home/%s/tmp\n' "$user" "$user" >> "$fixture/$port.conf"
  done
  touch "$fixture/$port.log"
  sudo /usr/sbin/sshd -f "$fixture/$port.conf" -E "$fixture/$port.log"
  printf '[127.0.0.1]:%s %s\n' "$port" "$(cut -d ' ' -f 1,2 "$fixture/host.pub")" >> "$fixture/known-hosts"
}

add_host() {
  local name="$1" user="$2" port="$3"
  cat >> "$HOME/.ssh/config" <<EOF
Host $name
  HostName 127.0.0.1
  Port $port
  User $user
  IdentityFile $fixture/client
  IdentitiesOnly yes
  StrictHostKeyChecking yes
  UserKnownHostsFile $fixture/known-hosts
EOF
}

sudo mkdir -p /run/sshd
make_sshd 30381 local key
make_sshd 30382 no key
make_sshd 30383 remote key
make_sshd 30384 yes key-restricted
add_host ci-bash umekobash 30381
add_host ci-zsh umekozsh 30381
add_host ci-sh umekosh 30381
add_host ci-noise umekonoise 30381
add_host ci-noise-success umekosuccess 30381
add_host ci-timeout umekotimeout 30381
add_host ci-no-forward umekobash 30382
add_host ci-remote-forward umekobash 30383
add_host ci-key-restricted umekobash 30384
ssh-keygen -q -t ed25519 -N '' -f "$fixture/wrong"
printf '[127.0.0.1]:30381 %s\n' "$(cut -d ' ' -f 1,2 "$fixture/wrong.pub")" > "$fixture/wrong-hosts"
add_host ci-auth-reject umekobash 30381
add_host ci-hostkey-reject umekobash 30381
add_host ci-network-reject umekobash 30981
sed -i '/^Host ci-auth-reject$/,+7 s@/client$@/wrong@' "$HOME/.ssh/config"
sed -i '/^Host ci-hostkey-reject$/,+7 s@/known-hosts$@/wrong-hosts@' "$HOME/.ssh/config"

# Validate the real interactive commands before asking Umeko.
ssh -o BatchMode=yes ci-bash 'exec /bin/bash -lic "set -e; login_probe; bashrc_probe; conda activate ~/test-env; printf \"%s\\n\" \"\$CONDA_PREFIX\"; module load probe && printf \"%s\\n\" \"\$UMEKO_MODULE_PROBE\""' </dev/null
ssh -o BatchMode=yes ci-zsh 'exec /usr/bin/zsh -lic "login_probe && zshrc_probe && conda activate ~/test-env && printf \"%s\\n\" \"\$CONDA_PREFIX\""' </dev/null
ssh -o BatchMode=yes ci-sh 'exec /bin/sh -lic login_probe' </dev/null
for host in ci-bash ci-zsh ci-sh ci-noise; do
  ssh -o BatchMode=yes "$host" 'test "$TMPDIR" = "$HOME/tmp" && test -w "$TMPDIR"' </dev/null
done
