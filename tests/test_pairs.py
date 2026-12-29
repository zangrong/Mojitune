import json

from mojitune import db as store
from mojitune import pairs
from mojitune.analyze import analyze
from mojitune.infer import Known

SONGS = ["渡口  蔡琴", "伤心1999  王杰", "爱如潮水  张信哲", "爱一回 伤一回  吕方", "白月光  张信哲", "水手 郑智化"]


def read(names, artists=(), library=(), folder="老歌"):
    got = pairs.read([(i, f"{folder}/{n}.mp3") for i, n in enumerate(names)], Known(artists, library))
    return [tuple(got.get(i, {}).get(k, (None,))[0] for k in ("title", "artist")) for i in range(len(names))], got


def test_folder_decides_which_side_is_the_artist():
    rows, got = read([f"{i:03d}.{s}" for i, s in enumerate(SONGS, 1)] + ["1012..完美世界 水木年华", "半点心 群星"])
    assert rows[:6] == [("渡口", "蔡琴"), ("伤心1999", "王杰"), ("爱如潮水", "张信哲"), ("爱一回 伤一回", "吕方"), ("白月光", "张信哲"), ("水手", "郑智化")]
    assert got[2]["artist"][2] == "high"
    assert rows[6] == ("完美世界", "水木年华") and got[6]["artist"][2] == "mid"        # 只靠同文件夹的写法，不算有把握
    assert rows[7] == ("半点心", None)
    flipped = [" ".join(reversed(s.split("  "))) for s in SONGS if "  " in s]
    assert read(flipped)[0][2] == ("爱如潮水", "张信哲")                                # 整个文件夹都是歌手在前


def test_one_reversed_song_and_label():
    rows, _ = read(["张信哲 - 白月光", "张信哲 - 爱如潮水", "王杰 - 伤心1999", "蔡琴 - 渡口", "陈明 - 我要找到你", "好久不见 - 张信哲", "选择坚强 - 指南针乐队"])
    assert rows[5] == ("好久不见", "张信哲") and rows[6] == ("选择坚强", "指南针乐队")
    rows, _ = read([f"{i:03d}怀旧-{s}" for i, s in enumerate(["香香 - 猪之歌", "庞龙 - 两只蝴蝶", "韦唯 - 爱的奉献", "关喆 - 想你的夜", "庞龙 - 家在东北", " 上帝是个女孩"], 1)])
    assert rows[1] == ("两只蝴蝶", "庞龙") and rows[5] == ("上帝是个女孩", None)


def test_library_artists_decide_when_folder_is_too_small():
    assert read(["平安 洋葱", "滴答 侃侃"])[0] == [(None, None)] * 2                    # 看不出来就不猜
    rows, got = read(["平安 洋葱", "滴答 侃侃"], library=["平安", "侃侃&小曾"])
    assert rows == [("洋葱", "平安"), ("滴答", "侃侃")] and got[0]["artist"][2] == "high"
    assert read(["海阔 天空", "春天 来了", "向 前走", "一起 走过", "明天 你好"])[0] == [(None, None)] * 5      # 歌名自己带空格


def test_bad_tags_give_way_to_file_name(tmp_path):
    db = store.connect(tmp_path / "t.db")
    tags = [{}, {"artist": "Íõ½Ü"}, {"title": "°®Èç³±Ë®", "artist": "ѧ"}, {"title": "某某汽车音响", "artist": "某某汽车音响"}, {"title": "白月光", "artist": "张信哲"}, {"artist": "郑智"}]
    for i, (s, t) in enumerate(zip(SONGS, tags), 1):
        db.execute("INSERT INTO tracks(id,audio_sha256,root,path,ext,tags) VALUES(?,?,'/x',?,'.mp3',?)", (i, str(i), f"{i:03d}.{s}.mp3", json.dumps(t)))
    analyze(db)
    got = [json.loads(r[0]) for r in db.execute("SELECT proposal FROM tracks ORDER BY id")]
    assert [(p["title"]["value"], p["artist"]["value"]) for p in got] == [tuple(s.rsplit(None, 1)) for s in SONGS]


def test_only_real_garbage_is_dropped():
    name = {"title": "蝶恋", "artist": "某人"}
    assert pairs.bad_tags({"artist": "脮脭脫陆禄陋"}, name) == pairs.bad_tags({"artist": "Íõ½Ü"}, name) == {"artist"}
    assert not any(pairs.bad_tags({"artist": a}, name) for a in ("狂徒 / 大宇", "品冠/梁静茹", "Björk", "王力宏", "安室奈美恵"))
