#!/usr/bin/env bash
# Pack dist/Bufkinator (made by PyInstaller) as .deb, .rpm and AppImage, into dist/.
# Usage, from the repository: VERSION=1.0.0 bash packaging/linux/build.sh
set -euo pipefail
: "${VERSION:?}"
export VERSION

tools="$(mktemp -d)"
trap 'rm -rf "$tools"' EXIT

fetch() { # URL SHA256 FILE
  curl -fsSL --retry 3 -o "$tools/$3" "$1"
  echo "$2  $tools/$3" | sha256sum --check --quiet
}
fetch https://github.com/goreleaser/nfpm/releases/download/v2.49.2/nfpm_2.49.2_Linux_x86_64.tar.gz \
  494554fc9105c0bcea5c5e8e6cb9b4ac155ff5b22f27501c9e9e8d8803ca1c15 nfpm.tar.gz
fetch https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage \
  ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0 appimagetool
fetch https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 \
  2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d runtime

tar -xzf "$tools/nfpm.tar.gz" -C "$tools" nfpm
for format in deb rpm; do
  "$tools/nfpm" package --config packaging/linux/nfpm.yaml --packager "$format" --target dist/
done

app="$tools/AppDir"
install -D -m 755 dist/Bufkinator "$app/usr/bin/bufkinator"
install -m 644 packaging/linux/bufkinator.desktop packaging/linux/bufkinator.png "$app/"
ln -s usr/bin/bufkinator "$app/AppRun"
chmod +x "$tools/appimagetool"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$tools/appimagetool" --runtime-file "$tools/runtime" \
  "$app" "dist/Bufkinator-$VERSION-x86_64.AppImage"
