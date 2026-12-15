#!/usr/bin/env bash
# Publish the same tested bytes to each APT suite. Never replace a published build.
set +x
set -euo pipefail
umask 077

: "${VDM_PACKAGES_USER:?Missing package publisher}" "${VDM_PACKAGES_TOKEN:?Missing package token}"
origin=${VDM_PACKAGES_URL:-https://get.vastdevelopmentmethod.com}
origin=${origin%/}
[[ $origin =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { echo 'Invalid package host.' >&2; exit 1; }
cd -- "$(dirname -- "$0")/.."
version=$(<VERSION)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
cd dist
file="octork_${version}_all.deb"
test -f "$file" && test ! -L "$file" || exit 1
sha256sum "$file" | cmp - SHA256SUMS
[[ $(dpkg-deb -f "$file" Package) == octork ]]
[[ $(dpkg-deb -f "$file" Version) == "$version" ]]
[[ $(dpkg-deb -f "$file" Architecture) == all ]]

tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
auth=$(printf '%s:%s' "$VDM_PACKAGES_USER" "$VDM_PACKAGES_TOKEN" | base64 -w0)
unset VDM_PACKAGES_USER VDM_PACKAGES_TOKEN
http=(curl -q --proto '=https' -sS --connect-timeout 15 --max-time 120 -w '%{http_code}')
public_download() {
    "${http[@]}" -L --proto-redir '=https' --retry 2 -o "$tmp/anonymous.deb" "$1"
}

for suite in noble resolute; do
    pool="$origin/api/packages/octoleo/debian/pool/$suite/main"
    code=$(public_download "$pool/$file")
    if [[ $code == 404 ]]; then
        # Credentials go only to the configured origin and never into argv.
        code=$(printf 'Authorization: Basic %s\n' "$auth" |
            "${http[@]}" -H @- --upload-file "$file" -o /dev/null "$pool/upload") || code=000
        case "$code" in
            201|409|000|5??) ;;
            *) echo "Upload failed for $suite (HTTP $code)." >&2; exit 1 ;;
        esac
        # Reconcile uncertain results by reading back, without retrying the upload.
        for delay in 0 2 4 8 16; do
            sleep "$delay"
            code=$(public_download "$pool/$file") || code=000
            if [[ $code == 200 ]]; then break; fi
        done
    fi
    [[ $code == 200 ]] || { echo "Package unavailable in $suite (HTTP $code)." >&2; exit 1; }
    cmp "$file" "$tmp/anonymous.deb" || { echo "Different bytes already published in $suite." >&2; exit 1; }
    printf 'Verified %s/%s\n' "$pool" "$file"
done
