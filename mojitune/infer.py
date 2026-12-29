"""第 3 步 推断：从文件名和目录名推出歌手、歌名，去掉序号和网站广告。"""
import re
import unicodedata
from collections import Counter

from opencc import OpenCC

_t2s = OpenCC("t2s")

URL = r"(?:https?://)?(?:www\.)?[a-z0-9][a-z0-9-]*\.(?:com|net|cn|org|cc|tv)(?:\.cn)?(?![a-z])"
_url = re.compile(URL, re.I)
_ad = re.compile(rf"[\[【(（☆★]*\s*www\.[^\s\[\]()（）]{{2,20}}\.(?:com|net|cn|org|cc)\s*[\]】)）☆★]*|[\[【(（☆★]*\s*{URL}\s*[\]】)）☆★]*|[\[【(（]?\s*QQ群?\s*[:：]?\s*\d{{5,}}\s*[\]】)）]?", re.I)
_quality = re.compile(r"[\[(（]?(?<![a-z\d])\d{2,3}\s*k(?:bps)?\b[\])）]?|CD音质|高音质|无损音质", re.I)
_collector = re.compile(r"收集整理|免费下载|卡号网|音乐网$|宣传联系")
_video_id = re.compile(r"\s*\[[\w-]{11}\]$")
_placeholder = re.compile(
    r"^(未知.*|<.*>|佚名|群星|unknown.*|various( artists)?|va|曲目\s*\d+|(audio)?\s*track\s*\d+|音轨\s*\d+|"
    r"无标题.*|untitled|title|artist|新歌|默认.*|\W*|\d+)$", re.I)
# 这些目录名说的是类别或合集，不是歌手
_generic = re.compile(
    r"流行|经典|精选|合集|歌曲|音乐|民歌|原声|专辑|歌集|大碟|金曲|老歌|情歌|其他|其它|下载|收藏|新歌|主题|电视剧|电影|游戏|动漫|"
    r"台湾|香港|内地|大陆|日韩|日本|韩国|欧美|英语|国语|粤语|纯音乐|国产|风$|"
    r"\b(ost|cd|disc|vol|mp3|music|songs?|album|best|soundtrack|collection|japan|korea|jpop|kpop|cartoon|guitar?|old|new|various|master|mix)\b",
    re.I)
_track = re.compile(r"^\s*(?:(\d{4})(?=\s*\.{2,})|[\[(（【]\s*(\d{1,3})\s*[\])）】]|(\d{1,3})(?=\s*[.\-_、．)）])|(\d{2,3})(?=\s)|"
                    r"(\d{1,2})(?=[\u3041-\u9fff《])(?![年月日点朵个度]))[\s.\-_、．)）]*")


def fold(s):
    """用于比较：繁转简、忽略大小写、重音、空格和标点。"""
    s = re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFKD", _t2s.convert(s or "")))      # é → e
    s = unicodedata.normalize("NFKC", s).lower().replace("&", "and")
    return re.sub(r"[\W_]+", "", s)


def is_placeholder(s):
    return not s or bool(_placeholder.match(s.strip()))


def clean(s, ad_names=()):
    """去掉广告、码率说明。返回 (干净文字, 是否去掉过广告)。"""
    if _collector.search(s):
        return "", True
    out = _ad.sub(" ", s)
    had_ad = out != s
    for a in ad_names:
        if a in out:
            out, had_ad = out.replace(a, " "), True
    tail = re.split(r"\s+-\s+", out)              # ID3v1 只有 30 字节，站名可能只剩前半截
    if len(tail) > 1 and len(tail[-1]) >= 4 and any(a.startswith(tail[-1]) for a in ad_names):
        out, had_ad = " - ".join(tail[:-1]), True
    out = re.sub(r"[\[(（【]\s*[\])）】]", " ", out)
    out = re.sub(r"\s{2,}", " ", out).strip(" -_|·☆★.,，")
    return out, had_ad


def learn_ad_names(values):
    """“新快音乐[v111.com]”里的“新快音乐”是站名：紧挨着网址、且反复出现的词。"""
    c = Counter()
    for v in values:
        for m in _url.finditer(v):
            before = re.sub(r"[\s\[【(（☆★]+$", "", v[:m.start()])
            name = re.split(r"[-\s_|—]", before)[-1]
            if 3 <= len(name) <= 12 and not re.search(r"[\[\](（.]", name) and not name.isascii():
                c[name] += 1
    return {n for n, k in c.items() if k >= 3}


