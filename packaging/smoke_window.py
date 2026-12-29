"""不带参数双击时走的路：开独立窗口，页面加载好，再打开一次只会叫出已有的窗口，然后退出。"""
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

exe, tmp = sys.argv[1], Path(sys.argv[2])
home = tmp / "home"
home.mkdir()
env = {**os.environ, "HOME": str(home), "APPDATA": str(home), "PATH": r"C:\Windows\System32;C:\Windows" if os.name == "nt" else "/usr/bin:/bin"}
p = subprocess.Popen([exe], env=env)


def log():
    f = next(home.rglob("log.txt"), None)
    return f.read_text(encoding="utf-8") if f else ""


def post(path):
    req = urllib.request.Request(url + path, b"{}", {"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=20).close()


try:
    for _ in range(120):
        if "窗口已打开" in log():
            break
        assert p.poll() is None, "程序退出了：" + log()
        time.sleep(0.5)
    else:
        raise SystemExit("窗口没打开：" + log())
    url = next(w for w in log().split() if w.startswith("http"))
    if ":8730/" in url:
        assert subprocess.run([exe], env=env, timeout=60).returncode == 0
    assert p.poll() is None
    post("api/quit")
    assert p.wait(20) == 0, p.returncode
    print("独立窗口可用")
finally:
    if p.poll() is None:
        p.kill()
    print(log())
