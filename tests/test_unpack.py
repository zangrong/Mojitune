import shutil
import subprocess
import zipfile

import pytest
from tinytag import TinyTag

from mojitune.unpack import unpack

pytestmark = pytest.mark.skipif(not (shutil.which("unar") and shutil.which("ffmpeg")), reason="需要 unar 和 ffmpeg")

CUE = 'PERFORMER "久石让"\nTITLE "专辑"\nFILE "整轨.wav" WAVE\n  TRACK 01 AUDIO\n    TITLE "第一首"\n    INDEX 01 00:00:00\n  TRACK 02 AUDIO\n    TITLE "第二首"\n    INDEX 01 00:02:00\n'


def test_unpack_and_split(tmp_path):
    src = tmp_path / "src" / "久石让"
    src.mkdir(parents=True)
    wav = tmp_path / "a.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=5", str(wav)], check=True)
    with zipfile.ZipFile(src / "专辑.zip", "w") as z:
        z.write(wav, "整轨.wav")
        z.writestr("整轨.cue", CUE.encode("gbk"))
        z.writestr("坏.exe", b"x")
    with zipfile.ZipFile(src / "空.zip", "w") as z:
        z.writestr("a.txt", b"x")
    before = (src / "专辑.zip").read_bytes()
    r = {x["archive"]: x for x in unpack(tmp_path / "src", tmp_path / "out")}
    assert r["久石让/专辑.zip"]["audio"] == 2, r
    d = tmp_path / "out/久石让/专辑"
    assert sorted(p.name for p in d.iterdir()) == ["01. 第一首.flac", "02. 第二首.flac", "整轨.cue"]
    t = TinyTag.get(d / "02. 第二首.flac")
    assert (t.title, t.artist, t.album, round(t.duration)) == ("第二首", "久石让", "专辑", 3)
    assert "没有音频" in r["久石让/空.zip"]["note"]
    assert (src / "专辑.zip").read_bytes() == before
    assert unpack(tmp_path / "src", tmp_path / "out")[0]["note"] == "已经解压过"


def test_cue_encoding():
    from mojitune.unpack import decode_text
    for enc, t in (("shift_jis", 'TITLE "おくりびとメモリー"'), ("gbk", 'TITLE "太阳照常升起"'), ("utf-8", 'TITLE "愛"')):
        assert decode_text(t.encode(enc)) == t
