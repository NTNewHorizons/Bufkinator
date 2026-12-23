#!/usr/bin/env bash
# Install the package on a clean system, use it, and remove it again.
# Run as root, in a container. Needs VERSION, DISPLAY and the repository at /src.
set -euo pipefail
dist=/src/dist

if command -v apt-get >/dev/null; then
  apt-get update -q
  apt-get install -yq "$dist/bufkinator_${VERSION}_amd64.deb"
  remove=(apt-get purge -yq bufkinator)
else
  dnf install -yq "$dist/bufkinator-$VERSION-1.x86_64.rpm"
  remove=(dnf remove -yq bufkinator)
fi

try() { # NAME PROGRAM
  echo "Trying the $1"
  [ "$("$2" --version | tail -n 1)" = "$VERSION" ]
  "$2" search chisel >/dev/null # HTTPS works
  code=0
  timeout 8 "$2" gui || code=$?
  [ "$code" = 124 ] # the window was still open when time ran out
}

try package bufkinator
cp "$dist/Bufkinator-$VERSION-x86_64.AppImage" /tmp/bufkinator.AppImage
chmod +x /tmp/bufkinator.AppImage
APPIMAGE_EXTRACT_AND_RUN=1 try AppImage /tmp/bufkinator.AppImage

"${remove[@]}"
[ ! -e /usr/bin/bufkinator ]
echo "All good"
