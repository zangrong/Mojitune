"""第 2、3、5 步：修乱码、推断、去重。全部在本地算，只写数据库里的建议。"""
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import classical, pairs, tracklist
from .infer import Known, clean, fold, folder_artist, is_code, is_placeholder, learn_ad_names, parse_name, suspect, tidy_album, tidy_title
from .mojibake import LABELS, is_junk, repair, undo_double

FIELDS = ("title", "artist", "album", "albumartist", "track", "year")
TEXT = FIELDS[:4]
RANK = {"high": 3, "mid": 2, "low": 1, "none": 0}


def fix_tags(tags, path, common):
    """返回 {字段: (值, 依据, 把握)}，以及是否修过乱码。"""
    out, repaired = {}, False
    text = {k: tags[k] for k in TEXT if tags.get(k)}
    for k in list(text):
        if is_junk(text[k]):
            fixed = undo_double(text[k])
            rest = re.sub(r"[\x00-\x1f\ue000-\uf8ff\ufffd]+$", "", text[k]).strip()
            if not fixed and len(rest) >= 2 and not is_junk(rest):      # 只是结尾多了个坏字符
                text[k] = rest
                continue
            if fixed:
                out[k] = (fixed, "乱码还原：Big5 曾被误当 GBK 转存，倒着转回", "mid")
                repaired = True
            del text[k]
    r = repair(text, path, common)
    for k, v in text.items():
        if r and k in r.fields:
            why = f"乱码还原（{LABELS[r.encoding]}）"
            if r.in_path:
                why += "，文件路径里也有同样的字"
            if r.truncated:
                why += "，结尾被截断过"
            out[k] = (r.fields[k], why, "high" if r.confident else "mid")
            repaired = True
        else:
            out[k] = (v, "原标签", "high")
    for k in ("track", "year"):
        v = str(tags.get(k, "")).split("/")[0].strip()
        v = v[:4] if k == "year" else v.lstrip("0")
        if v.isdigit() and (k == "track" and int(v) < 200 or k == "year" and 1900 < int(v) < 2100):
            out[k] = (v, "原标签", "high")
    return out, repaired


def propose(path, fixed, known, ad_names, listed=None, group=None, ads=()):
    parts = Path(path).parts[:-1]
    if group:
        text = {k: clean(v[0], ad_names)[0] for k, v in fixed.items() if k in TEXT}
        a, b, t = (fold(x) for x in (text.get("artist"), group.get("artist", ("",))[0], group.get("title", ("",))[0]))
        if a and a == t and b:                      # 标签里的歌手是文件名的另一边：听标签的
            group, a, b = {**group, "artist": group["title"], "title": group["artist"]}, a, t
        bad = pairs.bad_tags(text, {k: v[0] for k, v in group.items()}, ads)
        if a and a == b:
            group = {k: (v, why + "，和标签一致", "high") if k in ("title", "artist") else (v, why, lv) for k, (v, why, lv) in group.items()}
        if "artist" in group:
            bad |= set(suspect(text.get("title"), text.get("artist"))) & set(group)
        fixed = {k: v for k, v in fixed.items() if k not in bad}
    fields = {}
    for k, (v, why, level) in fixed.items():
        if k in TEXT:
            if "??" in v:                           # 转存时丢了字，只剩没坏的那段
                v, why, level = max(re.split(r"\?+\d*", v), key=len).strip(), why + "，去掉了丢失的字", "mid"
            c, had_ad = clean(v, ad_names)
            if had_ad:
                why += "，去掉了广告"
            if is_placeholder(c):
                continue
            v = c
        fields[k] = (v, why, level)
    if "title" in fields:
        v, why, level = fields["title"]
        t = tidy_title(v, fields.get("artist", ("",))[0], known)
        if is_code(t) and t.isascii() and not t.isdigit():
            del fields["title"]                    # 歌名写成 youlin27.mp3 这种编号
        elif t != v:
            fields["title"] = (t, why + f"，去掉了多余部分（原为“{v}”）", level)
    if "album" in fields:
        v, why, level = fields["album"]
        fields["album"] = (tidy_album(v, fields.get("track", (None,))[0]), why, level)
    name = group or parse_name(Path(path).stem, parts, known, ad_names)
    inferred = False
    for k in ("title", "artist", "track", "album"):
        if k not in fields and k in name:
            fields[k] = name[k]
            inferred = inferred or k in ("title", "artist")
        elif k == "title" and k in fields and k in name and fields[k][2] != "high" \
                and fold(fields[k][0]) == fold(name[k][0]):
            fields[k] = (fields[k][0], fields[k][1] + "，和文件名一致", "high")
    if listed and "title" not in fields:
        n, d = listed
        why = f"曲目单“{d['file'].name}”第 {n} 首"
        fields["title"], inferred = (d["tracks"][n], why, "high"), True
        fields.setdefault("track", (str(n), why, "high"))
        if d["album"]:
            fields.setdefault("album", (d["album"], why, "mid"))
        if "artist" not in fields and (a := tracklist.artist_of(d, known)):
            fields["artist"] = (a[0], f"曲目单“{d['file'].name}”", a[1])
    fa = None if group else folder_artist(parts, known)
    if fa and ("artist" not in fields or fields["artist"][2] == "low" and fa[2] == "high"):
        fields["artist"] = fa
        inferred = True
    # 标签和路径说法不一致时，不当作有把握
    if fa and fa[2] == "high" and "artist" in fields and fields["artist"][1] != fa[1]:
        a, b = fold(fields["artist"][0]), fold(fa[0])
        if a and b and a not in b and b not in a:
            fields["artist"] = (fields["artist"][0], fields["artist"][1] + f"；但目录写的是“{fa[0]}”", "mid")
    if group and all(k in fields and k in group for k in ("title", "artist")):
        pair = [(fold(fields[k][0]), fold(group[k][0])) for k in ("title", "artist")]
        if not any(a in b or b in a for a, b in pair):      # 歌名、歌手都对不上，不知道该信谁
            for k in ("title", "artist"):
                fields[k] = (fields[k][0], fields[k][1] + f"；但文件名写的是“{group[k][0]}”", "mid")
    if "title" in fields and "artist" in fields:
        level = min((fields[k][2] for k in ("title", "artist")), key=RANK.get)
    else:
        level = "none"
    return ({k: {"value": v, "basis": b, "level": lv} for k, (v, b, lv) in fields.items()}, level, inferred)