def strip_track(name):
    m = _track.match(name)
    if m and name[m.end():].strip():
        return name[m.end():], int(next(g for g in m.groups() if g))
    return name, None


def is_code(name):
    """807、SHIN227、2004621653230335 这类编号，看不出歌名。"""
    n = re.sub(r"[\W_]+", "", name)
    if not n:
        return True
    if is_placeholder(name) or not re.search(r"\s", name.strip()) and re.fullmatch(r"[a-z]+\d{2,}|[a-z]{3,}\d", n, re.I):
        return True
    digits = sum(c.isdigit() for c in n)
    return n.isascii() and (digits == len(n) or digits >= 3 and digits / len(n) >= 0.4
                            or bool(re.fullmatch(r"(track|cd|disc|music|audio|song)\d+", n, re.I)))


class Known:
    """这批歌的标签里，以及输出文件夹里（library）已经出现过的歌手，用来认目录名和文件名。不写死任何名单。"""

    def __init__(self, artists, library=()):
        count, names = Counter(), {}
        library = [x for a in library for x in {a, *re.split(r"\s*[&、,，/;；]\s*", a)}]
        sure = {fold(a) for a in library}           # 用户确认过才输出的，一首也算
        for a in (*artists, *library):
            f = fold(a)
            if len(f) >= 2 and not is_placeholder(a) and not _generic.search(a) and not _url.search(a):
                count[f] += 1
                names.setdefault(f, Counter())[_t2s.convert(a.strip())] += 1
        self.count = count
        self.names = {f: n.most_common(1)[0][0] for f, n in names.items() if count[f] >= 2 or f in sure}

    def get(self, s):
        return self.names.get(fold(s))


def folder_artist(parts, known):
    """从最近的一层目录往上找。返回 (歌手, 依据, 把握) 或 None。"""
    guess = None
    for i, part in enumerate(reversed(parts)):
        name = clean(strip_track(part)[0])[0]
        if a := known.get(name):
            return a, f"目录“{part}”，且曲库里 {known.count[fold(a)]} 首标签是这位歌手", "high"
        # “中孝介 -《心绊情歌》”“Bon.Jovi.-.[Bounce]”
        head = re.split(r"\s*[.\s]?-[.\s]?\s*|[《\[]", name)[0].replace(".", " ").strip()
        if head and head != name and (a := known.get(head)):
            return a, f"目录“{part}”的开头，且曲库里有这位歌手", "high"
        if guess is None and i < len(parts) - 1 and name and not is_code(name) \
                and not re.search(r"[《\[\]]", name) and not _generic.search(name) and len(name) <= 24:
            guess = (name, f"只有目录名“{part}”这一个线索", "low")
    return guess


def parse_name(stem, parts, known, ad_names=()):
    """拆文件名。返回 {title, artist, track}，每项是 (值, 依据, 把握)。"""
    out = {}
    s = _video_id.sub("", stem).replace("_", " ")
    if s.count(".") >= 3 and " " not in s.strip():
        s = s.replace(".-.", " - ").replace(".", " ")
    s = clean(_quality.sub(" ", s), ad_names)[0]
    s, n = strip_track(s)
    if n and n < 200:                      # 更大的是大合集里的编号，不是专辑序号
        out["track"] = (str(n), "文件名开头的序号", "mid")
    if is_code(s):
        return out
    s = s.strip(" -")
    if len(re.findall(r"[\[【]", s)) >= 3:                          # [歌名]-[日期]-[歌手]-[专辑]，顺序没有定规
        out["title"] = (s, "文件名里有多段方括号，分不清哪段是歌名", "low")
        return out
    m = re.fullmatch(r"[\[【(（][^\])）】]*[\]】)）]\s*(.+)", s)      # [经典歌曲]-一剪梅
    if m:
        s = m.group(1).strip(" -")
    m = re.fullmatch(r"(.+?)\s*[\[【(（]([^\])）】]+)[\]】)）]", s)    # 一剪梅[高胜美]
    if m and (a := known.get(m.group(2))):
        out["artist"] = (a, "文件名括号里是已知歌手", "high")
        out["title"] = (m.group(1).strip(" -"), "文件名", "high")
        return out
    seg = [x.strip() for x in re.split(r"\s+-+\s+|—+|–|(?<=[^\x00-\x7f])\s*-\s*|\s*-\s*(?=[^\x00-\x7f])", s) if x.strip()]
    if len(seg) == 1 and s.count("-") == 1:
        seg = [x.strip() for x in s.split("-") if x.strip()]
    if len(seg) > 1:
        hit = next((i for i, x in enumerate(seg) if known.get(x)), None)
        if hit is not None:
            rest = [x for i, x in enumerate(seg) if i != hit and fold(x) != fold(seg[hit]) and not is_code(x)]
            out["artist"] = (known.get(seg[hit]), f"文件名里的“{seg[hit]}”是已知歌手", "high")
            if rest:
                out["title"] = (rest[0], "文件名去掉歌手后的部分", "high" if len(rest) == 1 else "mid")
            return out
        if len(seg) == 2:
            fa = folder_artist(parts, known)
            if not (fa and fa[2] == "high"):
                out["artist"] = (seg[0], "文件名横线前面，未核实是不是歌手", "low")
                out["title"] = (seg[1], "文件名横线后面", "low")
                return out
        out["title"] = (s, "文件名", "mid")
        return out
    words = s.split()
    if len(words) >= 2 and not s.isascii():                          # 海阔天空 信乐团
        for artist, rest in ((words[-1], words[:-1]), (words[0], words[1:])):
            if a := known.get(artist):
                out["artist"] = (a, f"文件名里的“{artist}”是已知歌手", "high")
                out["title"] = (" ".join(rest), "文件名去掉歌手后的部分", "high")
                return out
    out["title"] = (s, "文件名", "high")
    return out


