#!/usr/bin/env bash
# Build one architecture-independent artifact for both Ubuntu suites.
set -euo pipefail
umask 022
cd -- "$(dirname -- "$0")/.."
version=$(<VERSION)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid VERSION" >&2; exit 1; }
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git show -s --format=%ct HEAD 2>/dev/null || stat -c %Y VERSION)}
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
chmod 755 "$root"
make -s install PREFIX=/usr DESTDIR="$root"
mkdir -p "$root/DEBIAN" dist
sed "s/@VERSION@/$version/" packaging/debian/control.in > "$root/DEBIAN/control"
(
    cd "$root"
    find usr -type f -print0 | LC_ALL=C sort -z | xargs -0 md5sum > DEBIAN/md5sums
    find . -exec touch --no-dereference --date="@$SOURCE_DATE_EPOCH" {} +
)
file="octork_${version}_all.deb"
dpkg-deb --build --root-owner-group -Zgzip "$root" "dist/$file"
(cd dist && sha256sum "$file" > SHA256SUMS)