def doubt(p):
    """把看着不对的原标签降为把握低，等指纹或人来定。返回可疑字段。已经由别的来源核实过的不算。"""
    value = lambda k: p.get(k, {}).get("value", "")
    sure = lambda k: re.search("指纹|联网|曲目单|手动|iTunes|MusicBrainz", p[k]["basis"])
    bad = {k: why for k, why in suspect(value("title"), value("artist")).items() if not sure(k)}
    for k, why in bad.items():
        if p[k]["level"] != "low":
            p[k] = {**p[k], "level": "low", "basis": f"{p[k]['basis']}（{why}）"}
    return bad


def compilations(db, statuses=("pending",)):
    """同一文件夹、同一专辑名却有 4 个以上不同歌手，是合辑：专辑歌手写“群星”，输出时放在一起。"""
    groups = defaultdict(list)
    for r in db.execute(f"SELECT id,root,path,proposal,status FROM tracks WHERE status IN({','.join('?' * len(statuses))})", statuses):
        p = json.loads(r["proposal"] or "{}")
        if "album" in p and "artist" in p:
            groups[r["root"], str(Path(r["path"]).parent), fold(p["album"]["value"])].append((r["id"], p))
    n = 0
    for g in groups.values():
        if len({fold(p["artist"]["value"]) for _, p in g}) >= 4:
            for i, p in g:
                if "albumartist" not in p:
                    p["albumartist"] = {"value": "群星", "basis": "同一张专辑里有多位歌手", "level": "high"}
                    db.execute("UPDATE tracks SET proposal=? WHERE id=?", (json.dumps(p, ensure_ascii=False), i))
                    n += 1
    db.commit()
    return n


def group_duplicates(rows, proposals):
    """exact：去掉标签后音频完全相同。similar：同歌名同歌手，只提示。"""
    audio, song = defaultdict(list), defaultdict(list)
    for r in rows:
        audio[r["audio_sha256"]].append(r["id"])
        p = proposals[r["id"]]
        if "title" in p and "artist" in p:
            song[fold(p["title"]["value"]) + "|" + fold(p["artist"]["value"])].append(r["id"])
    exact = {i: k[:16] for k, ids in audio.items() if len(ids) > 1 for i in ids}
    similar = {i: k for k, ids in song.items() if len(ids) > 1 for i in ids}
    return exact, similar


