#!/bin/bash
# 打包成解压就能用的 zip，放在 dist/。先运行 tools.sh。用法：build.sh 平台名（windows-x64、mac-arm64、mac-intel）
set -euo pipefail
cd "$(dirname "$0")/.."
name="Mojitune-$(uv version --short)-$1"

uv run --with pyinstaller==6.22.3 pyinstaller --noconfirm --log-level WARN --workpath build --distpath build/dist packaging/mojitune.spec

out="dist/$name"
rm -rf "$out" "$out.zip"
mkdir -p "$out/licenses"
if [ "$(uname)" = Darwin ]; then
  ditto build/dist/Mojitune.app "$out/Mojitune.app"
  codesign --verify --deep --strict "$out/Mojitune.app"
  cp packaging/先看我-mac.txt "$out/先看我.txt"
else
  cp -r build/dist/Mojitune/. "$out/"
  cp packaging/先看我-windows.txt "$out/先看我.txt"
fi
cp LICENSE "$out/licenses/Mojitune-MIT.txt"
cp packaging/THIRD-PARTY.md vendor/licenses/* "$out/licenses/"
uv run python -c '
import importlib.metadata as m, pathlib, shutil, sys
for p in ("tinytag", "opencc", "send2trash"):
    f = next(f for f in m.files(p) if f.name == "LICENSE")
    shutil.copy(f.locate(), pathlib.Path(sys.argv[1]) / f"{p}-LICENSE.txt")
' "$out/licenses"

if [ "$(uname)" = Darwin ]; then
  ditto -c -k --norsrc --keepParent "$out" "$out.zip"
else
  (cd dist && 7z a -tzip -mcu=on "$name.zip" "$name" >/dev/null)
fi
ls -lh "$out.zip"
