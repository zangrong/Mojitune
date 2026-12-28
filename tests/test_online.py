from mojitune.online import best, match, reconcile


def c(title, artist, dur, **k):
    return {"title": title, "artist": artist, "duration": dur, "album": "x", "source": "测试", **k}


def test_match_traditional_and_duration():
    assert match(c("愛你", "王心凌", 200), "爱你", "王心凌", 201)[0] == "high"
    assert match(c("愛你", "王心凌", 208), "爱你", "王心凌", 201)[0] == "mid"
    assert match(c("愛你", "王心凌", 260), "爱你", "王心凌", 201)[0] is None
    assert match(c("爱你", "陈芳语", 200), "爱你", "王心凌", 201)[0] is None


def test_version_and_missing_artist_never_high():
    assert match(c("爱你 (Live)", "王心凌", 201), "爱你", "王心凌", 201)[0] == "mid"
    assert match(c("爱你", "王心凌", 201), "爱你", "", 201)[0] == "mid"


def test_prefers_original_album():
    r = best([c("爱你", "王心凌", 201, album="精选", year="2003"), c("爱你", "王心凌", 201, album="爱你", year="2004")], "爱你", "王心凌", 201)
    assert r["album"] == "爱你"
    assert best([], "a", "b", 1) is None


def test_artist_spelling_variants():
    assert match(c("選擇", "葉蒨文 & 林子祥", 350), "选择", "叶倩文", 350)[0] == "high"
    assert match(c("Privacy", "Michael Jackson", 305), "Privacy", "Micheal Jackson", 305)[0] == "high"
    assert match(c("隻愛陌生人", "珠影樂團", 200), "只爱陌生人", "王菲", 200)[0] is None
    assert match(c("x", "李克", 200), "x", "李克勤", 200)[0] == "high"
    assert match(c("x", "王力", 200), "x", "王菲", 200)[0] is None


def test_fingerprint_must_agree_with_known_clues():
    f = lambda v, lv="high": {"value": v, "level": lv, "basis": ""}
    hit = {"title": "Through The Arbor", "artist": "Kevin Kern", "level": "high"}
    assert reconcile({"artist": f("Bandry", "low")}, hit) == ("Through The Arbor", "Kevin Kern", "mid")
    assert reconcile({"artist": f("Bandry")}, hit) is None
    assert reconcile({"title": f("Auld Lang Syne")}, {"title": "Part 101", "artist": "x", "level": "high"}) is None
    assert reconcile({"title": f("死性不改")}, {"title": "死性不改", "artist": "Twins", "level": "high"}) == ("死性不改", "Twins", "high")
    assert reconcile({"artist": f("Blue")}, {"title": "Like a Friend", "artist": "Blue", "level": "high"})[2] == "high"


def test_busy_service_is_skipped_for_a_while(monkeypatch):
    import pytest
    from mojitune import online
    calls = []

    def busy(*a):
        calls.append(1)
        raise online.Offline("忙")
    monkeypatch.setattr(online, "_fetch", busy)
    monkeypatch.setattr(online, "DOWN", {})
    for _ in range(6):
        with pytest.raises(online.Offline):
            online.fetch("musicbrainz", "x")
    assert len(calls) == 3


def test_lookup_album_needs_same_name_and_artist(tmp_path, monkeypatch):
    import threading

    from mojitune import db as store
    from mojitune import online
    calls = []
    def fake(album, artist, country):
        calls.append(country)
        return [{"album": "唱游", "artist": "別人", "year": "1990", "cover": "x"}, {"album": "唱游 (Remastered)", "artist": "王菲", "year": "1998", "cover": "y"}]
    monkeypatch.setattr(online, "itunes_albums", fake)
    db, lock = store.connect(tmp_path / "t.db"), threading.RLock()
    assert online.lookup_album(db, lock, "唱游", "王菲")["year"] == "1998"
    online.lookup_album(db, lock, "唱游", "王菲")
    assert calls == ["tw"]                                   # 第二次用缓存
    assert online.lookup_album(db, lock, "寓言", "王菲") is None and online.lookup_album(db, lock, "王菲精选", "王菲") is None


def test_same_question_asked_once_across_threads(tmp_path):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    from mojitune import db as store
    from mojitune import online
    db, lock, calls = store.connect(tmp_path / "q.db"), threading.RLock(), []
    def get():
        calls.append(1)
        time.sleep(0.05)
        return ["x"]
    with ThreadPoolExecutor(8) as ex:
        assert list(ex.map(lambda _: online.cached(db, lock, "k", get), range(8))) == [["x"]] * 8
    assert len(calls) == 1
