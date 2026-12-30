"""History storage: Postgres in the cloud, SQLite on your own computer.

Why two databases?
- On Google Cloud Run the server disk is temporary. When the app sleeps
  or restarts, files on that disk are gone. So history must live in an
  outside database: Postgres (for example Neon free), set with the
  DATABASE_URL environment variable.
- On your own computer, a simple SQLite file is enough. It is used
  automatically when DATABASE_URL is empty.

Both use the same tables and the same methods below, so the rest of
the app does not care which one is active.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_GOALS = {"calories": 2000.0, "protein": 80.0}


class Database:
    """Saves scans, goals, and today's totals.

    Give it a Postgres URL (database_url) for cloud hosting, or leave
    the URL empty and it uses the SQLite file at db_path.
    """

    def __init__(self, db_path: Path, database_url: str = "") -> None:
        self.db_path = Path(db_path)
        self.database_url = database_url.strip()
        # Some providers write postgres:// ; psycopg wants postgresql://
        if self.database_url.startswith("postgres://"):
            self.database_url = "postgresql://" + self.database_url[len("postgres://"):]
        self.is_postgres = bool(self.database_url)

    # ------------------------------------------------------------ connect

    def _connect(self):
        if self.is_postgres:
            # Imported here so local SQLite use needs no Postgres driver.
            import psycopg
            from psycopg.rows import dict_row

            return psycopg.connect(self.database_url, row_factory=dict_row)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _sql(self, query: str) -> str:
        """SQLite writes ? for values, Postgres writes %s. Same query."""
        return query.replace("?", "%s") if self.is_postgres else query

    # --------------------------------------------------------------- init

    def init(self) -> None:
        id_column = (
            "BIGSERIAL PRIMARY KEY" if self.is_postgres
            else "INTEGER PRIMARY KEY AUTOINCREMENT"
        )
        number = "DOUBLE PRECISION" if self.is_postgres else "REAL"
        with self._connect() as conn:
            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS scans (
                    id {id_column},
                    kind TEXT NOT NULL,
                    local_date TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    calories {number} NOT NULL DEFAULT 0,
                    protein {number} NOT NULL DEFAULT 0,
                    score {number},
                    image_data_url TEXT,
                    result_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )

    # -------------------------------------------------------------- scans

    def insert_scan(
        self,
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
        query = """
            INSERT INTO scans (kind, local_date, created_at, title, calories,
                               protein, score, image_data_url, result_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        values = (
            kind, local_date, created_at, title, calories, protein,
            score, image_data_url, json.dumps(result),
        )
        with self._connect() as conn:
            if self.is_postgres:
                row = conn.execute(
                    self._sql(query) + " RETURNING id", values
                ).fetchone()
                return int(row["id"]), created_at
            cursor = conn.execute(query, values)
            return int(cursor.lastrowid), created_at

    def list_history(self, limit: int = 100) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                self._sql("SELECT * FROM scans ORDER BY id DESC LIMIT ?"),
                (limit,),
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

    def delete_scan(self, scan_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                self._sql("DELETE FROM scans WHERE id = ?"), (scan_id,)
            )
            return cursor.rowcount > 0

    # -------------------------------------------------------------- goals

    def get_goals(self) -> dict:
        with self._connect() as conn:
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

    def save_goals(self, calories: float, protein: float) -> dict:
        goals = {"calories": float(calories), "protein": float(protein)}
        with self._connect() as conn:
            conn.execute(
                self._sql(
                    "INSERT INTO settings (key, value) VALUES ('goals', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                ),
                (json.dumps(goals),),
            )
        return goals

    # -------------------------------------------------------------- today

    def today_totals(self, local_date: str) -> dict:
        """Calories/protein/meals from today's plate scans only."""
        with self._connect() as conn:
            row = conn.execute(
                self._sql(
                    """
                    SELECT COALESCE(SUM(calories), 0) AS calories,
                           COALESCE(SUM(protein), 0) AS protein,
                           COUNT(*) AS meals
                    FROM scans
                    WHERE kind = 'plate' AND local_date = ?
                    """
                ),
                (local_date,),
            ).fetchone()
        return {
            "calories": float(row["calories"]),
            "protein": float(row["protein"]),
            "meals": int(row["meals"]),
        }
