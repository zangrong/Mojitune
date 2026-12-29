"""按声音找重复：同一段录音，即使格式、码率、标签都不同也能认出来。只标记，不删文件。"""
import array
import difflib
import json
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .infer import fold

LOSSLESS = {".flac", ".ape", ".wav", ".wv", ".tta", ".aif", ".aiff"}
SAME = 0.88           # 指纹逐位相同的比例；不相关的两首约 0.5
MAX_GAP = 5           # 时长最多差几秒
_VERSION = re.compile(r"live|remix|mix|伴奏|instrumental|karaoke|backing|demo|演唱会|现场|現場|acoustic|piano|version|版", re.I)


def compute(path):
    r = subprocess.run([shutil.which("fpcalc") or "fpcalc", "-raw", "-length", "120", str(path)], capture_output=True, text=True, errors="replace", timeout=120)
    m = re.search(r"FINGERPRINT=(\S+)", r.stdout)
    d = re.search(r"DURATION=([\d.]+)", r.stdout)
    return (float(d.group(1)) if d else 0.0, array.array("I", (int(x) & 0xFFFFFFFF for x in m.group(1).split(","))).tobytes() if m else b"")


def fill_prints(db, lock, progress=lambda d, t: None):
    with lock:
        rows = db.execute("""SELECT min(root) root,min(path) path,audio_sha256 sha FROM tracks t
                             WHERE NOT EXISTS(SELECT 1 FROM prints p WHERE p.audio_sha256=t.audio_sha256) GROUP BY audio_sha256""").fetchall()
        rows = [db.execute("SELECT root,path,audio_sha256 sha FROM tracks WHERE audio_sha256=?", (r["sha"],)).fetchone() for r in rows]
    with ThreadPoolExecutor(6) as ex:
        for i, (r, v) in enumerate(zip(rows, ex.map(lambda r: compute(Path(r["root"]) / r["path"]), rows)), 1):
            with lock:
                db.execute("INSERT OR REPLACE INTO prints VALUES(?,?,?)", (r["sha"], *v))
                if i % 50 == 0 or i == len(rows):
                    db.commit()
            progress(i, len(rows))


def similarity(a, b, shift=64):
    """a、b 为指纹字节。前后错开至多约 8 秒，取最像的一处。"""
    x, y = int.from_bytes(a, "little"), int.from_bytes(b, "little")
    na, nb, best = len(a) // 4, len(b) // 4, 0.0
    for s in range(-shift, shift + 1):
        n = min(na - max(s, 0), nb - max(-s, 0))
        if n < 40 or n < 0.7 * min(na, nb):
            continue
        mask = (1 << n * 32) - 1
        diff = ((x >> max(s, 0) * 32 ^ y >> max(-s, 0) * 32) & mask).bit_count()
        best = max(best, 1 - diff / (n * 32))
    return best


def pairs(prints):
    """prints: {键: 指纹字节}。返回可能相同的键对，不必两两比较。"""
    index = defaultdict(set)
    for k, raw in prints.items():
        for v in array.array("I", raw):
            if v % 4 == 1:
                index[v].add(k)
    shared = Counter()
    for ks in index.values():
        if 1 < len(ks) <= 30:
            ks = sorted(ks)
            shared.update((ks[i], ks[j]) for i in range(len(ks)) for j in range(i + 1, len(ks)))
    return [p for p, n in shared.items() if n >= 4]


def versions(title):
    return {m.lower() for m in _VERSION.findall(title or "")}


def groups(tracks, prints):
    """tracks: [{id, sha, duration, title}]。返回 [(一组 id, 最低相似度)]。每一首都必须和组里的代表直接相像，不靠间接传递。"""
    by = defaultdict(list)
    for t in tracks:
        by[t["sha"]].append(t)
    good = defaultdict(dict)
    for a, b in pairs({k: v for k, v in prints.items() if k in by and len(v) >= 160}):
        x, y = by[a][0], by[b][0]
        if abs((x["duration"] or 0) - (y["duration"] or 0)) > MAX_GAP or versions(x["title"]) != versions(y["title"]) and x["title"] and y["title"]:
            continue
        s = similarity(prints[a], prints[b])
        if s >= SAME:
            good[a][b] = good[b][a] = s
    out, used = [], set()
    for k in sorted(by, key=lambda k: -len(good[k])):
        if k in used:
            continue
        near = {n: s for n, s in good[k].items() if n not in used}
        ids = [t["id"] for n in (k, *near) for t in by[n]]
        used |= {k, *near}
        if len(ids) > 1:
            out.append((ids, min(near.values(), default=1.0)))
    return out


def quality(t):
    return 2000 if t["ext"] in LOSSLESS else t["bitrate"] or 0


