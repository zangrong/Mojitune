import json
import sqlite3
import threading
import time
import urllib.error
import urllib.request

import pytest

from mojitune import server


@pytest.fixture
def site(tmp_path):
    port = server.free_port(18730)
    s = server.make(tmp_path / "t.db", port)

    threading.Thread(target=s.serve_forever, daemon=True).start()
    db = server.store.connect(tmp_path / "t.db")
    for i, (level, p) in enumerate([("high", {"title": "a", "artist": "b"}), ("low", {"title": "c", "artist": "d"}), ("none", {"title": "e"})], 1):
        prop = {k: {"value": v, "basis": "x", "level": level if level != "none" else "high"} for k, v in p.items()}
        db.execute("INSERT INTO tracks(id,root,path,ext,tags,proposal,level) VALUES(?,?,?,?,?,?,?)",
                   (i, str(tmp_path), f"{i}.mp3", ".mp3", "{}", json.dumps(prop), level))
    db.commit()

    def call(path, body=None, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)
    yield call
    s.shutdown()
    s.server_close()


def test_batch_only_takes_high(site):
    assert site("/api/status", {"status": "approved", "batch": {"filter": "all"}})[1] == {"changed": 1}
    assert site("/api/summary")[1]["status"] == {"approved": 1, "pending": 2}


def test_cannot_approve_without_artist(site):
    assert site("/api/status", {"status": "approved", "ids": [3]})[0] == 400
    assert site("/api/edit", {"id": 3, "fields": {"artist": "王菲"}})[1]["level"] == "high"
    assert site("/api/status", {"status": "approved", "ids": [3]})[0] == 200


def test_other_sites_are_refused(site):
    assert site("/api/summary", headers={"Origin": "https://evil.example"})[0] == 403
    assert site("/api/summary", headers={"Host": "evil.example"})[0] == 403


def test_trash_needs_confirmation(site):
    assert site("/api/trash", {"ids": [1]})[0] == 400
    assert site("/api/trash", {"ids": [1], "confirm": True})[0] == 400      # 没转换过的不在清单里


def test_lookup_fills_blanks_only(tmp_path, monkeypatch):
    app = server.App(tmp_path / "t.db")
    f = lambda v: {"value": v, "basis": "原标签", "level": "high"}
    for i, extra in enumerate([{}, {"album": f("旧专辑")}, {"album": f("唱游")}], 1):
        app.db.execute("INSERT INTO tracks(id,root,path,ext,tags,proposal,level,has_cover) VALUES(?,'/',?,'.mp3','{}',?,'high',0)",
                       (i, str(i), json.dumps({"title": f("红豆"), "artist": f("王菲"), **extra}, ensure_ascii=False)))
    app.db.execute("INSERT INTO tracks(id,root,path,ext,tags,proposal,level,edited) VALUES(4,'/','4','.mp3','{}','{}','high',1)")
    hit = {"title": "紅豆", "artist": "王菲", "album": "唱遊", "year": "1998", "track": 5, "cover": "https://x/y", "level": "high", "basis": "测试"}
    monkeypatch.setattr(server.online, "lookup_text", lambda *a: hit)
    assert app.lookup(lambda d, t: None, {"level": "high"})["improved"] == 2
    got = [{k: v["value"] for k, v in json.loads(r[0]).items()} for r in app.db.execute("SELECT proposal FROM tracks ORDER BY id")]
    assert got[0]["album"] == "唱游" and got[0]["year"] == "1998" and got[0]["title"] == "红豆"
    assert got[1] == {"title": "红豆", "artist": "王菲", "album": "旧专辑"}
    assert got[2]["cover"] and got[2]["year"] == "1998"
    assert got[3] == {}


def test_merged_song_can_be_put_back(site, tmp_path):
    db = server.store.connect(tmp_path / "t.db")
    db.execute("UPDATE tracks SET status='merged',merged_into=2 WHERE id=1")
    db.commit()
    assert site("/api/tracks?status=merged")[1]["total"] == 1
    assert site("/api/status", {"status": "pending", "ids": [1]})[0] == 200
    assert db.execute("SELECT status,merged_into FROM tracks WHERE id=1").fetchone()[:] == ("pending", None)


def test_delete_needs_confirm(site):
    assert site("/api/delete", {"ids": [2]})[0] == 400
    assert site("/api/delete", {"ids": [2], "confirm": True}) == (200, {"moved": 0})
    assert site("/api/tracks")[1]["total"] == 2


