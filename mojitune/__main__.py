import argparse
import json
import sys

from . import db as store


def main():
    p = argparse.ArgumentParser(prog="mojitune", description="曲有名 Mojitune：整理本机老歌")
    p.add_argument("--db", help="数据库位置，默认在 ~/Library/Application Support/Mojitune")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("scan", help="扫描音乐文件夹（只读）并给出整理建议")
    s.add_argument("folder")
    u = sub.add_parser("unpack", help="把音乐文件夹里的 rar/zip/7z 解压到另一个文件夹，整轨按 CUE 切成单曲（原压缩包不动）")
    u.add_argument("folder")
    u.add_argument("out")
    sub.add_parser("analyze", help="重新计算整理建议")
    w = sub.add_parser("serve", help="打开网页界面（默认）")
    w.add_argument("--port", type=int, default=8730)
    w.add_argument("--no-open", action="store_true")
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
        serve(a.db, getattr(a, "port", 8730), not getattr(a, "no_open", False))


if __name__ == "__main__":
    main()
