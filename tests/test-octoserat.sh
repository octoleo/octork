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
dpkg --compare-versions "$(dpkg-query -W -f='${Version}' octoserat)" ge 3.2.0 ||
    fail 'Recurring triggers require OctoSerat 3.2.0 or later'
as_user /usr/bin/octork --version
printf '%s\n' "$credential" | as_user /usr/bin/octork tokens add ci --stdin
unset credential
as_user /usr/bin/octork add demo --owner octoleo --repo octoserat \
    --workflow tests.yml --ref master --token ci
as_user /usr/bin/octork run demo --dry-run

# Capture the dry service's stdout only in the disposable account.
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

# Printing instructions and previewing a change must leave the disposable
# account unscheduled. Installing a schedule must not start the scheduler.
config="$home/.config/octoserat/octoserat.conf"
assert_idle() {
    [[ ! -e $home/dry-run.log && ! -e $home/.local/state/octork/runs/demo.json ]] ||
        fail 'Unexpected early run or live dispatch receipt'
    local service
    for service in octoserat.service "$unit" octork@demo.service; do
        [[ $(ctl show -p ActiveState --value "$service") == inactive ]] ||
            fail "Unexpected start of $service"
    done
}

# Also confirm that explicitly printing live setup instructions is inert.
live=$(as_user /usr/bin/octork octoserat demo --trigger 03:00 --live)
[[ $live == *'octoserat add --unit octork@demo.service --schedule daily --trigger 03:00 --dry-run'* ]]
[[ ! -e $config ]] || fail 'Live instructions saved a schedule'
assert_idle

# Keep enough time for the CLI checks and a real read-only GitHub request.
due=$(( $(date +%s) + 8 ))
trigger=$(TZ=Africa/Windhoek date -d "@$due" +%T)
instructions=$(as_user /usr/bin/octork octoserat demo --trigger "$trigger")
[[ ! -e $config ]] || fail 'Printing OctoSerat commands saved a schedule'
assert_idle

# Accept only these literal dry-service commands. Never run output as shell code.
expected="  octoserat add --unit $unit --schedule daily --trigger $trigger"
mapfile -t printed < <(grep -F "  octoserat add --unit $unit " <<< "$instructions")
[[ ${#printed[@]} == 2 && ${printed[0]} == "$expected --dry-run" && ${printed[1]} == "$expected" ]] ||
    fail 'Expected exactly a preview and an install command for the dry service'
IFS=' ' read -r -a preview <<< "${printed[0]}"
IFS=' ' read -r -a install <<< "${printed[1]}"
as_user "${preview[@]}"
[[ ! -e $config ]] || fail 'Preview saved an OctoSerat schedule'
assert_idle
as_user "${install[@]}"
assert_idle
as_user /usr/bin/octoserat --check
as_user /usr/bin/octoserat list --json | jq -e --arg unit "$unit" --arg trigger "$trigger" '
    length == 1 and (.[0] | .unit == $unit and .enabled == true
    and .schedule == "daily" and .trigger == $trigger and .start == null and .end == null)' >/dev/null
as_user timeout 90 /usr/bin/octoserat --once
(( $(date +%s) >= due )) || fail 'Trigger ran early'
grep -Fq 'Dry run' "$home/dry-run.log"
[[ $(grep -Fc 'No dispatch' "$home/dry-run.log") == 1 ]] || fail 'Expected exactly one completed dry run'
[[ $(ctl show -p ActiveState --value "$unit") == inactive ]]
[[ $(ctl show -p ActiveState --value octork@demo.service) == inactive ]]
[[ ! -e $home/.local/state/octork/runs/demo.json ]] || fail 'Found a live dispatch receipt'
printf 'OctoSerat completed one scheduled Octork dry run under systemd.\n'
