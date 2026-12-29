import os
import sqlite3
import sys
from pathlib import Path

if sys.platform == "win32":
    _DATA = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
elif sys.platform == "darwin":
    _DATA = Path.home() / "Library/Application Support"
else:
    _DATA = Path.home() / ".local/share"
DEFAULT = _DATA / "Mojitune/library.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks(
  id INTEGER PRIMARY KEY, root TEXT, path TEXT, ext TEXT, size INT, mtime REAL,
  sha256 TEXT, audio_sha256 TEXT, duration REAL, bitrate INT, has_cover INT,
  tags TEXT, error TEXT,
  proposal TEXT,                       -- {字段: {value, basis, level}}
  level TEXT,                          -- high / mid / low / none
  repaired INT DEFAULT 0, inferred INT DEFAULT 0,
  status TEXT DEFAULT 'pending',       -- pending / approved / skipped / merged
  edited INT DEFAULT 0,
  dup_exact TEXT, dup_similar TEXT,
  UNIQUE(root, path));
CREATE TABLE IF NOT EXISTS others(root TEXT, path TEXT);
CREATE TABLE IF NOT EXISTS prints(audio_sha256 TEXT PRIMARY KEY, seconds REAL, raw BLOB);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS lookups(key TEXT PRIMARY KEY, response TEXT, at REAL);
CREATE TABLE IF NOT EXISTS exports(
  id INTEGER PRIMARY KEY, run TEXT, track_id INT, src TEXT, dst TEXT,
  before TEXT, after TEXT, dst_sha256 TEXT, converted INT, ok INT, note TEXT, undone INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS backups(     -- 直接在原文件夹处理时，存原来的头尾标签，撤销用
  export_id INTEGER PRIMARY KEY, head BLOB, tail BLOB, sha256 TEXT, mtime REAL);
"""


def connect(path=None):
    path = Path(path or DEFAULT).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    if "merged_into" not in {r["name"] for r in db.execute("PRAGMA table_info(tracks)")}:
        db.execute("ALTER TABLE tracks ADD COLUMN merged_into INT")      # 重复的歌合并到哪一首
        db.commit()
    return db


def setting(db, key, default=None):
    r = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default
