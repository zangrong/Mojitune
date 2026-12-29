# 随发布包附带的第三方软件

| 软件 | 协议 | 源码 |
|---|---|---|
| FFmpeg（ffmpeg、ffprobe，作为独立程序调用，未修改） | LGPL 2.1 或更高；Windows 版为 LGPL 3 | mac：https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz ；Windows：https://github.com/BtbN/FFmpeg-Builds/releases/tag/autobuild-2026-11-30-12-45 （对应 FFmpeg 提交 b19b76de55） |
| LAME 3.100（编入 ffmpeg） | LGPL 2 | https://lame.sourceforge.io/ |
| Chromaprint 1.6.2（fpcalc，作为独立程序调用，未修改；其中编入 FFmpeg） | LGPL 2.1 | https://github.com/acoustid/chromaprint/tree/v1.6.2 |
| tinytag | MIT | https://github.com/tinytag/tinytag |
| OpenCC | Apache-2.0 | https://github.com/BYVoid/OpenCC |
| Send2Trash | BSD-3-Clause | https://github.com/arsenetar/send2trash |
| pywebview | BSD-3-Clause | https://github.com/r0x0r/pywebview |
| bottle、proxy_tools（pywebview 用到） | MIT | https://github.com/bottlepy/bottle 、https://github.com/jtushman/proxy_tools |
| PyObjC（只在 mac 版） | MIT | https://github.com/ronaldoussoren/pyobjc |
| Python.NET、clr_loader（只在 Windows 版） | MIT | https://github.com/pythonnet/pythonnet |
| Python | PSF | https://www.python.org/ |
| PyInstaller 启动器 | GPL 2，带例外条款，允许打包任何协议的程序 | https://github.com/pyinstaller/pyinstaller |

mac 版 ffmpeg 的编译步骤在本项目的 `packaging/tools.sh`。`bin` 文件夹里的程序可以换成你自己编译的版本。
