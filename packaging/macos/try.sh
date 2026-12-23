#!/usr/bin/env bash
# Use the app the way someone who downloaded the .dmg would. Needs VERSION.
set -euo pipefail

mount="$(mktemp -d)"
apps="$(mktemp -d)"
hdiutil attach "dist/Bufkinator-$VERSION-macos.dmg" -mountpoint "$mount" -nobrowse -quiet
ditto "$mount/Bufkinator.app" "$apps/Bufkinator.app"
hdiutil detach "$mount" -quiet || hdiutil detach "$mount" -force -quiet

codesign --verify --deep --strict "$apps/Bufkinator.app"
program="$apps/Bufkinator.app/Contents/MacOS/Bufkinator"
architectures="$(lipo -archs "$program")"
echo "Architectures: $architectures"
[[ "$architectures" == *arm64* && "$architectures" == *x86_64* ]]

# Finder starts apps with little more than this in their environment.
finder=(env -i HOME="$HOME" USER="$USER" TMPDIR="${TMPDIR:-/tmp}" PATH=/usr/bin:/bin:/usr/sbin:/sbin)
[ "$("${finder[@]}" "$program" --version)" = "$VERSION" ]
"${finder[@]}" "$program" search chisel >/dev/null # HTTPS works
if arch -x86_64 /usr/bin/true 2>/dev/null; then
  [ "$("${finder[@]}" arch -x86_64 "$program" --version)" = "$VERSION" ]
  echo "Runs on Intel too"
fi

open -n "$apps/Bufkinator.app"
sleep 10
pgrep -fl "$program" || { echo "The window closed by itself"; exit 1; }
pkill -f "$program"
echo "All good"
