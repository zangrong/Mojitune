import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

exe, tmp = sys.argv[1], Path(sys.argv[2])
PORT = 18799
src = tmp / "老歌" / "王菲"
src.mkdir(parents=True)
bin_ = next(p for p in Path(exe).parents[1 if sys.platform == "darwin" else 0].rglob("bin") if p.is_dir())
ffmpeg = str(next(bin_.glob("ffmpeg*")))
for name, freq in (("红豆.mp3", 440), ("闷.wma", 700)):
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=4", "-metadata", f"title={name[:-4]}",
                    "-metadata", "artist=王菲", str(src / name)], check=True)
env = {**os.environ, "PATH": r"C:\Windows\System32;C:\Windows" if os.name == "nt" else "/usr/bin:/bin"}
p = subprocess.Popen([exe, "--db", str(tmp / "库.db"), "serve", "--port", str(PORT), "--no-open"], env=env)


def call(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r) if r.headers["Content-Type"].startswith("application/json") else r


def job(path, body):
    call(path, body)
    while (j := call("/api/job"))["running"]:
        time.sleep(0.2)
    assert not j.get("error"), j
    print(path, json.dumps(j["result"], ensure_ascii=False), flush=True)
    return j["result"]


try:
    for _ in range(120):
        try:
            call("/api/job")
            break
        except OSError:
            assert p.poll() is None, "程序没起来"
            time.sleep(0.5)
    assert call("/static/app.js").headers["Content-Type"].startswith("text/javascript")
    assert job("/api/scan", {"folder": str(src.parent)})["audio"] == 2
    assert call("/api/status", {"status": "approved", "ids": [1, 2]})["changed"] == 2
    out = tmp / "输出"
    r = job("/api/export", {"folder": str(out)})
    assert (r["ok"], r["failed"]) == (2, 0) and len(list(out.rglob("*.mp3"))) == 2
    job("/api/undo", {"run": r["run"]})                       # 用到系统的废纸篓、回收站
    assert not list(out.rglob("*.mp3"))
    r = job("/api/here", {"confirm": True})
    assert (r["ok"], r["failed"]) == (2, 0) and sorted(f.name for f in src.iterdir()) == ["红豆.mp3", "闷.mp3"]
    job("/api/merge", {})                                    # 用到 fpcalc
    call("/api/quit", {})
    assert p.wait(20) == 0
    print("打包的程序可用")
finally:
    if p.poll() is None:
        p.kill()
