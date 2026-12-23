import sqlite3
from pathlib import Path

DB_PATH = Path("data/andy.sqlite3")
DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def connect():
    db = sqlite3.connect(DB_PATH, timeout=15)
    db.row_factory = sqlite3.Row
    return db


def initialize():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        columns = {
            row["name"] for row in db.execute("PRAGMA table_info(messages)")
        }
        if "user_id" not in columns:
            db.execute("""
                ALTER TABLE messages
                ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local-dev'
            """)

        columns = {
            row["name"] for row in db.execute("PRAGMA table_info(memories)")
        }

        if not columns:
            db.execute("""
                CREATE TABLE memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_conversation_id TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, content)
                )
            """)
        elif "user_id" not in columns:
            db.execute("""
                CREATE TABLE memories_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_conversation_id TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, content)
                )
            """)
            db.execute("""
                INSERT INTO memories_new
                    (id, user_id, content, source_conversation_id, created_at)
                SELECT id, 'local-dev', content,
                       source_conversation_id, created_at
                FROM memories
            """)
            db.execute("DROP TABLE memories")
            db.execute("ALTER TABLE memories_new RENAME TO memories")

        db.execute("""
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                company TEXT NOT NULL DEFAULT '',
                interest TEXT NOT NULL DEFAULT '',
                message TEXT NOT NULL DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_user_conversation
            ON messages(user_id, conversation_id, id)
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_memories_user
            ON memories(user_id, id)
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_leads_created
            ON leads(created_at, id)
        """)


def history(user_id, conversation_id, limit=20):
    with connect() as db:
        rows = db.execute("""
            SELECT role, content FROM messages
            WHERE user_id = ? AND conversation_id = ?
            ORDER BY id DESC LIMIT ?
        """, (user_id, conversation_id, limit)).fetchall()
    return [dict(row) for row in reversed(rows)]


def list_conversations(user_id, limit=30):
    with connect() as db:
        rows = db.execute("""
            SELECT conversation_id AS id,
                   MAX(created_at) AS updated_at,
                   MAX(id) AS last_message_id
            FROM messages
            WHERE user_id = ?
            GROUP BY conversation_id
            ORDER BY last_message_id DESC
            LIMIT ?
        """, (user_id, limit)).fetchall()
    return [dict(row) for row in rows]


def get_conversation(user_id, conversation_id):
    with connect() as db:
        rows = db.execute("""
            SELECT role, content, created_at
            FROM messages
            WHERE user_id = ? AND conversation_id = ?
            ORDER BY id ASC
        """, (user_id, conversation_id)).fetchall()
    if not rows:
        return None
    return {
        "id": conversation_id,
        "messages": [dict(row) for row in rows]
    }


def save(user_id, conversation_id, role, content):
    with connect() as db:
        db.execute("""
            INSERT INTO messages(user_id, conversation_id, role, content)
            VALUES (?, ?, ?, ?)
        """, (user_id, conversation_id, role, content))


def save_lead(user_id, name, email="", phone="", company="", interest="", message=""):
    with connect() as db:
        cursor = db.execute("""
            INSERT INTO leads(user_id, name, email, phone, company, interest, message)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (user_id, name, email, phone, company, interest, message))
        return cursor.lastrowid


def remember(user_id, content, source_conversation_id=None):
    with connect() as db:
        db.execute("""
            INSERT OR IGNORE INTO memories
                (user_id, content, source_conversation_id)
            VALUES (?, ?, ?)
        """, (user_id, content, source_conversation_id))
        row = db.execute("""
            SELECT id FROM memories WHERE user_id = ? AND content = ?
        """, (user_id, content)).fetchone()
    return row["id"]


def list_memories(user_id, limit=100):
    with connect() as db:
        rows = db.execute("""
            SELECT id, content, created_at
            FROM memories WHERE user_id = ?
            ORDER BY id DESC LIMIT ?
        """, (user_id, limit)).fetchall()
    return [dict(row) for row in rows]


def update_memory(user_id, memory_id, content):
    with connect() as db:
        cursor = db.execute("""
            UPDATE memories SET content = ?
            WHERE id = ? AND user_id = ?
        """, (content, memory_id, user_id))
    return cursor.rowcount > 0


def forget(user_id, memory_id):
    with connect() as db:
        cursor = db.execute("""
            DELETE FROM memories WHERE id = ? AND user_id = ?
        """, (memory_id, user_id))
    return cursor.rowcount > 0
