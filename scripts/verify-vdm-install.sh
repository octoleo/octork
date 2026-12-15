#!/usr/bin/env bash
# For disposable CI hosts only. Compare the signed APT download with the tested
# artifact, check upgrades when a predecessor exists and finish on a clean install.
set -euo pipefail
mode=${1:?Expected candidate or published}
previous=${2-}
cd -- "$(dirname -- "$0")/.."
version=$(<VERSION)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ $(dpkg --print-architecture) == amd64 ]]
file="octork_${version}_all.deb"
(cd dist && sha256sum "$file" | cmp - SHA256SUMS)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
case $mode in
    candidate) package="$PWD/dist/$file" ;;
    published)
        apt-cache policy octork
        (cd "$tmp" && apt-get download "octork=$version")
        cmp "dist/$file" "$tmp/$file"
        package="octork=$version"
        ;;
    *) exit 2 ;;
esac

assert_version() {
    [[ $(dpkg-query -W -f='${Version}' octork) == "$1" ]]
    [[ $(/usr/bin/octork --version) == "octork $1" ]]
}
if [[ -n $previous ]]; then
    [[ $previous =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
    dpkg --compare-versions "$previous" lt "$version"
    sudo apt-get install -y "octork=$previous"
    assert_version "$previous"
    (
        umask 077
        export HOME="$tmp/user" XDG_CONFIG_HOME="$tmp/user/config" XDG_STATE_HOME="$tmp/user/state"
        printf '%s\n' 'fixture-value' | /usr/bin/octork tokens add ci --stdin
        dir="$XDG_CONFIG_HOME/octork"
        mkdir -p "$dir/tasks"
        cat > "$dir/tasks/demo.json" <<'JSON'
{"provider":"github","owner":"octoleo","repo":"octork","workflow":"tests.yml","ref":"main","token":"ci","inputs":{}}
JSON
        sha256sum "$dir/tokens/ci" "$dir/tasks/demo.json" > "$tmp/profile.sha256"
        /usr/bin/octork list > "$tmp/before"
        grep -qw demo "$tmp/before"
        sudo apt-get install -y --only-upgrade "$package"
        assert_version "$version"
        sha256sum --check "$tmp/profile.sha256"
        [[ $(stat -c '%a' "$dir/tokens/ci") == 600 ]]
        /usr/bin/octork list > "$tmp/after"
        grep -qw demo "$tmp/after"
    )
    sudo apt-get remove -y octork
    test ! -e /usr/bin/octork
fi
sudo apt-get install -y "$package"
assert_version "$version"
bash tests/package-smoke.sh
