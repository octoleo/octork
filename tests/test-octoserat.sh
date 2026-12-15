#!/usr/bin/env bash
# Installed-package test for a disposable systemd VM. Feed a read-only
# GitHub Actions token on stdin. Never schedule or start a live dispatch.
set +x
set -Eeuo pipefail

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ $EUID == 0 && $(cat /proc/1/comm) == systemd ]] || fail 'Run as root in a disposable systemd VM'
[[ ! -t 0 ]] || fail 'Supply a read-only GitHub token on standard input'
IFS= read -r credential
[[ -n $credential ]] || fail 'Missing GitHub token'
exec </dev/null
umask 077
account=octork-ci
home=/home/$account
if id "$account" >/dev/null 2>&1 || [[ -e $home || -L $home ]]; then
    fail 'The test account or home already exists'
fi
cd /
useradd -m -s /bin/bash "$account"
uid=$(id -u "$account")
runtime=/run/user/$uid
bus=unix:path=$runtime/bus
unit=octork-dry@demo.service

as_user() {
    runuser -u "$account" -- env -i HOME="$home" USER="$account" LOGNAME="$account" \
        PATH=/usr/bin:/bin XDG_RUNTIME_DIR="$runtime" DBUS_SESSION_BUS_ADDRESS="$bus" \
        XDG_CONFIG_HOME="$home/.config" XDG_STATE_HOME="$home/.local/state" \
        LANG=C.UTF-8 TZ=Africa/Windhoek "$@"
}
ctl() { as_user systemctl --user "$@"; }
cleanup() {
    local rc=$?
    trap - EXIT
    set +e
    if (( rc )); then
        ctl show "$unit" -p Result -p ExecMainStatus -p ActiveState
        journalctl -b --no-pager "_UID=$uid" "_SYSTEMD_USER_UNIT=$unit" -n 30
    fi
    loginctl disable-linger "$account"
    loginctl terminate-user "$account"
    systemctl stop "user@$uid.service"
    userdel -r "$account"
    exit "$rc"
}
trap cleanup EXIT

loginctl enable-linger "$account"
systemctl start "user@$uid.service"
for ((i=0; i<50; i++)); do
    ctl show-environment >/dev/null 2>&1 && break
    sleep 0.2
done
# Hosted runners can supply the runner's home and bus to new users.
ctl set-environment HOME="$home" XDG_RUNTIME_DIR="$runtime" DBUS_SESSION_BUS_ADDRESS="$bus" \
    XDG_CONFIG_HOME="$home/.config" XDG_STATE_HOME="$home/.local/state" TZ=Africa/Windhoek
as_user /usr/bin/octoserat --version
as_user /usr/bin/octork --version
printf '%s\n' "$credential" | as_user /usr/bin/octork tokens add ci --stdin
unset credential
as_user /usr/bin/octork add demo --owner trueChristian --repo daily-scripture \
    --workflow test.yml --ref master --token ci
as_user /usr/bin/octork run demo --dry-run

# Capture the actual service's stdout in this account only. No changes to
# ExecStart, the package files, or any account's saved OctoSerat schedule.
dropin="$runtime/systemd/user/$unit.d"
as_user mkdir -p "$dropin"
as_user tee "$dropin/output.conf" >/dev/null <<'CONF'
[Service]
StandardOutput=append:%h/dry-run.log
CONF
ctl daemon-reload
[[ $(ctl show -p FragmentPath --value "$unit") == /usr/lib/systemd/user/octork-dry@.service ]]
[[ $(ctl show -p ExecStart --value "$unit") == *'/usr/bin/octork run demo --dry-run'* ]] ||
    fail 'Refusing to run a service without the dry-run flag'

# Exercise OctoSerat's real wall clock and fixed-window lifecycle.
now=$(date +%s)
start=$(TZ=Africa/Windhoek date -d "@$((now + 3))" +%T)
end=$(TZ=Africa/Windhoek date -d "@$((now + 33))" +%T)
as_user tee "$home/window.conf" >/dev/null <<CONF
octoserat_timed_service --unit "$unit" --schedule daily --start "$start" --end "$end"
CONF
as_user /usr/bin/octoserat --config "$home/window.conf" --check
as_user timeout 60 /usr/bin/octoserat --config "$home/window.conf" --once
grep -Fq 'Dry run' "$home/dry-run.log"
[[ $(grep -Fc 'No dispatch' "$home/dry-run.log") == 1 ]] || fail 'Expected exactly one completed dry run'
[[ $(ctl show -p ActiveState --value "$unit") == inactive ]]
[[ $(ctl show -p ActiveState --value octork@demo.service) == inactive ]]
printf 'OctoSerat completed one scheduled Octork dry run under systemd.\n'
