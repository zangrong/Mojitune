#!/bin/bash
# 准备发布包里自带的 ffmpeg、ffprobe、fpcalc，放到 vendor/bin。版本和校验值都写死，换版本时一起改。
# ffmpeg 一律用 LGPL 版：mac 从源码编译，Windows 用 BtbN 编好的。
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p vendor/bin vendor/licenses vendor/src
cd vendor/src

FFMPEG=9.1 LAME=3.100 CHROMAPRINT=1.6.2

sha=$(command -v sha256sum || echo "shasum -a 256")      # Windows 只有前者，旧 mac 只有后者

get() {     # 网址 sha256 → 当前文件夹里的文件
  local f="${1##*/}"
  [ -f "$f" ] || curl -fsSL --retry 6 --retry-delay 15 --retry-all-errors -o "$f" "$1"
  echo "$2  $f" | $sha -c - >&2
}

fpcalc() {  # 平台名 扩展名 sha256
  local n="chromaprint-fpcalc-$CHROMAPRINT-$1"
  get "https://github.com/acoustid/chromaprint/releases/download/v$CHROMAPRINT/$n.$2" "$3"
  if [ "$2" = zip ]; then 7z x -y "$n.zip" >/dev/null; else tar xf "$n.tar.gz"; fi
  cp "$n"/fpcalc* ../bin/
}

case "$(uname -s)-$(uname -m)" in
Darwin-*)
  if [ "$(uname -m)" = arm64 ]; then
    fpcalc macos-arm64 tar.gz f3bc56cb42d89a01237bb3f3629329e4ec75f7c1b0217acf6e9bf952ac47979b
  else
    fpcalc macos-x86_64 tar.gz 5f7b21964163e9e1719ca76d89e71873e2bdba87e9c01d1bcb06da67132da2bb
  fi
  export MACOSX_DEPLOYMENT_TARGET=11.0
  jobs=$(sysctl -n hw.ncpu)
  get "https://downloads.sourceforge.net/project/lame/lame/$LAME/lame-$LAME.tar.gz" ddfe36cab873794038ae2c1210557ad34857a4b6bdc515785d1da9e175b1da1e
  get "https://ffmpeg.org/releases/ffmpeg-$FFMPEG.tar.xz" 1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
  tar xf "lame-$LAME.tar.gz"; tar xf "ffmpeg-$FFMPEG.tar.xz"
  prefix="$PWD/lame"
  (cd "lame-$LAME"
   sed -i '' '/lame_init_old/d' include/libmp3lame.sym      # 这个符号早就没有了，留着会链接失败
   ./configure --prefix="$prefix" --disable-shared --enable-static --disable-frontend --disable-dependency-tracking >/dev/null
   make -j"$jobs" >/dev/null 2>&1 && make install >/dev/null)
  (cd "ffmpeg-$FFMPEG"
   # 只处理声音，汇编优化可有可无，省掉 nasm
   ./configure --disable-autodetect --disable-doc --disable-ffplay --disable-network --disable-debug --disable-x86asm \
     --enable-zlib --enable-libmp3lame --extra-cflags="-I$prefix/include" --extra-ldflags="-L$prefix/lib" >/dev/null
   make -j"$jobs" >/dev/null 2>&1
   cp ffmpeg ffprobe ../../bin/)
  cp "ffmpeg-$FFMPEG/COPYING.LGPLv2.1" ../licenses/FFmpeg-LGPL-2.1.txt
  cp "lame-$LAME/COPYING" ../licenses/LAME-LGPL-2.txt
  ;;
MINGW*|MSYS*)
  fpcalc windows-x86_64 zip b74369726676670af3ab0eadff45f960cf969fdf4a87a971ba37eaf8d530e874
  n=ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1
  # BtbN 每月最后一天的版本会长期保留，平时的只留两周
  get "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/$n.zip" 6a8af335105d39a89a4314b03d913e5e2d37a54301ba3c88e9d4a02b04fdced7
  7z x -y "$n.zip" >/dev/null
  cp "$n"/bin/{ffmpeg.exe,ffprobe.exe,*.dll} ../bin/
  cp "$n/LICENSE.txt" ../licenses/FFmpeg-LICENSE.txt
  ;;
*) echo "不支持的系统" >&2; exit 1 ;;
esac

cd ../bin
./ffmpeg -version | grep -q -- --enable-gpl && { echo "ffmpeg 是 GPL 版，不能带" >&2; exit 1; }
./ffmpeg -hide_banner -encoders | grep -q libmp3lame
./fpcalc -version
ls -la
