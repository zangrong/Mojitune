"""“歌名 歌手”“歌手 - 歌名”这类文件名：按整个文件夹的写法判断哪边是歌手，个别写反的单独翻过来。"""
import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from .infer import _NOT_ARTIST, _generic, _quality, clean, fold, is_code, is_placeholder

_cjk = r"\u3041-\u9fff"
_number = re.compile(r"^\s*(?:\d{1,4}\s*[.、．]+|\d{1,3}(?=[\s\-_]))[\s\-_]*")
_label = re.compile(rf"^\s*\d{{1,4}}([{_cjk}]{{1,6}})\s*-+\s*\.?")          # 001怀旧-香香 - 猪之歌
_dash = re.compile(r"\s+-+\s+|—+|–|(?<=[^\x00-\x7f])\s*-+\s*|\s*-+\s*(?=[^\x00-\x7f])")
_several = re.compile(r"\s*[&＆、,，/+;；]\s*")
_band = re.compile(r"(乐队|乐团|组合|合唱团)$")
_extra = re.compile(r"现场|伴奏|国语|粤语|闽南语|英文|中文|完整|高清|原版|女声|男声|对唱|合唱|独唱|铃声|片头|片尾|版$|\b(live|dj|remix|mix|ktv|mv|demo|version)\b", re.I)
_double = "欧阳|司马|上官|诸葛|东方|皇甫|尉迟|公孙|慕容|令狐|司徒|端木|夏侯|呼延|南宫"
_surname = re.compile(rf"(?:{_double})[{_cjk}]{{1,2}}|"
                      "[赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏窦章苏潘葛范彭郎鲁韦马苗方俞任袁柳史唐费廉薛雷贺倪汤滕罗毕郝安常于傅"
                      "齐康伍余顾孟黄穆萧肖尹姚邵汪祁毛狄米贝臧戴宋庞熊纪舒屈项祝董梁杜阮蓝闵席季贾路江童颜郭梅林钟徐邱骆高夏蔡田樊胡凌霍万柯卢莫房解丁宣邓洪包左石崔吉"
                      "龚程邢裴陆荣翁甄曲封段焦谷侯全仇甘武符刘景詹龙叶黎白蒲赖卓乔温庄柴瞿阎闫向古易廖文关成师巩聂辛阚那简饶曾沙游权谭容车尚巫单佟邝伊巴腾凤羽]"
                      rf"[{_cjk}]{{1,2}}")


def _norm(s):
    return " ".join(s.split())


def _split(stem, labels):
    """返回 (写法, [(左, 右), …])：第一种按“左边是歌手”切，最后一种按“右边是歌手”切。"""
    s = _quality.sub(" ", stem.replace("_", " "))
    s = re.sub(rf"(?<=[{_cjk}])\s+and\s+(?=[{_cjk}])", "&", s)                   # 高旗 and 超载
    s = re.sub(r"\s*\(\d\)$", "", s)                                             # 重复下载留下的“(1)”
    m = _label.match(s)
    if m and m.group(1) in labels:
        s = s[m.end():]
    else:
        n = _number.match(s)
        s = s[n.end():] if n and s[n.end():].strip() else s
    s = s.strip(" -")
    seg = [x for x in map(str.strip, _dash.split(s)) if x]
    if len(seg) == 1 and s.count("-") == 1:
        seg = [x.strip() for x in s.split("-")]
    if len(seg) == 3 and seg[2][0] in "(（":
        seg = [seg[0], seg[1] + seg[2]]
    if len(seg) == 2:
        return "-", [tuple(seg)] * 2
    if len(seg) != 1:
        return None, s
    wide = re.split(r"\s{2,}", s)
    if len(wide) > 1:                                   # 两个以上空格是明确的分界，歌名自己的空格不算
        return " ", [(wide[0], " ".join(wide[1:])), (" ".join(wide[:-1]), wide[-1])]
    w = s.split()
    if len(w) < 2 or not re.search(rf"[{_cjk}]", s):
        return None, s
    i, j = 1, len(w) - 1                                # 英文名可能有好几个词
    while w[0].isascii() and i < len(w) - 1 and w[i].isascii():
        i += 1
    while w[-1].isascii() and j > 1 and w[j - 1].isascii():
        j -= 1
    return " ", [(" ".join(w[:i]), " ".join(w[i:])), (" ".join(w[:j]), " ".join(w[j:]))]


def _people(s):
    return [fold(x) for x in _several.split(s) if fold(x)]


def _shaped(s):
    return all(_surname.fullmatch(x) or _band.search(x) for x in _several.split(s))


def _possible(s):
    return bool(s) and len(s) <= 40 and not (is_code(s) or is_placeholder(s) or _extra.search(s) or _NOT_ARTIST.search(s) or _generic.search(s))


