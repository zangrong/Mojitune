"""古典合集的文件名：“045.钢琴诗人 肖邦 F小调第二钢琴协奏曲”。按编号相连、开头相同分组，再按每组的写法拆出作曲家、演奏者、专辑、曲名。"""
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from .infer import _t2s, is_placeholder, strip_track

# 常用译名: 其他译法。施特劳斯有好几位，文件名没写清楚的不替用户选
COMPOSERS = {
    "贝多芬": "", "巴赫": "", "莫扎特": "莫札特", "柴可夫斯基": "柴科夫斯基 柴可夫司基", "肖邦": "萧邦", "舒伯特": "", "门德尔松": "孟德尔颂 孟德尔松 门徳尔松",
    "勃拉姆斯": "布拉姆斯", "海顿": "", "施特劳斯": "史特劳斯 斯特劳斯", "约翰·施特劳斯": "约翰施特劳斯 小约翰·施特劳斯", "理查·施特劳斯": "理查施特劳斯 理查德·施特劳斯",
    "比才": "比捷", "舒曼": "", "李斯特": "", "德彪西": "德布西", "拉威尔": "拉维尔", "德沃夏克": "德弗札克 德沃扎克", "维瓦尔第": "韦瓦第 韦华第 维瓦第 威瓦尔第",
    "亨德尔": "韩德尔", "帕格尼尼": "", "拉赫玛尼诺夫": "拉赫曼尼诺夫 拉赫玛尼诺夫", "格里格": "葛利格", "西贝柳斯": "西贝流士", "瓦格纳": "华格纳", "威尔第": "",
    "普契尼": "浦契尼", "罗西尼": "", "古诺": "", "马斯奈": "马斯涅", "圣桑": "圣-桑", "萨拉萨蒂": "萨拉萨泰", "塔蒂尼": "", "维尼亚夫斯基": "维尼雅夫斯基",
    "福雷": "弗莱 佛瑞", "马勒": "", "布鲁克纳": "", "斯特拉文斯基": "史达拉汶斯基 史特拉汶斯基", "普罗科菲耶夫": "普罗高菲夫 浦罗高菲夫", "肖斯塔科维奇": "萧士塔高维契",
    "穆索尔斯基": "穆索斯基", "里姆斯基-科萨科夫": "林姆斯基·高沙可夫 里姆斯基·科萨科夫 里姆斯基科萨科夫", "雅纳切克": "杨纳杰克", "巴托克": "", "斯美塔那": "史麦塔纳",
    "奥芬巴赫": "", "柏辽兹": "白辽士", "韦伯": "", "帕赫贝尔": "", "鲍罗丁": "", "哈恰图良": "", "埃尔加": "艾尔加", "霍尔斯特": "", "苏佩": "", "克莱斯勒": "", "多尼采蒂": "",
}
_names = {a: k for k, v in COMPOSERS.items() for a in (k, *v.split())}
_any = "|".join(re.escape(a) for a in sorted(_names, key=len, reverse=True))
_work = re.compile(rf"{_any}|[响协]奏?曲|奏鸣曲|圆舞曲|小夜曲|进行曲|序曲|组曲|四重奏|乐章|\bop\.|\b(symphony|concerto|sonata|waltz|polka|overture|suite)\b", re.I)
_cjk = r"\u3400-\u9fff"


def composer(s):
    return _names.get(s.strip())


def _norm(stem):
    s = _t2s.convert(unicodedata.normalize("NFKC", stem).replace("∶", ":"))

    def latin(m):                                       # “J黵gen”：Jürgen 的两个字节被当成了一个汉字
        try:
            t = m.group().encode("gbk").decode("latin-1")
        except UnicodeEncodeError:
            return m.group()
        return t if t[0].isalpha() and t[1].isascii() and t[1].isalpha() else m.group()
    s = re.sub(rf"(?<=[A-Za-z])[{_cjk}](?=[a-z])", latin, s)
    s = re.sub(rf"^([{_cjk}]+)\s*(I{{1,3}}|IV|V)\s+(?=\S)", r"\1\2 ", s)      # “柏林之声 II”是一个词
    head = re.match(rf"^([{_cjk}]{{0,8}}?)\s*({_any})\s*(?=\S)(?![:：一])", s)     # “音乐诗人 舒曼猎人之歌”
    if head:
        s = f"{head.group(1)} {head.group(2)} {s[head.end():]}".strip()
    return re.sub(r"\s+", " ", s).strip()


