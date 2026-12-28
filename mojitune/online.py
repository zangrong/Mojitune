"""第 4 步 识别：只发送声音指纹、歌名、歌手，不上传音频。

文字查询走 iTunes 公开曲库和 MusicBrainz；指纹查询走 AcoustID（需要用户自己的 key）。
结果都缓存在本地，重复运行不会重复请求。
"""
import difflib
import json
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .infer import fold

UA = "Mojitune/0.1"


class Limit:
    def __init__(self, seconds):
        self.gap, self.next, self.lock = seconds, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.gap
        time.sleep(at - now)


LIMITS = {"itunes": Limit(3.1), "musicbrainz": Limit(1.1), "acoustid": Limit(0.4)}


class Offline(Exception):
    """连不上或被限流。和“查过了，没有”是两回事，不能混在一起。"""


DOWN = {}          # 服务: [连续失败次数, 在此之前先不再打扰它]


def fetch(service, url, data=None):
    """对方连续忙 3 次就歇 10 分钟，免得拖住其他查询，也不给它添负担。"""
    state = DOWN.setdefault(service, [0, 0.0])
    if time.monotonic() < state[1]:
        raise Offline(f"{service} 正忙，暂时跳过")
    try:
        r = _fetch(service, url, data)
    except Offline:
        state[0] += 1
        if state[0] >= 3:
            state[:] = [0, time.monotonic() + 600]
        raise
    state[0] = 0
    return r


def _fetch(service, url, data):
    for attempt in range(3):
        LIMITS[service].wait()
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429, 500, 502, 503):
                raise Offline(f"{service} 返回 {e.code}") from e
            time.sleep(4 * (attempt + 1))
        except (OSError, ValueError):
            time.sleep(2 * (attempt + 1))
    raise Offline(f"{service} 暂时连不上或被限流")


_ASKING = [threading.Lock() for _ in range(256)]


def cached(db, lock, key, get):
    """同一个问题同时只问一次，后来的等前一个的答案。"""
    with _ASKING[hash(key) % 256]:
        return _cached(db, lock, key, get)


def _cached(db, lock, key, get):
    with lock:
        r = db.execute("SELECT response FROM lookups WHERE key=?", (key,)).fetchone()
    if r:
        return json.loads(r["response"])
    v = get()
    with lock:
        db.execute("INSERT OR REPLACE INTO lookups VALUES(?,?,?)",
                   (key, json.dumps(v, ensure_ascii=False), time.time()))
        db.commit()
    return v


def itunes(title, artist, country="tw"):
    q = urllib.parse.urlencode({"term": f"{title} {artist}".strip(), "country": country,
                                "entity": "song", "limit": 25})
    return [{"title": x.get("trackName", ""), "artist": x.get("artistName", ""),
             "album": x.get("collectionName"), "track": x.get("trackNumber"),
             "year": (x.get("releaseDate") or "")[:4] or None,
             "duration": (x.get("trackTimeMillis") or 0) / 1000 or None,
             "cover": (x.get("artworkUrl100") or "").replace("100x100", "600x600") or None,
             "source": f"iTunes（{country}）"}
            for x in fetch("itunes", "https://itunes.apple.com/search?" + q).get("results", [])]


def _lucene(s):
    return re.sub(r'([+\-&|!(){}\[\]^"~*?:\\/])', r"\\\1", s)


def musicbrainz(title, artist):
    q = f'recording:"{_lucene(title)}"' + (f' AND artist:"{_lucene(artist)}"' if artist else "")
    d = fetch("musicbrainz", "https://musicbrainz.org/ws/2/recording?" +
              urllib.parse.urlencode({"query": q, "limit": 25, "fmt": "json"}))
    out = []
    for x in d.get("recordings", []):
        rel = next(iter(sorted(x.get("releases", []), key=lambda r: r.get("date") or "9999")), {})
        media = (rel.get("media") or [{}])[0]
        track = (media.get("track") or [{}])[0].get("number", "")
        out.append({"title": x.get("title", ""),
                    "artist": "".join(a["name"] + a.get("joinphrase", "") for a in x.get("artist-credit", [])),
                    "aliases": [al["name"] for a in x.get("artist-credit", [])
                                for al in a.get("artist", {}).get("aliases") or []],
                    "album": rel.get("title"), "track": track if track.isdigit() else None,
                    "year": (rel.get("date") or "")[:4] or None,
                    "duration": (x.get("length") or 0) / 1000 or None,
                    "cover": f"https://coverartarchive.org/release/{rel['id']}/front-500" if rel.get("id") else None,
                    "source": "MusicBrainz"})
    return out


