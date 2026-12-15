#!/usr/bin/env bash
# Exercise the installed files in an isolated account directory, without API calls.
set -euo pipefail
umask 077
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export HOME="$tmp" PATH=/usr/bin:/bin
export XDG_CONFIG_HOME="$tmp/config" XDG_STATE_HOME="$tmp/state"
unset PYTHONPATH PYTHONHOME
[[ $(command -v octork) == /usr/bin/octork ]]
[[ $(octork --version) == "octork $(dpkg-query -W -f='${Version}' octork)" ]]
octork --help > "$tmp/help"
grep -q 'run' "$tmp/help"
man -w octork >/dev/null
MANWIDTH=80 man -P cat octork > "$tmp/manual"
grep -qi octork "$tmp/manual"
bash --noprofile --norc -ec '
    source /usr/share/bash-completion/completions/octork
    complete -p octork >/dev/null
    COMP_WORDS=(octork octoserat sample --tri)
    COMP_CWORD=3
    _octork_complete
    [[ ${COMPREPLY[*]} == --trigger ]]
    COMP_WORDS=(octork octoserat sample --trigger 03:00 --)
    COMP_CWORD=5
    _octork_complete
    [[ ${COMPREPLY[*]} == *--live* && ${COMPREPLY[*]} != *--end* ]]
'
test -f /usr/lib/systemd/user/octork@.service
test -f /usr/lib/systemd/user/octork-dry@.service
printf '%s\n' 'fixture-value' | octork tokens add ci --stdin
octork tokens list > "$tmp/tokens"
grep -qw ci "$tmp/tokens"
if grep -q fixture-value "$tmp/tokens"; then
    echo 'Token value disclosed by tokens list.' >&2
    exit 1
fi
[[ $(stat -c '%a' "$XDG_CONFIG_HOME/octork/tokens/ci") == 600 ]]
octork list