def test_non_mp3_can_be_heard_whole_and_seeked(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("需要 ffmpeg")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=100", "-b:a", "64k", str(tmp_path / "a.wma")], check=True)
    port = server.free_port(18790)
    s = server.make(tmp_path / "h.db", port)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    db = server.store.connect(tmp_path / "h.db")
    db.execute("INSERT INTO tracks(id,root,path,ext) VALUES(1,?,'a.wma','.wma')", (str(tmp_path),))
    db.commit()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/audio/1", headers={"Range": "bytes=1500000-1500099"})
    with urllib.request.urlopen(req) as r:
        assert r.status == 206 and len(r.read()) == 100
        assert int(r.headers["Content-Range"].split("/")[1]) > 1_590_000      # 100 秒整首，不是前 90 秒
    s.shutdown()
    s.server_close()


def test_bulk_status_and_edit(site):
    # 第 3 首缺歌手：其余照常通过，只把它报出来
    assert site("/api/status", {"status": "approved", "ids": [1, 2, 3]})[1] == {"changed": 2, "missing": [3]}
    assert site("/api/summary")[1]["status"] == {"approved": 2, "pending": 1}
    assert site("/api/status", {"status": "pending", "ids": [1, 2]})[1]["changed"] == 2
    assert site("/api/edit", {"ids": [2, 3], "fields": {"artist": "佚名", "album": " "}})[1] == {"changed": 2}
    rows = {r["id"]: r["proposal"] for r in site("/api/tracks")[1]["rows"]}
    assert rows[2]["artist"]["value"] == rows[3]["artist"]["value"] == "佚名" and rows[2]["title"]["value"] == "c" and "album" not in rows[2]
    assert rows[1]["artist"]["value"] == "b"
    assert site("/api/edit", {"ids": [1, 2], "fields": {"title": "x"}})[0] == 400


def test_key_is_checked_before_saving(tmp_path, monkeypatch):
    app = server.App(tmp_path / "t.db")
    saved = lambda: server.store.setting(app.db, "acoustid_key")

    def works(key):
        if key == "offline":
            raise server.online.Offline("x")
        return key == "good"
    monkeypatch.setattr(server.online, "key_works", works)
    app.post("/api/settings", {"acoustid_key": " good "})
    assert saved() == "good"
    for key in ("bad", "offline", "", "  "):                      # 验证不过、连不上、空着，都不动原来的
        with pytest.raises(ValueError):
            app.post("/api/settings", {"acoustid_key": key})
        assert saved() == "good"
    app.post("/api/settings", {"clear": True})
    assert not saved()


def test_here_needs_confirm_and_quit_stops(site):
    assert site("/api/here", {})[0] == 400
    assert site("/api/unpack", {"folder": "/x", "out": " "})[0] == 400
    assert site("/api/quit", {})[0] == 200


def test_bundled_key_is_used_but_own_key_wins(tmp_path, monkeypatch):
    f = tmp_path / "acoustid.key"
    monkeypatch.setattr(server.desktop, "KEY_FILE", f)
    app = server.App(tmp_path / "t.db")
    assert app.key() == ""
    f.write_text("bundled\n")
    s = app.summary()
    assert (app.key(), s["has_key"], s["own_key"]) == ("bundled", True, False) and "bundled" not in json.dumps(s)
    app.db.execute("INSERT INTO settings VALUES('acoustid_key','mine')")
    assert app.key() == "mine"


def test_new_batch_archives_and_switches_back(tmp_path):
    app = server.App(tmp_path / "t.db")
    add = lambda i, p: app.db.execute("INSERT INTO tracks(id,root,path) VALUES(?,?,?)", (i, "/老歌", p))
    put = lambda k, v: app.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, v))
    songs = lambda: [r["path"] for r in app.db.execute("SELECT path FROM tracks")]
    with pytest.raises(ValueError, match="没有记录"):
        app.switch()
    add(1, "旧.mp3"), put("root", "/老歌"), put("acoustid_key", "旧key")
    app.db.execute("INSERT INTO exports(run,track_id,ok) VALUES('r',1,1)")
    app.db.execute("INSERT INTO backups(export_id,head) VALUES(1,x'00')")
    app.heard[1] = b"old"

    app.job = {"name": "扫描", "running": True}
    with pytest.raises(ValueError, match="还在进行"):
        app.switch()
    app.job = {"name": None, "running": False}
    good, app.copy = app.copy, lambda db, p: (_ for _ in ()).throw(sqlite3.OperationalError("disk full"))
    with pytest.raises(sqlite3.OperationalError):       # 存档失败，记录必须还在
        app.switch()
    assert songs() == ["旧.mp3"] and app.batches() == []
    app.copy = good

    app.switch()
    assert songs() == [] and not app.heard and app.summary()["runs"] == [] and app.summary()["root"] is None
    assert server.store.setting(app.db, "acoustid_key") == "旧key"
    [old] = app.batches()
    assert (old["count"], old["root"]) == (1, "/老歌")
    with pytest.raises(ValueError, match="找不到"):
        app.switch("../t.db")

    add(1, "新.mp3"), put("acoustid_key", "新key")
    app.switch(old["name"])
    assert songs() == ["旧.mp3"] and server.store.setting(app.db, "acoustid_key") == "新key"
    assert app.db.execute("SELECT count(*) FROM backups").fetchone()[0] == 1 and app.summary()["runs"][0]["ok"] == 1
    [new] = app.batches()
    app.switch(new["name"])
    assert songs() == ["新.mp3"] and [b["count"] for b in app.batches()] == [1]
    app.db.close()
    assert server.App(tmp_path / "t.db").db.execute("SELECT path FROM tracks").fetchone()[0] == "新.mp3"


def test_scan_learns_artists_from_out_folder(tmp_path, monkeypatch):
    app = server.App(tmp_path / "t.db")
    (tmp_path / "out").mkdir(), (tmp_path / "new").mkdir()
    (tmp_path / "new/平安 洋葱.mp3").write_bytes(b"x" * 2000)
    monkeypatch.setattr(server.ex, "artists_in", lambda out: {"平安"} if str(out) == str(tmp_path / "out") else set())
    app.db.execute("INSERT INTO settings VALUES('out',?)", (str(tmp_path / "out"),))
    app.db.execute("INSERT INTO tracks(root,path) VALUES('/x','旧.mp3')")
    app.switch()
    app.db.execute("DELETE FROM settings WHERE key='out'")      # 0.1.3 及以前，新的一批会清掉它，这时看存档
    app.db.commit()
    app.post("/api/scan", {"folder": str(tmp_path / "new")})
    while app.job["running"]:
        time.sleep(0.05)
    p = json.loads(app.db.execute("SELECT proposal FROM tracks").fetchone()[0])
    assert (p["title"]["value"], p["artist"]["value"], p["artist"]["level"]) == ("洋葱", "平安", "high")
