"""SQLite persistence for conversations, tasks, executions, reminders and RAG."""

from __future__ import annotations

import datetime as _dt
import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'New chat',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    conversation_id TEXT,
    tool TEXT NOT NULL,
    args TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    permission TEXT NOT NULL DEFAULT 'ask',
    result TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, created_at);
CREATE TABLE IF NOT EXISTS executions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT,
    tool TEXT NOT NULL,
    args_summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    due_at TEXT,
    due_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    notified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL DEFAULT '',
    mtime REAL NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    indexed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(document_id);
CREATE TABLE IF NOT EXISTS embeddings (
    chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    content, heading, content='chunks', content_rowid='id', tokenize='unicode61'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, content, heading) VALUES (new.id, new.content, new.heading);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, content, heading) VALUES ('delete', old.id, old.content, old.heading);
END;
CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, content, heading) VALUES ('delete', old.id, old.content, old.heading);
    INSERT INTO chunks_fts(rowid, content, heading) VALUES (new.id, new.content, new.heading);
END;
"""

TASK_STATUSES = (
    "awaiting_approval",
    "queued",
    "running",
    "done",
    "failed",
    "denied",
    "cancelled",
)


def utcnow() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


class Database:
    def __init__(self, path: str):
        self.path = str(path)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        self.fts_enabled = True
        self._init_schema()

    # ----------------------------------------------------------- connections
    def _connect(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=30000")
            self._local.conn = conn
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> sqlite3.Cursor:
        with self.transaction() as conn:
            return conn.execute(sql, params)

    def executemany(self, sql: str, seq: list[tuple[Any, ...]]) -> None:
        with self.transaction() as conn:
            conn.executemany(sql, seq)

    def query(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[sqlite3.Row]:
        return self._connect().execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> sqlite3.Row | None:
        return self._connect().execute(sql, params).fetchone()

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # ---------------------------------------------------------------- schema
    def _init_schema(self) -> None:
        with self._init_lock:
            conn = self._connect()
            conn.executescript(_SCHEMA)
            try:
                conn.executescript(_FTS_SCHEMA)
                self.fts_enabled = True
            except sqlite3.OperationalError:
                self.fts_enabled = False
            conn.commit()

    def _initialize_if_needed(self, conn: sqlite3.Connection) -> None:
        conn.executescript(_SCHEMA)

    # ---------------------------------------------------------- conversations
    def create_conversation(self, title: str = "New chat", conversation_id: str | None = None, model: str = "") -> dict[str, Any]:
        cid = conversation_id or new_id("c_")
        now = utcnow()
        self.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at, model) VALUES (?,?,?,?,?)",
            (cid, (title or "New chat")[:120], now, now, model[:120]),
        )
        return self.get_conversation(cid)  # type: ignore[return-value]

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM conversations WHERE id=?", (conversation_id,))
        return dict(row) if row else None

    def ensure_conversation(self, conversation_id: str | None) -> dict[str, Any]:
        if conversation_id:
            conv = self.get_conversation(conversation_id)
            if conv:
                return conv
            return self.create_conversation(conversation_id=conversation_id)
        return self.create_conversation()

    def list_conversations(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.query(
            """
            SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id) AS message_count,
                   (SELECT content FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) AS last_message
            FROM conversations c ORDER BY c.updated_at DESC, c.rowid DESC LIMIT ?
            """,
            (limit,),
        )
        out = []
        for r in rows:
            d = dict(r)
            if d.get("last_message"):
                d["last_message"] = str(d["last_message"])[:140]
            out.append(d)
        return out

    def rename_conversation(self, conversation_id: str, title: str) -> bool:
        cur = self.execute(
            "UPDATE conversations SET title=?, updated_at=? WHERE id=?",
            ((title or "New chat").strip()[:120] or "New chat", utcnow(), conversation_id),
        )
        return cur.rowcount > 0

    def delete_conversation(self, conversation_id: str) -> bool:
        cur = self.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))
        return cur.rowcount > 0

    def touch_conversation(self, conversation_id: str, model: str | None = None) -> None:
        if model:
            self.execute(
                "UPDATE conversations SET updated_at=?, model=? WHERE id=?",
                (utcnow(), model[:120], conversation_id),
            )
        else:
            self.execute("UPDATE conversations SET updated_at=? WHERE id=?", (utcnow(), conversation_id))

    # --------------------------------------------------------------- messages
    def add_message(self, conversation_id: str, role: str, content: str, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        now = utcnow()
        meta_json = json.dumps(meta or {}, ensure_ascii=False)
        with self.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at, meta) VALUES (?,?,?,?,?)",
                (conversation_id, role, content, now, meta_json),
            )
            msg_id = cur.lastrowid
            conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conversation_id))
            if role == "user":
                row = conn.execute("SELECT title, (SELECT COUNT(*) FROM messages WHERE conversation_id=?) AS n FROM conversations WHERE id=?", (conversation_id, conversation_id)).fetchone()
                if row is not None and row["n"] == 1 and row["title"] == "New chat":
                    title = " ".join(str(content).split())[:60] or "New chat"
                    conn.execute("UPDATE conversations SET title=? WHERE id=?", (title, conversation_id))
        return {"id": msg_id, "conversation_id": conversation_id, "role": role, "content": content, "created_at": now, "meta": meta or {}}

    def _row_to_message(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["meta"] = json.loads(d.get("meta") or "{}")
        except json.JSONDecodeError:
            d["meta"] = {}
        return d

    def list_messages(self, conversation_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        if limit:
            rows = self.query(
                "SELECT * FROM (SELECT * FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (conversation_id, limit),
            )
        else:
            rows = self.query("SELECT * FROM messages WHERE conversation_id=? ORDER BY id ASC", (conversation_id,))
        return [self._row_to_message(r) for r in rows]

    # ------------------------------------------------------------------ tasks
    def create_task(
        self,
        tool: str,
        args: dict[str, Any] | None,
        *,
        status: str,
        conversation_id: str | None = None,
        description: str = "",
        permission: str = "ask",
        task_id: str | None = None,
    ) -> dict[str, Any]:
        tid = task_id or new_id("t_")
        now = utcnow()
        self.execute(
            """INSERT INTO tasks (id, conversation_id, tool, args, status, description, permission, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (tid, conversation_id, tool, json.dumps(args or {}, ensure_ascii=False), status, description[:300], permission, now),
        )
        return self.get_task(tid)  # type: ignore[return-value]

    def _task_row(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["args"] = json.loads(d.get("args") or "{}")
        except json.JSONDecodeError:
            d["args"] = {}
        return d

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        return self._task_row(row) if row else None

    def update_task(self, task_id: str, **fields: Any) -> None:
        allowed = {"status", "result", "error", "started_at", "finished_at", "description", "permission"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        cols = ", ".join(f"{k}=?" for k in updates)
        sql = f"UPDATE tasks SET {cols} WHERE id=?"  # nosec B608  # noqa: S608 - cols are fixed internal column names
        self.execute(sql, (*updates.values(), task_id))

    def list_tasks(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if status:
            rows = self.query("SELECT * FROM tasks WHERE status=? ORDER BY created_at DESC, rowid DESC LIMIT ?", (status, limit))
        else:
            rows = self.query("SELECT * FROM tasks ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
        return [self._task_row(r) for r in rows]

    def next_queued_task(self) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM tasks WHERE status='queued' ORDER BY created_at ASC, rowid ASC LIMIT 1")
        return self._task_row(row) if row else None

    def recover_interrupted_tasks(self) -> int:
        cur = self.execute(
            "UPDATE tasks SET status='failed', error=?, finished_at=? WHERE status='running'",
            ("Interrupted: IBI stopped while this task was running.", utcnow()),
        )
        return cur.rowcount

    # ------------------------------------------------------------- executions
    def add_execution(self, tool: str, status: str, duration_ms: int, *, task_id: str | None = None, args_summary: str = "", error: str = "") -> int:
        cur = self.execute(
            """INSERT INTO executions (task_id, tool, args_summary, status, duration_ms, error, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (task_id, tool, args_summary[:300], status, int(duration_ms), error[:500], utcnow()),
        )
        return int(cur.lastrowid or 0)

    def list_executions(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.query("SELECT * FROM executions ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # -------------------------------------------------------------- reminders
    def add_reminder(self, text: str, due_at: str | None = None, due_text: str = "") -> dict[str, Any]:
        cur = self.execute(
            "INSERT INTO reminders (text, due_at, due_text, created_at) VALUES (?,?,?,?)",
            (text[:500], due_at, due_text[:120], utcnow()),
        )
        return self.get_reminder(int(cur.lastrowid or 0))  # type: ignore[return-value]

    def get_reminder(self, reminder_id: int) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM reminders WHERE id=?", (reminder_id,))
        return dict(row) if row else None

    def list_reminders(self, include_done: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        if include_done:
            rows = self.query("SELECT * FROM reminders ORDER BY (done=0) DESC, id DESC LIMIT ?", (limit,))
        else:
            rows = self.query("SELECT * FROM reminders WHERE done=0 ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def complete_reminder(self, reminder_id: int) -> bool:
        cur = self.execute("UPDATE reminders SET done=1 WHERE id=?", (reminder_id,))
        return cur.rowcount > 0

    def delete_reminder(self, reminder_id: int) -> bool:
        cur = self.execute("DELETE FROM reminders WHERE id=?", (reminder_id,))
        return cur.rowcount > 0

    def due_reminders(self, now_iso: str) -> list[dict[str, Any]]:
        rows = self.query(
            "SELECT * FROM reminders WHERE done=0 AND notified=0 AND due_at IS NOT NULL AND due_at <= ? ORDER BY due_at ASC",
            (now_iso,),
        )
        return [dict(r) for r in rows]

    def mark_reminder_notified(self, reminder_id: int) -> None:
        self.execute("UPDATE reminders SET notified=1 WHERE id=?", (reminder_id,))

    # --------------------------------------------------------------- settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.query_one("SELECT value FROM settings WHERE key=?", (key,))
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )
