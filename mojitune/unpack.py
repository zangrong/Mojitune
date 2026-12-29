"""解压 zip 到单独的文件夹，整轨文件按 CUE 切成单曲。原压缩包不改动，只解出歌、封面、曲目单等。"""
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from pathlib import Path

from .mojibake import ENCODINGS, PRIOR, _score
from .scan import AUDIO

ARCHIVES = {".zip"}
KEEP = AUDIO | {".cue", ".jpg", ".jpeg", ".png", ".txt", ".mid"}


def _run(*args):
    if not shutil.which(args[0]):
        raise RuntimeError(f"没有找到 {args[0]}")
    return subprocess.run(args, capture_output=True)


def listing(z):
    """[(条目, 干净的相对路径)]。没标明编码的文件名按 GBK、Big5 等猜；去掉 ..、盘符等跳出文件夹的部分。"""
    items = [x for x in z.infolist() if not x.is_dir()]
    if any(x.flag_bits & 1 for x in items):
        raise RuntimeError("压缩包有密码")
    raw = [x for x in items if not x.flag_bits & 0x800]
    names = decode_text("\n".join(x.orig_filename for x in raw).encode("cp437"), z.filename).split("\n")
    names = dict(zip(map(id, raw), names))
    out = []
    for x in items:
        parts = [re.sub(r'[:*?"<>|\x00-\x1f]', "_", s).strip(" .") for s in re.split(r"[/\\]", names.get(id(x), x.orig_filename))]
        parts = [s for s in parts if s]
        if parts and not parts[-1].startswith("._") and parts[0] != "__MACOSX":
            out.append((x, "/".join(parts)))
    return out


def unpack(root, out, progress=lambda d, t: None, stopped=lambda: False):
    """返回每个压缩包的结果。已经解过的跳过。"""
    if not str(root).strip() or not str(out).strip():
        raise ValueError("先选音乐文件夹和解压到的文件夹")
    root, out = Path(root).expanduser().resolve(), Path(out).expanduser().resolve()
    if out == root or root in out.parents or out in root.parents:
        raise ValueError("解压文件夹不能和原音乐文件夹互相包含")
    out.mkdir(parents=True, exist_ok=True)
    report = []
    found = sorted(p for p in root.rglob("*") if p.suffix.lower() in ARCHIVES and p.is_file() and not p.name.startswith("._"))
    for i, a in enumerate(found):
        if stopped():
            break
        progress(i, len(found))
        rel = a.relative_to(root)
        dst = out / rel.with_suffix("")
        row = {"archive": rel.as_posix(), "audio": 0, "note": ""}
        report.append(row)
        if dst.exists():
            row["note"] = "已经解压过"
            continue
        tmp = None
        try:
            with zipfile.ZipFile(a) as z:
                items = [(x, n) for x, n in listing(z) if Path(n).suffix.lower() in KEEP]
                if not any(Path(n).suffix.lower() in AUDIO for _, n in items):
                    row["note"] = "里面没有音频，跳过"
                    continue
                if shutil.disk_usage(out).free < sum(x.file_size for x, _ in items) * 2 + (2 << 30):
                    raise RuntimeError("磁盘空间不够")
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = Path(tempfile.mkdtemp(prefix=".unpacking-", dir=dst.parent))
                for x, n in items:
                    p, k = tmp / n, 2
                    p.parent.mkdir(parents=True, exist_ok=True)
                    while p.exists():
                        p = (tmp / n).with_name(f"{Path(n).stem} ({k}){Path(n).suffix}")
                        k += 1
                    with z.open(x) as f, open(p, "wb") as g:
                        shutil.copyfileobj(f, g, 1 << 20)
            for cue in [p for p in tmp.rglob("*") if p.suffix.lower() == ".cue"]:
                n = split_cue(cue)
                if n:
                    row["note"] += f"整轨切成 {n} 首；"
            row["audio"] = sum(p.suffix.lower() in AUDIO for p in tmp.rglob("*") if p.is_file())
            os.chmod(tmp, 0o755)
            os.rename(tmp, dst)
            tmp = None
        except (RuntimeError, OSError, zipfile.BadZipFile, NotImplementedError, zlib.error) as e:
            row["note"] = f"失败：{e}"
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)        # 只清理本程序刚建的临时文件夹
    return report


def decode_text(b, context=""):
    """认不准编码时，和修乱码一样按“像不像正常文字”打分。"""
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16", "replace")
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    best = (-9.0, b.decode("latin-1"))
    for enc in ENCODINGS[1:]:
        try:
            t = b.decode(enc)
        except UnicodeDecodeError:
            continue
        best = max(best, (_score([t], enc, context, frozenset()) + PRIOR[enc], t))
    return best[1]


def read_cue(path):
    text = decode_text(Path(path).read_bytes(), str(path))
    album, tracks, files, cur = {}, [], [], None
    for line in text.splitlines():
        m = re.match(r'\s*(REM DATE|TITLE|PERFORMER|FILE|TRACK|INDEX 01)\s+"?(.*?)"?\s*(?:WAVE|AUDIO|MP3|BINARY)?\s*$', line, re.I)
        if not m:
            continue
        k, v = m.group(1).upper(), m.group(2).strip().rstrip('"')
        if k == "FILE":
            files.append(v)
        elif k == "TRACK":
            cur = {"track": int(re.match(r"\d+", v).group())}
            tracks.append(cur)
        elif k == "INDEX 01" and cur is not None:
            mm, ss, ff = map(int, v.split(":"))
            cur["start"] = mm * 60 + ss + ff / 75
        else:
            (album if cur is None else cur)[k] = v
    return album, tracks, files


def split_cue(cue):
    """切成无损 flac 并写好标签，核对总时长后删掉解压出来的整轨。返回曲目数，不适用时返回 0。"""
    album, tracks, files = read_cue(cue)
    if len(set(files)) != 1 or len(tracks) < 2 or any("start" not in t for t in tracks):
        return 0
    folder = cue.parent
    same = [p for p in folder.iterdir() if p.suffix.lower() in AUDIO]
    src = next((p for p in same if p.name == files[0]), None) or next((p for p in same if p.stem == cue.stem), None) \
        or (same[0] if len(same) == 1 else None)
    if not src:
        return 0
    made = []
    for i, t in enumerate(tracks):
        title = t.get("TITLE") or f"Track {t['track']}"
        name = re.sub(r'[/\\:*?"<>|]', "_", title)[:80]
        dst = folder / f"{t['track']:02d}. {name}.flac"
        args = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(src), "-ss", f"{t['start']:.4f}"]
        if i + 1 < len(tracks):
            args += ["-to", f"{tracks[i + 1]['start']:.4f}"]
        tags = {"title": title, "artist": t.get("PERFORMER") or album.get("PERFORMER"), "album": album.get("TITLE"),
                "track": str(t["track"]), "date": album.get("REM DATE")}
        args += ["-map", "0:a:0", "-map_metadata", "-1", "-c:a", "flac"]
        for k, v in tags.items():
            if v:
                args += ["-metadata", f"{k}={v}"]
        r = _run(*args, str(dst))
        if r.returncode:
            raise RuntimeError("按 CUE 切歌出错：" + r.stderr.decode(errors="replace")[-200:])
        made.append(dst)

    def length(p):
        return float(_run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)).stdout or 0)
    if abs(sum(map(length, made)) - (length(src) - tracks[0]["start"])) > 1:
        raise RuntimeError("按 CUE 切歌后总时长对不上")
    src.unlink()                     # 整轨仍在原压缩包里
    return len(made)
