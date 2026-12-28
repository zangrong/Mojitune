from mojitune.tracklist import lookup, parse


def test_plain_list():
    d = parse("(2)吐鲁番的姑娘 \n巴哈尔古丽演唱专集 \n01吐鲁番的姑娘 \n02最美还是我们新疆 \n03高高白杨 易域风情04你何时才能应允 \n05天山儿女 \n07一二三", ["易域风情"])[2]
    assert d["head"] == ["巴哈尔古丽演唱专集"]
    assert d["tracks"] == {1: "吐鲁番的姑娘", 2: "最美还是我们新疆", 3: "高高白杨", 4: "你何时才能应允", 5: "天山儿女", 7: "一二三"}


def test_discs_and_lookup(tmp_path):
    body = "\n".join(f"{i:02d}.歌{i}" for i in range(1, 7))
    d = parse(f"班得瑞\n[01](寂静山林)\n{body}\n\n[02](琉璃湖畔)\n{body}")
    assert d[2]["album"] == "琉璃湖畔"
    lists = {(tmp_path, k): v for k, v in d.items()}
    assert lookup(lists, tmp_path / "02" / "05.mp3")[1]["album"] == "琉璃湖畔"
    assert lookup(lists, tmp_path / "02" / "09.mp3") is None
    one = {(tmp_path / "8", None): d[1]}
    assert lookup(one, tmp_path / "8" / "803.MP3")[0] == 3
    assert lookup(one, tmp_path / "8" / "703.MP3") is None


def test_ordinary_text_is_not_a_list():
    assert parse("歌词\n第一句\n第二句 12\n1 个人") == {}
