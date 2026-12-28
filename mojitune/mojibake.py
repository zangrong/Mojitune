"""乱码还原：旧标签按 GBK/Big5/日文编码存，却被当成 Latin-1 读出来。

做法：把文字退回原始字节，用几种编码分别解码，按“解出来像不像正常文字”打分，取最高的。
只给建议和依据，不直接改文件。
"""
import re
from dataclasses import dataclass

ENCODINGS = ("utf_8", "gb18030", "big5hkscs", "euc_jp", "shift_jis", "euc_kr")
# 得分接近时谁优先：中文曲库里 GBK 最常见，日韩编码需要更强的证据
PRIOR = {"utf_8": 0.05, "gb18030": 0.0, "big5hkscs": -0.05, "euc_jp": -0.12,
         "shift_jis": -0.05, "euc_kr": -0.12}
LABELS = {"utf_8": "UTF-8", "gb18030": "GBK", "big5hkscs": "Big5", "euc_jp": "EUC-JP",
          "shift_jis": "Shift-JIS", "euc_kr": "EUC-KR"}


@dataclass
class Repair:
    fields: dict
    encoding: str
    score: float
    margin: float      # 比第二名（解出不同文字的）高多少
    truncated: bool    # 结尾有半个字被截断
    in_path: bool = False   # 还原出的文字在文件名或目录名里也出现

    @property
    def confident(self):
        if self.in_path and not self.truncated and self.score >= 0.7:
            return True
        return self.score >= 0.85 and self.margin >= 0.15 and not self.truncated


def to_bytes(s):
    """退回原始字节；不是由单字节误读而来则返回 None。"""
    out = bytearray()
    for ch in s:
        if ord(ch) < 256:
            out.append(ord(ch))
        else:
            try:
                out += ch.encode("cp1252")
            except UnicodeEncodeError:
                return None
    return bytes(out)


def _is_western(s):
    """é、ü 这类重音字母是单个夹在字母中间的，不是乱码。"""
    for m in re.finditer(r"[^\x00-\x7f]+", s):
        run = m.group()
        if len(run) > 1 or not (run.isalpha() or run in "’‘“”–—…°´®©™·"):
            return False
    ascii_letters = len(re.findall(r"[A-Za-z]", s))
    high = sum(ord(c) > 127 for c in s)
    return ascii_letters >= 2 * high


def looks_garbled(s):
    if not s or s.isascii():
        return False
    b = to_bytes(s)
    return b is not None and any(x > 127 for x in b) and not _is_western(s)


def _char_score(ch, context, common):
    o = ord(ch)
    if ch in context:
        return 1.3
    if 0x3400 <= o < 0xE000:
        if ch in common:
            return 1.0
    if 0x0410 <= o <= 0x044F or o in (0x401, 0x451):
        return 0.95
    if 0xC0 <= o <= 0x17F and ch.isalpha():    # UTF-8 误读还原出的重音字母
        return 1.0
    if 0x3041 <= o <= 0x30FE:              # 假名字节恰好也是 Big5 最常用字，略加权
        return 1.1
    if 0xAC00 <= o <= 0xD7A3:
        return 0.8
    if 0x4E00 <= o <= 0x9FFF:
        try:                               # GB2312 一级字：最常用的 3755 个简体字
            b = ch.encode("gb2312")
            return 1.0 if b[0] <= 0xD7 else 0.45
        except UnicodeEncodeError:
            pass
        try:                               # Big5 常用字区
            b = ch.encode("big5")
            return 0.9 if b[0] <= 0xC6 else 0.1
        except UnicodeEncodeError:
            pass
        try:                               # 日文第一水准
            b = ch.encode("shift_jis")
            return 0.85 if b[0] <= 0x97 else 0.1
        except UnicodeEncodeError:
            return 0.0
    if ch in "，。、！？：；（）《》〈〉「」『』【】～…—·“”‘’〜・　×＆＋－":
        return 0.7
    if 0xFF01 <= o <= 0xFF5E:
        return 0.7
    if 0x2160 <= o <= 0x217F:
        return 0.5
    return -0.5                            # 半角片假名、制表符、私用区等，正常歌名里很少见


