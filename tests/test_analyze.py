import json

from mojitune import db as store
from mojitune.analyze import unify_case


def test_unify_case(tmp_path):
    db = store.connect(tmp_path / "t.db")
    data = [("Eagles", 0), ("Eagles", 0), ("EAGLES", 0), ("eagles", 1), ("Blue", 0), ("BOA", 0), ("Boa", 0)]
    for i, (a, edited) in enumerate(data):
        db.execute("INSERT INTO tracks(id,path,proposal,status,edited) VALUES(?,?,?,'approved',?)",
                   (i, str(i), json.dumps({"artist": {"value": a, "basis": "", "level": "high"}}), edited))
    assert not unify_case(db)                        # 默认不动已通过的
    unify_case(db, ("approved",))
    got = [json.loads(r[0])["artist"]["value"] for r in db.execute("SELECT proposal FROM tracks ORDER BY id")]
    assert got == ["Eagles", "Eagles", "Eagles", "eagles", "Blue", "Boa", "Boa"]


def test_compilation_gets_one_album_artist(tmp_path):
    import json

    from mojitune import db as store
    from mojitune.analyze import compilations
    db = store.connect(tmp_path / "c.db")
    f = lambda v: {"value": v, "level": "high", "basis": "x"}
    for i, (d, a) in enumerate([("合辑", "A"), ("合辑", "B"), ("合辑", "C"), ("合辑", "D"), ("个人", "A"), ("个人", "A & B")]):
        db.execute("INSERT INTO tracks(root,path,proposal) VALUES('r',?,?)", (f"{d}/{i}.mp3", json.dumps({"title": f(str(i)), "artist": f(a), "album": f(d)})))
    assert compilations(db) == 4
    assert all("albumartist" not in json.loads(r[0]) for r in db.execute("SELECT proposal FROM tracks WHERE path LIKE '个人%'"))
