import argparse
import json
import multiprocessing
import sys

from . import db as store
from . import desktop


def main():
    multiprocessing.freeze_support()
    for f in (sys.stdout, sys.stderr):
        if f:
            f.reconfigure(encoding="utf-8", errors="replace")      # Windows 重定向时默认编码写不了中文
    desktop.use_bundled_tools()
    p = argparse.ArgumentParser(prog="mojitune", description="曲有名 Mojitune：整理本机老歌")
    p.add_argument("--db", help=f"数据库位置，默认在 {store.DEFAULT.parent}")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("scan", help="扫描音乐文件夹（只读）并给出整理建议")
    s.add_argument("folder")
    u = sub.add_parser("unpack", help="把音乐文件夹里的 zip 解压到另一个文件夹，整轨按 CUE 切成单曲（原压缩包不动）")
    u.add_argument("folder")
    u.add_argument("out")
    sub.add_parser("analyze", help="重新计算整理建议")
    w = sub.add_parser("serve", help="打开操作界面（默认）")
    w.add_argument("--port", type=int, default=8730)
    w.add_argument("--no-open", action="store_true")
    w.add_argument("--window", action="store_true", help="用独立窗口打开，不用浏览器。发布版默认如此")
    a = p.parse_args()
    if a.cmd == "unpack":
        from .unpack import unpack
        for r in unpack(a.folder, a.out):
            print(f"{r['audio']:4d} 首  {r['archive']}  {r['note']}")
        return
    db = store.connect(a.db)
    if a.cmd == "scan":
        from .scan import scan
        print(json.dumps(scan(db, a.folder, lambda d, t: print(f"\r{d}/{t}", end="", file=sys.stderr)),
                         ensure_ascii=False))
    if a.cmd in ("scan", "analyze"):
        from .analyze import analyze
        print(json.dumps(analyze(db), ensure_ascii=False))
    if a.cmd in (None, "serve"):
        from .server import serve
        window = getattr(a, "window", False) or getattr(sys, "frozen", False)
        serve(a.db, getattr(a, "port", 8730), not getattr(a, "no_open", False), window)


if __name__ == "__main__":
    main()
