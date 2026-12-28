"""声音指纹识别率：python tests/fingerprint_rate.py 数据库 输出.csv（key 从数据库设置里读）

已知组：标签完整的歌，看指纹查到的歌名对不对。未识别组：缺歌名或歌手的歌，看能查到多少。
"""
import collections
import csv
import json
import random
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mojitune import db as store
from mojitune.online import Offline, _core, _same_artist, lookup_audio


def main(dbfile, out):
    db, lock, rnd = store.connect(dbfile or None), threading.Lock(), random.Random(20261228)
    key = store.setting(db, "acoustid_key")
    rows = db.execute("SELECT * FROM tracks ORDER BY path").fetchall()
    known = [r for r in rows if r["level"] == "high" and not r["inferred"]]
    none = [r for r in rows if r["level"] == "none"]
    jobs = [("已知", r) for r in rnd.sample(known, 60)] + [("未识别", r) for r in rnd.sample(none, 90)]

    def run(job):
        kind, r = job
        p = json.loads(r["proposal"])
        t, a = (p.get(k, {}).get("value", "") for k in ("title", "artist"))
        try:
            h = lookup_audio(db, lock, str(Path(r["root"]) / r["path"]), r["audio_sha256"], key)
        except Offline as e:
            return [kind, "网络失败", r["path"], t, a, "", "", str(e)]
        except Exception as e:
            return [kind, "指纹失败", r["path"], t, a, "", "", str(e)[:100]]
        if not h:
            return [kind, "没查到", r["path"], t, a, "", "", ""]
        res = "查到（把握" + {"high": "高", "mid": "中"}[h["level"]] + "）"
        if kind == "已知":
            res += "歌名" + ("对" if _core(t) in _core(h["title"]) or _core(h["title"]) in _core(t) else "不同")
            res += "歌手" + ("对" if _same_artist(a, h["artist"]) else "不同")
        return [kind, res, r["path"], t, a, h["title"], h["artist"], h["basis"]]

    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(run, jobs))
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows([["组", "结果", "文件", "歌名", "歌手", "查到歌名", "查到歌手", "依据"], *res])
    for k, n in sorted(collections.Counter((x[0], x[1]) for x in res).items()):
        print(*k, n)
    print(collections.Counter(("/".join(x[2].split("/")[:3]), x[1]) for x in res if x[0] == "未识别").most_common(14))
    for x in res:
        if "不同" in x[1] or x[0] == "未识别" and x[1].startswith("查到"):
            print(x[1], x[2][-45:], "|", x[3], "/", x[4], "→", x[5], "/", x[6], "|", x[7])
    print({x[7] for x in res if "失败" in x[1]})


if __name__ == "__main__":
    main(*sys.argv[1:])
