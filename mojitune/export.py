"""第 7、8 步：wma 转 mp3、写标签、复制到新文件夹、核对、撤销。

原文件只读。所有写入都发生在用户选的新文件夹里。
"""
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from send2trash import send2trash
from tinytag import TinyTag

from .db import setting
from .scan import AUDIO, audio_range, hashes, scan

BITRATES = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
BITRATES_LOW = (16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)    # 采样率低于 32k 时可用


# ---------- 写标签（ID3v2.3） ----------

def _frame(name, body):
    return name.encode() + len(body).to_bytes(4, "big") + b"\x00\x00" + body


def id3v2(tags, cover=None):
    """tags: title/artist/album/albumartist/track/year；cover: (mime, bytes)。"""
    names = {"title": "TIT2", "artist": "TPE1", "album": "TALB", "albumartist": "TPE2", "track": "TRCK", "year": "TYER"}
    out = b""
    for k, f in names.items():
        if v := str(tags.get(k) or "").strip():
            out += _frame(f, b"\x01" + v.encode("utf-16"))
    if cover:
        out += _frame("APIC", b"\x00" + cover[0].encode() + b"\x00\x03\x00" + cover[1])
    out += b"\x00" * 512
    n = len(out)
    return b"ID3\x03\x00\x00" + bytes([n >> 21 & 127, n >> 14 & 127, n >> 7 & 127, n & 127]) + out


def write_mp3(src, dst, tags, cover):
    """新标签 + 原音频数据，音频一个字节都不动。"""
    with open(src, "rb") as f, open(dst, "wb") as g:
        a, b = audio_range(f, os.path.getsize(src))
        g.write(id3v2(tags, cover))
        f.seek(a)
        left = b - a
        while left and (chunk := f.read(min(1 << 20, left))):
            g.write(chunk)
            left -= len(chunk)


# ---------- 转换 ----------

def pick_bitrate(kbps, samplerate):
    """略高于原码率即可，再高音质也不会变好。"""
    table = BITRATES if (samplerate or 44100) >= 32000 else BITRATES_LOW
    return next((b for b in table if b >= (kbps or 128) * 1.1), table[-1])


def _ffmpeg(*args):
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("没有找到 ffmpeg，不能转换格式")
    return subprocess.run([exe, "-hide_banner", "-nostdin", "-v", "error", *args], capture_output=True, text=True, errors="replace")


def convert(src, dst):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels,bit_rate:format=bit_rate",
                        "-of", "json", src], capture_output=True)
    d = json.loads(r.stdout)
    a = d["streams"][0]
    kbps = int(a.get("bit_rate") or d["format"].get("bit_rate") or 0) / 1000
    rate = pick_bitrate(kbps, int(a["sample_rate"]))
    r = _ffmpeg("-y", "-i", src, "-map", "0:a:0", "-vn", "-map_metadata", "-1", *(["-ac", "2"] if a["channels"] > 2 else []),
                "-c:a", "libmp3lame", "-b:a", f"{rate}k", "-id3v2_version", "0", "-write_id3v1", "0", dst)
    if r.returncode or not os.path.exists(dst):
        raise RuntimeError("转换失败：" + r.stderr.strip()[-200:])
    return rate


def seconds(path):
    """完整解码一遍，返回实际时长；解码出错抛异常。"""
    r = subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0",
                        "-f", "null", "-progress", "pipe:1", "-"], capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise RuntimeError("解码失败：" + r.stderr.strip()[-200:])
    us = re.findall(r"out_time_us=(\d+)", r.stdout)
    return int(us[-1]) / 1e6 if us else 0.0


# ---------- 命名 ----------

_KO = ("g kk n d tt r m b pp s ss _ j jj ch k t p h".replace("_", "-").split(" "), "a ae ya yae eo e yeo ye o wa wae oe yo u wo we wi yu eu ui i".split(" "),
       " k k k n n n t l k m p l l p l m p p t t ng t t k t p t".split(" "))


