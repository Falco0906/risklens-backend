from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from dotenv import load_dotenv
import sqlite3
import json
import os
import openai
from threading import Lock

load_dotenv()
openai.api_key = os.getenv("OPENAI_API_KEY")

app = FastAPI(title="RiskLens Backend")

# ---------------- CORS ----------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------- DB ----------------
DB_LOCK = Lock()

def get_db():
    conn = sqlite3.connect("risklens.db", check_same_thread=False)
    return conn

with get_db() as conn:
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_system TEXT,
        event_type TEXT,
        severity TEXT,
        description TEXT,
        raw_json TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)
    conn.commit()

# ---------------- MODELS ----------------
class Event(BaseModel):
    source_system: str
    event_type: str
    severity: str
    description: str
    raw_json: dict

# ---------------- ROUTES ----------------
@app.get("/")
def health():
    return {"status": "RiskLens backend running"}

@app.post("/events")
def ingest_event(event: Event):
    with DB_LOCK:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO events
            (source_system, event_type, severity, description, raw_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                event.source_system.lower(),
                event.event_type,
                event.severity.lower(),
                event.description,
                json.dumps(event.raw_json)
            )
        )
        conn.commit()
        conn.close()
    return {"status": "event stored"}

@app.get("/events")
def get_events():
    with DB_LOCK:
        conn = get_db()
        cursor = conn.cursor()
        rows = cursor.execute(
            """
            SELECT source_system, event_type, severity, description, created_at
            FROM events
            ORDER BY created_at DESC
            LIMIT 50
            """
        ).fetchall()
        conn.close()

    return [
        {
            "source_system": r[0],
            "event_type": r[1],
            "severity": r[2],
            "description": r[3],
            "created_at": r[4],
        }
        for r in rows
    ]

@app.get("/summary")
def ai_summary():
    with DB_LOCK:
        conn = get_db()
        cursor = conn.cursor()
        rows = cursor.execute(
            """
            SELECT event_type, severity, description
            FROM events
            ORDER BY created_at DESC
            LIMIT 30
            """
        ).fetchall()
        conn.close()

    if not rows:
        return {"summary": "No critical operational risks detected.", "mode": "fallback"}

    events_text = "\n".join(
        f"- [{r[1]}] {r[0]}: {r[2]}"
        for r in rows
    )

    prompt = f"""
You are an operations risk analyst for a large e-commerce company.

From the following internal HR and Finance events:
- Ignore routine noise
- Identify the TOP risks that could disrupt supply chain execution

Explain:
- What is happening
- Why it matters
- What could break next

Events:
{events_text}
"""

    try:
        response = openai.ChatCompletion.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3
        )

        return {
            "summary": response.choices[0].message.content.strip(),
            "mode": "ai"
        }

    except Exception:
        return {
            "summary": (
                "Operational risk signals detected.\n\n"
                "• Finance approval delays may block supplier payments.\n"
                "• HR hiring slowdowns may reduce fulfillment capacity.\n\n"
                "Immediate review recommended."
            ),
            "mode": "fallback",
            "note": "AI quota unavailable — deterministic fallback used"
        }