def _conflict(titles):
    """同一种文字却完全不同的歌名，说明有一首标错了；中英文对照不算。"""
    kinds = defaultdict(set)
    for t in titles:
        if t:
            kinds["latin" if re.sub(r"[\W\d_]", "", t).isascii() else "han"].add(re.sub(r"[\W_]", "", fold(t)))
    return any(difflib.SequenceMatcher(None, a, b).ratio() < 0.6 and a not in b and b not in a
               for ts in kinds.values() for a in ts for b in ts)


def merge(db, lock, judge=None):
    """合并待确认的重复歌；已通过的，只在同一首已经输出过时才合并。已经输出过的不改状态，只记下 merged_into，由 export.changes 列给用户。

    judge(一组歌的行) 返回标题正确的那些 id，用来裁定歌名矛盾；返回空就不合并。
    """
    with lock:
        rows = {r["id"]: r for r in db.execute("SELECT * FROM tracks")}
        prints = {r["audio_sha256"]: r["raw"] for r in db.execute("SELECT * FROM prints")}
        exported = {r["track_id"] for r in db.execute("SELECT track_id FROM exports WHERE ok=1 AND undone=0")}
    props = {i: json.loads(r["proposal"] or "{}") for i, r in rows.items()}
    value = lambda i, k: props[i].get(k, {}).get("value", "")
    found = groups([{"id": i, "sha": r["audio_sha256"], "duration": r["duration"], "title": value(i, "title")}
                    for i, r in rows.items() if r["status"] not in ("skipped", "merged")], prints)
    rank = {"high": 3, "mid": 2, "low": 1, "none": 0}
    report = {"merged": 0, "groups": 0, "redundant": [], "better": [], "conflicts": []}
    for ids, score in found:
        trusted = ids
        if _conflict([value(i, "title") for i in ids]):
            trusted = judge([rows[i] for i in ids]) if judge else []
            if not trusted:
                report["conflicts"].append(ids)
                continue
        top = min(max(quality(rows[i]) for i in ids), 320)
        def key(i):
            enough = min(quality(rows[i]), 320) >= 0.8 * top
            return (enough, i in exported, i in trusted, rank[rows[i]["level"]], "album" in props[i],
                    bool(rows[i]["has_cover"] or "cover" in props[i]), quality(rows[i]))
        keep = max(ids, key=key)
        rest = [i for i in ids if i != keep]
        out = [i for i in rest if i in exported]
        report["groups"] += 1
        if keep in exported:
            report["redundant"] += [(i, keep) for i in out]
        elif out:                                   # 换成更好的一份，信息沿用用户通过的那份
            report["better"].append((keep, out))
            if rows[keep]["edited"] != 1:
                props[keep].update({k: dict(v) for k, v in props[out[0]].items() if k != "cover" or not rows[keep]["has_cover"]})
        else:
            _complete(props, rows, keep, [i for i in trusted if i != keep], keep not in trusted)
        with lock:
            if keep not in exported and (rows[keep]["status"] == "pending" or out and rows[keep]["edited"] != 1):
                p = props[keep]
                level = min((p[k]["level"] for k in ("title", "artist")), key=rank.get) if "title" in p and "artist" in p else "none"
                db.execute("UPDATE tracks SET proposal=?,level=?,edited=CASE WHEN edited=1 THEN 1 ELSE 2 END WHERE id=?",
                           (json.dumps(p, ensure_ascii=False), level, keep))
            for i in rest:
                if i in exported:                   # 只作标记，输出过的文件由用户确认后再处理
                    db.execute("UPDATE tracks SET merged_into=? WHERE id=?", (keep, i))
                else:
                    report["merged"] += db.execute("UPDATE tracks SET status='merged',merged_into=? WHERE id=? AND status IN('pending',?)",
                                                   (keep, i, "approved" if keep in exported else "pending")).rowcount
            db.commit()
    return report


def _complete(props, rows, keep, others, wrong_title):
    """从同一录音的其他几首补齐信息。"""
    rank = {"high": 3, "mid": 2, "low": 1}
    p = props[keep]
    others = sorted(others, key=lambda i: (-min((rank[props[i][k]["level"]] for k in ("title", "artist") if k in props[i]), default=0), i))
    for i in others:
        q, why = props[i], f"同一段录音的另一份“{Path(rows[i]['path']).name}”"
        for k in ("title", "artist"):
            if k in q and (k not in p or rank[q[k]["level"]] > rank[p[k]["level"]] or wrong_title and k == "title"):
                p[k] = {**q[k], "basis": why + "：" + q[k]["basis"]}
        wrong_title = False
        if "album" not in p and "album" in q:
            for k in ("album", "track", "year", "albumartist"):
                if k in q:
                    p[k] = {**q[k], "basis": why}
        if not rows[keep]["has_cover"] and "cover" not in p and "cover" in q and q.get("album", {}).get("value") == p.get("album", {}).get("value"):
            p["cover"] = {**q["cover"], "basis": why}
