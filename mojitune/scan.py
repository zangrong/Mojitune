"""第 1 步 扫描：只读。读标签、时长、码率、哈希，存进本地 SQLite。"""
import hashlib
import json
import os
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from tinytag import TinyTag

AUDIO = {".mp3", ".wma", ".asf", ".flac", ".ape", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wv", ".tta", ".aif", ".aiff", ".mpc"}


def probe(path):
    """tinytag 不认识的格式（如 ape）用 ffprobe 读。"""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration,bit_rate:format_tags:stream=codec_type",
                        "-of", "json", path], capture_output=True)
    d = json.loads(r.stdout or b"{}")
    f = d.get("format", {})
    if not f.get("duration"):
        raise ValueError(r.stderr.decode(errors="replace")[-150:] or "读不出内容")
    t = {k.lower().replace("_", ""): v for k, v in f.get("tags", {}).items()}
    tags = {"title": t.get("title"), "artist": t.get("artist"), "album": t.get("album"), "albumartist": t.get("albumartist"),
            "track": t.get("track"), "year": t.get("date") or t.get("year")}
    return tags, float(f["duration"]), round(int(f.get("bit_rate") or 0) / 1000), \
        any(x["codec_type"] == "video" for x in d.get("streams", []))

TINYTAG = {".mp3", ".wma", ".asf", ".flac", ".wav", ".m4a", ".ogg", ".opus", ".aif", ".aiff"}


def id3v2_size(head):
    """文件开头 ID3v2 标签占多少字节，没有则 0。"""
    if len(head) < 10 or head[:3] != b"ID3" or max(head[6:10]) > 127:
        return 0
    n = head[6] << 21 | head[7] << 14 | head[8] << 7 | head[9]
    return n + 10 + (10 if head[5] & 0x10 else 0)


def audio_range(f, size):
    """去掉头尾标签后，纯音频数据的起止位置。"""
    start = 0
    while True:                            # 有的文件叠了两个 ID3v2 标签
        f.seek(start)
        n = id3v2_size(f.read(10))
        if not n or start + n >= size:
            break
        start += n
    end = size
    while True:                            # 结尾的 ID3v1 和 APE 也可能叠了几层
        before = end
        if end - start >= 128:
            f.seek(end - 128)
            if f.read(3) == b"TAG":
                end -= 128
        if end - start >= 32:
            f.seek(end - 32)
            foot = f.read(32)
            if foot[:8] == b"APETAGEX":
                n = int.from_bytes(foot[12:16], "little") + (32 if foot[23] & 0x80 else 0)
                if 32 <= n < end - start:
                    end -= n
        if end == before:
            break
    return (start, end) if start < end else (0, size)


def hashes(path):
    """(整个文件的 sha256, 去掉标签后音频的 sha256)。"""
    size = os.path.getsize(path)
    whole, audio = hashlib.sha256(), hashlib.sha256()
    is_mp3 = path.lower().endswith(".mp3")
    with open(path, "rb") as f:
        a, b = audio_range(f, size) if is_mp3 else (0, size)
        f.seek(0)
        pos = 0
        while chunk := f.read(1 << 20):
            whole.update(chunk)
            audio.update(chunk[max(0, a - pos):max(0, b - pos)])
            pos += len(chunk)
    return whole.hexdigest(), audio.hexdigest()