def unify_case(db, statuses=("pending",)):
    """只差大小写的歌手名统一成曲库里最常见的写法。手动改过的不动。返回 {(旧, 新): 首数}。"""
    rows = [(r, json.loads(r["proposal"] or "{}")) for r in db.execute("SELECT id,proposal,status,edited FROM tracks")]
    count = defaultdict(Counter)
    for _, p in rows:
        for k in ("artist", "albumartist"):
            if k in p:
                count[p[k]["value"].lower()][p[k]["value"]] += 1
    # 次数相同时，优先大小写混合的写法（Eagles 胜过 EAGLES、eagles）
    best = {k: max(c, key=lambda v: (c[v], v != v.upper() and v != v.lower(), v)) for k, c in count.items() if len(c) > 1}
    changed = Counter()
    for r, p in rows:
        hit = False
        for k in ("artist", "albumartist"):
            old = p.get(k, {}).get("value", "")
            new = best.get(old.lower(), old)
            if new != old and r["status"] in statuses and r["edited"] != 1:
                p[k] = {**p[k], "value": new, "basis": p[k]["basis"] + f"，大小写统一（原为“{old}”）"}
                changed[old, new] += 1
                hit = True
        if hit:
            db.execute("UPDATE tracks SET proposal=? WHERE id=?", (json.dumps(p, ensure_ascii=False), r["id"]))
    db.commit()
    return changed


def analyze(db, library=()):
    """library: 输出文件夹里已有的歌手名，拿来认这一批的文件名。"""
    rows = db.execute("SELECT * FROM tracks ORDER BY path").fetchall()
    common = frozenset(c for r in rows for c in r["path"] if ord(c) >= 0x3400)
    fixed = {r["id"]: fix_tags(json.loads(r["tags"]), r["path"], common) for r in rows}
    ad_names = learn_ad_names(f[k][0] for f, _ in fixed.values() for k in TEXT if k in f)
    known = Known((clean(f["artist"][0], ad_names)[0] for f, _ in fixed.values() if "artist" in f), library)
    lists = {root: tracklist.find(root, tracklist.JUNK) for root in {r["root"] for r in rows} if Path(root).is_dir()}
    groups = {}
    for root in {r["root"] for r in rows}:
        here = [r for r in rows if r["root"] == root]
        by_folder = {d: folder_artist(d.parts, known) for d in {Path(r["path"]).parent for r in here}}
        alone = [(r["id"], r["path"]) for r in here if (by_folder[Path(r["path"]).parent] or ("", "", ""))[2] != "high"]      # 目录已经是歌手的不用拆
        groups |= pairs.read(alone, known, ad_names)
        groups |= classical.read([(r["id"], r["path"], fixed[r["id"]][0].get("artist", (None,))[0]) for r in here])
    shared = defaultdict(set)                       # 同一个歌名标签用在好几首不同的歌上，是广告
    for i, g in groups.items():
        if "title" in g and "title" in fixed[i][0]:
            shared[clean(fixed[i][0]["title"][0], ad_names)[0]].add(fold(g["title"][0]))
    ads = {t for t, names in shared.items() if len(names) >= 5}
    proposals, stats = {}, defaultdict(int)
    for r in rows:
        if r["edited"] or r["status"] != "pending" and r["proposal"]:      # 改过、联网补过、已通过的不覆盖
            proposals[r["id"]] = json.loads(r["proposal"])
            continue
        f, repaired = fixed[r["id"]]
        p, level, inferred = propose(r["path"], f, known, ad_names,
                                            tracklist.lookup(lists.get(r["root"], {}), Path(r["root"]) / r["path"]), groups.get(r["id"]), ads)
        if doubt(p) and "title" in p and "artist" in p:
            level = "low"
        proposals[r["id"]] = p
        stats[level] += 1
        stats["repaired"] += repaired
        stats["inferred"] += inferred
        db.execute("UPDATE tracks SET proposal=?,level=?,repaired=?,inferred=? WHERE id=?",
                   (json.dumps(p, ensure_ascii=False), level, repaired, inferred, r["id"]))
    exact, similar = group_duplicates(rows, proposals)
    db.executemany("UPDATE tracks SET dup_exact=?,dup_similar=? WHERE id=?",
                   [(exact.get(r["id"]), similar.get(r["id"]), r["id"]) for r in rows])
    db.commit()
    unify_case(db)
    compilations(db)
    stats.update(total=len(rows), exact=len(exact), similar=len(similar),
                 ad_names=sorted(ad_names), known_artists=len(known.names))
    return dict(stats)
