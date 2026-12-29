import json
import os
import shutil
import subprocess
import threading

import pytest
from tinytag import TinyTag

from mojitune import db as store
from mojitune.analyze import analyze
from mojitune.export import adopt, apply_changes, changes, check_out, converted_originals, export, pick_bitrate, process_here, safe, trash_originals, undo, waiting, waiting_here
from mojitune.scan import hashes, scan

ff = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(not ff, reason="需要 ffmpeg")


@pytest.fixture
def lib(tmp_path):
    src = tmp_path / "src" / "王菲"
    src.mkdir(parents=True)

    def make(name, *args, freq=440):
        subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=3", *args, str(src / name)], check=True)
    make("01.a.mp3", "-metadata", "title=红豆", "-metadata", "artist=王菲", "-metadata", "album=唱游/大世界")
    make("b.wma", "-metadata", "title=闷", "-metadata", "artist=王菲", "-b:a", "64k", freq=600)
    shutil.copy(src / "01.a.mp3", src / "copy.mp3")
    db = store.connect(tmp_path / "t.db")
    scan(db, tmp_path / "src")
    analyze(db)
    db.execute("UPDATE tracks SET status='approved'")
    db.commit()
    return db, threading.RLock(), tmp_path


def snapshot(d):
    return {str(p): (hashes(str(p))[0], p.stat().st_mtime) for p in d.rglob("*") if p.is_file()}


def test_export_verify_undo(lib):
    db, lock, tmp = lib
    before = snapshot(tmp / "src")
    assert len(waiting(db, lock)[0]) == 2                         # 界面提示的首数和实际输出的一致
    r = export(db, lock, tmp / "out")
    assert (r["ok"], r["failed"], r["skipped"]) == (2, 0, 1)      # 相同的两份只输出一份
    assert waiting(db, lock)[0] == []
    f = tmp / "out/王菲/唱游_大世界"
    names = [p.name for p in f.iterdir()]
    assert len(names) == 1 and names[0].endswith("红豆.mp3")
    t = TinyTag.get(f / names[0])
    assert (t.title, t.artist, t.album) == ("红豆", "王菲", "唱游/大世界")
    assert hashes(str(f / names[0]))[1] == hashes(str(tmp / "src/王菲/01.a.mp3"))[1]
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json",
                            str(tmp / "out/王菲/未知专辑/闷.mp3")], capture_output=True, text=True)
    assert json.loads(probe.stdout)["format"]["tags"]["title"] == "闷"
    assert not list((tmp / "out").rglob(".mojitune-*"))
    assert export(db, lock, tmp / "out")["ok"] == 0               # 再跑一次不会重复输出

    (tmp / "out/王菲/未知专辑/闷.mp3").open("ab").write(b"x")       # 用户后来改过的，撤销时不动
    u = undo(db, lock, r["run"], trash=os.unlink)
    assert u["moved"] == 1 and len(u["kept"]) == 1
    assert snapshot(tmp / "src") == before                        # 原文件自始至终没变


def test_trash_only_verified_conversions(lib):
    db, lock, tmp = lib
    export(db, lock, tmp / "out")
    ok = converted_originals(db, lock)
    assert [r["path"] for r in ok] == ["王菲/b.wma"]
    mp3 = db.execute("SELECT id FROM tracks WHERE path LIKE '%a.mp3'").fetchone()[0]
    gone = []
    with pytest.raises(ValueError):
        trash_originals(db, lock, [ok[0]["id"], mp3], trash=gone.append)
    assert gone == []
    trash_originals(db, lock, [ok[0]["id"]], trash=gone.append)
    assert [p.name for p in gone] == ["b.wma"]


def test_out_folder_must_be_separate(tmp_path):
    for bad in (tmp_path, tmp_path / "x", tmp_path.parent):
        with pytest.raises(ValueError):
            check_out(tmp_path, bad)


def test_names_and_bitrate():
    assert safe("AC/DC: Live?") == "AC_DC_ Live_"
    assert len(safe("很" * 300, 80)) == 80
    assert pick_bitrate(64, 44100) == 80 and pick_bitrate(16, 22050) == 24 and pick_bitrate(192, 44100) == 224


