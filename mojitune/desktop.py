"""和系统打交道的小事：打包后找到自带的工具，弹出选文件夹的窗口。"""
import os
import subprocess
import sys
from pathlib import Path

KEY_FILE = Path(__file__).parent / "acoustid.key"       # 发布版打包时放进来，仓库里没有


def use_bundled_tools():
    """发布包自带 ffmpeg、ffprobe、fpcalc，优先用它们。"""
    d = Path(getattr(sys, "_MEIPASS", "")) / "bin"
    if getattr(sys, "frozen", False) and d.is_dir():
        os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


def bundled_key():
    return KEY_FILE.read_text().strip() if KEY_FILE.is_file() else ""


_WINDOWS = """
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
$top = New-Object System.Windows.Forms.Form -Property @{TopMost = $true}
$d = New-Object System.Windows.Forms.FolderBrowserDialog
if ($d.ShowDialog($top) -eq 'OK') { $d.SelectedPath }
"""


def pick_folder():
    """返回选中的文件夹，取消则为空。"""
    if sys.platform == "win32":
        cmd = ["powershell", "-NoProfile", "-STA", "-Command", _WINDOWS]
    elif sys.platform == "darwin":
        cmd = ["osascript", "-e", "activate", "-e", 'POSIX path of (choose folder with prompt "选择文件夹")']
    else:
        raise ValueError("这个系统上请直接填写文件夹路径")
    path = subprocess.run(cmd, capture_output=True).stdout.decode("utf-8", "replace").strip()
    return path.rstrip("/") or path
