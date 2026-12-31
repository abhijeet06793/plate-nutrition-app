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
from datetime import date, datetime, timedelta, timezone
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

            return psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5)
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
        consumed_column = "BOOLEAN DEFAULT TRUE" if self.is_postgres else "INTEGER DEFAULT 1"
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
                    result_json TEXT NOT NULL,
                    consumed {consumed_column},
                    description TEXT,
                    correction TEXT
                )
                """
            )
            # Migration for databases made before the consumed column:
            # old scans count as consumed (their old behaviour), new
            # plate scans are inserted with consumed = NULL (not chosen).
            # Migration for databases made before description/correction:
            # they let Retry re-run a text scan with the original words.
            if self.is_postgres:
                conn.execute(
                    "ALTER TABLE scans ADD COLUMN IF NOT EXISTS "
                    "consumed BOOLEAN DEFAULT TRUE"
                )
                conn.execute(
                    "ALTER TABLE scans ADD COLUMN IF NOT EXISTS description TEXT"
                )
                conn.execute(
                    "ALTER TABLE scans ADD COLUMN IF NOT EXISTS correction TEXT"
                )
            else:
                columns = {
                    row[1] for row in conn.execute("PRAGMA table_info(scans)")
                }
                if "consumed" not in columns:
                    conn.execute(
                        "ALTER TABLE scans ADD COLUMN consumed INTEGER DEFAULT 1"
                    )
                if "description" not in columns:
                    conn.execute(
                        "ALTER TABLE scans ADD COLUMN description TEXT"
                    )
                if "correction" not in columns:
                    conn.execute(
                        "ALTER TABLE scans ADD COLUMN correction TEXT"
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
        consumed: Optional[bool] = None,
        description: Optional[str] = None,
        correction: Optional[str] = None,
    ) -> tuple[int, str]:
        """Save one result. Returns (new id, created_at ISO time)."""
        created_at = datetime.now(timezone.utc).isoformat()
        query = """
            INSERT INTO scans (kind, local_date, created_at, title, calories,
                               protein, score, image_data_url, result_json,
                               consumed, description, correction)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        # Postgres wants a real bool, SQLite wants 1/0. None = not chosen.
        consumed_value = consumed if self.is_postgres else (
            None if consumed is None else int(consumed)
        )
        values = (
            kind, local_date, created_at, title, calories, protein,
            score, image_data_url, json.dumps(result), consumed_value,
            description, correction,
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
        return [self._history_item(row) for row in rows]

    @staticmethod
    def _history_item(row) -> dict:
        consumed = row["consumed"]
        return {
            "id": row["id"],
            "kind": row["kind"],
            "localDate": row["local_date"],
            "createdAt": row["created_at"],
            "imageDataUrl": row["image_data_url"],
            # True = ate it, False = not eating, None = not chosen yet.
            "consumed": None if consumed is None else bool(consumed),
            "description": row["description"],
            "correction": row["correction"],
            "result": json.loads(row["result_json"]),
        }

    def get_scan(self, scan_id: int) -> Optional[dict]:
        with self._connect() as conn:
            row = conn.execute(
                self._sql("SELECT * FROM scans WHERE id = ?"), (scan_id,)
            ).fetchone()
        return self._history_item(row) if row is not None else None

    def set_consumption(self, scan_id: int, consumed: bool) -> Optional[dict]:
        value = consumed if self.is_postgres else int(consumed)
        with self._connect() as conn:
            cursor = conn.execute(
                self._sql("UPDATE scans SET consumed = ? WHERE id = ?"),
                (value, scan_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_scan(scan_id)

    def update_scan(
        self,
        scan_id: int,
        *,
        title: str,
        calories: float,
        protein: float,
        score: Optional[float],
        result: dict,
        image_data_url: Optional[str] = None,
        description: Optional[str] = None,
        correction: Optional[str] = None,
    ) -> Optional[dict]:
        """Replace a scan's result after Retry / correction.

        The scan keeps its id, date, time, and consumed choice, so the
        dashboard updates in place instead of counting a second meal.
        A new photo replaces the saved one only when one is given.
        """
        with self._connect() as conn:
            cursor = conn.execute(
                self._sql(
                    """
                    UPDATE scans
                    SET title = ?, calories = ?, protein = ?, score = ?,
                        result_json = ?,
                        image_data_url = COALESCE(?, image_data_url),
                        description = COALESCE(?, description),
                        correction = COALESCE(?, correction)
                    WHERE id = ?
                    """
                ),
                (
                    title, calories, protein, score, json.dumps(result),
                    image_data_url, description, correction, scan_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_scan(scan_id)

    def set_prediction(self, scan_id: int, confirmed: bool) -> Optional[dict]:
        scan = self.get_scan(scan_id)
        if scan is None:
            return None
        result = dict(scan["result"])
        result["predictionConfirmed"] = bool(confirmed)
        with self._connect() as conn:
            conn.execute(self._sql("UPDATE scans SET result_json = ? WHERE id = ?"), (json.dumps(result), scan_id))
        return self.get_scan(scan_id)

    def delete_scan(self, scan_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                self._sql("DELETE FROM scans WHERE id = ?"), (scan_id,)
            )
            return cursor.rowcount > 0

    # -------------------------------------------------------------- goals

    def get_goals(self, conn=None) -> dict:
        if conn is not None:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'goals'"
            ).fetchone()
        else:
            with self._connect() as own:
                row = own.execute(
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
        """Calories/protein/meals from today's consumed plate scans only."""
        with self._connect() as conn:
            row = conn.execute(
                self._sql(
                    """
                    SELECT COALESCE(SUM(calories), 0) AS calories,
                           COALESCE(SUM(protein), 0) AS protein,
                           COUNT(*) AS meals
                    FROM scans
                    WHERE kind = 'plate' AND consumed IS TRUE AND local_date = ?
                    """
                ),
                (local_date,),
            ).fetchone()
            goals = self.get_goals(conn)
        return {
            "calories": float(row["calories"]),
            "protein": float(row["protein"]),
            "meals": int(row["meals"]),
            "goals": goals,
        }


    def dashboard(self, local_date: str) -> dict:
        """Today + last 7 days, counting only food the user ate."""
        end = date.fromisoformat(local_date)
        start = end - timedelta(days=6)
        with self._connect() as conn:
            rows = conn.execute(
                self._sql(
                    """
                    SELECT local_date,
                           COALESCE(SUM(calories), 0) AS calories,
                           COALESCE(SUM(protein), 0) AS protein,
                           COUNT(*) AS meals
                    FROM scans
                    WHERE kind = 'plate' AND consumed IS TRUE
                      AND local_date >= ? AND local_date <= ?
                    GROUP BY local_date
                    """
                ),
                (start.isoformat(), end.isoformat()),
            ).fetchall()
        by_day = {row["local_date"]: row for row in rows}
        days = []
        for offset in range(7):
            day = start + timedelta(days=offset)
            row = by_day.get(day.isoformat())
            days.append({
                "localDate": day.isoformat(),
                "calories": float(row["calories"]) if row else 0.0,
                "protein": float(row["protein"]) if row else 0.0,
                "meals": int(row["meals"]) if row else 0,
            })
        week_calories = sum(d["calories"] for d in days)
        week_protein = sum(d["protein"] for d in days)
        logged_days = sum(1 for d in days if d["meals"] > 0)
        # pending + goals on the SAME connection: one Neon round trip
        # set instead of opening new connections (cold/slow before).
        with self._connect() as conn:
            pending = conn.execute(self._sql(
                "SELECT COUNT(*) AS n FROM scans WHERE kind = 'plate' "
                "AND consumed IS NULL AND local_date = ?"), (local_date,)).fetchone()
            goals = self.get_goals(conn)
        return {
            "localDate": local_date,
            "today": days[-1],
            "days": days,
            "weekCalories": week_calories,
            "weekProtein": week_protein,
            "weekMeals": sum(d["meals"] for d in days),
            "averageCalories": week_calories / logged_days if logged_days else 0,
            "averageProtein": week_protein / logged_days if logged_days else 0,
            "loggedDays": logged_days,
            "pendingMeals": int(pending["n"]),
            "caloriesLeft": max(0.0, goals["calories"] - days[-1]["calories"]),
            "goals": goals,
        }
