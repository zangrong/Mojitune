import shutil
import subprocess

import pytest

from mojitune.dedupe import compute, groups, similarity

pytestmark = pytest.mark.skipif(not (shutil.which("fpcalc") and shutil.which("ffmpeg")), reason="需要 fpcalc 和 ffmpeg")


def test_same_recording_across_formats(tmp_path):
    def make(name, seed, *args):
        tune = "+".join(f"0.2*sin(2*PI*t*{220 * 2 ** ((seed * k * 5 % 24) / 12):.1f})*lt(mod(t*{k + 1}\\,3)\\,1.4)" for k in range(1, 5))
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc={tune}:d=30", *args, str(tmp_path / name)], check=True)
        return compute(tmp_path / name)
    a, b, c = make("a.flac", 1), make("a.mp3", 1, "-b:a", "64k"), make("c.mp3", 7)
    assert similarity(a[1], b[1]) > 0.9 > similarity(a[1], c[1])
    t = [{"id": i, "sha": i, "duration": 30, "title": x} for i, x in enumerate(["歌", "歌", "别的"])]
    p = {0: a[1], 1: b[1], 2: c[1]}
    assert [sorted(g) for g, _ in groups(t, p)] == [[0, 1]]
    t[1]["title"] = "歌 (Live)"                      # 版本说明不同就不合并
    assert groups(t, p) == []


def test_merge_keeps_best_and_never_touches_exported(tmp_path, monkeypatch):
    import json
    import threading

    from mojitune import db as store
    from mojitune import dedupe
    db = store.connect(tmp_path / "t.db")
    f = lambda v, lv="high": {"value": v, "level": lv, "basis": "x"}
    data = [(1, ".mp3", 128, {"title": f("红豆"), "artist": f("王菲"), "album": f("唱游")}, "pending"),
            (2, ".flac", 900, {"title": f("红豆", "low")}, "pending"),
            (3, ".mp3", 192, {"title": f("a"), "artist": f("b")}, "approved"), (4, ".mp3", 192, {"title": f("a"), "artist": f("b")}, "approved"),
            (5, ".mp3", 128, {"title": f("黄沙"), "artist": f("c")}, "pending"), (6, ".mp3", 128, {"title": f("夜的第七章"), "artist": f("c")}, "pending"),
            (7, ".mp3", 128, {"title": f("稻香"), "artist": f("d"), "album": f("魔杰座")}, "approved"), (8, ".mp3", 320, {"title": f("稻香"), "artist": f("d")}, "approved"),
            (9, ".mp3", 128, {"title": f("a"), "artist": f("b")}, "approved")]
    for i, ext, kb, p, st in data:
        db.execute("INSERT INTO tracks(id,path,ext,bitrate,proposal,level,status,has_cover,audio_sha256) VALUES(?,?,?,?,?,'high',?,0,?)",
                   (i, f"{i}{ext}", ext, kb, json.dumps(p), st, str(i)))
    for i in (3, 4, 7):
        db.execute("INSERT INTO exports(track_id,ok) VALUES(?,1)", (i,))
    monkeypatch.setattr(dedupe, "groups", lambda t, p: [([1, 2], 1.0), ([3, 4], 1.0), ([5, 6], 1.0), ([7, 8], 1.0), ([9, 3], 1.0)])
    r = dedupe.merge(db, threading.RLock())
    st = {x["id"]: (x["status"], x["merged_into"]) for x in db.execute("SELECT * FROM tracks")}
    assert st[1] == ("merged", 2) and st[2] == ("pending", None)
    best = json.loads(db.execute("SELECT proposal FROM tracks WHERE id=2").fetchone()[0])
    assert (best["title"]["level"], best["artist"]["value"], best["album"]["value"]) == ("high", "王菲", "唱游")
    assert st[3][0] == st[4][0] == "approved" and len(r["redundant"]) == 1
    assert r["conflicts"] == [[5, 6]]
    better = json.loads(db.execute("SELECT proposal FROM tracks WHERE id=8").fetchone()[0])
    assert st[8] == ("approved", None) and st[7] == ("approved", 8) and better["album"]["value"] == "魔杰座"     # 换成更好的，专辑沿用旧的
    assert st[9] == ("merged", 3)                       # 已通过、但同一首输出过，不再输出


def test_conflict_ignores_translations_and_subtitles():
    from mojitune.dedupe import _conflict
    assert not _conflict(["prism (棱镜)", "棱镜"]) and not _conflict(["故乡", "Hometown"]) and _conflict(["黄沙", "夜的第七章"])