def tidy_title(title, artist, known):
    """标签里的歌名带着序号、歌手或扩展名时去掉：02-花园-梁静茹 → 花园。"""
    t = re.sub(r"\.(mp3|wma)$", "", title, flags=re.I)
    m = re.match(r"^\s*\d{1,2}\s*[.\-、]\s*(?=\D)|^\s*\d{2}\s+(?=[\u3041-\u9fff])", t)
    if m:
        t = t[m.end():]
    seg = [x.strip() for x in re.split(r"\s*-+\s*", t)]
    if len(seg) == 2:
        rest = [x for x in seg if not (known.get(x) or artist and fold(x) == fold(artist))]
        if len(rest) == 1 and rest[0]:
            t = rest[0]
    return re.sub(r"[\s‘“《(（]+$", "", t).strip() or title


def tidy_album(album, track):
    """《依然范特西》 → 依然范特西；03 髮如雪（序号正好是 3）→ 髮如雪。"""
    m = re.fullmatch(r"[《【\[]([^《》【】\[\]]+)[》】\]]", album)
    a = m.group(1).strip() if m else album
    m = re.match(r"^(\d{2})[\s.]+(?=\D)", a)
    if m and track and int(m.group(1)) == int(track):
        a = a[m.end():]
    return a


_AD = re.compile(r"天籁村|花木兰音乐|音乐网|音樂網|官方网站|试听更多|正版CD|诚信mp3|音乐CLUB|抢先听|歌曲的版权|更多精彩|音乐地带|收藏[）)]?$|\[club$|https?:|www\.|\.(com|net|cn)\b", re.I)
_NOT_ARTIST = re.compile(r"^(ost|e|soundtrack|original soundtrack|various( (stars|artists))?|合辑various|群星|unknown( artist)?|\[unknown\]|电视原声带|原声带|校园民谣|葫芦丝|古筝|配乐|奥斯卡)$"
                         r"|ost$|插曲$|主题曲|名曲$|精选$|greatest.?hits|演唱会|电视剧$|^《.*》$|^【.*】$", re.I)


def suspect(title, artist):
    """原标签里的字没有乱码，但看着不像歌名或歌手。返回 {字段: 原因}。"""
    out = {}
    if _AD.search(title or ""):
        out["title"] = "像网站广告"
    elif re.fullmatch(r"\d+", title or "") or title and _odd_brackets(title) and len(title.encode("gb18030")) < 26:      # 更长的是老标签 30 字节截断，歌名本身没错
        out["title"] = "不像完整的歌名"
    if artist:
        if _AD.search(artist):
            out["artist"] = "像网站广告"
        elif _NOT_ARTIST.search(artist):
            out["artist"] = "像合辑或作品名，不是歌手"
        elif re.match(r"0\d\d?\D", artist) or _odd_brackets(artist):
            out["artist"] = "不像完整的歌手名"
        elif title and fold(title) == fold(artist):
            out["artist"] = "和歌名一样"
    return out


def _odd_brackets(s):
    return any(s.count(a) != s.count(b) for a, b in ("()", "[]", "（）", "《》"))