def _decode(b, enc):
    """返回 (文字, 是否截断)。ID3v1 只有 30 字节，常把最后一个字切掉一半。"""
    b = b.rstrip(b"\x00 ")
    try:
        return b.decode(enc), False
    except UnicodeDecodeError as e:
        if e.start >= len(b) - 2 and e.start > 0:
            try:
                return b[:e.start].decode(enc), True
            except UnicodeDecodeError:
                pass
        return None, False


def _score(texts, enc, context, common):
    if enc == "euc_kr" and not any(0xAC00 <= ord(c) <= 0xD7A3 for t in texts for c in t):
        return -1.0                        # 没有谚文就不当韩文
    marks = [_char_score(c, context, common) for t in texts for c in t if ord(c) > 127]
    return min(1.0, sum(marks) / len(marks)) if marks else -1.0


def _merge(parts):
    merged = {}
    for r in parts:
        merged.update(r.fields)
    worst = min(parts, key=lambda r: (r.confident, r.score))
    return Repair(merged, worst.encoding, worst.score, worst.margin,
                  any(r.truncated for r in parts), all(r.in_path for r in parts))


def repair(fields, context="", common=frozenset()):
    """fields: {'title': ..., 'artist': ...}。同一首歌的几个字段一起判断，字多更准。

    context: 这首歌的路径（文件名通常没乱码，是很强的证据）。
    common:  整个曲库路径里出现过的汉字。
    """
    bad = {k: to_bytes(v) for k, v in fields.items() if looks_garbled(v)}
    if not bad:
        return None
    results = []
    for enc in ENCODINGS:
        out, cut = {}, False
        for k, b in bad.items():
            text, t = _decode(b, enc)
            if text is None:
                break
            out[k], cut = text.strip("\x00 "), cut or t
        else:
            rank = _score(list(out.values()), enc, context, common) + PRIOR[enc] - (0.1 if cut else 0)
            results.append((rank, enc, out, cut))
    if not results:
        # 几个字段编码不一致时逐个来
        if len(bad) > 1:
            parts = [r for k in bad if (r := repair({k: fields[k]}, context, common))]
            if parts:
                return _merge(parts)
        return None
    results.sort(key=lambda r: -r[0])
    if len(bad) > 1:
        # 个别文件各字段编码不同（如歌名 Big5、歌手 GBK）：分开判断明显更好时就分开
        parts = [repair({k: fields[k]}, context, common) for k in bad]
        if all(parts) and sum(p.score for p in parts) / len(parts) > results[0][0] + 0.12 \
                and len({p.encoding for p in parts}) > 1:
            return _merge(parts)
    score, enc, out, cut = results[0]
    if score < 0.4:
        return None
    second = next((r[0] for r in results[1:] if r[2] != out), 0.0)
    seen = any(len(re.sub(r"[\x00-\x7f]", "", v)) >= 2 and v in context for v in out.values())
    return Repair(out, enc, round(min(score, 1.0), 2), round(score - max(second, 0.0), 2), cut, seen)


def is_junk(s):
    """读出来就不是文字：控制字符、私用区字符。原字节已丢，无法可靠还原。"""
    return any(ord(c) < 32 or 0xE000 <= ord(c) <= 0xF8FF or c == "\ufffd" for c in s)


def undo_double(s):
    """Big5 文字先被当成 GBK 转成了 Unicode（ぃ\ue66f\ue64e → 不可以），倒着转回来。"""
    if not any(0xE000 <= ord(c) <= 0xF8FF for c in s):
        return None
    try:
        out = s.encode("gb18030").decode("big5hkscs")
    except UnicodeError:
        return None
    ok = [c for c in out if 0x4E00 <= ord(c) <= 0x9FFF and _char_score(c, "", ()) >= 0.45]
    return out if len(ok) >= 0.8 * len(out) else None
