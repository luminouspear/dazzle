#!/bin/bash
# tools/build-appimage-local.sh — mirror of the CI linux job, runnable
# on any Arch-family Linux box with FUSE. Output:
#   ./dazzle-local-x86_64.AppImage
#
# Used to test the payload (e.g. the Linux audio backend) locally
# before committing to a full CI run. Mirrors the AppDir assembly in
# .github/workflows/build-windows.yml's linux job.
#
# Usage:
#   ./tools/build-appimage-local.sh          # from the repo root
#   ./dazzle-local-x86_64.AppImage           # run the result
#
# Gotchas encoded from CI lessons (EXPORTINGAPPSTRATEGY.md §2.6):
#   - venv MUST use --copies: linuxdeploy dereferences symlinks out
#     from under itself otherwise.
#   - never pre-create AppDir/usr/bin/python3 — linuxdeploy deploys
#     the -e executable itself; a pre-made symlink ENOENTs.
#   - FUSE not installed? linuxdeploy runs via --appimage-extract;
#     the OUTPUT image runs via --appimage-extract-and-run, or just
#     install fuse2 (pacman -S fuse2).

set -euo pipefail

rm -rf build-venv AppDir
python3 -m venv --copies build-venv
./build-venv/bin/pip install -q --upgrade pip
./build-venv/bin/pip install -q -r requirements.txt
./build-venv/bin/pip install -q pillow

mkdir -p AppDir/usr/share/dazzle
cp -r dazzle main.py AppDir/usr/share/dazzle/
# deps land beside the payload; AppRun puts them on PYTHONPATH
./build-venv/bin/pip install -q --target AppDir/usr/share/dazzle/lib \
    $(./build-venv/bin/pip freeze | grep -Ev '^(pip|setuptools|wheel)==')

mkdir -p AppDir/usr/share/applications \
         AppDir/usr/share/icons/hicolor/512x512/apps
cat > dazzle.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=dazzle
Comment=Music visualizer
Exec=dazzle
Icon=dazzle
Categories=AudioVideo;Audio;
EOF
cp dazzle.desktop AppDir/usr/share/applications/dazzle.desktop
./build-venv/bin/python3 - <<'EOF'
from PIL import Image
img = Image.open('dazzle/assets/dazzle_icon.png').convert('RGBA')
img.thumbnail((512, 512), Image.LANCZOS)
canvas = Image.new('RGBA', (512, 512), (0, 0, 0, 0))
canvas.paste(img, ((512 - img.width) // 2, (512 - img.height) // 2), img)
canvas.save('AppDir/usr/share/icons/hicolor/512x512/apps/dazzle.png')
EOF

cat > AppDir/AppRun <<'EOF'
#!/bin/sh
HERE=$(dirname "$(readlink -f "$0")")
export PYTHONPATH="$HERE/usr/share/dazzle/lib${PYTHONPATH:+:$PYTHONPATH}"
exec "$HERE/usr/bin/python3" "$HERE/usr/share/dazzle/main.py" "$@"
EOF
chmod +x AppDir/AppRun

# guards copied from CI: fail early instead of shipping a broken image
test -d AppDir/usr/share/dazzle/lib/numpy \
  || { echo "ERROR: deps missing (numpy absent)"; exit 1; }

mkdir -p tooling && cd tooling
if [ ! -x appimagetool ]; then
  curl -sL -o appimagetool \
    https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  curl -sL -o linuxdeploy \
    https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/linuxdeploy-x86_64.AppImage
  chmod +x appimagetool linuxdeploy
fi
cd ..

# linuxdeploy is itself an AppImage; extract-run avoids needing FUSE.
./tooling/linuxdeploy --appimage-extract >/dev/null
./squashfs-root/AppRun \
  --appdir AppDir \
  -e build-venv/bin/python3 \
  -d AppDir/usr/share/applications/dazzle.desktop \
  -i AppDir/usr/share/icons/hicolor/512x512/apps/dazzle.png \
  --output appimage

test -f AppDir/usr/bin/python3 \
  || { echo "ERROR: linuxdeploy did not deploy python3"; exit 1; }

mv dazzle*-x86_64.AppImage dazzle-local-x86_64.AppImage
echo "Built: dazzle-local-x86_64.AppImage"
