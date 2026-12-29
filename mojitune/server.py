"""本机网页界面。只监听 127.0.0.1。"""
import json
import re
import shutil
import socket
import sqlite3
import subprocess
import threading
import traceback
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db as store
from . import dedupe, desktop
from . import export as ex
from . import online
from .analyze import FIELDS, analyze
from .infer import _t2s, fold
from .scan import scan
from .unpack import unpack

STATIC = Path(__file__).parent / "static"
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}      # 不查系统，Windows 注册表里可能是错的
FILTERS = {
    "all": "1", "repaired": "repaired=1", "inferred": "inferred=1", "none": "level='none'",
    "low": "level IN('low','mid')", "exact": "dup_exact IS NOT NULL", "similar": "dup_similar IS NOT NULL",
    "wma": "ext!='.mp3'", "poor": "bitrate<=64", "online": "edited=2",
}


class App:
    def __init__(self, dbfile):
        self.db, self.lock = store.connect(dbfile), threading.RLock()
        path = Path(dbfile or store.DEFAULT).expanduser()
        self.archive = path.with_name(path.stem + "-存档")
        self.job, self.stop = {"name": None, "running": False}, False
        self.heard, self.hearing = {}, threading.Lock()
        self.quit = self.show = None
        self.pick = desktop.pick_folder

    def key(self):
        with self.lock:
            return store.setting(self.db, "acoustid_key") or desktop.bundled_key()

    # ---------- 分批：旧记录整份存档，随时切回来 ----------
    def batches(self):
        out = []
        with self.lock:
            for p in sorted(self.archive.glob("*.db"), reverse=True):
                db = store.connect(p)
                n = db.execute("SELECT count(*) FROM tracks").fetchone()[0]
                out.append({"name": p.name, "count": n, "root": store.setting(db, "root")})
                db.close()
        return out

    def switch(self, name=None):
        """存档现在的记录，再清空，或换成 name 那一份。只动记录，不动歌曲文件。"""
        with self.lock:
            if self.job["running"]:
                raise ValueError(f"“{self.job['name']}”还在进行，等它结束或先停止")
            if name is not None and name not in {p.name for p in self.archive.glob("*.db")}:
                raise ValueError("找不到这份存档")
            used = self.db.execute("SELECT EXISTS(SELECT 1 FROM tracks) OR EXISTS(SELECT 1 FROM exports)").fetchone()[0]
            if name is None and not used:
                raise ValueError("现在没有记录，直接扫描就行")
            self.db.commit()
            if used:                                # 先写成 .part，写完整了才算存档，失败时现有记录还在
                self.archive.mkdir(exist_ok=True)
                new = self.archive / datetime.now().strftime("%Y%m%d-%H%M%S-%f.db")
                self.copy(self.db, new.with_suffix(".part"))
                new.with_suffix(".part").rename(new)
            if name is None:
                for t in ("tracks", "others", "exports", "backups"):
                    self.db.execute(f"DELETE FROM {t}")
                self.db.execute("DELETE FROM settings WHERE key='root'")          # 输出文件夹留着，下一批通常还输出到那里
            else:
                key = store.setting(self.db, "acoustid_key")
                old = store.connect(self.archive / name)
                old.backup(self.db)
                old.close()
                if key is not None:                 # key 用现在的，不退回存档时的
                    self.db.execute("INSERT OR REPLACE INTO settings VALUES('acoustid_key',?)", (key,))
            self.db.commit()
            if name is not None:
                (self.archive / name).unlink()
            self.job = {"name": None, "running": False}
        with self.hearing:                          # 编号会重新从 1 开始，试听缓存不能沿用
            self.heard.clear()
        return {}

    @staticmethod
    def copy(db, path):
        dst = sqlite3.connect(path)
        try:
            db.backup(dst)
        finally:
            dst.close()

    # ---------- 后台任务：同一时间只跑一个 ----------
    def start(self, name, fn):
        with self.lock:
            if self.job["running"]:
                raise ValueError(f"“{self.job['name']}”还在进行，等它结束")
            self.job = {"name": name, "running": True, "done": 0, "total": 0, "result": None, "error": None}
            self.stop = False

        def run():
            job = self.job
            try:
                job["result"] = fn(lambda d, t: job.update(done=d, total=t))
            except Exception as e:
                traceback.print_exc()
                job["error"] = str(e)
            job["running"] = False
        threading.Thread(target=run, daemon=True).start()
        return self.job

    def listen(self, i, path):
        """浏览器放不了 wma、ape 等，整首转成 mp3 供试听和拖动，只在内存里留最近 5 首。"""
        with self.hearing:
            if i not in self.heard:
                out = subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0",
                                      "-f", "mp3", "-b:a", "128k", "-"], capture_output=True).stdout
                while len(self.heard) >= 5:
                    self.heard.pop(next(iter(self.heard)))
                self.heard[i] = out
            return self.heard[i]

    # ---------- 查询 ----------
    def summary(self):
        with self.lock:
            one = lambda q: self.db.execute(q).fetchone()[0]
            counts = {k: one(f"SELECT count(*) FROM tracks WHERE {w}") for k, w in FILTERS.items()}
            status = dict(self.db.execute("SELECT status,count(*) FROM tracks GROUP BY status").fetchall())
            levels = dict(self.db.execute("SELECT level,count(*) FROM tracks GROUP BY level").fetchall())
            others = {}
            for (p,) in self.db.execute("SELECT path FROM others"):
                e = Path(p).suffix.lower() or "无扩展名"
                others[e] = others.get(e, 0) + 1
            runs = [dict(r) for r in self.db.execute(
                """SELECT run,sum(ok) ok,sum(1-ok) failed,sum(undone) undone,min(dst) dst,
                   max(ok AND id IN(SELECT export_id FROM backups)) here FROM exports WHERE run!='' GROUP BY run ORDER BY run DESC""")]
            return {"root": store.setting(self.db, "root"), "out": store.setting(self.db, "out"),
                    "has_key": bool(self.key()), "own_key": bool(store.setting(self.db, "acoustid_key")),
                    "tools": {t: bool(shutil.which(t)) for t in ("ffmpeg", "fpcalc")},
                    "size": one("SELECT coalesce(sum(size),0) FROM tracks"), "counts": counts, "waiting": len(ex.waiting(self.db, self.lock)[0]), "waiting_here": len(ex.waiting_here(self.db, self.lock)),
                    "status": status, "levels": levels, "others": others, "runs": runs}

    def where(self, q):
        sql, args = [FILTERS.get(q.get("filter"), "1")], []
        if q.get("status") in ("pending", "approved", "skipped", "merged"):
            sql.append("status=?")
            args.append(q["status"])
        if q.get("level") in ("high", "mid", "low", "none"):
            sql.append("level=?")
            args.append(q["level"])
        if q.get("q"):
            sql.append("(path LIKE ? OR proposal LIKE ?)")
            args += [f"%{q['q']}%"] * 2
        return " AND ".join(f"({s})" for s in sql), args

    def tracks(self, q):
        w, args = self.where(q)
        order = {"exact": "dup_exact,path", "similar": "dup_similar,path"}.get(q.get("filter"), "path")
        with self.lock:
            total = self.db.execute(f"SELECT count(*) FROM tracks WHERE {w}", args).fetchone()[0]
            high = self.db.execute(f"SELECT count(*) FROM tracks WHERE {w} AND level='high' AND status='pending'", args).fetchone()[0]
            rows = self.db.execute(f"SELECT * FROM tracks WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?",
                                   [*args, min(int(q.get("limit", 50)), 200), int(q.get("offset", 0))]).fetchall()
        out = []
        for r in rows:
            d = {k: r[k] for k in ("id", "path", "ext", "size", "duration", "bitrate", "has_cover", "level", "status", "error",
                                   "dup_exact", "dup_similar", "repaired", "inferred", "edited")}
            d["tags"], d["proposal"] = json.loads(r["tags"]), json.loads(r["proposal"] or "{}")
            with self.lock:
                d["copies"] = len(ex.copies(self.db, r["id"]))
            out.append(d)
        return {"total": total, "batch": high, "rows": out}

    # ---------- 修改 ----------
    def set_status(self, b):
        status = b["status"]
        if status not in ("pending", "approved", "skipped"):
            raise ValueError("状态不对")
        with self.lock:
            if b.get("batch"):                      # 批量只作用于把握高、还没处理的
                w, args = self.where(b["batch"])
                n = self.db.execute(f"UPDATE tracks SET status=? WHERE {w} AND level='high' AND status='pending'",
                                    [status, *args]).rowcount
            else:
                n, missing = 0, []
                for i in b["ids"]:
                    r = self.db.execute("SELECT proposal FROM tracks WHERE id=?", (i,)).fetchone()
                    p = json.loads(r["proposal"] or "{}") if r else {}
                    if not r or status == "approved" and not ("title" in p and "artist" in p):
                        missing.append(i)
                if missing and len(b["ids"]) == 1:
                    raise ValueError("歌名和歌手都填上才能通过")
                for i in set(b["ids"]) - set(missing):
                    n += self.db.execute("UPDATE tracks SET status=?,merged_into=NULL WHERE id=?", (status, i)).rowcount
            self.db.commit()
        return {"changed": n} if b.get("batch") else {"changed": n, "missing": missing}

    def edit(self, b):
        if "ids" in b:                              # 批量：空着的字段表示不改
            fields = {k: v for k, v in b["fields"].items() if str(v).strip()}
            if not fields or "title" in fields:
                raise ValueError("批量只能改歌手、专辑和年份，至少填一项")
            with self.lock:
                for i in b["ids"]:
                    self.edit({"id": i, "fields": fields})
            return {"changed": len(b["ids"])}
        with self.lock:
            r = self.db.execute("SELECT proposal FROM tracks WHERE id=?", (b["id"],)).fetchone()
            p = json.loads(r["proposal"] or "{}")
            for k, v in b["fields"].items():
                if k not in FIELDS:
                    raise ValueError("没有这个字段")
                v = str(v).strip()
                if not v:
                    p.pop(k, None)
                elif p.get(k, {}).get("value") != v:
                    p[k] = {"value": v, "basis": "手动填写", "level": "high"}
            level = min((p[k]["level"] for k in ("title", "artist")), key=("low", "mid", "high").index) \
                if "title" in p and "artist" in p else "none"
            self.db.execute("UPDATE tracks SET proposal=?,level=?,edited=1 WHERE id=? AND status!='merged'",
                            (json.dumps(p, ensure_ascii=False), level, b["id"]))
            self.db.commit()
        return {"proposal": p, "level": level}

    # ---------- 联网识别 ----------
    def lookup(self, progress, q):
        w, args = self.where(q)
        with self.lock:
            rows = self.db.execute(f"SELECT * FROM tracks WHERE {w} AND status='pending' AND edited!=1 ORDER BY path", args).fetchall()
            key = self.key()
        n = {"improved": 0, "not_found": 0, "failed": 0}
        broken = 0

        def find(r):
            """返回 (状态, 建议, 结果或原因)。"""
            if self.stop:
                return "stopped", None, None
            p = json.loads(r["proposal"] or "{}")
            t, a, al = (p.get(k, {}).get("value", "") for k in ("title", "artist", "album"))
            if r["level"] == "high" and al and p.get("year") and (r["has_cover"] or p.get("cover")):
                return "complete", p, None
            try:
                if r["level"] == "high" and al:      # 只缺年份或封面：按专辑查，整张只问一次
                    return "album", p, online.lookup_album(self.db, self.lock, al, p.get("albumartist", p["artist"])["value"])
                hit = online.lookup_text(self.db, self.lock, t, a, r["duration"], al) if t and a else None
                if not hit and key and r["level"] != "high":
                    hit = online.lookup_audio(self.db, self.lock, str(Path(r["root"]) / r["path"]), r["audio_sha256"], key)
                return "ok", p, hit
            except online.Offline as e:
                return "offline", p, str(e)
            except Exception as e:
                return "error", p, str(e)

        # 并行只为让各网站互不等待，每个网站的请求间隔仍由 online.LIMITS 控制
        with ThreadPoolExecutor(8) as pool:
            for i, (r, (state, p, hit)) in enumerate(zip(rows, pool.map(find, rows)), 1):
                if state == "album":
                    broken = 0
                    n["improved" if hit and self.fill_album(r, p, hit) else "not_found"] += 1
                elif state == "ok":
                    broken = 0
                    if hit:
                        n["improved"] += self.apply(r, p, hit)
                    else:
                        n["not_found"] += 1
                elif state in ("offline", "error"):
                    n["failed"] += 1
                    broken = broken + 1 if state == "offline" and "itunes" in hit else broken
                    if broken >= 30 and not self.stop:
                        self.stop = True
                        raise RuntimeError(f"连续 30 首查询失败，已停下：{hit}")
                progress(i, len(rows))
        return n

    def fill_album(self, r, p, hit):
        if hit.get("year") and "year" not in p:
            p["year"] = {"value": hit["year"], "basis": hit["basis"], "level": "high"}
        if hit.get("cover") and "cover" not in p and not r["has_cover"]:
            p["cover"] = {"value": hit["cover"], "basis": hit["basis"], "level": "high"}
        new = json.dumps(p, ensure_ascii=False)
        with self.lock:
            c = self.db.execute("UPDATE tracks SET proposal=?,edited=2 WHERE id=? AND edited!=1 AND status='pending' AND proposal!=?", (new, r["id"], new))
            self.db.commit()
        return c.rowcount

    def apply(self, r, p, hit):
        """联网结果只补空缺、只提高把握，不覆盖已有的文字。"""
        lv, why = hit["level"], hit["basis"]
        simplified = all(_t2s.convert(p[k]["value"]) == p[k]["value"] for k in ("title", "artist") if k in p)
        conv = _t2s.convert if simplified else (lambda s: s)
        if hit.get("audio"):
            r3 = online.reconcile(p, hit)
            if not r3:
                return 0
            for k, v in zip(("title", "artist"), r3):
                old = p.get(k)
                if old and old["value"] == v:
                    if old["level"] != "high":
                        p[k] = {"value": v, "basis": old["basis"] + "；" + why, "level": r3[2]}
                else:
                    p[k] = {"value": conv(v), "basis": why, "level": r3[2]}
            lv = r3[2]
        for k in ("title", "artist"):
            if k not in p:
                p[k] = {"value": conv(hit[k]), "basis": why, "level": lv}
            elif p[k]["level"] != "high" and lv == "high":
                p[k].update(level="high", basis=p[k]["basis"] + "；联网核实：" + why)
        if lv == "high" and hit.get("album"):
            if "album" not in p:
                p["album"] = {"value": conv(hit["album"]), "basis": why, "level": lv}
                for k in ("track", "year"):
                    if hit.get(k) and k not in p:
                        p[k] = {"value": str(hit[k]), "basis": why, "level": lv}
            same = fold(p["album"]["value"]) == fold(hit["album"])
            if same:
                for k in ("track", "year"):
                    if hit.get(k) and k not in p:
                        p[k] = {"value": str(hit[k]), "basis": why, "level": lv}
            if same and hit.get("cover") and not r["has_cover"]:
                p["cover"] = {"value": hit["cover"], "basis": why, "level": lv}
        level = min((p[k]["level"] for k in ("title", "artist")), key=("low", "mid", "high").index)
        new = json.dumps(p, ensure_ascii=False)
        with self.lock:
            # 查询期间用户可能已手动改过或通过了这首，那就以用户的为准
            c = self.db.execute("UPDATE tracks SET proposal=?,level=?,edited=2 WHERE id=? AND edited!=1 AND status='pending' AND proposal!=?",
                                (new, level, r["id"], new))
            self.db.commit()
        return c.rowcount

    def library(self):
        """上次用的输出文件夹；这一批还没选过，就看最近的存档。不在了返回 None。"""
        out = store.setting(self.db, "out")
        for p in sorted(self.archive.glob("*.db"), reverse=True) if not out else ():
            old = store.connect(p)
            out = store.setting(old, "out")
            old.close()
            if out:
                break
        return out if out and Path(out).expanduser().is_dir() else None

    # ---------- 合并重复 ----------
    def merge(self, progress):
        out, root = store.setting(self.db, "out"), store.setting(self.db, "root")
        try:
            ex.check_out(root or "", out or "")
        except ValueError:
            pass                                    # 没选输出文件夹，或不能用，就只比对这一批
        else:
            ex.adopt(self.db, self.lock, out, progress)
        dedupe.fill_prints(self.db, self.lock, progress)
        key = self.key()

        def judge(rows):
            """歌名互相矛盾时，看指纹库认哪一个。"""
            names = set()
            try:
                for r in rows if key else ():
                    fp, sec = online.fingerprint(str(Path(r["root"]) / r["path"]))
                    names |= {online._core(c["title"]) for c in online.cached(self.db, self.lock, f"acoustid:{r['audio_sha256']}",
                                                                              lambda: online.acoustid(fp, sec, key)) if c["score"] >= 0.8}
            except online.Offline:
                return []
            title = lambda r: online._core(json.loads(r["proposal"] or "{}").get("title", {}).get("value", ""))
            return [r["id"] for r in rows if title(r) and any(title(r) in n or n in title(r) for n in names if n)]
        r = dedupe.merge(self.db, self.lock, judge)
        return {"merged": r["merged"], "conflicts": len(r["conflicts"]), "redundant": len(r["redundant"]), "better": len(r["better"])}

    def export(self, progress, out):
        """输出前先和输出文件夹里已有的歌比对，已经有的不再输出一份。"""
        before = len(ex.waiting(self.db, self.lock)[0])
        if before:
            for (root,) in self.db.execute("SELECT DISTINCT root FROM tracks WHERE status='approved' AND id NOT IN(SELECT track_id FROM exports WHERE ok=1 AND undone=0)").fetchall():
                ex.check_out(root, out)
            self.merge(progress)
        known = before - len(ex.waiting(self.db, self.lock)[0])
        return {**ex.export(self.db, self.lock, out, progress, lambda: self.stop), "known": known}

    # ---------- 路由 ----------
    def post(self, path, b):
        if path == "/api/scan":
            def job(progress):
                r = scan(self.db, b["folder"], progress)
                return {**r, **analyze(self.db, ex.artists_in(out) if (out := self.library()) else ())}
            return self.start("扫描", job)
        if path == "/api/batch":
            return self.switch(b.get("name"))
        if path == "/api/status":
            return self.set_status(b)
        if path == "/api/edit":
            return self.edit(b)
        if path == "/api/lookup":
            return self.start("联网识别", lambda pr: self.lookup(pr, b))
        if path == "/api/merge":
            return self.start("合并重复", self.merge)
        if path == "/api/stop":
            self.stop = True
            return {}
        if path == "/api/settings":
            key = str(b.get("acoustid_key") or "").strip()
            if not b.get("clear"):
                if not key:
                    raise ValueError("先粘贴 key。原来的没有动")
                try:
                    good = online.key_works(key)
                except online.Offline:
                    raise ValueError("连不上 AcoustID，没法验证，没有保存。请稍后再试")
                if not good:
                    raise ValueError("AcoustID 说这个 key 无效，没有保存。原来的没有动")
            with self.lock:
                self.db.execute("INSERT OR REPLACE INTO settings VALUES('acoustid_key',?)", ("" if b.get("clear") else key,))
                self.db.commit()
            return {}
        if path == "/api/pick":
            return {"folder": self.pick()}
        if path == "/api/show":
            self.show()
            return {}
        if path == "/api/quit":
            if self.job["running"]:
                raise ValueError(f"“{self.job['name']}”还在进行，等它结束或先停止")
            threading.Timer(0.3, self.quit).start()
            return {}
        if path == "/api/unpack":
            def job(progress):
                r = unpack(b["folder"], b["out"], progress, lambda: self.stop)
                return {"out": b["out"], "zips": len(r), "audio": sum(x["audio"] for x in r),
                        "notes": [f"{x['archive']}：{x['note']}" for x in r if x["note"]]}
            if not str(b["out"]).strip():
                raise ValueError("先选解压到哪个文件夹")
            return self.start("解压", job)
        if path == "/api/here":
            if b.get("confirm") is not True:
                raise ValueError("需要用户确认")
            return self.start("处理", lambda pr: ex.process_here(self.db, self.lock, pr, lambda: self.stop))
        if path == "/api/export":
            with self.lock:
                self.db.execute("INSERT OR REPLACE INTO settings VALUES('out',?)", (b["folder"],))
                self.db.commit()
            return self.start("输出", lambda pr: self.export(pr, b["folder"]))
        if path == "/api/undo":
            return self.start("撤销", lambda pr: ex.undo(self.db, self.lock, b["run"]))
        if path == "/api/changes":
            if b.get("confirm") is not True:
                raise ValueError("需要用户确认")
            return self.start("更新已输出", lambda pr: ex.apply_changes(self.db, self.lock, store.setting(self.db, "out"), pr, lambda: self.stop))
        if path == "/api/delete":
            if b.get("confirm") is not True:
                raise ValueError("需要用户确认")
            return ex.delete_songs(self.db, self.lock, b["ids"])
        if path == "/api/trash":
            if b.get("confirm") is not True:
                raise ValueError("需要用户确认")
            return ex.trash_originals(self.db, self.lock, b["ids"])
        raise KeyError(path)

    def get(self, path, q):
        if path == "/api/summary":
            return self.summary()
        if path == "/api/tracks":
            return self.tracks(q)
        if path == "/api/job":
            return self.job
        if path == "/api/batches":
            return self.batches()
        if path == "/api/converted":
            return ex.converted_originals(self.db, self.lock)
        if path == "/api/changes":
            return ex.changes(self.db, self.lock)
        if path == "/api/failed":
            with self.lock:
                return [dict(r) for r in self.db.execute("SELECT src,note FROM exports WHERE ok=0 AND run=?", (q["run"],))]
        raise KeyError(path)