def test_apply_changes_rewrites_and_drops_only_after_listing(lib):
    from mojitune.export import apply_changes, changes
    db, lock, tmp = lib
    before = snapshot(tmp / "src")
    export(db, lock, tmp / "out")
    assert changes(db, lock) == {"update": [], "drop": [], "rename": []}
    a, b = (db.execute("SELECT track_id i,dst FROM exports e JOIN tracks t ON t.id=e.track_id WHERE t.ext=?", (x,)).fetchone() for x in (".mp3", ".wma"))
    p = json.loads(db.execute("SELECT proposal FROM tracks WHERE id=?", (b["i"],)).fetchone()[0])
    p["album"] = {"value": "寓言", "basis": "x", "level": "high"}
    db.execute("UPDATE tracks SET proposal=? WHERE id=?", (json.dumps(p), b["i"]))
    assert [x["id"] for x in changes(db, lock)["update"]] == [b["i"]] and os.path.exists(b["dst"])
    r = apply_changes(db, lock, tmp / "out", trash=os.unlink)
    assert r["updated"] == 1 and not os.path.exists(b["dst"]) and TinyTag.get(tmp / "out/王菲/寓言/闷.mp3").album == "寓言"
    # 路径不变、只改专辑歌手以外的标签时，也不会留下“(2)”
    p["year"] = {"value": "2000", "basis": "x", "level": "high"}
    db.execute("UPDATE tracks SET proposal=? WHERE id=?", (json.dumps(p), b["i"]))
    apply_changes(db, lock, tmp / "out", trash=os.unlink)
    assert [x.name for x in (tmp / "out/王菲/寓言").iterdir()] == ["闷.mp3"]

    db.execute("UPDATE tracks SET merged_into=? WHERE id=?", (b["i"], a["i"]))
    assert [x["id"] for x in changes(db, lock)["drop"]] == [a["i"]]
    assert apply_changes(db, lock, tmp / "out", trash=os.unlink)["dropped"] == 1
    assert not os.path.exists(a["dst"]) and changes(db, lock) == {"update": [], "drop": [], "rename": []}
    assert export(db, lock, tmp / "out")["ok"] == 0
    assert snapshot(tmp / "src") == before


def test_folder_cover_used_when_nothing_embedded(lib):
    db, lock, tmp = lib
    for name, color in (("back.jpg", "red"), ("Cover.jpg", "blue")):
        subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=1400x1400", "-frames:v", "1", str(tmp / "src/王菲" / name)], check=True)
    export(db, lock, tmp / "out")
    f = next((tmp / "out/王菲/唱游_大世界").glob("*.mp3"))
    img = TinyTag.get(f, image=True).images.any
    assert img and img.data[:3] == b"\xff\xd8\xff"
    assert TinyTag.get(tmp / "out/王菲/未知专辑/闷.mp3", image=True).images.any is None      # 没有专辑的不配封面


def test_kept_song_is_exported_when_identical_copy_was_merged(lib):
    db, lock, tmp = lib
    a, b = [r[0] for r in db.execute("SELECT id FROM tracks WHERE ext='.mp3' ORDER BY id")]
    db.execute("UPDATE tracks SET status='merged',merged_into=? WHERE id=?", (a, b))
    assert export(db, lock, tmp / "out")["ok"] == 2


def test_update_and_rescan_after_originals_are_gone(lib):
    from mojitune.export import apply_changes, changes
    db, lock, tmp = lib
    export(db, lock, tmp / "out")
    r = db.execute("SELECT t.id,t.root,t.path,t.proposal,e.dst FROM exports e JOIN tracks t ON t.id=e.track_id WHERE t.ext='.wma'").fetchone()
    audio = hashes(r["dst"])[1]
    os.unlink(os.path.join(r["root"], r["path"]))
    scan(db, tmp / "src")
    p = json.loads(r["proposal"])
    p["album"] = {"value": "寓言", "basis": "x", "level": "high"}
    db.execute("UPDATE tracks SET proposal=? WHERE id=?", (json.dumps(p), r["id"]))
    assert len(changes(db, lock)["update"]) == 1
    assert apply_changes(db, lock, tmp / "out", trash=os.unlink)["updated"] == 1
    assert hashes(str(tmp / "out/王菲/寓言/闷.mp3"))[1] == audio