def read_one(args):
    root, rel = args
    path = os.path.join(root, rel)
    r = {"path": rel, "ext": os.path.splitext(rel)[1].lower(), "error": None,
         "tags": {}, "duration": None, "bitrate": None, "has_cover": 0}
    st = os.stat(path)
    r["size"], r["mtime"] = st.st_size, st.st_mtime
    r["sha256"], r["audio_sha256"] = hashes(path)
    try:
        if r["ext"] not in TINYTAG:
            tags, r["duration"], r["bitrate"], cover = probe(path)
            r["has_cover"] = int(cover)
            r["tags"] = {k: str(v).replace("\x00", " ").strip() for k, v in tags.items() if v}
            return r
        t = TinyTag.get(path, image=True)
        r["duration"], r["bitrate"] = t.duration, t.bitrate and round(t.bitrate)
        r["has_cover"] = int(t.images.any is not None)
        for k in ("title", "artist", "album", "albumartist", "track", "year"):
            v = getattr(t, k)
            if v not in (None, "", 0):
                r["tags"][k] = str(v).replace("\x00", " ").strip()
    except Exception as e:                        # 坏文件照样入库，界面上能看到原因
        r["error"] = f"{type(e).__name__}: {e}"[:200]
    return r


def scan(db, root, progress=lambda done, total: None, skip=None):
    """skip：登记输出文件夹时用，已经有记录的文件 {(设备号, 文件号)}；这时不改当前音乐文件夹。"""
    if not str(root).strip():               # 空路径会变成当前目录，双击打开时就是整个硬盘
        raise ValueError("先选音乐文件夹")
    root = str(Path(root).expanduser().resolve())
    if not os.path.isdir(root):
        raise ValueError(f"文件夹不存在：{root}")
    audio, other = [], []
    for d, dirs, files in os.walk(root):
        dirs.sort()
        for f in sorted(files):
            if f.startswith(("._", ".mojitune-")) or f == ".DS_Store":
                continue
            if skip:
                st = os.stat(os.path.join(d, f), follow_symlinks=False)
                if (st.st_dev, st.st_ino) in skip:
                    continue
            rel = os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/")
            (audio if Path(f).suffix.lower() in AUDIO else other).append(rel)
    progress(0, len(audio))
    known = {r["path"]: (r["size"], r["mtime"]) for r in
             db.execute("SELECT path,size,mtime FROM tracks WHERE root=?", (root,))}
    todo = []
    for rel in audio:
        st = os.stat(os.path.join(root, rel))
        if known.get(rel) != (st.st_size, st.st_mtime):
            todo.append((root, rel))
    done = len(audio) - len(todo)
    with ProcessPoolExecutor(min(8, os.cpu_count() or 4)) as ex:
        for r in ex.map(read_one, todo, chunksize=8):
            db.execute(
                """INSERT INTO tracks(root,path,ext,size,mtime,sha256,audio_sha256,duration,bitrate,
                   has_cover,tags,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(root,path) DO UPDATE SET size=excluded.size,mtime=excluded.mtime,
                   sha256=excluded.sha256,audio_sha256=excluded.audio_sha256,duration=excluded.duration,
                   bitrate=excluded.bitrate,has_cover=excluded.has_cover,tags=excluded.tags,
                   error=excluded.error,status='pending',edited=0""",
                (root, r["path"], r["ext"], r["size"], r["mtime"], r["sha256"], r["audio_sha256"],
                 r["duration"], r["bitrate"], r["has_cover"],
                 json.dumps(r["tags"], ensure_ascii=False), r["error"]))
            done += 1
            if done % 50 == 0:
                db.commit()
                progress(done, len(audio))
    gone = set(known) - set(audio)
    # 已输出或已合并的，原文件清理掉以后仍保留记录
    db.executemany("""DELETE FROM tracks WHERE root=? AND path=? AND status!='merged'
                      AND id NOT IN(SELECT track_id FROM exports WHERE ok=1 AND undone=0)""", [(root, p) for p in gone])
    if skip is None:
        db.execute("DELETE FROM others WHERE root=?", (root,))
        db.executemany("INSERT INTO others(root,path) VALUES(?,?)", [(root, p) for p in other])
        db.execute("INSERT OR REPLACE INTO settings VALUES('root',?)", (root,))
    db.commit()
    progress(len(audio), len(audio))
    return {"audio": len(audio), "new": len(todo), "removed": len(gone), "other": len(other)}
