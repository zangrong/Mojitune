"""从歌曲旁边的曲目单 txt 里，按编号找歌名。"""
import re
from pathlib import Path

from .unpack import decode_text

JUNK = ["易域风情社区论坛", "易域风情"]        # 曲目单里夹带的论坛署名，遇到新的加在这里
_line = re.compile(r"^\s*(\d{1,2})\s*[.．、\-\s]?\s*(\S.*?)\s*$")
_disc = re.compile(r"^\s*[\[【(（]?\s*(\d{1,2})\s*[\])）】]\s*[(（]?(.*?)[)）]?\s*$")


def parse(text, junk=()):
    """返回 {碟号或 None: {"album": 碟名, "head": 开头几行, "tracks": {编号: 歌名}}}。"""
    for j in junk:
        text = text.replace(j, " ")
    discs, cur = {}, None
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _disc.match(line)
        # 后面三行内又从 1 号数起，才是碟名；否则“[02]歌名”只是一首歌
        if m and any(re.match(r"\s*0?1(?!\d)", x) for x in lines[i + 1:i + 4]):
            top = discs.get(None, {}).get("head", [])
            cur = discs.setdefault(int(m.group(1)), {"album": m.group(2).strip(), "head": list(top), "tracks": {}})
            continue
        if cur is None:
            cur = discs.setdefault(None, {"album": "", "head": [], "tracks": {}})
        m = _line.match(line)
        if m and int(m.group(1)) > max(cur["tracks"], default=0):
            n, title = int(m.group(1)), m.group(2)
            # 两首挤在一行：03高高白杨 04你何时才能应允
            two = re.match(rf"^(.*?)\s*0?{n + 1}(?=[^\d\s.])(.+)$", title) if n + 1 >= 2 else None
            if two and two.group(1).strip():
                cur["tracks"][n], cur["tracks"][n + 1] = two.group(1).strip(), two.group(2).strip()
            else:
                cur["tracks"][n] = re.sub(r"[\s^]+$", "", title)
        elif not cur["tracks"] and line.strip():
            cur["head"].append(line.strip())
    return {k: d for k, d in discs.items() if len(d["tracks"]) >= 5 and min(d["tracks"]) == 1}


def find(root, junk=()):
    """{(txt 所在目录, 碟号): 内容}"""
    out = {}
    for t in Path(root).rglob("*.txt"):
        if t.stat().st_size < 100_000:
            for no, d in parse(decode_text(t.read_bytes(), str(t)), junk).items():
                out[t.parent, no] = {**d, "file": t}
    return out


def lookup(lists, path):
    """path 是编号命名的歌。返回 (编号, 曲目单) 或 None。"""
    path, stem = Path(path), Path(path).stem
    if not re.fullmatch(r"\d{1,4}", stem):
        return None
    num = int(stem[-2:])
    same = [d for (folder, no), d in lists.items() if folder == path.parent]
    if len(same) == 1:                                   # 812：第 8 张第 12 首，碟号要和目录一致
        prefix = stem[:-2].lstrip("0")
        if not prefix or prefix == path.parent.name.lstrip("0"):
            return (num, same[0]) if num in same[0]["tracks"] else None
    if path.parent.name.isdigit() and len(stem) <= 2:
        d = lists.get((path.parent.parent, int(path.parent.name)))
        if d and num in d["tracks"]:
            return num, d
    return None


def artist_of(d, known):
    """曲目单开头或文件名里的歌手。返回 (歌手, 把握) 或 None。"""
    words = [w for t in (*d["head"], d["album"], d["file"].stem) for w in re.split(r"[\s《》:：]+", t) if w]
    for w in words:
        w = re.sub(r"(演唱)?专[集辑]$", "", w)
        if a := known.get(w):
            return a, "high"
    for w in words:
        if m := re.fullmatch(r"(.{2,8}?)(演唱)?专[集辑]", w):
            return m.group(1), "mid"
    return None
