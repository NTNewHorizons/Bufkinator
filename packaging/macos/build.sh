#!/usr/bin/env bash
# Pack dist/Bufkinator.app (made by PyInstaller) as a .dmg to drag it to Applications from.
# Usage, from the repository: VERSION=1.0.0 bash packaging/macos/build.sh
set -euo pipefail
: "${VERSION:?}"

folder="$(mktemp -d)"
trap 'rm -rf "$folder"' EXIT
ditto dist/Bufkinator.app "$folder/Bufkinator.app"
ln -s /Applications "$folder/Applications"

# hdiutil now and then fails with "Resource busy" on build machines.
for attempt in 1 2 3 4 5; do
  if hdiutil create -volname Bufkinator -srcfolder "$folder" -format UDZO -ov "dist/Bufkinator-$VERSION-macos.dmg"; then
    exit 0
  fi
  sleep $((attempt * 3))
done
exit 1