def test_delete_only_unwanted_and_with_copies(lib):
    from mojitune.export import delete_songs
    db, lock, tmp = lib
    a, b = [r[0] for r in db.execute("SELECT id FROM tracks WHERE ext='.mp3' ORDER BY id")]
    w = db.execute("SELECT id FROM tracks WHERE ext='.wma'").fetchone()[0]
    with pytest.raises(ValueError):
        delete_songs(db, lock, [a], trash=os.unlink)              # 已通过的不能删
    db.execute("UPDATE tracks SET status='pending' WHERE id=?", (a,))
    db.execute("UPDATE tracks SET status='merged',merged_into=? WHERE id=?", (a, b))
    assert delete_songs(db, lock, [a], trash=os.unlink) == {"moved": 2}
    assert [r[0] for r in db.execute("SELECT id FROM tracks")] == [w]
    assert [p.name for p in (tmp / "src/王菲").iterdir()] == ["b.wma"]


def test_here_rewrites_in_place_and_undo_restores(lib):
    db, lock, tmp = lib
    d, bin_ = tmp / "src/王菲", tmp / "bin"
    bin_.mkdir()
    before = snapshot(d)
    audio = hashes(str(d / "01.a.mp3"))[1]
    r = process_here(db, lock, trash=lambda p: shutil.move(p, bin_))
    assert (r["ok"], r["failed"]) == (3, 0)                        # 相同的拷贝也各自写标签，不删
    assert sorted(p.name for p in d.iterdir()) == ["01.a.mp3", "b.mp3", "copy.mp3"]
    assert [p.name for p in bin_.iterdir()] == ["b.wma"]
    assert hashes(str(d / "01.a.mp3"))[1] == audio
    assert TinyTag.get(d / "b.mp3").title == "闷"
    assert waiting_here(db, lock) == [] and waiting(db, lock)[0] == []
    assert scan(db, tmp / "src")["new"] == 0                       # 重新扫描不会当成新歌
    assert not converted_originals(db, lock)

    i = db.execute("SELECT id FROM tracks WHERE path LIKE '%a.mp3'").fetchone()[0]
    p = json.loads(db.execute("SELECT proposal FROM tracks WHERE id=?", (i,)).fetchone()[0])
    p["title"]["value"] = "红豆二"
    db.execute("UPDATE tracks SET proposal=?,status='approved' WHERE id=?", (json.dumps(p), i))
    db.commit()
    todo = changes(db, lock)
    assert ([x["id"] for x in todo["update"]], todo["drop"]) == ([i], [])
    assert apply_changes(db, lock, None, trash=os.unlink)["updated"] == 1
    assert TinyTag.get(d / "01.a.mp3").title == "红豆二"

    (d / "copy.mp3").open("ab").write(b"x")                        # 后来又改过的，撤销时不动
    u = undo(db, lock, r["run"], trash=os.unlink)
    assert (u["restored"], u["moved"], len(u["kept"])) == (1, 0, 2)
    assert snapshot(d)[str(d / "01.a.mp3")] == before[str(d / "01.a.mp3")]      # 改过两次也回到最初，逐字节相同


def test_here_failures_leave_originals(lib):
    db, lock, tmp = lib
    d = tmp / "src/王菲"
    (d / "copy.mp3").open("ab").write(b"x")                        # 扫描后变过
    before = snapshot(d)

    def broken(p):
        raise OSError("没有回收站")
    r = process_here(db, lock, trash=broken)
    assert (r["ok"], r["failed"]) == (1, 2)
    now = snapshot(d)
    assert set(now) == set(before)                                 # wma 还在，没留下半成品
    assert all(now[k] == before[k] for k in before if not k.endswith("01.a.mp3"))


