import random
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(title="Pocket Post Office")
DB_PATH = Path("post_office.db")
STATIC_DIR = Path("static")

SOUVENIRS = [
    {"name": "Brass Button", "emoji": "🔘"},
    {"name": "Very Good Leaf", "emoji": "🍃"},
    {"name": "Acorn Cap", "emoji": "🌰"},
    {"name": "Shiny Pebble", "emoji": "🪨"},
    {"name": "Pressed Clover", "emoji": "🍀"},
    {"name": "Tiny Postage Stub", "emoji": "🎫"},
]

SNAIL_NOTES = [
    "Crawling steadily past the clover patch.",
    "Paused under a mushroom for a quick nap.",
    "Sheltering from a light drizzle beneath a fern.",
    "Stopped to say hello to a passing beetle.",
    "Admiring a very shiny pebble on the path.",
    "Taking a slow detour around a fallen twig.",
]


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS letters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                stamp_data TEXT,
                sent_at TEXT NOT NULL,
                deliver_at TEXT NOT NULL,
                opened INTEGER DEFAULT 0,
                souvenir_name TEXT,
                souvenir_emoji TEXT
            )
            """
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(letters)").fetchall()}
        if "recipient_type" not in columns:
            conn.execute("ALTER TABLE letters ADD COLUMN recipient_type TEXT NOT NULL DEFAULT 'future_self'")
        conn.commit()


init_db()


class LetterCreate(BaseModel):
    title: str
    body: str
    stamp_data: Optional[str] = None
    delay_seconds: int  # Use 30 or 60 for testing, 86400 for 1 day, etc.
    recipient_type: str = "future_self"


def get_snail_status(letter_id: int, progress: float, delivered: bool, opened: bool) -> str:
    if opened:
        return "Resting happily outside the post office."
    if delivered:
        return "Arrived at your doorstep! Waiting for you to break the seal."
    # Deterministic cozy status that shifts roughly every 2 minutes
    bucket = int(datetime.now(timezone.utc).timestamp() // 120)
    return SNAIL_NOTES[(letter_id + bucket) % len(SNAIL_NOTES)]


@app.get("/")
def serve_home():
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/letters")
def send_letter(payload: LetterCreate):
    if not payload.title.strip() or not payload.body.strip():
        raise HTTPException(status_code=400, detail="Title and message cannot be empty.")
    if payload.recipient_type not in {"friends", "future_self"}:
        raise HTTPException(status_code=400, detail="Choose a valid postcard type.")

    now = datetime.now(timezone.utc)
    deliver_at = now + timedelta(seconds=max(10, payload.delay_seconds))

    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            """
            INSERT INTO letters (title, body, stamp_data, sent_at, deliver_at, recipient_type)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                payload.title.strip(),
                payload.body.strip(),
                payload.stamp_data,
                now.isoformat(),
                deliver_at.isoformat(),
                payload.recipient_type,
            ),
        )
        conn.commit()
        letter_id = cur.lastrowid

    return {"id": letter_id, "deliver_at": deliver_at.isoformat()}


@app.get("/api/letters")
def list_letters():
    now = datetime.now(timezone.utc)
    results = []

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM letters ORDER BY id DESC").fetchall()

    for row in rows:
        sent_at = datetime.fromisoformat(row["sent_at"])
        deliver_at = datetime.fromisoformat(row["deliver_at"])
        total = max((deliver_at - sent_at).total_seconds(), 1)
        elapsed = (now - sent_at).total_seconds()
        progress = min(max(elapsed / total, 0.0), 1.0)
        delivered = now >= deliver_at
        opened = bool(row["opened"])

        results.append(
            {
                "id": row["id"],
                "title": row["title"],
                "recipient_type": row["recipient_type"],
                "stamp_data": row["stamp_data"],
                "sent_at": row["sent_at"],
                "deliver_at": row["deliver_at"],
                "progress": round(progress, 4),
                "delivered": delivered,
                "opened": opened,
                "status_note": get_snail_status(row["id"], progress, delivered, opened),
                # Lock enforced server-side: body is withheld until deliver_at!
                "body": row["body"] if (delivered and opened) else None,
                "souvenir": (
                    {"name": row["souvenir_name"], "emoji": row["souvenir_emoji"]}
                    if opened and row["souvenir_name"]
                    else None
                ),
            }
        )

    return results


@app.post("/api/letters/{letter_id}/open")
def open_letter(letter_id: int):
    now = datetime.now(timezone.utc)

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM letters WHERE id = ?", (letter_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Letter not found.")

        deliver_at = datetime.fromisoformat(row["deliver_at"])
        if now < deliver_at:
            raise HTTPException(status_code=403, detail="Your snail hasn't arrived yet!")

        if not row["opened"]:
            souvenir = random.choice(SOUVENIRS)
            conn.execute(
                """
                UPDATE letters
                SET opened = 1, souvenir_name = ?, souvenir_emoji = ?
                WHERE id = ?
                """,
                (souvenir["name"], souvenir["emoji"], letter_id),
            )
            conn.commit()
            souvenir_out = souvenir
        else:
            souvenir_out = {
                "name": row["souvenir_name"],
                "emoji": row["souvenir_emoji"],
            }

        return {
            "id": row["id"],
            "title": row["title"],
            "body": row["body"],
            "stamp_data": row["stamp_data"],
            "souvenir": souvenir_out,
        }


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")