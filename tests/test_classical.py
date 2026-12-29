from mojitune import classical


def read(names, artists={}):
    got = classical.read([(i, f"{i:03d}.{n}.mp3", artists.get(i)) for i, n in enumerate(names, 1)])
    return [tuple(got.get(i, {}).get(k, (None,))[0] for k in ("artist", "album", "title")) for i in range(1, len(names) + 1)], got


BACH = ["音乐之父 巴赫  D小调托卡塔与赋格", "音乐之父 巴赫 鲁特琴组曲", "音乐之父 巴赫 G大调小步舞曲", "音乐之父 勃兰登堡协奏曲第二号1"]


def test_composer_group():
    rows, got = read(BACH + ["音乐诗人 舒曼 士兵进行曲", "音乐诗人 舒曼猎人之歌", "音乐诗人 舒曼 小提琴协奏曲", "音乐诗人 舒曼 第一乐章：快板"])
    assert rows[0] == ("巴赫", "音乐之父 巴赫", "D小调托卡塔与赋格")
    assert rows[3] == ("巴赫", "音乐之父 巴赫", "勃兰登堡协奏曲第二号1") and got[4]["artist"][2] == "mid"     # 省略了名字，靠同组推的
    assert rows[5] == ("舒曼", "音乐诗人 舒曼", "猎人之歌") and got[6]["track"][0] == "2"
    assert got[8]["title"][2] == "mid"                                                                # 没写是哪部作品


def test_album_groups():
    rows, got = read([
        "红魔鬼 Eiji Oue - Liszt - Mephista Waltz No.1", "红魔鬼 Eiji Oue - Liadov - Baba Yaga", "红魔鬼 Eiji Oue - Franck - The Accursed Huntsman",
        "红魔鬼 Eiji Oue - Strauss, Johann Jr _ Champagne Polka, Op. 211",
        "柏林之声 III John Lee Hooker - Early one morning", "柏林之声 III Hans J黵gen Schonoor - Orgelwerke", "柏林之声 III Gioacchino Rossini - Sonata I G-Dur", "柏林之声 III Hugh Masekela - Stimela",
        "管弦乐精选 史达拉汶斯基：火鸟选段1", "管弦乐精选 查域克：谐谑间奏曲", "管弦乐精选 穆索斯基一拉威尔：图书展览会一基辅大门1", "管弦乐精选 莫扎特：第21钢琴协奏曲一行板",
        "试音 Alla turca 莫扎特土耳其进行曲", "试音 For Elise 贝多芬致爱丽丝", "试音 Waltz op.64 肖邦圆舞曲", "试音 Serenade 舒伯特小夜曲",
        "苏菲穆特 卡门幻想曲 Ravel∶ Tzigane 10∶01 　拉威尔：茨冈", "苏菲穆特 卡门幻想曲 Fauré∶ Berceuse op.16 　弗莱：摇篮曲", "苏菲穆特 卡门幻想曲 Massenet∶ Méditation 　马斯奈：沉思", "苏菲穆特 卡门幻想曲 Sarasate∶ op.20 萨拉萨蒂：吉普赛之歌"])
    assert rows[0] == ("Eiji Oue", "红魔鬼", "Liszt: Mephista Waltz No.1")
    assert rows[3] == ("Eiji Oue", "红魔鬼", "Johann Strauss Jr: Champagne Polka, Op. 211")
    assert rows[4] == ("John Lee Hooker", "柏林之声 III", "Early one morning") and rows[5][0] == "Hans Jürgen Schonoor"
    assert rows[8] == ("斯特拉文斯基", "管弦乐精选", "火鸟选段1") and rows[9][0] == "查域克" and got[10]["artist"][2] == "mid"
    assert rows[10] == ("穆索尔斯基", "管弦乐精选", "图书展览会：基辅大门1")
    assert rows[12] == ("莫扎特", "试音", "土耳其进行曲 Alla turca")
    assert rows[16] == ("苏菲穆特", "卡门幻想曲", "拉威尔：茨冈")


def test_missing_artist_stays_missing_unless_same_series():
    names = BACH + [f"牛仔(1) Song {c} Waltz" for c in "abcd"] + [f"牛仔(2) Tune {c}" for c in "abcd"] + [f"试音碟 Track {c}x" for c in "abcd"]
    rows, got = read(names, {i: "Kunzel" for i in range(5, 9)} | {i: "???" for i in range(9, 13)})
    assert rows[8] == ("Kunzel", "牛仔(2)", "Tune a") and got[9]["artist"][2] == "mid"
    assert rows[12] == (None, "试音碟", "Track ax")


def test_pop_folders_are_left_alone():
    assert read([f"刘德华 {t}" for t in ("忘情水", "一起走过的日子", "冰雨", "中国人", "笨小孩", "练习")])[1] == {}
