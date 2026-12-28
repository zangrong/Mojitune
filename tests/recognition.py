"""识别率测试：抽 100 首，统计联网文字查询的命中情况。

用法：python tests/recognition.py 数据库 输出.csv
分层抽样，固定随机种子：华语 50、外语 30、其他 20。每层一半是“已知答案”（标签完整），一半不完整。
已知答案组：隐藏歌手，只拿歌名去查，看查回来的歌手对不对；另外再带歌手查一次，看曲库里有没有。
"""
import csv
import json
import random
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from mojitune import db as store
from mojitune.infer import fold
from mojitune.online import Offline, lookup_text

GROUPS = {"华语": (50, ("华语流行",)), "外语": (30, ("英语", "日韩")), "其他": (20, ("纯音乐", "OST", "Cartoon", "其他"))}


def pick(db):
    rnd, out = random.Random(20261228), []
    for g, (n, tops) in GROUPS.items():
        rows = [r for r in db.execute("SELECT * FROM tracks ORDER BY path") if r["path"].split("/")[0] in tops]
        known, unknown = [], []
        for r in rows:
            p = json.loads(r["proposal"])
            whole = r["level"] == "high" and not r["inferred"] and "title" in p and "artist" in p
            (known if whole else unknown).append(r)
        out += [(g, "已知", r) for r in rnd.sample(known, n // 2)]
        out += [(g, "不完整", r) for r in rnd.sample(unknown, n - n // 2)]
    return out


def report(rows):
    for kind in ("已知", "不完整"):
        for g in [*GROUPS, "合计"]:
            x = [r for r in rows if r["类型"] == kind and g in (r["组"], "合计")]
            n = lambda k, v: sum(r.get(k, "").startswith(v) for r in x)
            print(f"{kind} {g}：{len(x)} 首，命中 {n('结果', '命中')}，疑似 {n('结果', '疑似')}，未命中 {n('结果', '未命中')}，"
                  f"没歌名 {n('结果', '没有')}，网络失败 {n('结果', '网络')}" +
                  (f"；只用歌名盲查：对 {n('盲查', '对')}，错 {n('盲查', '错')}，没查到 {n('盲查', '没')}" if kind == "已知" else ""))


def main(dbfile, csvfile):
    db, lock = store.connect(dbfile), threading.Lock()

    def run(item):
        g, kind, r = item
        p = json.loads(r["proposal"])
        t, a = (p.get(k, {}).get("value", "") for k in ("title", "artist"))
        row = {"组": g, "类型": kind, "文件": r["path"], "歌名": t, "歌手": a, "时长": round(r["duration"] or 0)}
        if not t:
            return {**row, "结果": "没有歌名，只能靠指纹"}
        try:
            hit = lookup_text(db, lock, t, a, r["duration"])
        except Offline as e:
            return {**row, "结果": "网络失败", "依据": str(e)}
        row["结果"] = {"high": "命中", "mid": "疑似"}[hit["level"]] if hit else "未命中"
        if hit:
            row.update({"查到歌名": hit["title"], "查到歌手": hit["artist"], "查到专辑": hit["album"], "依据": hit["basis"]})
        if kind == "已知":
            try:
                blind = lookup_text(db, lock, t, "", r["duration"], countries=("tw",))
            except Offline:
                blind = None
                row["盲查"] = "网络失败"
            if blind:
                x, y = fold(blind["artist"]), fold(a)
                row["盲查"] = "对" if x in y or y in x else "错"
                row["盲查歌手"] = blind["artist"]
            row.setdefault("盲查", "没查到")
        return row

    with ThreadPoolExecutor(8) as ex:
        rows = []
        for r in ex.map(run, pick(db)):
            rows.append(r)
            print(len(rows), r["结果"], r["歌名"], r["歌手"], flush=True)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(csvfile, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(rows)
    report(rows)


if __name__ == "__main__":
    main(*sys.argv[1:])