def read(items, known, ad_names=()):
    """items: [(编号, 路径)]。返回 {编号: {字段: (值, 依据, 把握)}}；看不出哪边是歌手的不管。"""
    folders, out = defaultdict(list), {}
    for i, path in items:
        p = PurePosixPath(path)
        folders[p.parent].append((i, p.stem))
    seen = set(known.names)                                     # 前面认出的歌手，后面也用；所以先看歌多的
    for files in sorted(folders.values(), key=len, reverse=True):
        labels = {k for k, n in Counter(x for _, s in files for x in _label.findall(s)).items() if n >= 5}
        kinds, rest = defaultdict(list), 0
        for i, stem in files:
            kind, cuts = _split(stem, labels)
            if kind:
                kinds[kind].append((i, [tuple(clean(_norm(x), ad_names)[0] for x in c) for c in cuts]))
            else:
                rest += 1
                if (m := _label.match(stem)) and m.group(1) in labels and not is_code(cuts):     # 只写了歌名
                    out[i] = {"title": (_norm(cuts), "文件名", "high")}
        for kind, rows in sorted(kinds.items(), key=lambda x: -len(x[1])):
            sides = [[c[side][side] for _, c in rows] for side in (0, 1)]                        # 左边当歌手、右边当歌手
            names = []
            for side in sides:
                n = Counter(x for s in side if _possible(s) for x in _people(s))
                names.append({x for x, k in n.items() if k >= 2 or x in seen})
            sure = lambda s, side: _possible(s) and all(x in names[side] for x in _people(s))
            score = [sum(sure(s, k) or _possible(s) and _shaped(s) for s in sides[k]) / len(rows) for k in (0, 1)]
            side = int(score[1] > score[0])
            if len(rows) < 5 or kind == " " and len(rows) < 0.6 * (len(rows) + rest):
                if kind == " " and len(rows) < 5:                                      # 歌太少看不出规律，只有一边像人名才拆
                    for i, c in rows:
                        for test, why, level in ((lambda s: all(x in seen for x in _people(s)), "文件名里的这一段，在别的歌里是歌手", "high"),
                                                 (_shaped, "文件名里像人名的一段，未核实", "low")):
                            fit = [k for k in (0, 1) if _possible(c[k][k]) and test(c[k][k])]
                            if len(fit) == 1 and c[fit[0]][1 - fit[0]]:
                                k = fit[0]
                                out[i] = {"artist": (known.get(c[k][k]) or c[k][k], why, level), "title": (c[k][1 - k], "文件名去掉歌手后的部分", level)}
                            if fit:
                                break
                continue
            if score[side] < 0.4 or score[side] < 1.5 * score[1 - side]:
                continue
            seen |= {x for s in sides[side] if _possible(s) and _shaped(s) for x in _people(s)}
            for i, c in rows:
                k, a, b = side, c[side][side], c[1 - side][1 - side]
                sung = lambda s: _possible(s) and all(x in known.names for x in _people(s))
                flip = sung(b) and not sung(a)
                if flip or _possible(b) and not sure(a, k) and not _shaped(a) and (_band.search(b) or all(x in names[side] for x in _people(b))):
                    k = 1 - side                                                                 # 这一首写反了
                a, t = c[k][k], c[k][1 - k]
                if t and is_placeholder(a) and not a.isdigit():                                                      # 半点心 群星
                    out[i] = {"title": (t, "文件名", "high")}
                if not _possible(a) or not t:
                    continue
                where = "前面" if k == 0 else "后面"
                if k != side:
                    why, level = f"文件名{where}是歌手，和同文件夹其他歌的顺序相反", "high" if flip else "mid"
                elif sure(a, k):
                    why, level = f"文件名{where}是歌手，这位在同文件夹里不止一首" if known.get(a) is None else f"文件名{where}是已知歌手", "high"
                elif _shaped(a) and score[side] >= 0.8:
                    why, level = f"文件名{where}是歌手，同文件夹都是这种写法", "high"
                else:
                    why, level = f"按同文件夹的写法，文件名{where}是歌手", "mid"
                out[i] = {"artist": (known.get(a) or a, why, level), "title": (t, "文件名去掉歌手后的部分", level)}
    return out


def _lost(s):
    """中文读坏以后只剩零星几个希腊、音标、阿拉伯字母，或整段拉丁重音字母。"""
    odd = [c for c in s if ord(c) > 127 and c.isalpha()]
    return bool(odd) and all(0x80 <= ord(c) < 0x700 for c in odd) and len(odd) >= 0.6 * sum(c.isalpha() for c in s)


def _twice(s):
    """乱码又被转存过一次：李宗盛 → ÀîÚÊ¢ → 脌卯脳脷脢垄。"""
    try:
        raw = s.encode("gb18030")
        once = raw.decode("utf_8", "ignore")                             # 结尾可能缺一两个字节，中间不许有解不开的
        return bool(re.search(rf"[{_cjk}]", s)) and len(once.encode()) >= len(raw) - 2 and _lost(once)
    except UnicodeError:
        return False


def bad_tags(tags, name, ads=()):
    """文件名已经拆出歌手和歌名时，标签里哪些不能信。tags、name: {title, artist} 的文字；ads: 好多首不同的歌共用的歌名。"""
    t, a = tags.get("title", ""), tags.get("artist", "")
    nt, na = fold(name.get("title", "")), fold(name.get("artist", ""))
    bad = {k for k, v in (("title", t), ("artist", a), ("album", tags.get("album", "")), ("albumartist", tags.get("albumartist", ""))) if v and (_lost(v) or _twice(v))}
    if t in ads:
        bad.add("title")
    if t and a and fold(t) == fold(a) and nt != fold(t):                 # 歌名、歌手都写成同一句广告
        bad |= {"title", "artist"}
    if na and nt and na in fold(t) and nt in fold(t):                    # 126.张芸京 - 偏爱
        bad.add("title")
    if na and a and na != fold(a) and (na.startswith(fold(a)) or re.fullmatch(r"\d+" + re.escape(na), fold(a))):       # 陈奕（截断）、11.刘德华
        bad.add("artist")
    return bad