def handler(app, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "Mojitune"

        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json; charset=utf-8", extra=()):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def guard(self):
            """防止别的网页借浏览器操作本机服务。"""
            origin = self.headers.get("Origin")
            if self.headers.get("Host") not in hosts or origin and urlparse(origin).netloc not in hosts:
                self.close_connection = True
                self.send(403, {"error": "只能在本机打开"})
                return False
            return True

        def answer(self, fn):
            try:
                self.send(200, fn())
            except KeyError as e:
                self.send(404, {"error": f"没有这个接口或参数：{e}"})
            except ValueError as e:
                self.send(400, {"error": str(e)})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                traceback.print_exc()
                self.send(500, {"error": f"{type(e).__name__}: {e}"})

        def do_GET(self):
            if not self.guard():
                return
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if m := re.fullmatch(r"/api/audio/(\d+)", u.path):
                return self.audio(int(m.group(1)))
            if u.path.startswith("/api/"):
                return self.answer(lambda: app.get(u.path, q))
            f = STATIC / ("index.html" if u.path == "/" else Path(u.path).name)
            if not f.is_file():
                return self.send(404, b"", "text/plain")
            self.send(200, f.read_bytes(), TYPES.get(f.suffix, "text/plain") + "; charset=utf-8")

        def do_POST(self):
            body = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1 << 20))
            if not self.guard():
                return
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self.send(415, {"error": "只接受 JSON"})
            self.answer(lambda: app.post(urlparse(self.path).path, json.loads(body or b"{}")))

        def audio(self, i):
            with app.lock:
                r = app.db.execute("SELECT root,path,ext FROM tracks WHERE id=?", (i,)).fetchone()
            p = r and Path(r["root"]) / r["path"]
            if not p or not p.is_file():
                return self.send(404, b"", "text/plain")
            try:
                data = None if r["ext"] == ".mp3" else app.listen(i, p)
                size, a, b, code = p.stat().st_size if data is None else len(data), 0, None, 200
                if m := re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or ""):
                    a, b, code = int(m.group(1)), int(m.group(2)) if m.group(2) else None, 206
                b = min(size - 1, a + (1 << 21) if b is None and code == 206 else size - 1 if b is None else b)
                if a > b:
                    return self.send(416, b"", "audio/mpeg", [("Content-Range", f"bytes */{size}")])
                if data is None:
                    with open(p, "rb") as f:
                        f.seek(a)
                        data = f.read(b - a + 1)
                else:
                    data = data[a:b + 1]
                self.send(code, data, "audio/mpeg", [("Accept-Ranges", "bytes")] +
                          ([("Content-Range", f"bytes {a}-{b}/{size}")] if code == 206 else []))
            except (BrokenPipeError, ConnectionResetError):
                pass
    return H


