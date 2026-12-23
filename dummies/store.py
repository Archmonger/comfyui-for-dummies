"""SQLite conversation store + attachment files."""
from __future__ import annotations

import json
import mimetypes
import re
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .config import data_dir

_local = threading.local()
_init_lock = threading.Lock()
_inited: set[str] = set()

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".gifv"}
AUDIO_EXT = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".opus"}
TEXT_EXT = {
    ".txt", ".md", ".json", ".csv", ".yaml", ".yml", ".py", ".js", ".ts", ".html", ".xml",
    ".log", ".toml", ".ini", ".srt", ".vtt", ".tsv",
}


def kind_for(name: str, mime: str | None = None) -> str:
    ext = Path(name).suffix.lower()
    mime = mime or mimetypes.guess_type(name)[0] or ""
    if ext in IMAGE_EXT or mime.startswith("image/"):
        return "image"
    if ext in VIDEO_EXT or mime.startswith("video/"):
        return "video"
    if ext in AUDIO_EXT or mime.startswith("audio/"):
        return "audio"
    if ext in TEXT_EXT or mime.startswith("text/"):
        return "text"
    return "file"


def _db() -> sqlite3.Connection:
    path = str(data_dir() / "conversations.db")
    conn = getattr(_local, "conn", None)
    if conn is None or getattr(_local, "path", None) != path:
        conn = sqlite3.connect(path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn, _local.path = conn, path
    with _init_lock:
        if path not in _inited:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations(
                    id TEXT PRIMARY KEY, title TEXT NOT NULL,
                    created REAL NOT NULL, updated REAL NOT NULL, endpoint_id TEXT);
                CREATE TABLE IF NOT EXISTS messages(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conv_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS conv_mem(
                    conv_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE, snap TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS conv_sys(
                    conv_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE, summary_id INTEGER NOT NULL, system TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS conv_tools(
                    conv_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE, snap TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conv_id, id);
                CREATE TABLE IF NOT EXISTS queued(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conv_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    text TEXT NOT NULL, attachments TEXT NOT NULL, mode TEXT NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS attachments(
                    id TEXT PRIMARY KEY, conv_id TEXT, name TEXT NOT NULL, kind TEXT NOT NULL,
                    mime TEXT, size INTEGER, path TEXT NOT NULL, comfy_name TEXT, created REAL NOT NULL);
                """
            )
            if "archived" not in {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}:
                conn.execute("ALTER TABLE conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
            if "pinned" not in {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}:
                conn.execute("ALTER TABLE conversations ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
            conn.commit()
            _inited.add(path)
    return conn


# ---------------------------------------------------------------- conversations
def create_conversation(title: str = "New chat", endpoint_id: str | None = None) -> dict[str, Any]:
    cid = uuid.uuid4().hex[:16]
    now = time.time()
    db = _db()
    db.execute(
        "INSERT INTO conversations(id,title,created,updated,endpoint_id) VALUES(?,?,?,?,?)",
        (cid, title, now, now, endpoint_id),
    )
    db.commit()
    return get_conversation(cid)  # type: ignore[return-value]


def get_conversation(cid: str) -> dict[str, Any] | None:
    r = _db().execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
    return dict(r) if r else None


def set_endpoint(cid: str, endpoint_id: str | None) -> None:
    with _db() as db:
        db.execute("UPDATE conversations SET endpoint_id=? WHERE id=?", (endpoint_id, cid))


def list_conversations() -> list[dict[str, Any]]:
    rows = _db().execute("SELECT * FROM conversations ORDER BY updated DESC").fetchall()
    return [dict(r) for r in rows]


def get_mem_seen(cid: str) -> dict[str, Any] | None:
    r = _db().execute("SELECT snap FROM conv_mem WHERE conv_id=?", (cid,)).fetchone()
    return json.loads(r["snap"]) if r else None


def set_mem_seen(cid: str, snap: dict[str, Any]) -> None:
    db = _db()
    db.execute("INSERT INTO conv_mem(conv_id,snap) VALUES(?,?) ON CONFLICT(conv_id) DO UPDATE SET snap=excluded.snap", (cid, json.dumps(snap)))
    db.commit()


def get_sys(cid: str) -> dict[str, Any] | None:
    r = _db().execute("SELECT summary_id, system FROM conv_sys WHERE conv_id=?", (cid,)).fetchone()
    return {"summary_id": r["summary_id"], "system": r["system"]} if r else None


def set_sys(cid: str, summary_id: int, system: str) -> None:
    db = _db()
    db.execute("INSERT INTO conv_sys(conv_id,summary_id,system) VALUES(?,?,?) ON CONFLICT(conv_id) DO UPDATE SET summary_id=excluded.summary_id, system=excluded.system",
               (cid, summary_id, system))
    db.commit()


def clear_sys(cid: str) -> None:
    """Forget the frozen system prompt so the next turn builds a current one."""
    db = _db()
    db.execute("DELETE FROM conv_sys WHERE conv_id=?", (cid,))
    db.commit()


def get_tools_seen(cid: str) -> dict[str, Any] | None:
    r = _db().execute("SELECT snap FROM conv_tools WHERE conv_id=?", (cid,)).fetchone()
    return json.loads(r["snap"]) if r else None


def set_tools_seen(cid: str, snap: dict[str, Any]) -> None:
    db = _db()
    db.execute("INSERT INTO conv_tools(conv_id,snap) VALUES(?,?) ON CONFLICT(conv_id) DO UPDATE SET snap=excluded.snap", (cid, json.dumps(snap)))
    db.commit()


def set_pinned(cid: str, pinned: bool) -> None:
    db = _db()
    db.execute("UPDATE conversations SET pinned=? WHERE id=?", (1 if pinned else 0, cid))
    db.commit()


def set_archived(cid: str, archived: bool) -> None:
    db = _db()
    db.execute("UPDATE conversations SET archived=? WHERE id=?", (1 if archived else 0, cid))
    db.commit()


def rename_conversation(cid: str, title: str) -> None:
    db = _db()
    db.execute("UPDATE conversations SET title=? WHERE id=?", (title.strip()[:120] or "New chat", cid))
    db.commit()


def touch_conversation(cid: str) -> None:
    db = _db()
    db.execute("UPDATE conversations SET updated=? WHERE id=?", (time.time(), cid))
    db.commit()


def delete_conversation(cid: str) -> None:
    db = _db()
    rows = db.execute("SELECT path FROM attachments WHERE conv_id=?", (cid,)).fetchall()
    for r in rows:
        shutil.rmtree(Path(r["path"]).parent, ignore_errors=True)
    db.execute("DELETE FROM attachments WHERE conv_id=?", (cid,))
    db.execute("DELETE FROM conversations WHERE id=?", (cid,))
    db.commit()


# ---------------------------------------------------------------- messages
def add_message(cid: str, role: str, body: dict[str, Any]) -> int:
    db = _db()
    cur = db.execute(
        "INSERT INTO messages(conv_id,role,body,created) VALUES(?,?,?,?)",
        (cid, role, json.dumps(body, ensure_ascii=False), time.time()),
    )
    db.execute("UPDATE conversations SET updated=? WHERE id=?", (time.time(), cid))
    db.commit()
    return int(cur.lastrowid)


def update_message(mid: int, body: dict[str, Any]) -> None:
    db = _db()
    db.execute("UPDATE messages SET body=? WHERE id=?", (json.dumps(body, ensure_ascii=False), mid))
    db.commit()


# ---- messages sent while the assistant is working: "queue" waits for the end of the turn, "steer" goes in after the current step
def _queued(r: sqlite3.Row) -> dict[str, Any]:
    return {"id": r["id"], "text": r["text"], "attachments": json.loads(r["attachments"]), "mode": r["mode"], "created": r["created"]}


def queue_add(cid: str, text: str, attachment_ids: list[str], mode: str) -> int:
    db = _db()
    cur = db.execute("INSERT INTO queued(conv_id,text,attachments,mode,created) VALUES(?,?,?,?,?)",
                     (cid, text, json.dumps(attachment_ids), "steer" if mode == "steer" else "queue", time.time()))
    db.commit()
    return int(cur.lastrowid)


def queue_list(cid: str) -> list[dict[str, Any]]:
    return [_queued(r) for r in _db().execute("SELECT * FROM queued WHERE conv_id=? ORDER BY id", (cid,))]


def queue_has_steer(cid: str) -> bool:
    return _db().execute("SELECT 1 FROM queued WHERE conv_id=? AND mode='steer' LIMIT 1", (cid,)).fetchone() is not None


def queue_set_mode(cid: str, qid: int, mode: str) -> bool:
    db = _db()
    n = db.execute("UPDATE queued SET mode=? WHERE conv_id=? AND id=?", ("steer" if mode == "steer" else "queue", cid, qid)).rowcount
    db.commit()
    return n > 0


def queue_take(cid: str, qid: int | None = None, steer_only: bool = False) -> dict[str, Any] | None:
    """Remove and return one waiting message: the given one, else the oldest steered one, else (unless steer_only) the oldest queued one."""
    db = _db()
    if qid is not None:
        r = db.execute("SELECT * FROM queued WHERE conv_id=? AND id=?", (cid, qid)).fetchone()
    else:
        r = db.execute("SELECT * FROM queued WHERE conv_id=? AND mode='steer' ORDER BY id LIMIT 1", (cid,)).fetchone()
        if not r and not steer_only:
            r = db.execute("SELECT * FROM queued WHERE conv_id=? ORDER BY id LIMIT 1", (cid,)).fetchone()
    if not r:
        return None
    db.execute("DELETE FROM queued WHERE id=?", (r["id"],))
    db.commit()
    return _queued(r)


def get_messages(cid: str) -> list[dict[str, Any]]:
    rows = _db().execute("SELECT * FROM messages WHERE conv_id=? ORDER BY id", (cid,)).fetchall()
    out = []
    for r in rows:
        body = json.loads(r["body"])
        body["id"] = r["id"]
        body["role"] = r["role"]
        body["created"] = r["created"]
        out.append(body)
    return out


def count_messages(cid: str, roles: Any) -> int:
    roles = list(roles)
    q = f"SELECT COUNT(*) FROM messages WHERE conv_id=? AND role IN ({','.join('?' * len(roles))})"
    return int(_db().execute(q, (cid, *roles)).fetchone()[0])


def fork_conversation(cid: str, upto_id: int, title: str) -> dict[str, Any]:
    """A new conversation holding a copy of `cid` up to and including message `upto_id`.
    Attachments are duplicated so that deleting either chat never breaks the other."""
    src = get_conversation(cid)
    if not src:
        raise KeyError(cid)
    db = _db()
    rows = db.execute("SELECT * FROM messages WHERE conv_id=? AND id<=? ORDER BY id", (cid, upto_id)).fetchall()
    new = create_conversation(title, src.get("endpoint_id"))
    try:
        _fork_into(db, cid, new["id"], rows)
        db.commit()
    except BaseException:   # no half-copied chat in the sidebar
        db.rollback()
        delete_conversation(new["id"])
        raise
    return get_conversation(new["id"])  # type: ignore[return-value]


def _fork_into(db: sqlite3.Connection, cid: str, new_id: str, rows: list[sqlite3.Row]) -> None:
    new = {"id": new_id}
    idmap: dict[int, int] = {}
    for r in rows:
        body = json.loads(r["body"])
        if r["role"] == "user" and body.get("attachments"):
            body["attachments"] = [_clone_attachment(a, new["id"]) for a in body["attachments"]]
        if r["role"] == "summary" and body.get("upto"):   # points at the last message it replaced
            body["upto"] = max((n for o, n in idmap.items() if o <= body["upto"]), default=0)
        cur = db.execute("INSERT INTO messages(conv_id,role,body,created) VALUES(?,?,?,?)",
                         (new["id"], r["role"], json.dumps(body, ensure_ascii=False), r["created"]))
        idmap[r["id"]] = int(cur.lastrowid)
    # Keep the frozen system prompt (and what the model was already told about memories/tools) when it still applies.
    # If memory/tool updates happened after the fork point, conv_mem/conv_tools reflect those dropped updates, so drop the frozen snapshot.
    upto_id = rows[-1]["id"] if rows else 0
    dropped = db.execute("SELECT role, body FROM messages WHERE conv_id=? AND id>?", (cid, upto_id)).fetchall()
    dropped_updates = any(
        r["role"] in ("memory_update", "tools_update")
        or (r["role"] == "tool" and json.loads(r["body"]).get("name") in ("add_memory", "edit_memory", "remove_memory"))
        for r in dropped
    )
    sysrow = db.execute("SELECT summary_id, system FROM conv_sys WHERE conv_id=?", (cid,)).fetchone()
    if not dropped_updates and sysrow and (sysrow["summary_id"] == 0 or sysrow["summary_id"] in idmap):
        db.execute("INSERT INTO conv_sys(conv_id,summary_id,system) VALUES(?,?,?)", (new["id"], idmap.get(sysrow["summary_id"], 0), sysrow["system"]))
        for table in ("conv_mem", "conv_tools"):
            snap = db.execute(f"SELECT snap FROM {table} WHERE conv_id=?", (cid,)).fetchone()
            if snap:
                db.execute(f"INSERT INTO {table}(conv_id,snap) VALUES(?,?)", (new["id"], snap["snap"]))


def _clone_attachment(a: dict[str, Any], conv_id: str) -> dict[str, Any]:
    row = get_attachment(a.get("id", ""))
    if not row:
        return a
    aid = uuid.uuid4().hex[:12]
    folder = data_dir() / "attachments" / aid
    try:
        shutil.copytree(Path(row["path"]).parent, folder)
    except Exception:
        return a
    path = str(folder / Path(row["path"]).name)
    db = _db()
    db.execute("INSERT INTO attachments(id,conv_id,name,kind,mime,size,path,comfy_name,created) VALUES(?,?,?,?,?,?,?,?,?)",
               (aid, conv_id, row["name"], row["kind"], row["mime"], row["size"], path, row["comfy_name"], row["created"]))
    return {**a, "id": aid, "path": path}


def delete_messages_from(cid: str, message_id: int) -> None:
    db = _db()
    db.execute("DELETE FROM messages WHERE conv_id=? AND id>=?", (cid, message_id))
    db.commit()


# ---------------------------------------------------------------- attachments
def _trim_utf8(s: str, max_bytes: int) -> str:
    b = s.encode("utf-8")
    if len(b) <= max_bytes:
        return s
    return b[:max_bytes].decode("utf-8", errors="ignore")


def safe_name(name: str, max_bytes: int = 120) -> str:
    name = Path(name.replace("\\", "/")).name or "file"
    name = re.sub(r"[^\w.\- ()]+", "_", name).strip(" .") or "file"
    p = Path(name)
    ext = p.suffix if p.stem and len(p.suffix.encode("utf-8")) <= 32 else ""
    stem = name[:-len(ext)] if ext else name
    budget = max(1, max_bytes - len(ext.encode("utf-8")))
    stem = _trim_utf8(stem, budget).rstrip(" .") or "file"
    return stem + ext


def comfy_input_dir() -> Path:
    import folder_paths  # type: ignore

    return Path(folder_paths.get_input_directory())


def add_attachment(
    conv_id: str | None, name: str, data: bytes, mime: str | None = None, copy_to_comfy: bool = True
) -> dict[str, Any]:
    aid = uuid.uuid4().hex[:12]
    name = safe_name(name)
    folder = data_dir() / "attachments" / aid
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    kind = kind_for(name, mime)
    comfy_name = None
    if copy_to_comfy and kind in ("image", "video", "audio"):
        # Prefix keeps names unique so uploads never clobber each other in input/.
        comfy_name = f"dummies_{aid}_{name}"
        try:
            shutil.copyfile(path, comfy_input_dir() / comfy_name)
        except Exception:
            comfy_name = None
    db = _db()
    db.execute(
        "INSERT INTO attachments(id,conv_id,name,kind,mime,size,path,comfy_name,created) VALUES(?,?,?,?,?,?,?,?,?)",
        (aid, conv_id, name, kind, mime or mimetypes.guess_type(name)[0], len(data), str(path), comfy_name, time.time()),
    )
    db.commit()
    return get_attachment(aid)  # type: ignore[return-value]


def get_attachment(aid: str) -> dict[str, Any] | None:
    r = _db().execute("SELECT * FROM attachments WHERE id=?", (aid,)).fetchone()
    return dict(r) if r else None


def bind_attachment(aid: str, conv_id: str) -> None:
    db = _db()
    db.execute("UPDATE attachments SET conv_id=? WHERE id=?", (conv_id, aid))
    db.commit()


def find_attachment_by_name(name: str, conv_id: str | None = None) -> dict[str, Any] | None:
    db = _db()
    for col in ("comfy_name", "name"):
        q = f"SELECT * FROM attachments WHERE {col}=?" + (" AND conv_id=?" if conv_id else "")
        args = (name, conv_id) if conv_id else (name,)
        r = db.execute(q + " ORDER BY created DESC", args).fetchone()
        if r:
            return dict(r)
    return None
