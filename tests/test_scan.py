import io

import pytest

from mojitune.scan import audio_range, scan


def test_stacked_tags():
    head = b"ID3\x03\x00\x00\x00\x00\x00\x05" + b"\x00" * 5
    v1 = b"TAG" + b"a" * 125
    ape = b"i" * 10 + b"APETAGEX" + b"\x00" * 4 + (42).to_bytes(4, "little") + b"\x00" * 16
    audio = b"\xff\xfb" + b"m" * 500
    data = head * 2 + audio + ape + v1 * 2
    assert audio_range(io.BytesIO(data), len(data)) == (30, 30 + len(audio))


def test_empty_folder_is_refused(tmp_path, monkeypatch):
    from mojitune.export import check_out
    from mojitune.unpack import unpack
    monkeypatch.chdir(tmp_path)                 # 空路径不能当成当前目录
    for f in (lambda: scan(None, " "), lambda: check_out("/x", ""), lambda: unpack("", "/x"), lambda: unpack("/x", "")):
        with pytest.raises(ValueError, match="先选"):
            f()