def test_new_batch_joins_songs_already_in_out(tmp_path):
    from mojitune.server import App
    out, trashed = tmp_path / "out", []

    def noise(p, kbps, title, seed):
        p.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", f"aevalsrc='sin(2*PI*t*(300+200*sin({seed}*t)))*0.5':d=30", "-b:a", f"{kbps}k",
                        "-metadata", f"title={title}", "-metadata", "artist=王菲", str(p)], check=True)

    def batch(app, folder):
        scan(app.db, folder)
        analyze(app.db)
        app.db.execute("UPDATE tracks SET status='approved',edited=1 WHERE status='pending'")
        app.db.commit()
        return app.export(lambda d, t: None, str(out))

    app = App(tmp_path / "t.db")
    app.key = lambda: None
    app.db.execute("INSERT INTO settings VALUES('out',?)", (str(out),))
    noise(tmp_path / "a/闷.mp3", 64, "闷", 1.7)
    noise(tmp_path / "a/红豆.mp3", 192, "红豆", 0.9)
    assert batch(app, tmp_path / "a")["ok"] == 2
    assert app.export(lambda d, t: None, str(out))["ok"] == 0
    assert app.db.execute("SELECT count(*) FROM tracks").fetchone()[0] == 2     # 自己输出的不会当成新歌再登记

    app.switch()                                        # 新的一批：一首完全相同，一首低码率，一首更好，一首新歌
    shutil.copy(tmp_path / "a/红豆.mp3", tmp_path / "红豆.mp3")
    noise(tmp_path / "b/红豆.mp3", 64, "红豆", 0.9)
    noise(tmp_path / "b/闷.mp3", 256, "闷", 1.7)
    noise(tmp_path / "b/暗涌.mp3", 128, "暗涌", 3.1)
    shutil.move(tmp_path / "红豆.mp3", tmp_path / "b/红豆 拷贝.mp3")
    before = snapshot(out)
    r = batch(app, tmp_path / "b")
    assert (r["ok"], r["failed"]) == (2, 0) and r["known"] >= 1
    assert all(snapshot(out)[k] == v for k, v in before.items() if k.endswith(".mp3"))     # 已有的文件一个字节都没动
    assert len(app.summary()["runs"]) == 1              # 登记的旧歌不出现在可撤销的记录里
    with pytest.raises(ValueError):
        undo(app.db, app.lock, "", trashed.append)

    drop = changes(app.db, app.lock)
    assert [os.path.basename(d["dst"]) for d in drop["drop"]] == ["闷.mp3"] and not drop["update"]

    def trash(p):
        trashed.append(p)
        os.unlink(p)
    assert apply_changes(app.db, app.lock, out, trash=trash)["dropped"] == 1
    assert sorted(p.name for p in out.rglob("*.mp3")) == ["暗涌.mp3", "红豆.mp3", "闷.mp3"]
    assert TinyTag.get(next(out.rglob("闷.mp3"))).bitrate > 200
    assert app.export(lambda d, t: None, str(out))["ok"] == 0
    assert changes(app.db, app.lock) == {"update": [], "drop": [], "rename": []}
    app.db.close()


def test_names_with_two_spellings_are_made_portable(lib):
    from unicodedata import normalize

    from mojitune.export import portable
    for a, b in {"Céline Dion": "Celine Dion", "ミリオンセラーアルバム": "ミリオンセラーアルハ゛ム", "ぱ": "は゜", "마리오 & 송보람": "mario & songboram", "王菲 ABC～": "王菲 ABC～"}.items():
        assert portable(a) == portable(normalize("NFD", a)) == b and normalize("NFC", b) == normalize("NFD", b)

    db, lock, tmp = lib
    out = (tmp / "out").resolve()
    assert export(db, lock, out)["ok"] == 2
    (out / "王菲/未知专辑").rename(out / "王菲/アルバム")          # 旧版本输出的
    (out / "王菲/アルバム/.DS_Store").write_bytes(b"")
    old = out / "王菲/アルバム/闷.mp3"
    db.execute("UPDATE exports SET dst=? WHERE dst LIKE '%闷.mp3'", (str(old),))
    db.execute("INSERT INTO settings VALUES('out',?)", (str(out),))
    data = old.read_bytes()
    [x] = changes(db, lock)["rename"]
    assert old.exists() and x["new"].endswith(os.path.join("アルハ゛ム", "闷.mp3"))
    assert apply_changes(db, lock, out)["renamed"] == 1
    assert (out / "王菲/アルハ゛ム/闷.mp3").read_bytes() == data and not old.parent.exists()
    assert changes(db, lock) == {"update": [], "drop": [], "rename": []}
    assert undo(db, lock, db.execute("SELECT run FROM exports").fetchone()[0], os.unlink)["moved"] == 2


def test_adopted_song_is_still_known_after_rename(lib):
    db, lock, tmp = lib
    out = (tmp / "out").resolve()
    (out / "Céline").mkdir(parents=True)
    shutil.copy(tmp / "src/王菲/01.a.mp3", out / "Céline/a.mp3")
    db.execute("INSERT INTO settings VALUES('out',?)", (str(out),))
    assert adopt(db, lock, out) == 1
    assert apply_changes(db, lock, out)["renamed"] == 1
    assert db.execute("SELECT path FROM tracks WHERE root=?", (str(out),)).fetchall()[0][0] == "Celine/a.mp3"
    assert adopt(db, lock, out) == 0
    (out / "Celine/a.mp3").unlink()                                # 用户拿走后，记录也要跟着去掉
    adopt(db, lock, out)
    assert not db.execute("SELECT 1 FROM exports WHERE undone=0").fetchall()