def portable(s):
    """é、バ、마 在系统里各有两种存法，访达往某些移动硬盘上拷会因此报“已存在”。换成只有一种存法的写法：e、ハ゛、ma。"""
    out = ""
    for c in unicodedata.normalize("NFC", s):
        d = unicodedata.normalize("NFD", c)
        if "가" <= c <= "힣":
            n = ord(c) - 0xAC00
            c = _KO[0][n // 588].strip("-") + _KO[1][n % 588 // 28] + _KO[2][n % 28]
        elif d != c:
            c = "".join({"\u3099": "゛", "\u309a": "゜"}.get(x, "" if unicodedata.combining(x) else x) for x in d)
        out += c
    return out


def safe(s, limit=60 if os.name == "nt" else 80):      # Windows 整条路径不能超过 260 字
    s = re.sub(r'[/\\:*?"<>|\x00-\x1f]', "_", portable(s)).strip(" .")
    while len(s.encode()) > limit * 3 or len(s) > limit:
        s = s[:-1].rstrip(" .")
    if re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", s, re.I):      # Windows 不许用的名字
        s = "_" + s
    return s or "_"


def target(tags):
    track = str(tags.get("track") or "")
    name = (f"{int(track):02d} " if track.isdigit() else "") + safe(tags["title"])
    return Path(safe(tags.get("albumartist") or tags["artist"])) / safe(tags.get("album") or "未知专辑") / (name + ".mp3")


def values(proposal):
    return {k: v["value"] for k, v in proposal.items() if v.get("value")}


# ---------- 输出 ----------

def folder_cover(src, cache):
    """同一文件夹里的封面图（cover/folder/front.jpg，或唯一的一张）。大图缩到 1000 像素。"""
    d = os.path.dirname(src)
    if ("dir", d) in cache:
        return cache["dir", d]
    names = os.listdir(d)
    images = [n for n in names if n.lower().endswith((".jpg", ".jpeg", ".png")) and not re.search(r"back|inside|logo|booklet|cd\.jpg", n, re.I)]
    front = [n for n in images if re.search(r"cover|folder|front|封面", n, re.I)] or (images if len(images) == 1 else [])
    out = None
    if front and sum(Path(n).suffix.lower() in AUDIO for n in names) <= 60:        # 歌太多的是杂烩文件夹，不是一张专辑
        r = subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-nostdin", "-i", os.path.join(d, min(front, key=len)), "-frames:v", "1",
                            "-vf", "scale='min(1000,iw)':-2", "-q:v", "3", "-f", "mjpeg", "-"], capture_output=True)
        out = ("image/jpeg", r.stdout) if r.stdout[:3] == b"\xff\xd8\xff" else None
    cache["dir", d] = out
    return out