def make(dbfile, port):
    app = App(dbfile)
    s = ThreadingHTTPServer(("127.0.0.1", port), handler(app, port))
    app.quit, app.show, s.app = s.shutdown, lambda: webbrowser.open(f"http://127.0.0.1:{port}/"), app
    return s


def free_port(port):
    """端口被别的程序占着就往后找一个。"""
    for p in range(port, port + 50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)):
                return p
    raise RuntimeError("找不到空闲端口，请用 --port 指定")


def running(port):
    """这个端口上是不是已经开着本程序。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/job", timeout=2) as r:
            return r.headers.get("Server", "").startswith("Mojitune")
    except (OSError, ValueError):
        return False


def serve(dbfile, port, open_ui, window=False):
    if not dbfile and running(port):            # 重复打开：直接用已经在跑的那个
        print("曲有名 Mojitune 已经在运行")
        if open_ui:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/show", b"{}", {"Content-Type": "application/json"}), timeout=5).close()
        return
    port = free_port(port)
    s = make(dbfile, port)
    url = f"http://127.0.0.1:{port}/"
    print(f"曲有名 Mojitune 已启动：{url}（按 Ctrl+C 退出）", flush=True)
    if open_ui and window:
        threading.Thread(target=s.serve_forever, daemon=True).start()
        if desktop.open_window(s.app, url, Path(dbfile or store.DEFAULT).parent / "log.txt"):
            return
        webbrowser.open(url)                    # 窗口打不开就退回浏览器，等页面上点“退出”
        done = threading.Event()
        s.app.quit = done.set
        done.wait()
        return
    if open_ui:
        webbrowser.open(url)
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        pass
