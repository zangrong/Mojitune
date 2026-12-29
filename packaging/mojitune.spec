# PyInstaller 打包配置，由 build.sh 调用
import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
datas, binaries, hidden = collect_all("opencc")
datas += [(str(ROOT / "mojitune/static"), "mojitune/static")]
if (ROOT / "mojitune/acoustid.key").is_file():
    datas += [(str(ROOT / "mojitune/acoustid.key"), "mojitune")]

a = Analysis([str(ROOT / "packaging/run.py")], pathex=[str(ROOT)], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter"])
# utf8：Windows 默认编码不是 UTF-8，打包后统一按 UTF-8 读写
exe = EXE(PYZ(a.pure), a.scripts, [("X utf8", None, "OPTION")], exclude_binaries=True, name="Mojitune", console=False, icon=str(ROOT / "packaging/icon.png"))
tools = Tree(str(ROOT / "vendor/bin"), prefix="bin", typecode="BINARY")       # 不参与依赖分析，免得 dll 存两份
coll = COLLECT(exe, a.binaries, a.datas, tools, name="Mojitune")
if sys.platform == "darwin":
    BUNDLE(coll, name="Mojitune.app", icon=str(ROOT / "packaging/icon.png"), bundle_identifier="io.github.mojitune", version=VERSION,
           info_plist={"CFBundleDisplayName": "曲有名 Mojitune", "LSMinimumSystemVersion": "11.0"})
