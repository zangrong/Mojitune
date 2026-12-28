"""路径推断准确率：拿标签完整的歌，假装标签是空的，只看路径推断，再和标签比。

用法：python tests/inference_accuracy.py 数据库
推断某首歌时，认歌手的名单里不算它自己的标签，避免自己证明自己。
"""
import collections
import json
import sys

from mojitune import db as store
from mojitune.analyze import fix_tags, propose
from mojitune.infer import Known, clean, fold, learn_ad_names


def main(dbfile):
    rows = store.connect(dbfile).execute("SELECT * FROM tracks").fetchall()
    common = frozenset(c for r in rows for c in r["path"] if ord(c) >= 0x3400)
    fixed = {r["id"]: fix_tags(json.loads(r["tags"]), r["path"], common)[0] for r in rows}
    ads = learn_ad_names(v[0] for f in fixed.values() for v in f.values())
    artists = {i: clean(f["artist"][0], ads)[0] for i, f in fixed.items() if "artist" in f}
    known = Known(artists.values())
    result, wrong = collections.Counter(), []
    for r in rows:
        f = fixed[r["id"]]
        truth, *_ = propose(r["path"], f, known, ads)
        if not ("title" in truth and "artist" in truth and "title" in f and "artist" in f):
            continue
        k = fold(artists[r["id"]])
        known.count[k] -= 1
        saved = known.names.pop(k, None) if known.count[k] < 2 else None
        guess, level, _ = propose(r["path"], {}, known, ads)
        known.count[k] += 1
        if saved:
            known.names[k] = saved
        for field in ("title", "artist"):
            if field not in guess:
                result[field, "空着"] += 1
                continue
            a, b = fold(guess[field]["value"]), fold(truth[field]["value"])
            ok = a in b or b in a
            result[field, guess[field]["level"], "对" if ok else "不同"] += 1
            if not ok and guess[field]["level"] == "high":
                wrong.append((field, guess[field]["value"], truth[field]["value"], r["path"]))
    for f in ("title", "artist"):
        for lv in ("high", "mid", "low"):
            y, n = result[f, lv, "对"], result[f, lv, "不同"]
            if y + n:
                print(f"{f:7}{lv:5} 推断 {y + n:4} 首，与标签一致 {y / (y + n):.1%}")
        print(f"{f:7}空着  {result[f, '空着']} 首")
    print("\n把握高却和标签不同的例子（推断 / 标签 / 文件）：")
    for w in wrong[::max(1, len(wrong) // 24)]:
        print("  ", *w, sep=" | ")


if __name__ == "__main__":
    main(sys.argv[1])