def _cover(src, tags, cache):
    try:
        img = TinyTag.get(src, image=True).images.any
        if img and img.data[:3] == b"\xff\xd8\xff":
            return "image/jpeg", img.data
        if img and img.data[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png", img.data
    except Exception:
        pass
    if tags.get("album") and (img := folder_cover(src, cache)):
        return img
    url = tags.get("cover")
    if not url or not url.startswith("https://"):
        return None
    if url not in cache:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mojitune/0.1"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read(8 << 20)
            cache[url] = ("image/jpeg", data) if data[:3] == b"\xff\xd8\xff" else \
                ("image/png", data) if data[:8] == b"\x89PNG\r\n\x1a\n" else None
        except OSError:
            cache[url] = None
    return cache[url]


def export_one(src, dst, tags, cache):
    """写到临时文件，核对通过才改成正式名字。返回 (是否转换, 说明)。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".mp3", prefix=".mojitune-", dir=dst.parent)
    os.close(fd)
    mid = tmp + ".audio.mp3"
    try:
        with open(src, "rb") as f:
            head = f.read(4)
        is_mp3 = src.lower().endswith(".mp3") and head != b"RIFF"
        note = ""
        if is_mp3:
            write_mp3(src, tmp, tags, _cover(src, tags, cache))
            if hashes(tmp)[1] != hashes(src)[1]:
                raise RuntimeError("核对不通过：音频内容变了")
        else:
            before = seconds(src)
            rate = convert(src, mid)
            write_mp3(mid, tmp, tags, _cover(src, tags, cache))
            after = seconds(tmp)
            if abs(before - after) > max(0.5, before * 0.005):
                raise RuntimeError(f"核对不通过：时长 {before:.1f} 秒变成 {after:.1f} 秒")
            note = f"转成 mp3 {rate}k"
        t = TinyTag.get(tmp)
        for k in ("title", "artist", "album"):
            if (getattr(t, k) or "") != str(tags.get(k) or "").strip():
                raise RuntimeError(f"核对不通过：标签 {k} 没写对")
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
        return not is_mp3, note
    finally:
        for p in (tmp, mid):
            if os.path.exists(p):
                os.unlink(p)


def check_out(root, out):
    if not str(out).strip():
        raise ValueError("先选输出文件夹")
    out = Path(out).expanduser().resolve()
    root = Path(root).resolve()
    if out == root or root in out.parents or out in root.parents:
        raise ValueError("输出文件夹不能和原音乐文件夹互相包含，请另选一个")
    return out


def to_trash(path):
    path = os.path.abspath(path)
    if os.path.exists("/usr/bin/trash"):            # 较新的 macOS 自带，废纸篓里能“放回原处”
        subprocess.run(["/usr/bin/trash", path], check=True, capture_output=True)
        return
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(os.path.splitdrive(path)[0] + "\\") != 3:
            raise ValueError("这个文件在 U 盘或网络盘上，没有回收站，为免直接删掉，没有移动")
    send2trash(path)


def waiting_here(db, lock):
    """直接在原文件夹处理时要动的歌：只限当前音乐文件夹里已通过的。相同的拷贝各自写标签，不删。"""
    with lock:
        return db.execute("""SELECT * FROM tracks WHERE status='approved' AND root=(SELECT value FROM settings WHERE key='root')
                             AND id NOT IN(SELECT track_id FROM exports WHERE ok=1 AND undone=0) ORDER BY path""").fetchall()


def waiting(db, lock):
    """已通过的歌里还要输出的，以及已通过的全部。完全相同的只输出一份。"""
    with lock:
        rows = db.execute("SELECT * FROM tracks WHERE status='approved' ORDER BY path").fetchall()
        done = {r["track_id"] for r in db.execute("SELECT track_id FROM exports WHERE ok=1 AND undone=0")}
        seen_audio = {r["audio_sha256"] for r in db.execute(
            "SELECT t.audio_sha256 FROM exports e JOIN tracks t ON t.id=e.track_id WHERE e.ok=1 AND e.undone=0")}
        # 已并到别的歌里的，完全相同的拷贝也不再输出；留下的那首自己除外
        merged = {}
        for r in db.execute("SELECT audio_sha256,merged_into FROM tracks WHERE status='merged'"):
            merged.setdefault(r[0], set()).add(r[1])
    todo = []
    for r in rows:
        if r["id"] in done or r["audio_sha256"] in seen_audio or r["id"] not in merged.get(r["audio_sha256"], {r["id"]}):
            continue
        seen_audio.add(r["audio_sha256"])
        todo.append(r)
    return todo, rows


def artists_in(out):
    """输出文件夹里已有的歌手名。只读标签。"""
    def artist(p):
        try:
            return TinyTag.get(p, duration=False).artist
        except Exception:                       # 坏文件不影响扫描
            return None
    files = [os.path.join(d, f) for d, _, fs in os.walk(Path(out).expanduser()) for f in fs if Path(f).suffix.lower() in AUDIO and not f.startswith(".")]
    return {a.strip() for a in map(artist, files) if a and a.strip()}


def adopt(db, lock, out, progress=lambda d, t: None):
    """把输出文件夹里已有、但这份记录不认识的歌登记成“已输出”，之后才能和新歌比对重复。只读，不改文件。返回新登记的首数。"""
    out = str(Path(out).expanduser().resolve())
    if not os.path.isdir(out):
        return 0
    with lock:
        live = db.execute("SELECT e.id,e.dst,t.root,t.path FROM exports e JOIN tracks t ON t.id=e.track_id WHERE e.ok=1 AND e.undone=0").fetchall()
    skip = set()
    for r in live:
        own = r["root"] == out and Path(r["dst"]) == Path(out, r["path"])      # 按路径比：Windows 上斜杠可能混用
        try:
            st = os.stat(r["dst"])
            if not own:                                 # 按文件号认，不怕路径的大小写或编码写法不同
                skip.add((st.st_dev, st.st_ino))
        except OSError:
            if own:                                     # 登记过、后来被用户拿走的
                db.execute("DELETE FROM exports WHERE id=?", (r["id"],))
    scan(db, out, progress, skip)
    with lock:
        rows = db.execute("""SELECT * FROM tracks WHERE root=? AND (status='pending' OR status='approved'
                             AND id NOT IN(SELECT track_id FROM exports WHERE ok=1 AND undone=0))""", (out,)).fetchall()
        for r in rows:
            p = {k: {"value": v, "basis": "输出文件夹里已有", "level": "high"} for k, v in json.loads(r["tags"]).items()}
            mine = r["proposal"] if r["edited"] or r["status"] == "approved" else None      # 用户改过、通过的信息保留
            db.execute("UPDATE tracks SET status='approved',edited=1,merged_into=NULL,level=?,proposal=? WHERE id=?",
                       ("high" if "title" in p and "artist" in p else "none", mine or json.dumps(p, ensure_ascii=False), r["id"]))
            db.execute("DELETE FROM exports WHERE track_id=? AND undone=0", (r["id"],))
            path = str(Path(out, r["path"]))
            db.execute("INSERT INTO exports(run,track_id,src,dst,before,after,dst_sha256,converted,ok) VALUES('',?,?,?,?,?,?,0,1)",
                       (r["id"], path, path, r["tags"], json.dumps(values(p), ensure_ascii=False), r["sha256"]))
        db.commit()
    return len(rows)


def export(db, lock, out, progress=lambda d, t: None, stopped=lambda: False):
    todo, rows = waiting(db, lock)
    if not rows:
        raise ValueError("还没有通过的歌，先在“确认”里通过一些")
    out = Path(out).expanduser().resolve()
    for root in {r["root"] for r in todo}:
        check_out(root, out)
    run = time.strftime("%Y%m%d-%H%M%S")
    taken, jobs, skipped = set(), [], len(rows) - len(todo)
    for r in todo:
        tags = values(json.loads(r["proposal"]))
        rel = target(tags)
        dst, n = out / rel, 2
        while str(dst).lower() in taken or dst.exists():
            dst = out / rel.with_name(f"{rel.stem} ({n}).mp3")
            n += 1
        taken.add(str(dst).lower())
        jobs.append((r, tags, dst))
    need = sum(r["size"] for r, _, _ in jobs)
    out.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(out).free < need * 1.05 + (1 << 30):
        raise ValueError(f"磁盘空间不够，需要约 {need / 1e9:.1f} GB")
    cache, count = {}, {"ok": 0, "failed": 0, "skipped": skipped}

    def work(job):
        r, tags, dst = job
        if stopped():
            return None
        src = os.path.join(r["root"], r["path"])
        try:
            st = os.stat(src)
            if (st.st_size, st.st_mtime) != (r["size"], r["mtime"]):
                raise RuntimeError("原文件在扫描后变过，请重新扫描")
            conv, note = export_one(src, dst, tags, cache)
            return job, 1, conv, note, hashlib.sha256(dst.read_bytes()).hexdigest()
        except Exception as e:
            return job, 0, not r["path"].lower().endswith(".mp3"), str(e)[:300], None

    with ThreadPoolExecutor(4) as ex:
        for i, res in enumerate(ex.map(work, jobs), 1):
            if res:
                (r, tags, dst), ok, conv, note, sha = res
                with lock:
                    db.execute("INSERT INTO exports(run,track_id,src,dst,before,after,dst_sha256,converted,ok,note) "
                               "VALUES(?,?,?,?,?,?,?,?,?,?)",
                               (run, r["id"], os.path.join(r["root"], r["path"]), str(dst), r["tags"],
                                json.dumps(tags, ensure_ascii=False), sha, conv, ok, note))
                    db.commit()
                count["ok" if ok else "failed"] += 1
            progress(i, len(jobs))
    write_log(db, lock, run, out)
    return {"run": run, "out": str(out), **count}


def _write_here(db, lock, r, tags, cache, export_id, trash):
    """把一首歌的新标签写进原文件夹。mp3 原地换标签；其他格式在旁边生成 mp3，原文件进废纸篓。返回 (新路径, 是否转换, 说明)。"""
    src = Path(r["root"]) / r["path"]
    if src.is_symlink():
        raise RuntimeError("这是一个快捷方式，没有改动")
    st = src.stat()
    if (st.st_size, st.st_mtime) != (r["size"], r["mtime"]):
        raise RuntimeError("原文件在扫描后变过，请重新扫描")
    if shutil.disk_usage(src.parent).free < st.st_size * 2 + (100 << 20):
        raise RuntimeError("磁盘空间不够")
    new = src.with_name(f".mojitune-new-{r['id']}.mp3")
    conv, note = export_one(str(src), new, tags, cache)
    try:
        whole, audio = hashes(str(new))
        shutil.copymode(src, new)
        head = tail = None
        if not conv:
            with open(src, "rb") as f:
                a, b = audio_range(f, st.st_size)
                f.seek(0)
                head = f.read(a)
                f.seek(b)
                tail = f.read()
        with lock:          # 先存好原标签再动文件，中途断电也找得回来
            db.execute("INSERT OR IGNORE INTO backups(export_id,head,tail,sha256,mtime) VALUES(?,?,?,?,?)",
                       (export_id, head, tail, r["sha256"], r["mtime"]))
            db.commit()
        dst = src
        if conv:
            dst, n = src.with_suffix(".mp3"), 2
            while dst.exists():
                dst = src.with_name(f"{src.stem} ({n}).mp3")
                n += 1
        os.replace(new, dst)
        if conv:
            try:
                trash(src)
            except Exception:
                dst.unlink()            # 刚生成的 mp3；原文件还在，当作没处理
                raise
    finally:
        if new.exists():
            new.unlink()
    st = dst.stat()
    with lock:              # 库里跟着改，下次扫描才认得这是处理过的
        db.execute("UPDATE tracks SET path=?,ext='.mp3',size=?,mtime=?,sha256=?,audio_sha256=? WHERE id=?",
                   (dst.relative_to(r["root"]).as_posix(), st.st_size, st.st_mtime, whole, audio, r["id"]))
        db.execute("UPDATE exports SET dst=?,after=?,dst_sha256=?,converted=max(coalesce(converted,0),?),ok=1,note=? WHERE id=?",
                   (str(dst), json.dumps(tags, ensure_ascii=False), whole, conv, note, export_id))
        db.commit()


def process_here(db, lock, progress=lambda d, t: None, stopped=lambda: False, trash=to_trash):
    """直接在原文件夹处理。要由用户看过风险、确认后才调用。文件名和位置不变，不去重。"""
    rows, run, cache, count = waiting_here(db, lock), time.strftime("%Y%m%d-%H%M%S"), {}, {"ok": 0, "failed": 0}
    if not rows:
        raise ValueError("没有要处理的歌，先在“确认”里通过一些")
    # shortcut: 一首一首处理，几千首要几分钟；嫌慢再改成多线程
    for i, r in enumerate(rows, 1):
        if stopped():
            break
        src = str(Path(r["root"]) / r["path"])
        with lock:
            n = db.execute("INSERT INTO exports(run,track_id,src,dst,before,ok,converted) VALUES(?,?,?,?,?,0,0)", (run, r["id"], src, src, r["tags"])).lastrowid
            db.commit()
        try:
            _write_here(db, lock, r, values(json.loads(r["proposal"])), cache, n, trash)
            count["ok"] += 1
        except Exception as e:
            with lock:
                db.execute("UPDATE exports SET note=? WHERE id=?", (str(e)[:300], n))
                db.commit()
            count["failed"] += 1
        progress(i, len(rows))
    return {"run": run, **count}


def _undo_here(db, lock, r, b):
    """把原来的标签装回去，核对和处理前逐字节相同才替换。返回是否成功。"""
    p = Path(r["dst"])
    if b["head"] is None or not p.exists() or hashes(str(p))[0] != r["dst_sha256"]:
        return False                    # 转换过的原文件在废纸篓里，要用户自己放回；处理后又改过的不动
    data = p.read_bytes()
    with open(p, "rb") as f:
        x, y = audio_range(f, len(data))
    data = b["head"] + data[x:y] + b["tail"]
    if hashlib.sha256(data).hexdigest() != b["sha256"]:
        return False
    tmp = p.with_name(f".mojitune-old-{r['id']}.mp3")
    try:
        tmp.write_bytes(data)
        shutil.copymode(p, tmp)
        os.utime(tmp, (b["mtime"], b["mtime"]))
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    st = p.stat()
    with lock:
        db.execute("UPDATE tracks SET size=?,mtime=?,sha256=? WHERE id=?", (st.st_size, st.st_mtime, b["sha256"], r["track_id"]))
        db.execute("UPDATE exports SET undone=1 WHERE id=?", (r["id"],))
        db.commit()
    return True


def write_log(db, lock, run, out):
    with lock:
        rows = db.execute("SELECT * FROM exports WHERE run=? ORDER BY id", (run,)).fetchall()
    with open(out / f"改动记录-{run}.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["结果", "原文件", "新文件", "改前歌名", "改前歌手", "改前专辑", "改后歌名", "改后歌手", "改后专辑", "说明"])
        for r in rows:
            a, b = json.loads(r["before"]), json.loads(r["after"])
            w.writerow(["成功" if r["ok"] else "失败", r["src"], r["dst"] if r["ok"] else "",
                        *(a.get(k, "") for k in ("title", "artist", "album")),
                        *(b.get(k, "") for k in ("title", "artist", "album")), r["note"]])


# ---------- 撤销和移到废纸篓 ----------

def undo(db, lock, run, trash=to_trash):
    """把这次输出的文件移到废纸篓。输出后又被改过的不动，列出来。"""
    if not run:                         # 空的是 adopt 登记的，本来就在那里，不是这里输出的
        raise ValueError("没有这次输出")
    with lock:
        rows = db.execute("SELECT * FROM exports WHERE run=? AND ok=1 AND undone=0", (run,)).fetchall()
        saved = {b["export_id"]: b for b in db.execute("SELECT b.* FROM backups b JOIN exports e ON e.id=b.export_id WHERE e.run=?", (run,))}
    moved, restored, kept = 0, 0, []
    for r in rows:
        if r["id"] in saved:
            if _undo_here(db, lock, r, saved[r["id"]]):
                restored += 1
            else:
                kept.append(r["dst"])
            continue
        p = Path(r["dst"])
        if p.exists():
            if hashlib.sha256(p.read_bytes()).hexdigest() != r["dst_sha256"]:
                kept.append(str(p))
                continue
            trash(p)
            moved += 1
            for d in (p.parent, p.parent.parent):       # 只清空出来的空文件夹
                try:
                    d.rmdir()
                except OSError:
                    break
        with lock:
            db.execute("UPDATE exports SET undone=1 WHERE id=?", (r["id"],))
            db.commit()
    return {"moved": moved, "restored": restored, "kept": kept}


def converted_originals(db, lock):
    """已转成 mp3 且核对通过、新文件还在的原 wma。"""
    with lock:
        rows = db.execute("""SELECT t.id,t.root,t.path,t.size,t.bitrate,e.dst FROM exports e JOIN tracks t ON t.id=e.track_id
                             WHERE e.ok=1 AND e.converted=1 AND e.undone=0 AND t.ext IN('.wma','.asf') ORDER BY t.path""").fetchall()
    return [dict(r) for r in rows if os.path.exists(r["dst"]) and os.path.exists(os.path.join(r["root"], r["path"]))]


def trash_originals(db, lock, ids, trash=to_trash):
    """只接受 converted_originals 列出过的，并且要由用户在界面上确认后才调用。"""
    allowed = {r["id"]: r for r in converted_originals(db, lock)}
    bad = [i for i in ids if i not in allowed]
    if bad:
        raise ValueError(f"{len(bad)} 个文件不在“已转换并核对通过”的清单里，没有移动任何文件")
    for i in ids:
        trash(Path(allowed[i]["root"]) / allowed[i]["path"])
    return {"moved": len(ids)}


# ---------- 输出之后又改了信息，或者发现重复 ----------

def changes(db, lock):
    """已输出的文件里，哪些需要更新标签、哪些是多余的一份。只列出，不改动。

    多余：merged_into 指向的那首（音质更好或信息更全）也已经输出。直接在原文件夹处理的不算，那是用户的原文件。
    """
    with lock:
        rows = db.execute("""SELECT e.id eid,e.dst,e.dst_sha256,e.after,e.id IN(SELECT export_id FROM backups) here,t.* FROM exports e JOIN tracks t ON t.id=e.track_id
                             WHERE e.ok=1 AND e.undone=0 ORDER BY e.dst""").fetchall()
        out = setting(db, "out")
    out = out and Path(out).expanduser().resolve()
    have = {r["id"]: r for r in rows if not r["here"]}
    update, drop, rename = [], [], []
    for r in rows:
        new, old = values(json.loads(r["proposal"])), json.loads(r["after"])
        show = lambda v: " · ".join(v.get(k, "") for k in ("title", "artist", "album") if v.get(k))
        if not r["here"] and (keep := have.get(r["merged_into"])):
            drop.append({"id": r["id"], "dst": r["dst"], "keep": keep["dst"], "bitrate": r["bitrate"], "keep_bitrate": keep["bitrate"]})
        elif r["status"] == "approved" and new != old and "title" in new and "artist" in new:
            update.append({"id": r["id"], "dst": r["dst"], "old": show(old), "new": show(new)})
        if not r["here"] and out and out in Path(r["dst"]).parents and portable(name := str(Path(r["dst"]).relative_to(out))) != name:
            rename.append({"eid": r["eid"], "dst": r["dst"], "old": name, "new": portable(name)})
    return {"update": update, "drop": drop, "rename": rename}


def _rename(db, lock, out, item):
    """只改文件夹和文件的名字，标签不动。"""
    with lock:
        r = db.execute("SELECT e.dst,e.track_id,t.root,t.path FROM exports e JOIN tracks t ON t.id=e.track_id WHERE e.id=? AND e.ok=1 AND e.undone=0", (item["eid"],)).fetchone()
        if not r or r["dst"] != item["dst"] or not os.path.exists(r["dst"]):     # 刚才更新或去掉了
            return 0
        old, new, n = Path(r["dst"]), out / item["new"], 2
        first = new
        while new.exists():
            new, n = first.with_name(f"{first.stem} ({n}).mp3"), n + 1
        new.parent.mkdir(parents=True, exist_ok=True)
        old.rename(new)
        db.execute("UPDATE exports SET dst=? WHERE id=?", (str(new), item["eid"]))
        if old == Path(r["root"], r["path"]):                                    # adopt 登记的，原文件就是它
            db.execute("UPDATE tracks SET path=? WHERE id=?", (new.relative_to(r["root"]).as_posix(), r["track_id"]))
        db.commit()
    for d in old.parents:                                                        # 只清空出来的空文件夹
        if d == out:
            break
        (d / ".DS_Store").unlink(missing_ok=True) if os.listdir(d) == [".DS_Store"] else None
        try:
            d.rmdir()
        except OSError:
            break
    return 1


def apply_changes(db, lock, out, progress=lambda d, t: None, stopped=lambda: False, trash=to_trash):
    """要由用户确认后才调用。新文件核对通过后，旧文件才移到废纸篓；输出后被人改过的文件不动。"""
    todo = changes(db, lock)
    out, run, cache = out and Path(out).expanduser().resolve(), time.strftime("%Y%m%d-%H%M%S"), {}
    freed = []
    count, kept, total = {"updated": 0, "dropped": 0, "failed": 0}, [], len(todo["update"]) + len(todo["drop"])
    for n, item in enumerate(todo["drop"] + todo["update"], 1):
        if stopped():
            break
        progress(n, total)
        with lock:
            r = db.execute("SELECT t.*,e.id eid,e.dst,e.dst_sha256,e.id IN(SELECT export_id FROM backups) here FROM exports e JOIN tracks t ON t.id=e.track_id "
                           "WHERE e.track_id=? AND e.ok=1 AND e.undone=0", (item["id"],)).fetchone()
        old = Path(r["dst"])
        if not old.exists() or hashlib.sha256(old.read_bytes()).hexdigest() != r["dst_sha256"]:
            kept.append(str(old))
            continue
        if "keep" in item:
            if not Path(item["keep"]).exists() or old.samefile(item["keep"]):
                kept.append(str(old))
                continue
            trash(old)
            with lock:
                db.execute("UPDATE exports SET undone=1 WHERE id=?", (r["eid"],))
                db.execute("UPDATE tracks SET status='merged' WHERE id=?", (r["id"],))
                db.commit()
            count["dropped"] += 1
            freed.append((item["keep"], old))
        else:
            tags, src = values(json.loads(r["proposal"])), os.path.join(r["root"], r["path"])
            if r["here"]:
                try:
                    _write_here(db, lock, r, tags, cache, r["eid"], trash)
                    count["updated"] += 1
                except Exception as e:
                    count["failed"] += 1
                    kept.append(f"{old}：{e}")
                continue
            if not os.path.exists(src):
                src = str(old)                      # 原文件已清理，就用输出的那份，音频是核对过的
            dst = out / target(tags)
            new = dst.with_name(f".mojitune-new-{r['id']}.mp3")
            try:
                conv, note = export_one(src, new, tags, cache)
            except Exception as e:
                count["failed"] += 1
                kept.append(f"{old}：{e}")
                continue
            trash(old)
            free, i = dst, 2
            while free.exists():
                free = dst.with_name(f"{dst.stem} ({i}).mp3")
                i += 1
            os.replace(new, free)
            with lock:
                db.execute("UPDATE exports SET undone=1 WHERE id=?", (r["eid"],))
                db.execute("INSERT INTO exports(run,track_id,src,dst,before,after,dst_sha256,converted,ok,note) VALUES(?,?,?,?,?,?,?,?,1,?)",
                           (run, r["id"], src, str(free), r["tags"], json.dumps(tags, ensure_ascii=False),
                            hashlib.sha256(free.read_bytes()).hexdigest(), conv, note))
                db.commit()
            count["updated"] += 1
        for d in (old.parent, old.parent.parent):
            try:
                d.rmdir()
            except OSError:
                break
    for was, old in freed:                              # “歌名 (2).mp3”替下了“歌名.mp3”，就用回原来的名字
        keep = Path(was)
        if keep.parent == old.parent and re.fullmatch(re.escape(old.stem) + r" \(\d+\)", keep.stem) and keep.exists() and not old.exists():
            with lock:
                keep.rename(old)
                db.execute("UPDATE exports SET dst=? WHERE dst=? AND ok=1 AND undone=0", (str(old), was))
                db.commit()
    count["renamed"] = sum(_rename(db, lock, out, x) for x in changes(db, lock)["rename"]) if not stopped() else 0      # 上面可能动过名字，重新列
    if out and db.execute("SELECT 1 FROM exports WHERE run=?", (run,)).fetchone():
        write_log(db, lock, run, out)
    return {**count, "kept": kept}


# ---------- 不想要的歌 ----------

def copies(db, i):
    """并到这首里的其他几份，包括间接并过来的。"""
    out, todo = [], [i]
    while todo:
        for r in db.execute("SELECT * FROM tracks WHERE status='merged' AND merged_into=?", (todo.pop(),)):
            if r["id"] != i and r["id"] not in {x["id"] for x in out}:
                out.append(r)
                todo.append(r["id"])
    return out


def delete_songs(db, lock, ids, trash=to_trash):
    """把不想要的歌连同并进来的重复文件移到废纸篓。要由用户在界面上确认后才调用。已通过、已输出的不接受。"""
    with lock:
        rows = [db.execute("SELECT * FROM tracks WHERE id=?", (i,)).fetchone() for i in ids]
        if any(r is None or r["status"] not in ("pending", "skipped") for r in rows):
            raise ValueError("只能删除待确认或已跳过的歌，已通过的请先退回")
        rows += [c for i in ids for c in copies(db, i)]
        done = {r[0] for r in db.execute("SELECT track_id FROM exports WHERE ok=1 AND undone=0")}
        if any(r["id"] in done for r in rows):
            raise ValueError("这首已经输出过，没有删除")
        moved = 0
        for r in reversed(rows):                    # 先移重复的，中途出错时主记录还在，可以重试
            p = Path(r["root"]) / r["path"]
            if p.exists():
                trash(p)
                moved += 1
            db.execute("DELETE FROM tracks WHERE id=?", (r["id"],))
            db.commit()
    return {"moved": moved}
