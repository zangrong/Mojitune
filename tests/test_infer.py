from mojitune.infer import Known, clean, fold, is_code, parse_name, strip_track, tidy_album, tidy_title

K = Known(["王菲", "王菲", "信乐团", "信乐团", "高胜美", "高胜美", "范逸臣", "范逸臣", "ABBA", "ABBA"])


def val(stem, parts=()):
    return {k: v[0] for k, v in parse_name(stem, parts, K).items()}


def test_patterns():
    assert val("海阔天空 信乐团") == {"title": "海阔天空", "artist": "信乐团"}
    assert val("[经典歌曲]-一剪梅[高胜美]") == {"title": "一剪梅", "artist": "高胜美"}
    assert val("ABBA-Se Me Esta Escapando") == {"title": "Se Me Esta Escapando", "artist": "ABBA"}
    assert val("范逸臣 - 一直") == {"title": "一直", "artist": "范逸臣"}
    assert val("06.惊天动地") == {"title": "惊天动地", "track": "6"}


def test_no_guess_from_codes():
    for s in ("807", "SHIN227", "2004621653230335", "Track 01", "曲目 13", "youlin27"):
        assert is_code(s), s
        assert "title" not in val(s), s


def test_opus_number_is_a_title():
    assert not is_code("On the Beautiful Blue Danube, Op. 314")


def test_leading_numbers_that_belong_to_title():
    assert strip_track("98°- I DO")[1] is None
    assert strip_track("99年的爱")[1] is None
    assert strip_track("2一期一会") == ("一期一会", 2)


def test_ads():
    assert clean("新快音乐[v111.com]", {"新快音乐"}) == ("", True)
    assert clean("王贝 QQ:230426")[0] == "王贝"
    assert clean("峥嵘收集整理")[0] == ""
    assert clean("Mr. Blue") == ("Mr. Blue", False)


def test_tidy_and_fold():
    assert tidy_title("02-花园-梁静茹", "梁静茹", K) == "花园"
    assert tidy_title("15 月迷風影(Slow Version)", "", K) == "月迷風影(Slow Version)"
    assert tidy_title("Anti-Hero", "Taylor Swift", K) == "Anti-Hero"
    assert fold("愛你 (Live)") == fold("爱你（live）")


def test_ads_seen_in_real_library():
    assert clean("周杰伦(www.雅丹.com)")[0] == "周杰伦"
    assert clean("依然范特西 搜啦EP - 全球华语De", {"全球华语Demo音乐网"})[0] == "依然范特西 搜啦EP"


def test_tidy_album():
    assert tidy_album("《依然范特西》", None) == "依然范特西"
    assert tidy_album("03 髮如雪", "3") == "髮如雪"
    assert tidy_album("21", "3") == "21"


def test_fold_accents_but_not_kana():
    assert fold("Tempête") == fold("Tempete")
    assert fold("が") != fold("か")


def test_suspect_tags():
    from mojitune.infer import suspect
    for t, a in [("天鹅", "(花木兰音乐)"), ("Venus", "Venus"), ("When I Fall In Love", "Soundtrack"), ("night", "049last"),
                 ("欧若拉[club", "张韶涵[club"), ("飘摇", "王菲，梦艺收藏"), ("13", "braveheart")]:
        assert suspect(t, a), (t, a)
    for t, a in [("红豆", "王菲"), ("99 Luftballons", "98°"), ("Smile", "50Cent"), ("Stay (Live)", "4 Non Blondes"), ("a", "911")]:
        assert not suspect(t, a), (t, a)
