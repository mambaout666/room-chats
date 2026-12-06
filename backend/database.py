import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATABASE_PATH = Path(os.getenv("ROOM_CHAT_DB", PROJECT_ROOT / "data" / "chat.sqlite"))

MESSAGE_COLUMNS = """
    messages.id, messages.room_id, messages.sender_id, users.username AS sender,
    messages.body, messages.client_message_id, messages.created_at
"""


@contextmanager
def connect():
    with closing(sqlite3.connect(DATABASE_PATH)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def initialize():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                username TEXT NOT NULL,
                username_key TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rooms (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id TEXT NOT NULL REFERENCES rooms(id),
                sender_id INTEGER NOT NULL REFERENCES users(id),
                body TEXT NOT NULL,
                client_message_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (room_id, sender_id, client_message_id)
            );
            CREATE INDEX IF NOT EXISTS messages_room_id ON messages (room_id, id);
        """)
        db.executemany(
            "INSERT OR IGNORE INTO rooms (id, name) VALUES (?, ?)",
            [("lobby", "大厅"), ("study", "学习交流"), ("project", "项目讨论")],
        )


def find_room(room_id):
    with connect() as db:
        return db.execute("SELECT id, name FROM rooms WHERE id = ?", (room_id,)).fetchone()


def newest_message_id(room_id):
    with connect() as db:
        return db.execute(
            "SELECT COALESCE(MAX(id), 0) FROM messages WHERE room_id = ?", (room_id,)
        ).fetchone()[0]


def list_messages(room_id, *, after=None, before=None, through=None, limit=30):
    filters = ["messages.room_id = ?"]
    values = [room_id]
    for condition, value in (
        ("messages.id > ?", after),
        ("messages.id < ?", before),
        ("messages.id <= ?", through),
    ):
        if value is not None:
            filters.append(condition)
            values.append(value)

    order = "ASC" if after is not None else "DESC"
    with connect() as db:
        rows = db.execute(
            f"""
            SELECT {MESSAGE_COLUMNS} FROM messages JOIN users ON users.id = messages.sender_id
            WHERE {" AND ".join(filters)} ORDER BY messages.id {order} LIMIT ?
            """,
            [*values, limit + 1],
        ).fetchall()
    messages = [dict(row) for row in rows[:limit]]
    if order == "DESC":
        messages.reverse()
    return {"messages": messages, "has_more": len(rows) > limit}


def save_message(room_id, user_id, client_message_id, body):
    created_at = datetime.now(UTC).isoformat(timespec="milliseconds")
    with connect() as db:
        inserted = db.execute(
            """
            INSERT INTO messages (room_id, sender_id, client_message_id, body, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (room_id, sender_id, client_message_id) DO NOTHING
            """,
            (room_id, user_id, client_message_id, body, created_at),
        ).rowcount == 1
        message = db.execute(
            f"""
            SELECT {MESSAGE_COLUMNS} FROM messages JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id = ? AND messages.sender_id = ? AND messages.client_message_id = ?
            """,
            (room_id, user_id, client_message_id),
        ).fetchone()
    return dict(message), inserted