def fingerprint(path):
    exe = shutil.which("fpcalc")
    if not exe:
        raise Offline("没有找到 fpcalc，请先安装 chromaprint")
    r = subprocess.run([exe, "-json", path], capture_output=True, timeout=120)
    if r.returncode and not r.stdout:
        raise ValueError(r.stderr.decode(errors="replace")[:200])
    d = json.loads(r.stdout)
    return d["fingerprint"], round(d["duration"])


def key_works(key):
    """带一个假指纹去问：key 对就说指纹不对（代码 3），key 错就说 key 无效（代码 4）。不发送任何歌曲信息。"""
    body = urllib.parse.urlencode({"client": key, "fingerprint": "x", "duration": 10, "format": "json"}).encode()
    LIMITS["acoustid"].wait()
    try:
        with urllib.request.urlopen(urllib.request.Request("https://api.acoustid.org/v2/lookup", data=body, headers={"User-Agent": UA}), timeout=15):
            return True
    except urllib.error.HTTPError as e:
        try:
            code = json.load(e)["error"]["code"]
        except (ValueError, KeyError, TypeError):
            code = None
        if code in (3, 4):
            return code == 3
        raise Offline(f"acoustid 返回 {e.code}") from e
    except OSError as e:
        raise Offline("acoustid 连不上") from e


def acoustid(fp, duration, key):
    body = urllib.parse.urlencode({"client": key, "fingerprint": fp, "duration": duration,
                                   "meta": "recordings releasegroups compress", "format": "json"}).encode()
    d = fetch("acoustid", "https://api.acoustid.org/v2/lookup", body)
    out = []
    for res in d.get("results", []):
        for x in res.get("recordings", []):
            if x.get("title"):
                rg = (x.get("releasegroups") or [{}])[0]
                out.append({"title": x["title"], "artist": "".join(
                    a["name"] + a.get("joinphrase", "") for a in x.get("artists", [])),
                    "album": rg.get("title"), "duration": x.get("duration"),
                    "score": res.get("score", 0), "audio": True, "source": "声音指纹（AcoustID）"})
    return out


def _core(s):
    """去掉括号里的说明：夜曲 (Live) → 夜曲"""
    return fold(re.sub(r"[(（\[【《].*?[)）\]】》]", "", s)) or fold(s)


def _same_artist(a, name):
    """'same' 一致或互相包含；'near' 只差一个字或拼写小差；否则 None。"""
    x, y = fold(a), fold(name)
    if x == y or len(x) >= 2 and x in y or len(y) >= 2 and y in x:
        return "same"
    for part in re.split(r"[&,、/，]|feat\.?|with", name):
        y = fold(part)
        if len(x) == len(y) >= 3 and not x.isascii() and sum(i != j for i, j in zip(x, y)) == 1:
            return "near"                          # 叶倩文 / 葉蒨文
        if min(len(x), len(y)) >= 8 and x.isascii() and difflib.SequenceMatcher(None, x, y).ratio() >= 0.9:
            return "near"                          # Micheal Jackson / Michael Jackson
    return None


_VERSION = re.compile(r"live|remix|mix|伴奏|instrumental|karaoke|demo|演唱会|現場|现场|cover|翻唱|dj|acoustic|纯音乐|piano|钢琴", re.I)


def match(c, title, artist, duration):
    """候选与本地这首是否同一首。返回 high / mid / None，以及依据。"""
    if _core(c["title"]) != _core(title):
        if difflib.SequenceMatcher(None, _core(c["title"]), _core(title)).ratio() < 0.88:
            return None, ""
    near = False
    if artist:
        how = {_same_artist(artist, n) for n in [c["artist"], *c.get("aliases", [])]}
        if not how & {"same", "near"}:
            return None, ""
        near = "same" not in how
    gap = abs(c["duration"] - duration) if c.get("duration") and duration else None
    if gap is None or gap > 12:
        return None, ""
    same_version = set(m.lower() for m in _VERSION.findall(c["title"])) == set(m.lower() for m in _VERSION.findall(title))
    if gap <= 3 and artist and same_version:
        return "high", ("歌名一致，歌手写作“" + c["artist"] + "”" if near else "歌名、歌手一致") + f"，时长差 {gap:.0f} 秒"
    return "mid", ("歌名、歌手一致" if artist else "只有歌名一致") + f"，时长差 {gap:.0f} 秒" + \
        ("" if same_version else "，但版本说明不同")


_COMPILATION = re.compile(r"精选|精選|best|greatest|hits|collection|合辑|合輯|essential|经典|經典|anthology|金曲", re.I)