def _tidy(t):
    t = re.sub(r"~\d+$|[,.]{2,}$|\s*作品$", "", t.strip(" -_"))
    t = re.sub(rf"(?<=[{_cjk}》])\s*:\s*", "：", t)
    t = re.sub(rf"(?<=[{_cjk}》])\s*,\s*(?=[{_cjk}])", "，", t)
    t = re.sub(r"(?<=[曲会])一(?![首号个])", "：", t)          # “第九交响曲一谐谑曲”，横线被认成了“一”
    return t.strip(" -_")


def _flip(s):
    """“Strauss, Johann Jr & Strauss, Josef” → “Johann Strauss Jr & Josef Strauss”"""
    return " & ".join(re.sub(r"^([^,]+), (\S+)( .+)?$", r"\2 \1\3", x.strip()) for x in s.split("&"))


def _common(rows):
    n = 0
    while all(len(r) > n + 1 and r[n] == rows[0][n] for r in rows):
        n += 1
    return rows[0][:n]


def _run(names):
    """一组文件名（已去掉序号）→ [{字段: (值, 依据, 把握)}]"""
    words = [n.split(" ") for n in names]
    first, count = words[0][0], len(names)
    whos = [next((composer(w) for w in ws[:2] if composer(w)), None) for ws in words]
    who, hits = Counter(w for w in whos if w).most_common(1)[0] if any(whos) else (None, 0)
    out = []
    if hits * 2 > count or hits >= 3 and len({w for w in whos if w}) == 1 and all(whos[:hits]):      # 整组是一位作曲家，后面的可能省略了名字
        pre = _common([ws for ws, w in zip(words, whos) if w])
        at = next(i for i, w in enumerate(pre) if composer(w))
        album = " ".join(pre[at + 1:] or ([*pre[:at], who] if at else []))
        titles = []
        for ws, w in zip(words, whos):
            ws = ws[len(_common([ws, pre + ["", ""]])):] if w else ws[1:] if at else ws
            titles.append(_tidy(" ".join(ws)))
        for t, w in zip(titles, whos):
            why, level = "文件名", "high"
            if re.match(r"第[一二三四五六]乐章", t) and not re.search(r"[响协奏]曲|四重奏|小夜曲", t):
                why, level = "文件名只写了乐章，没写是哪部作品", "mid"
            f = {"title": (t, why, level), "artist": (who, "文件名里的作曲家" if w else f"同一组“{first}”的其他 {hits} 首写着这位作曲家", "high" if w else "mid")}
            if album:
                f["album"] = (album, "这一组文件名共同的开头", "mid")
            out.append(f)
        return out
    pre = _common(words)
    album, player, k = first, None, 1
    if "-" in pre:                                       # 红魔鬼 Eiji Oue - Liszt - …
        k = pre.index("-") + 1
        player = " ".join(pre[1:k - 1]) or None
    elif len(pre) >= 2 and not pre[1].isascii() and not first.isascii():      # 苏菲穆特 卡门幻想曲 …
        player, album, k = first, pre[1], 2
    rest = [" ".join(ws[k:]) for ws in words]
    colon = [re.match(rf"([{_cjk}·]{{2,12}})\s*:\s*(.+)", r) for r in rest]
    colon_ok = sum(bool(m) and bool(re.match(_any, m.group(1))) for m in colon) * 2 >= count
    dash = sum(r.count(" - ") == 1 for r in rest) == count
    for r, c in zip(rest, colon):
        f = {"album": (re.sub(r"(?<=\D)(I{1,3}|IV|V)$", r" \1", album), "这一组文件名共同的开头", "mid")}
        why, lost = "文件名", re.search(r"(?<=[a-z])(?<!\bop)(?<!\bno)\.(?=[a-z])", r)      # Sph.renkl.nge：重音字母丢了
        level = "mid" if lost else "high"
        why += "，有字母丢失" if lost else ""
        both = re.match(rf"(.+?) ((?:{_any})\s*:\s*.+)$", r)                 # Ravel: Tzigane 拉威尔：茨冈
        tail = re.match(rf"([^{_cjk}]+?) ({_any})\s*([{_cjk}].*)$", r)       # Alla turca 莫扎特土耳其进行曲
        if player:
            f["artist"] = (player, "这一组文件名里共同的演奏者", "high" if k > 2 and len(player.split()) > 1 else "mid")
            if " _ " in r:
                a, b = r.split(" _ ", 1)
                r = f"{_flip(a)}: {b}"
            elif " - " in r:
                r = r.replace(" - ", ": ", 1)
            f["title"] = (_tidy(both.group(2) if both else r), why, level)
        elif colon_ok and c:
            m = re.match(_any, c.group(1))
            f["artist"] = (_names[m.group()], f"文件名冒号前的作曲家“{c.group(1)}”", "high") if m else (c.group(1), "文件名冒号前面，不在认得的作曲家里", "mid")
            f["title"] = (_tidy(c.group(2)), why, level)
        elif tail:
            f["artist"] = (_names[tail.group(2)], f"文件名里的作曲家“{tail.group(2)}”", "high")
            f["title"] = (_tidy(f"{tail.group(3)} {tail.group(1)}"), "文件名，中文名在前", level)
        elif dash:
            a, b = r.split(" - ")
            f["artist"], f["title"] = (a, "这一组都是“歌手 - 曲名”", "high"), (_tidy(b), why, level)
        else:
            f["title"] = (_tidy(r), why, level)
        out.append(f)
    return out


