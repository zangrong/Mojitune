from mojitune.mojibake import looks_garbled, repair


def garble(s, enc):
    return s.encode(enc).decode("latin-1")


def test_gbk():
    r = repair({"title": "¸ôÊÀÇéÔµ"})
    assert r.fields["title"] == "隔世情缘"


def test_japanese_in_gbk_or_eucjp():
    assert repair({"title": "¤¤¤Ä¤âºÎ¶È¤Ç¤â"}).fields["title"] == "いつも何度でも"


def test_shift_jis():
    r = repair({"title": garble("残酷な天使のテーゼ", "shift_jis")})
    assert r.fields["title"] == "残酷な天使のテーゼ"


def test_big5():
    r = repair({"title": "¬K", "album": "¤ß²Ì±¡ºq"})
    assert r.fields == {"title": "春", "album": "心絆情歌"}


def test_western_untouched():
    for s in ("Alizée", "Mylène Farmer", "Björk", "Beyoncé", "Don’t Stop", "J'en Ai Marre!", "王菲"):
        assert not looks_garbled(s), s
        assert repair({"title": s}) is None


def test_truncated_id3v1():
    b = "新娱乐文化歌曲宣传联系我们".encode("gbk")[:-1].decode("latin-1")
    r = repair({"album": b})
    assert r.truncated and r.fields["album"] == "新娱乐文化歌曲宣传联系我"
    assert not r.confident


def test_mixed_encoding_only_bad_fields():
    r = repair({"title": garble("海阔天空", "gbk"), "artist": "Beyond"})
    assert r.fields == {"title": "海阔天空"}


def test_utf8_read_as_latin1():
    assert repair({"artist": garble("Alizée", "utf-8")}).fields["artist"] == "Alizée"


def test_cyrillic_in_gbk():
    assert repair({"title": garble("Опера", "gbk")}).fields["title"] == "Опера"


def test_path_is_evidence():
    r = repair({"title": garble("姊妹", "gbk"), "artist": garble("杨千嬅", "gbk")}, "香港/杨千嬅/杨千嬅 - 姊妹.mp3")
    assert r.fields == {"title": "姊妹", "artist": "杨千嬅"} and r.confident


def test_gbk_that_is_also_valid_utf8():
    assert repair({"title": garble("农民", "gbk")}, "Beyond/农民.MP3").fields["title"] == "农民"


def test_fields_in_different_encodings():
    r = repair({"title": garble("自由自在", "big5"), "artist": garble("許巍", "gbk")}, "许巍-自由自在.mp3")
    assert r.fields == {"title": "自由自在", "artist": "許巍"}


def test_double_conversion():
    from mojitune.mojibake import undo_double
    assert undo_double("и\ue61d炒\ue5f0稲柑") == "我已陷入愛裡"
    assert undo_double("王菲") is None