def best(cands, title, artist, duration, album=None):
    ok = []
    for c in cands:
        level, why = match(c, title, artist, duration)
        if level:
            gap = abs(c["duration"] - duration)
            same = bool(album and c.get("album") and _core(album) == _core(c["album"]))
            ok.append((level != "high", not same, bool(_COMPILATION.search(c.get("album") or "")),
                       c.get("year") or "9999", gap, c, level, why))
    if not ok:
        return None
    ok.sort(key=lambda x: x[:5])
    *_, c, level, why = ok[0]
    return {**c, "level": level, "basis": f"{c['source']}：{why}"}


def lookup_text(db, lock, title, artist, duration, album=None, countries=("tw", "hk")):
    """先 iTunes 后 MusicBrainz。查不到返回 None；连不上抛 Offline。"""
    key = f"{fold(title)}|{fold(artist)}"
    found, errors = None, []
    steps = [(f"itunes:{c}:{key}", lambda c=c: itunes(title, artist, c)) for c in countries]
    steps.append((f"mb:{key}", lambda: musicbrainz(title, artist)))
    for k, get in steps:
        try:
            hit = best(cached(db, lock, k, get), title, artist, duration, album)
        except Offline as e:
            errors.append(str(e))
            continue
        if hit and hit["level"] == "high":
            return hit
        found = found or hit
    if not found and errors:
        raise Offline("；".join(sorted(set(errors))))
    return found


def itunes_albums(album, artist, country):
    q = urllib.parse.urlencode({"term": f"{album} {artist}".strip(), "country": country, "entity": "album", "limit": 25})
    return [{"album": x.get("collectionName", ""), "artist": x.get("artistName", ""), "year": (x.get("releaseDate") or "")[:4] or None,
             "cover": (x.get("artworkUrl100") or "").replace("100x100", "600x600") or None}
            for x in fetch("itunes", "https://itunes.apple.com/search?" + q).get("results", [])]


def lookup_album(db, lock, album, artist, countries=("tw", "jp")):
    """按专辑补年份和封面，一张专辑只查一次。专辑名和歌手都要一致才算。"""
    def name(s):
        return fold(re.sub(r"original soundtrack|オリジナル・?サウンドトラック|soundtrack|\bost\b|- (single|ep)$", "", _core(s) and re.sub(r"[(（\[【].*?[)）\]】]", "", s) or s, flags=re.I))
    if _COMPILATION.search(album) or len(name(album)) < 2:
        return None
    for c in countries:
        for x in cached(db, lock, f"album:{c}:{fold(album)}|{fold(artist)}", lambda: itunes_albums(album, artist, c)):
            if name(x["album"]) == name(album) and _same_artist(artist, x["artist"]):
                return {**x, "basis": f"iTunes（{c}）：专辑名、歌手一致"}
    return None


def lookup_audio(db, lock, path, sha, key):
    fp, dur = fingerprint(path)
    cands = cached(db, lock, f"acoustid:{sha}", lambda: acoustid(fp, dur, key))
    cands = [c for c in cands if c["score"] >= 0.8 and
             (not c.get("duration") or abs(c["duration"] - dur) <= 10)]
    if not cands:
        return None
    c = max(cands, key=lambda c: c["score"])
    names = {_core(x["title"]) for x in cands}
    level = "high" if c["score"] >= 0.92 and len(names) == 1 else "mid"
    return {**c, "audio": True, "level": level, "basis": f"声音指纹吻合度 {c['score']:.0%}" +
            ("" if len(names) == 1 else f"，但有 {len(names)} 个不同歌名")}


def reconcile(p, hit):
    """指纹认出的是“声音”，要和已有线索互相印证，库里也有错配（老歌被认成有声书）。

    返回 (要写入的歌名, 歌手, 把握)；和已有歌名矛盾时返回 None，保持未识别。
    """
    title, artist = p.get("title"), p.get("artist")
    if not hit.get("artist"):
        return None
    t_ok = a_ok = False
    if title:
        x, y = _core(title["value"]), _core(hit["title"])
        t_ok = x == y or min(len(x), len(y)) >= 2 and (x in y or y in x) or difflib.SequenceMatcher(None, x, y).ratio() >= 0.8
        if not t_ok:
            return None
    if artist:
        a_ok = bool(_same_artist(artist["value"], hit["artist"]))
        if not a_ok and artist["level"] != "low":
            return None                            # 标签写明的歌手和指纹不同，留给人判断
    level = "high" if hit["level"] == "high" and (t_ok or a_ok) else "mid"
    return (title["value"] if title else hit["title"],
            artist["value"] if artist and a_ok else hit["artist"], level)