def read(items):
    """items: [(编号, 路径, 标签里的歌手)]。返回 {编号: {字段: (值, 依据, 把握)}}，不是古典合集的不管。"""
    folders, out = defaultdict(list), {}
    for i, path, artist in items:
        p = PurePosixPath(path)
        name, n = strip_track(p.stem)
        if n:
            folders[p.parent].append((n, i, _norm(name), artist))
    for files in folders.values():
        files.sort(key=lambda x: x[0])
        if len(files) < 5 or sum(bool(_work.search(x[2])) for x in files) < len(files) * 0.3:
            continue
        runs = []
        for x in files:
            if runs and runs[-1][0][2].split(" ")[0] == x[2].split(" ")[0]:
                runs[-1].append(x)
            else:
                runs.append([x])
        series = {}                                      # 同系列另一张的标签：万宝路(1) → 万宝路(2)
        key = lambda s: re.sub(r"\W*(\d+|I{1,3}|IV|V)\W*$", "", s)
        runs = [r for r in runs if len(r) >= 4 and re.search(rf"[{_cjk}]", r[0][2].split(" ")[0])]
        for r in runs:
            a = {x[3] for x in r}
            if len(a) == 1 and not is_placeholder(next(iter(a))):
                series[key(r[0][2].split(" ")[0])] = (a.pop(), r[0][2].split(" ")[0])
        for r in runs:
            found, k = _run([x[2] for x in r]), key(r[0][2].split(" ")[0])
            for pos, (x, f) in enumerate(zip(r, found), 1):
                f["track"] = (str(pos), "在这一组里的顺序", "mid")
                if "artist" not in f and k in series and series[k][1] != r[0][2].split(" ")[0]:
                    f["artist"] = (series[k][0], f"同系列的“{series[k][1]}”标签里是这位", "mid")
                out[x[1]] = f
    return out
