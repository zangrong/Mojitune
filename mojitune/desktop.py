"""和系统打交道的小事：独立窗口，打包后找到自带的工具，弹出选文件夹的窗口。"""
import os
import subprocess
import sys
import threading
import traceback
from pathlib import Path

KEY_FILE = Path(__file__).parent / "acoustid.key"       # 发布版打包时放进来，仓库里没有


def use_bundled_tools():
    """发布包自带 ffmpeg、ffprobe、fpcalc，优先用它们。"""
    d = Path(getattr(sys, "_MEIPASS", "")) / "bin"
    if getattr(sys, "frozen", False) and d.is_dir():
        os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


class _NoConsole(subprocess.Popen):
    """窗口程序调用 ffmpeg 等时，不让 Windows 每次弹一个黑框。"""
    def __init__(self, *a, **k):
        k.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
        super().__init__(*a, **k)


def open_window(app, url, log):
    """用系统自带的网页内核开一个独立窗口，关掉才返回。打不开返回 False。"""
    if getattr(sys, "frozen", False):           # 打包后没有终端，输出写到日志
        sys.stdout = sys.stderr = open(log, "w", encoding="utf-8", buffering=1)
    if sys.platform == "win32":
        subprocess.Popen = _NoConsole
    try:
        import webview
        if sys.platform == "win32":
            from webview.platforms.winforms import is_chromium
            if not is_chromium:                 # 没装 WebView2 时它会改用 IE 内核，页面跑不了
                raise RuntimeError("没有 WebView2")
        screen = webview.screens[0]             # 小屏幕放不下默认大小，直接最大化
        w = webview.create_window("曲有名 Mojitune", url + "?window", width=1280, height=820, min_size=(860, 560), text_select=True,
                                  maximized=screen.width < 1400 or screen.height < 900)

        def closing():
            if app.job["running"]:
                threading.Thread(target=w.evaluate_js, args=("toast('还在处理，等它结束或先点停止，再关窗口')",)).start()
                return False

        def pick():
            r = w.create_file_dialog(webview.FileDialog.FOLDER)
            return r[0] if r else ""
        w.events.closing += closing
        w.events.loaded += lambda: print("窗口已打开", url, flush=True)
        app.quit, app.pick, app.show = w.destroy, pick, lambda: (w.restore(), w.show())
        menu = {"about": "关于", "services": "服务", "view": "显示", "edit": "编辑", "hide": "隐藏", "hideOthers": "隐藏其他", "showAll": "全部显示",
                "quit": "退出", "fullscreen": "进入全屏", "cut": "剪切", "copy": "拷贝", "paste": "粘贴", "selectAll": "全选"}
        webview.start(localization={f"cocoa.menu.{k}": v for k, v in menu.items()})
        return True
    except Exception:
        traceback.print_exc()
        return False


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
