"""SQLite storage (Python standard library only, no extra dependency).

Saves every plate/fridge result and the daily goals, so History and
Today come from the backend, not from the browser.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_GOALS = {"calories": 2000.0, "protein": 80.0}


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS scans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                local_date TEXT NOT NULL,
                created_at TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                calories REAL NOT NULL DEFAULT 0,
                protein REAL NOT NULL DEFAULT 0,
                score REAL,
                image_data_url TEXT,
                result_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )


def insert_scan(
    db_path: Path,
    *,
    kind: str,
    local_date: str,
    title: str,
    calories: float,
    protein: float,
    score: Optional[float],
    image_data_url: Optional[str],
    result: dict,
) -> tuple[int, str]:
    """Save one result. Returns (new id, created_at ISO time)."""
    created_at = datetime.now(timezone.utc).isoformat()
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO scans (kind, local_date, created_at, title, calories,
                               protein, score, image_data_url, result_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                kind,
                local_date,
                created_at,
                title,
                calories,
                protein,
                score,
                image_data_url,
                json.dumps(result),
            ),
        )
        return int(cursor.lastrowid), created_at


def list_history(db_path: Path, limit: int = 100) -> list[dict]:
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM scans ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [
        {
            "id": row["id"],
            "kind": row["kind"],
            "localDate": row["local_date"],
            "createdAt": row["created_at"],
            "imageDataUrl": row["image_data_url"],
            "result": json.loads(row["result_json"]),
        }
        for row in rows
    ]


def delete_scan(db_path: Path, scan_id: int) -> bool:
    with _connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM scans WHERE id = ?", (scan_id,))
        return cursor.rowcount > 0


def get_goals(db_path: Path) -> dict:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = 'goals'"
        ).fetchone()
    if row is None:
        return dict(DEFAULT_GOALS)
    try:
        goals = json.loads(row["value"])
        return {
            "calories": float(goals["calories"]),
            "protein": float(goals["protein"]),
        }
    except (ValueError, KeyError, TypeError):
        return dict(DEFAULT_GOALS)


def save_goals(db_path: Path, calories: float, protein: float) -> dict:
    goals = {"calories": float(calories), "protein": float(protein)}
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('goals', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(goals),),
        )
    return goals


def today_totals(db_path: Path, local_date: str) -> dict:
    """Calories/protein/meals from today's plate scans only."""
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(calories), 0) AS calories,
                   COALESCE(SUM(protein), 0) AS protein,
                   COUNT(*) AS meals
            FROM scans
            WHERE kind = 'plate' AND local_date = ?
            """,
            (local_date,),
        ).fetchone()
    return {
        "calories": float(row["calories"]),
        "protein": float(row["protein"]),
        "meals": int(row["meals"]),
    }
