#!/bin/bash
# 把打好的 zip 解压到新文件夹，用里面的程序实际跑一遍：扫描、通过、输出、直接处理、移到废纸篓、退出。用法：smoke.sh 平台名
set -euo pipefail
cd "$(dirname "$0")/.."
name="Mojitune-$(uv version --short)-$1"
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
if [ "$(uname)" = Darwin ]; then
  ditto -x -k "dist/$name.zip" "$t"
  exe="$t/$name/Mojitune.app/Contents/MacOS/Mojitune"
else
  7z x -y "-o$(cygpath -m "$t")" "dist/$name.zip" >/dev/null
  t=$(cygpath -m "$t")
  exe="$t/$name/Mojitune.exe"
fi
# 不让程序找到系统里装的 ffmpeg，确认用的是自带的
uv run python packaging/smoke.py "$exe" "$t"
uv run python packaging/smoke_window.py "$exe" "$t"
