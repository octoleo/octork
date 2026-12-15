#!/usr/bin/env bash
# Install a per-source APT keyring after checking the OctoLeo signing key.
set -euo pipefail
(( EUID == 0 )) || { echo 'Run the APT setup with sudo.' >&2; exit 1; }
source /etc/os-release
case "$ID/$VERSION_ID/$VERSION_CODENAME" in
    ubuntu/24.04/noble|ubuntu/26.04/resolute) ;;
    *) echo "Expected Ubuntu 24.04 or 26.04." >&2; exit 1 ;;
esac
origin=${VDM_PACKAGES_URL:-https://get.vastdevelopmentmethod.com}
origin=${origin%/}
[[ $origin =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { echo 'Invalid package host.' >&2; exit 1; }
feed="$origin/api/packages/octoleo/debian"
cd -- "$(dirname -- "$0")/.."
fingerprint=$(<.github/vdm-apt-fingerprint)
[[ $fingerprint =~ ^[A-F0-9]{40}$ ]]
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export GNUPGHOME="$tmp"
curl -qfsSL --proto '=https' --proto-redir '=https' --retry 3 --max-time 60 "$feed/repository.key" > "$tmp/key"
gpg --batch --import "$tmp/key"
actual=$(gpg --batch --list-keys --with-colons | awk -F: '$1=="pub"{primary=1} $1=="fpr" && primary{print $10;primary=0}')
[[ $actual == "$fingerprint" ]] || { echo "OctoLeo APT fingerprint mismatch." >&2; exit 1; }
gpg --batch --export "$fingerprint" > "$tmp/keyring"
test -s "$tmp/keyring"
ring=/etc/apt/keyrings/vdm-octoleo.gpg
install -Dm644 "$tmp/keyring" "$ring"
cat > "$tmp/octoleo.sources" <<SOURCE
Types: deb
URIs: $feed
Suites: $VERSION_CODENAME
Components: main
Architectures: $(dpkg --print-architecture)
Signed-By: $ring
SOURCE
install -Dm644 "$tmp/octoleo.sources" /etc/apt/sources.list.d/vdm-octoleo.sources
